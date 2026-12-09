"""Final PLY compatibility plus independent mesh hit/miss checks."""
from contextlib import redirect_stdout
import errno
from io import StringIO
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import trimesh
from mkgraticule_planet import _rust, mkgraticule
from mkgraticule_planet.cli import main
from mkgraticule_planet._rust import rust_points

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks"))
from validate_ply_outputs import compare


class RustPLY(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(shutil.which("mkgraticule-ray"))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)

    def test_auto_prefers_embree_then_bundled_rust_then_trimesh(self):
        model = self.work / "mesh.obj"
        trimesh.creation.icosphere(subdivisions=1).export(model)
        executable = Path(shutil.which("mkgraticule-ray"))
        bundled = self.work / "libexec" / "mkgraticule-planet" / "bin" / executable.name
        bundled.parent.mkdir(parents=True)
        shutil.copy2(executable, bundled)
        options = dict(input_mesh=model, grid=(90, 45), res=(15, 15), metadata=True)
        result_file = self.work / "auto.ply"

        with patch.object(sys, "prefix", str(self.work)):
            embree = mkgraticule(result_file, **options)
            self.assertEqual(embree.ray_engine, "embree")
            with patch.dict(sys.modules, {"trimesh.ray.ray_pyembree": None}):
                log = StringIO()
                args = [str(result_file), "-mesh", str(model), "-g", "90", "45", "-r", "15", "15", "-meta"]
                with (
                    redirect_stdout(log),
                    patch.object(sys, "argv", ["mkgraticule", *args]),
                    patch.object(subprocess, "check_output", wraps=subprocess.check_output) as probe,
                ):
                    main()
                probe.assert_called_once()
                self.assertEqual(probe.call_args.args[0], [bundled, "--version"])
                self.assertIn("[INFO] Embree is unavailable. Using the bundled Rust ray intersector.", log.getvalue())
                self.assertNotIn("[WARN] Embree", log.getvalue())
                self.assertIn("(rust)", log.getvalue())
                self.assertIn('comment mkgraticule ray_engine="rust"', result_file.read_text(encoding="utf-8"))
                reference_file = self.work / "trimesh.ply"
                mkgraticule(reference_file, ray_engine="trimesh", **options)
                report = compare(reference_file, result_file)
                self.assertTrue(report["passed"], report)


    def test_auto_skips_unusable_bundled_rust(self):
        model = self.work / "mesh.obj"
        trimesh.creation.icosphere(subdivisions=1).export(model)
        executable = Path(shutil.which("mkgraticule-ray"))
        bundled = self.work / "libexec" / "mkgraticule-planet" / "bin" / executable.name
        bundled.parent.mkdir(parents=True)
        bundled.touch()
        result_file = self.work / "auto.ply"
        args = [str(result_file), "-mesh", str(model), "-g", "90", "45", "-r", "15", "15", "-meta"]
        outcomes = (
            ("exit status 7", {"side_effect": subprocess.CalledProcessError(7, "mkgraticule-ray", stderr="")}),
            ("expected MKGRAY01", {"return_value": "mkgraticule-ray 2.2.0 UNKNOWN\n"}),
            ("Permission denied", {"side_effect": PermissionError(errno.EACCES, "Permission denied")}),
            ("Exec format error", {"side_effect": OSError(errno.ENOEXEC, "Exec format error")}),
        )
        with (
            patch.object(sys, "prefix", str(self.work)),
            patch.dict(sys.modules, {"trimesh.ray.ray_pyembree": None}),
            patch.object(
                trimesh.ray.ray_pyembree.RayMeshIntersector,
                "intersects_location",
                side_effect=AssertionError("Fallback used Embree"),
            ),
        ):
            for reason, outcome in outcomes:
                with self.subTest(reason=reason), patch.object(subprocess, "check_output", **outcome) as probe:
                    log = StringIO()
                    with redirect_stdout(log), patch.object(sys, "argv", ["mkgraticule", *args]):
                        main()
                    probe.assert_called_once()
                    messages = log.getvalue()
                    warnings = [
                        "[WARN] Embree intersector is not available",
                        "[WARN] Embree initialization failed:",
                        "[WARN] Bundled Rust intersector is unavailable:",
                        "[WARN] Falling back to the trimesh/rtree ray intersector",
                    ]
                    positions = [messages.index(warning) for warning in warnings]
                    self.assertEqual(positions, sorted(positions))
                    self.assertIn(reason, log.getvalue())
                    self.assertIn("(trimesh)", log.getvalue())
                    self.assertIn('comment mkgraticule ray_engine="trimesh"', result_file.read_text(encoding="utf-8"))

                    with self.assertRaises(RuntimeError) as error:
                        mkgraticule(result_file, input_mesh=model, grid=(90, 45), res=(15, 15), ray_engine="rust")
                    self.assertIn(str(bundled), str(error.exception))
                    self.assertIn(reason, str(error.exception))

    def test_rust_calculation_decodes_invalid_utf8(self):
        mesh = trimesh.creation.icosphere(subdivisions=1)
        binary = self.work / "mkgraticule-ray"
        run = subprocess.run

        def run_bad_backend(command, **kwargs):
            self.assertEqual(command[0], binary)
            code = "import sys; sys.stderr.buffer.write(b'ray failure: \\xff\\xfe\\xfd'); sys.exit(5)"
            return run([sys.executable, "-c", code], **kwargs)

        with patch.object(subprocess, "run", side_effect=run_bad_backend):
            with self.assertRaises(RuntimeError) as error:
                rust_points(mesh, np.array([[1., 0., 0.]]), np.zeros(3), 4., 0., 1, backend=(binary, "2.2.0"))
        self.assertIn(str(binary), str(error.exception))
        self.assertIn("ray failure: \ufffd\ufffd\ufffd", str(error.exception))

    def test_auto_falls_back_when_bundled_rust_probe_times_out(self):
        model = self.work / "mesh.obj"
        trimesh.creation.icosphere(subdivisions=1).export(model)
        output = self.work / "auto.ply"
        check_output = subprocess.check_output
        kwargs = dict(input_mesh=model, grid=(90, 45), res=(15, 15))

        with (
            patch.object(sys, "prefix", str(self.work)),
            patch.dict(sys.modules, {"trimesh.ray.ray_pyembree": None}),
            patch.object(_rust, "_RUST_PROBE_TIMEOUT", 0.1),
        ):
            bundled = _rust.bundled_rust_binary()
            bundled.parent.mkdir(parents=True)
            bundled.touch()

            def check_slow_backend(command, **options):
                self.assertEqual(command, [bundled, "--version"])
                self.assertEqual(options["timeout"], 0.1)
                return check_output([sys.executable, "-c", "import time; time.sleep(10)"], **options)

            args = [str(output), "-mesh", str(model), "-g", "90", "45", "-r", "15", "15", "-meta"]
            log = StringIO()
            with patch.object(subprocess, "check_output", side_effect=check_slow_backend):
                with redirect_stdout(log), patch.object(sys, "argv", ["mkgraticule", *args]):
                    main()
                reason = "did not respond to --version within 0.1 seconds"
                self.assertIn(reason, log.getvalue())
                self.assertIn("(trimesh)", log.getvalue())
                self.assertIn('comment mkgraticule ray_engine="trimesh"', output.read_text(encoding="utf-8"))

                with self.assertRaises(RuntimeError) as error:
                    mkgraticule(output, **kwargs, ray_engine="rust")
                self.assertIn(str(bundled), str(error.exception))
                self.assertIn(reason, str(error.exception))

                with patch.dict(sys.modules, {"rtree": None}):
                    with self.assertRaises(RuntimeError) as error:
                        mkgraticule(output, **kwargs)
                    self.assertIn(reason, str(error.exception))
                    self.assertIn(str(bundled), str(error.exception))
                    self.assertNotIn("--ray-engine rust", str(error.exception))

                    bundled.unlink()
                    with self.assertRaises(RuntimeError) as error:
                        mkgraticule(output, **kwargs)
                    self.assertIn("--ray-engine rust", str(error.exception))

    def test_auto_ignores_rust_on_path(self):
        model = self.work / "mesh.obj"
        trimesh.creation.icosphere(subdivisions=1).export(model)
        result_file = self.work / "auto.ply"
        with (
            patch.object(sys, "prefix", str(self.work)),
            patch.dict(sys.modules, {"trimesh.ray.ray_pyembree": None}),
            patch.object(subprocess, "check_output", wraps=subprocess.check_output) as probe,
        ):
            self.assertIsNotNone(shutil.which("mkgraticule-ray"))
            fallback = mkgraticule(result_file, input_mesh=model, grid=(90, 45), res=(15, 15))
        probe.assert_not_called()
        self.assertEqual(fallback.ray_engine, "trimesh")
        self.assertEqual(fallback.metadata["ray_engine"], "trimesh")

    def test_exterior_first_hit_and_open_mesh(self):
        vertices = [[0, -2, -2], [0, 2, -2], [0, 0, 2], [1,-2,-2],[1,2,-2],[1,0,2]]
        mesh = trimesh.Trimesh(vertices=vertices, faces=[[0,1,2],[3,4,5],[0,0,0]], process=False)
        d = np.array([[1.,0,0],[-1.,0,0],[0.,1.,0]])
        points, hit, _ = rust_points(mesh,d,np.zeros(3),4.,.125,1)
        np.testing.assert_equal(hit,[True,True,False])
        np.testing.assert_allclose(points[:2], [[1.125,0,0],[-.125,0,0]])
        self.assertTrue(np.isnan(points[2]).all())

    def test_equivalence_including_seams_offsets_and_threads(self):
        mesh = trimesh.creation.icosphere(subdivisions=2)
        mesh.vertices *= (3,2,1)
        mesh.vertices += (.03,.015,-.017)
        # Remove a cap to exercise misses and broken polylines as well.
        for shape in ("closed", "open"):
            if shape == "open":
                mesh.update_faces(mesh.triangles_center[:,0] < 2.2)
            path = self.work / f"{shape}.obj"
            mesh.export(path)
            for tube in (0, .01):
                opts = dict(input_mesh=path, grid=(45,45), res=(6,6), batch_size=23,
                            origin=(.1,0,0), color=(50,20,17), tube_radius=tube, offset_fraction=.001)
                reference = self.work / "embree.ply"
                ref = mkgraticule(reference, ray_engine="embree", **opts)
                for engine, threads in (("trimesh","1"),("rust","1"),("rust","3")):
                    with self.subTest(shape=shape, tube=tube, engine=engine, threads=threads):
                        out = self.work / "candidate.ply"
                        with patch.dict(os.environ, MKGRATICULE_RUST_THREADS=threads):
                            result=mkgraticule(out,ray_engine=engine,**opts)
                        self.assertEqual(result.metadata["ray_misses"],ref.metadata["ray_misses"])
                        report=compare(reference,out)
                        self.assertTrue(report["passed"],report)
                        if engine=="rust":
                            cli=self.work/"cli.ply"
                            subprocess.run([sys.executable,"-m","mkgraticule_planet",str(cli),"-mesh",str(path),
                                            "-g","45","45","-r","6","6","-rbatch","23","-rorig",".1","0","0",
                                            "-ofrac",".001","-prgb","50,20,17","-trad",str(tube),
                                            "--ray-engine","rust"],check=True,stdout=subprocess.DEVNULL)
                            self.assertEqual(out.read_bytes(),cli.read_bytes())
