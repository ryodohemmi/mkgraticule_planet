"""Final PLY compatibility plus independent mesh hit/miss checks."""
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
from mkgraticule_planet import mkgraticule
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
