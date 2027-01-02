"""Core API, kernel and geometry regression tests without reference dependencies."""
from contextlib import closing, redirect_stdout
from hashlib import sha256
from importlib.util import find_spec
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from osgeo import gdal, ogr, osr
from mkgraticule_planet import get_body_radii, list_bodies, mkgraticule
from mkgraticule_planet import _cli
from mkgraticule_planet._cli import _plot_ply_quick_view
from mkgraticule_planet._kernels import DateToken, TextKernelStore
from mkgraticule_planet._shape import ellipsoid_points


class V2Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.kernel = self.directory / "mission.tf"
        self.kernel.write_bytes(b"KPL/FK\r\nBODY401_RADII = 0\r\n\\begindata\r\n"
                                b"NAIF_BODY_NAME += 'Demo Body'\r\nNAIF_BODY_CODE += 401\r\n"
                                b"BODY401_RADII = ( 3d0, 2, 1 )\r\n"
                                b"X = (10 @1972-JAN-1)\r\nx = 'Can''t //'\r\n")

    def test_crs_checks_api(self):
        # The API has no command line to correct, so callers must be able to catch these
        # errors, and a rejected CRS must not replace their file.
        output = self.directory / "grid.gpkg"
        output.write_bytes(b"original")
        definition = self.directory / "moon.prj"
        definition.write_text("+proj=laea +lat_0=30 +R=1737400\n", encoding="utf-8")
        polar = self.directory / "polar.prj"
        polar.write_text("+proj=stere +lat_0=90 +lat_ts=-70 +R=1737400\n", encoding="utf-8")
        options = dict(grid=(10, 10), res=(5, 5), extent=(0, 70, 20, 50))
        for srs, override, error, message in (
            ("+proj=laea +lat_0=30 +R=1737400", dict(lat_orig=45), ValueError, "PROJ string"),
            (definition, dict(lat_orig=45), ValueError, "PROJ string"),
            ("IAU_2015:30110", dict(lat_sp=90), RuntimeError, "Allowed: -90 < --lat-sp < 90"),
            ("+proj=eqc +lat_ts=90 +R=1737400", {}, RuntimeError, "Allowed: -90 < [+]lat_ts < 90"),
            (polar, {}, RuntimeError, "[+]lat_0=90 becomes [+]lat_0=-90"),
        ):
            for dry_run in (False, True):
                with self.subTest(srs=srs, dry_run=dry_run):
                    with self.assertRaisesRegex(error, message):
                        mkgraticule(output, srs=srs, dry_run=dry_run, **override, **options)
                    self.assertEqual(output.read_bytes(), b"original")
        with self.assertRaisesRegex(RuntimeError, "-45 < latitude <= 90"):
            mkgraticule(output, srs="+proj=pconic +lat_1=30 +lat_2=60 +R=1737400", dry_run=True,
                        **{**options, "extent": (0, 70, 20, -50)})
        for dry_run in (True, False):
            # Callers get the QGIS warning in the result, because the API prints nothing.
            result = mkgraticule(output, srs="+proj=merc +ellps=WGS84 +over", dry_run=dry_run, **options)
            self.assertEqual(sum("QGIS can" in text and "ignore +over" in text for text in result.warnings), 1)
        mkgraticule(output, srs="IAU_2015:30180", lat_orig=60, **options)
        ds = ogr.Open(str(output))
        layer = ds.GetLayer(0)
        # The new origin is at 60 degrees north, and the CRS is no longer the registered one.
        parallel = next(feature for feature in layer if feature["lat"] == 60)
        self.assertAlmostEqual(parallel.GetGeometryRef().GetY(0), 0, places=4)
        self.assertIsNone(layer.GetSpatialRef().GetAuthorityCode(None))

    def test_vector_fid_api(self):
        source = self.directory / "areas.geojson"
        source.write_text(json.dumps({"type": "FeatureCollection", "features": [
            {"type": "Feature", "id": i, "properties": {},
             "geometry": {"type": "LineString", "coordinates": [[x, 1], [x+2, 4]]}}
            for i, x in [(5, 1), (17, 21)]]}))
        result = mkgraticule(self.directory / "grid.gpkg", vector=source, fid=17)
        self.assertEqual(result.metadata["fid"], 17)
        self.assertEqual(result.metadata["extent"], "20 5 25 0")

    def test_vector_api(self):
        source = self.directory / "moon.gpkg"
        mkgraticule(source, srs="IAU_2015:30100", extent=(0, 10, 10, 0), layer="sites")
        output = self.directory / "grid.gpkg"
        with self.assertRaisesRegex(ValueError, "--fid"):
            mkgraticule(output, vector=source, fid=True)
        with self.assertRaisesRegex(ValueError, "FID"):
            mkgraticule(output, vector=source, fid=9999)
        plan = mkgraticule(output, vector=source, vector_layer="sites", dry_run=True)
        self.assertFalse(output.exists())
        result = mkgraticule(output, vector=source, vector_layer="sites")
        self.assertEqual(plan.metadata["extent"], "0 10 10 0")
        self.assertEqual(result.metadata["extent"], plan.metadata["extent"])
        ds = ogr.Open(str(output))
        self.assertAlmostEqual(ds.GetLayer(0).GetSpatialRef().GetSemiMajor(), 1737400)
        for conflict in (dict(kernel_generic=True, body="MOON"), dict(input_mesh="test.obj"),
                         dict(lat_orig=30), dict(raster_tolerance=0)):
            with self.assertRaisesRegex(ValueError, "--vector"):
                mkgraticule(output, vector=source, **conflict)

    def test_raster_api(self):
        raster = self.directory / "rotated.tif"
        ds = gdal.GetDriverByName("GTiff").Create(str(raster), 10, 10, 1)
        ds.SetGeoTransform((0.5, 1, 1, 10, 1, -1))
        crs = osr.SpatialReference()
        crs.SetFromUserInput("IAU_2015:30100")
        ds.SetSpatialRef(crs)
        ds = None
        output = self.directory / "grid.gpkg"
        for conflict in (dict(srs="EPSG:4326"), dict(extent=(0, 90, 360, -90)),
                         dict(kernel_generic=True, body="MOON"), dict(input_mesh="test.obj")):
            with self.assertRaisesRegex(ValueError, "--raster"):
                mkgraticule(output, raster=raster, **conflict)
        plan = mkgraticule(output, raster=raster, dry_run=True)
        self.assertEqual(plan.metadata["extent"], "0 20 25 0")
        with self.assertRaisesRegex(ValueError, "raster-tolerance"):
            mkgraticule(output, raster=raster, raster_tolerance=1.5, dry_run=True)
        self.assertFalse(output.exists())
        with patch.object(_cli, "_show_quick_view") as view:
            result = mkgraticule(output, raster=raster, qview=True)
            view.assert_called_once()
        self.assertEqual(result.feature_counts["lines"], 11)
        ds = ogr.Open(str(output))
        self.assertAlmostEqual(ds.GetLayer(0).GetSpatialRef().GetSemiMajor(), 1737400)
        self.assertEqual(result.metadata["extent"], plan.metadata["extent"])
        self.assertCountEqual([f.GetGeometryRef().GetEnvelope() for f in ds.GetLayer(0)],
                              [(x, x, 0, 20) for x in range(0, 26, 5)] +
                              [(0, 25, y, y) for y in range(0, 21, 5)])

    def test_raster_api_bounds(self):
        sphere = "+R=1737400 +units=m +type=crs"
        cases = [((9.9988, 0.002, 0, 1, 0, -0.01), 1, 100, "EPSG:4326", (1, 1), "9 1 10 0"),
                 ((9.999999998, 4e-10, 0, 1, 0, -0.01), 10, 100, "EPSG:4326", (5, 1), "5 1 15 0"),
                 ((-5e6, 2000, 0, 2e6, 0, -1000), 1000, 1000, "+proj=sinu " + sphere, (5, 5), "-180 60 -115 30"),
                 ((1737300, 1000, 0, 20000, 0, -2000), 10, 10, "+proj=ortho +lat_0=0 " + sphere, (5, 5), "85 5 90 0")]
        for transform, width, height, crs, grid, extent in cases:
            with self.subTest(extent=extent):
                raster = self.directory / "bounds.vrt"
                ds = gdal.GetDriverByName("VRT").Create(str(raster), width, height, 1)
                ds.SetGeoTransform(transform)
                srs = osr.SpatialReference()
                srs.SetFromUserInput(crs)
                ds.SetSpatialRef(srs)
                ds = None
                plan = mkgraticule(self.directory / "bounds.gpkg", raster=raster, grid=grid, dry_run=True)
                self.assertEqual(plan.metadata["extent"], extent)

    def test_ply_ascii_matches_previous_writer(self):
        # Near-pole wrapped line, then a line with leading and internal misses.
        points = np.array([
            [0.001, 0., 1048576.],
            [0., 0.001, 1048576.125],
            [-0.001, 0., 1048576.],
            [0., -0.001, 1048575.875],
            [4194304., 1., 2.],
            [4194305., 2., 3.],
            [4194306., 3., 4.],
            [4194307., 4., 5.],
            [4194308., 4., 5.],
            [4194309., 4., 5.],
        ])
        mask = np.array([True, True, True, True, False, True, False, True, True, False])
        ranges = [(0, 4), (4, 10)]
        specs = [{"wrap": True}, {"wrap": False}]
        vertices, edges, lines = _cli._build_ply_vertices_and_edges(points, mask, ranges, specs)
        metadata = {"ray_engine": "rust", "ray_misses": 3}
        self.assertEqual([list(line) for line in lines], [[0, 1, 2, 3, 0], [7, 8]])
        color = (50, 20, 17)
        edge_file = self.directory / "edges.ply"
        _cli._write_ply_edges(edge_file, vertices, edges, color, metadata)
        tube_file = self.directory / "tube.ply"
        tube_vertices, faces = _cli._make_tube_mesh_from_polylines(points, lines, .125, segments=3)
        _cli._write_ply_mesh(tube_file, tube_vertices, faces, color, metadata)

        # Baseline ASCII from 17d52da, including metadata and the order of caps and faces.
        for path, digest in (
            (edge_file, "aa1eb8a1ef066595342f346a2e11d960cd3364c7ea340cdffbd403f695b706d3"),
            (tube_file, "3ea2199682128876fb759053125d4fc2be5a0cdf6acdb527738b33342c209cd7"),
        ):
            with self.subTest(output=path.name):
                content = path.read_text(encoding="utf-8")
                self.assertIn('comment mkgraticule ray_engine="rust"\n', content)
                self.assertEqual(sha256(content.encode("utf-8")).hexdigest(), digest)

    def test_pool_is_atomic_and_case_sensitive(self):
        store = TextKernelStore()
        store.load(self.kernel)
        self.assertEqual(store.values["x"], ("Can't //",))
        self.assertEqual(store.values["X"], (10, DateToken("@1972-JAN-1")))
        bad = self.directory / "bad"
        for raw in (b"DAF/PCK", b"DAS/DSK", b"KPL/MK", b"\0",
                    b"\\begindata\nKERNELS_TO_LOAD = 'other'",
                    b"\\begindata\nX = 1\nY = (1 'a')", b"\\begindata\nX = (",
                    b"\\begindata\nEMPTY = ()"):
            bad.write_bytes(raw)
            with self.assertRaises(ValueError):
                store.load(bad)
            self.assertEqual(len(store.sources), 1)
            self.assertIsInstance(store.values["X"][1], DateToken)

    def test_names_and_precedence(self):
        self.assertEqual(get_body_radii("  demo   body", kernel_generic=True, kernel=self.kernel), (3, 2, 1))
        self.assertEqual(list_bodies(kernel=self.kernel), {401: "Demo Body"})
        self.assertEqual(get_body_radii(401, kernel_generic=True), (13, 11.4, 9.1))
        with self.assertRaisesRegex(ValueError, "Unknown"):
            get_body_radii("demo body", kernel_generic=True)
        self.kernel.write_text("\\begindata\nBODY1234567_RADII = (1 2 3)\n")
        self.assertEqual(list_bodies(kernel=self.kernel), {1234567: None})
        for values in ("1 2", "1 -2 3", "1 0 3", "'a' 'b' 'c'", "1 1 1D999"):
            self.kernel.write_text(f"\\begindata\nBODY1234567_RADII = ({values})\n")
            with self.assertRaises(ValueError):
                get_body_radii(1234567, kernel=self.kernel)

    def test_replaced_date_radius_provenance(self):
        original = self.kernel.read_text()
        self.kernel.write_text(original + "BODY401_RADII = @1972-JAN-1\nBODY401_RADII = (3 2 1)\n")
        result = mkgraticule(self.directory / "history.ply", kernel=self.kernel, body=401,
                             dry_run=True, metadata=True)
        self.assertEqual(result.metadata["radii_definitions"][-2]["values"], ({"date": "@1972-JAN-1"},))

    def test_cli_and_api_analytic(self):
        for first, second, body in (("-kgen", "-k", "-b"), ("--kernel-generic", "--kernel", "--body")):
            for radius in (0, .02):
                cli = self.directory / "cli.ply"
                command = [sys.executable, "-m", "mkgraticule_planet", second, str(self.kernel), first,
                           body, "401", "-g", "20", "20", "-r", "5", "5", "-trad", str(radius), str(cli)]
                out = subprocess.check_output(command, text=True)
                self.assertLess(out.index("pck00011.tpc"), out.index("mission.tf"))
                api = self.directory / "api.ply"
                with redirect_stdout(io.StringIO()) as capture, patch.object(sys, "argv", None), patch("builtins.input", side_effect=AssertionError):
                    result = mkgraticule(api, body=401, kernel=self.kernel, kernel_generic=True, grid=(20,20),
                                         res=(5,5), tube_radius=radius)
                self.assertEqual(capture.getvalue(), "")
                self.assertEqual(cli.read_bytes(), api.read_bytes())
                self.assertIsNone(result.ray_engine)
                self.assertGreater(result.vertex_count, 0)
                self.assertGreater(result.face_count if radius else result.edge_count, 0)
                self.assertEqual(result.metadata["original_radii_km"], (3, 2, 1))
                self.assertEqual(result.metadata["radii_definitions"][-1]["order"], 2)

    def test_analytic_ply_quick_view_uses_saved_centerlines(self):
        output = self.directory / "grid.ply"
        options = dict(kernel=self.kernel, body=401, grid=(90, 45), res=(30, 20),
                       extent=(-180, 80, 180, -80))
        mkgraticule(output, **options)
        header, data = output.read_text().split("end_header\n", 1)
        count = int(next(line.split()[2] for line in header.splitlines() if line.startswith("element vertex ")))
        rows = [line.split() for line in data.splitlines()]
        vertices = np.array([row[:3] for row in rows[:count]], dtype=float)
        edges = np.array([row[:2] for row in rows[count:]], dtype=int)

        for radius, element in ((0, "edge"), (0.02, "face")):
            with self.subTest(tube_radius=radius):
                output.write_bytes(b"original")

                def check_preview(path, preview):
                    self.assertEqual(Path(path), output)
                    self.assertIn(f"element {element} ", output.read_text())
                    points, polylines = preview
                    segments = [(a, b) for line in polylines for a, b in zip(line, line[1:])]
                    np.testing.assert_allclose(points[segments], vertices[edges], atol=5.1e-10)

                with patch("mkgraticule_planet._cli._show_quick_view", side_effect=check_preview) as view:
                    mkgraticule(output, **options, tube_radius=radius, qview=True)
                view.assert_called_once()

        with patch("mkgraticule_planet._cli._show_quick_view") as view, \
             patch("mkgraticule_planet._cli.os.replace", side_effect=PermissionError("locked")):
            with self.assertRaisesRegex(RuntimeError, "Cannot replace"):
                mkgraticule(output, **options, qview=True)
        view.assert_not_called()

    @unittest.skipUnless(find_spec("matplotlib"), "Matplotlib is not installed")
    def test_ply_quick_view_renders_uneven_centerlines(self):
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure

        points = np.array([[0, 0, 0], [1, 2, 0], [2, 2, 0], [np.nan] * 3, [3, 0, 0], [4, 2, 0]])
        fig = Figure()
        _plot_ply_quick_view(fig, "grid.ply", points, [[0, 1, 2], [4, 5]])
        FigureCanvasAgg(fig).draw()
        ax = fig.axes[0]
        segments = ax.collections[0].get_segments()
        self.assertEqual([len(line) for line in segments], [3, 2])
        self.assertTrue(all(np.isfinite(line).all() for line in segments))
        limits = ax.get_xlim3d(), ax.get_ylim3d(), ax.get_zlim3d()
        scales = ax.get_box_aspect() / [high - low for low, high in limits]
        np.testing.assert_allclose(scales, scales[0])

    def test_kernel_crs_units_and_conventions(self):
        for ext, method, equator, pole in (("gpkg", "biaxial", 2500, 1000),
                                          ("sqlite", "mean-radius", 2000, 2000),
                                          ("gpkg", "volume-equivalent", 6**(1/3)*1000, 6**(1/3)*1000)):
            with self.subTest(ext=ext, method=method):
                file = self.directory / f"crs.{ext}"
                result = mkgraticule(file, kernel=self.kernel, body=401, ellipsoid=method,
                                     projection="+proj=eqc +lon_0=180", metadata=True,
                                     extent=(0,10,10,0), grid=(5,5), res=(1,1))
                self.assertEqual(result.feature_counts["lines"], 6)
                with ogr.Open(str(file)) as ds:
                    ref = ds.GetLayerByName("grid").GetSpatialRef()
                    self.assertAlmostEqual(ref.GetSemiMajor(), equator, places=7)
                    self.assertAlmostEqual(ref.GetSemiMinor(), pole, places=7)
                    self.assertIn("Demo Body", ref.GetAttrValue("DATUM"))
                    self.assertEqual(ref.GetLinearUnits(), 1)
                    self.assertEqual(ref.GetAttrValue("PRIMEM"), "Reference meridian")
                    self.assertEqual(float(ref.GetAttrValue("PRIMEM", 1)), 0)
                with closing(sqlite3.connect(file)) as con:
                    record = dict(con.execute("select key,value from mkgraticule_metadata"))
                self.assertEqual(record["latitude_type"], "planetographic")
                self.assertEqual(json.loads(record["kernels"])[0]["file"], self.kernel.name)
                self.assertNotIn(str(self.directory), repr(record))

    def test_prolate_kernel_requires_spherical_2d_crs(self):
        self.kernel.write_text("KPL/PCK\n\\begindata\nBODY401_RADII = ( 10 10 12 )\n")
        options = dict(kernel=self.kernel, body=401, extent=(0, 10, 10, 0), grid=(5, 5), res=(1, 1))
        path = self.directory / "prolate.gpkg"
        path.write_bytes(b"original")
        for overrides in ({}, {"ellipsoid": "biaxial", "projection": "+proj=eqc"}):
            with self.subTest(overrides=overrides), self.assertRaisesRegex(
                ValueError, r"polar radius.*--ellipsoid mean-radius.*--ellipsoid volume-equivalent"
            ):
                mkgraticule(path, **options, **overrides)
            self.assertEqual(path.read_bytes(), b"original")

        result = mkgraticule(path, **options, ellipsoid="mean-radius")
        self.assertEqual(result.feature_counts["lines"], 6)
        result = mkgraticule(path.with_suffix(".ply"), **options)
        self.assertEqual(result.metadata["effective_radii_km"], (10, 10, 12))
        self.assertGreater(result.edge_count, 0)

    def test_geometric_truth_and_units(self):
        d = np.array([[1,2,3],[-2,1,.3],[0,0,1],[1,0,0]], dtype=float)
        d /= np.linalg.norm(d, axis=1)[:,None]
        for axes in ((2,2,2), (3,3,1), (4,3,1)):
            for kind in ("planetocentric","planetographic"):
                pts = ellipsoid_points(d, axes, kind)
                np.testing.assert_allclose(((pts/axes)**2).sum(axis=1), 1)
                vector = pts if kind == "planetocentric" else pts / np.square(axes)
                np.testing.assert_allclose(vector/np.linalg.norm(vector,axis=1)[:,None], d)
        out = self.directory / "scaled.ply"
        mkgraticule(out, kernel=self.kernel, body=401, coordinate_unit="m", offset_distance=10,
                    extent=(0,10,10,0), res=(1,1), origin=(1,0,0))
        self.assertEqual(out.read_text().split("end_header\n")[1].splitlines()[0],"3011.000000000 0.000000000 0.000000000")

    def test_protection_and_gdal_state(self):
        target = self.directory / "protected.gpkg"
        target.write_bytes(b"original")
        for extra in ({"ellipsoid": "triaxial"}, {"srs": "EPSG:4326"}, {"ray_engine":"rust"},
                      {"ellipsoid":"biaxial", "projection":"+proj=eqc +datum=WGS84"},
                      {"ellipsoid":"biaxial", "res":(.001,.001)}):
            with self.assertRaises(ValueError), patch("builtins.input", side_effect=AssertionError):
                mkgraticule(target, body=401, kernel=self.kernel, **extra)
            self.assertEqual(target.read_bytes(), b"original")
        before = [m.GetUseExceptions() for m in (gdal,ogr,osr)]
        result = mkgraticule(target, body=401, kernel=self.kernel, ellipsoid="biaxial", dry_run=True)
        self.assertEqual(before, [m.GetUseExceptions() for m in (gdal,ogr,osr)])
        self.assertEqual(target.read_bytes(), b"original")
        self.assertIsNone(result.feature_counts)
        self.assertIn("GEOGCRS", result.metadata["crs_wkt"])
        self.assertIn('PRIMEM["Reference meridian",0', result.metadata["crs_wkt"])
