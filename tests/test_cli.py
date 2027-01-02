"""Integration tests shared by the package, standalone Python and R CLIs."""
from contextlib import closing
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from osgeo import gdal, ogr, osr

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from mkgraticule_planet import _cli

R_COMMAND = json.loads(os.environ["MKGRATICULE_R_COMMAND"]) if os.environ.get("MKGRATICULE_R_COMMAND") else ([shutil.which("Rscript")] if shutil.which("Rscript") else None)
PLY_AVAILABLE = bool(importlib.util.find_spec("trimesh") and importlib.util.find_spec("rtree"))
if os.environ.get("MKGRATICULE_REQUIRE_PLY") == "1" and not PLY_AVAILABLE:
    raise RuntimeError("CI requires trimesh and rtree; PLY tests must not be skipped.")


class SharedCLI:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mkgraticule-test-")
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)

    def run_cli(self, *options, success=True, exit_code=None):
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        result = subprocess.run(self.command + list(map(str, options)), cwd=ROOT,
                                env=env, text=True, encoding="utf-8", errors="replace",
                                capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
        if exit_code is not None:
            self.assertEqual(result.returncode, exit_code, result.stdout + result.stderr)
        elif success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def grid(self, output, *extra, success=True):
        return self.run_cli("-g", 5, 5, "-r", 1, 1, "-e", 0, 10, 10, 0,
                            "-srs", "IAU_2015:30100", *extra, output, success=success)

    def raster(self, transform, crs="EPSG:4326"):
        path = self.work / "reference.tif"
        ds = gdal.GetDriverByName("GTiff").Create(str(path), 10, 10, 1)
        if transform is not None:
            ds.SetGeoTransform(transform)
        if crs:
            srs = osr.SpatialReference()
            srs.SetFromUserInput(crs)
            ds.SetSpatialRef(srs)
        ds.GetRasterBand(1).SetNoDataValue(0)
        ds = None
        return path

    def vector_source(self, layers, epsg=4326):
        path = self.work / "reference.gpkg"
        ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
        crs = osr.SpatialReference()
        crs.SetFromUserInput(f"EPSG:{epsg}" if isinstance(epsg, int) else epsg)
        for name, coords in layers.items():
            layer = ds.CreateLayer(name, crs, ogr.wkbPoint)
            for x, y in coords:
                feat = ogr.Feature(layer.GetLayerDefn())
                feat.SetGeometry(ogr.CreateGeometryFromWkt(f"POINT ({x} {y})"))
                layer.CreateFeature(feat)
        ds = None
        return path

    def test_vector_fid(self):
        path = self.work / "areas.gpkg"
        ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
        crs = osr.SpatialReference()
        crs.ImportFromEPSG(4326)
        layer = ds.CreateLayer("areas", crs, ogr.wkbMultiPolygon)
        layer.CreateField(ogr.FieldDefn(".ogr_fid", ogr.OFTInteger))
        for fid, wkt in [(2, "MULTIPOLYGON (((40 40,41 40,41 41,40 40)))"),
                         (17, "MULTIPOLYGON (((1 1,2 1,2 2,1 1)),((8 6,9 6,9 7,8 6)))"),
                         (2**53 + 1, "MULTIPOLYGON (((31 1,32 1,32 2,31 1)))"),
                         (18, None)]:
            feat = ogr.Feature(layer.GetLayerDefn())
            feat.SetFID(fid)
            feat.SetField(".ogr_fid", 17 if fid == 2 else 2)
            if wkt:
                feat.SetGeometry(ogr.CreateGeometryFromWkt(wkt))
            layer.CreateFeature(feat)
        ds = None
        output = self.work / "grid.gpkg"
        args = ("-vector", path, "-layer", "areas", "-g", 5, 5)
        self.run_cli(*args, "-fid", 17, "--metadata", output)
        with closing(sqlite3.connect(output)) as con:
            record = dict(con.execute("SELECT key, value FROM mkgraticule_metadata"))
        self.assertEqual(record["extent"], "0 10 10 0")
        self.assertEqual(record["fid"], "17")
        self.run_cli(*args, "--fid", 2**53 + 1, "--metadata", output)
        with closing(sqlite3.connect(output)) as con:
            record = dict(con.execute("SELECT key, value FROM mkgraticule_metadata"))
        self.assertEqual(record["fid"], "9007199254740993")
        self.assertEqual(record["extent"], "30 5 35 0")
        before = output.read_bytes()
        for value in (1, 18, -1, "1.5", 2**63):
            self.run_cli(*args, "--fid", value, output, success=False)
        self.run_cli("-srs", "EPSG:4326", "-fid", 2, output, success=False)
        self.assertEqual(output.read_bytes(), before)

    def test_vector_zero_fid(self):
        path = self.work / "lines.shp"
        ds = ogr.GetDriverByName("ESRI Shapefile").CreateDataSource(str(path))
        crs = osr.SpatialReference()
        crs.ImportFromEPSG(4326)
        layer = ds.CreateLayer("lines", crs, ogr.wkbLineString)
        for wkt in ("LINESTRING (1 1, 4 4)", "LINESTRING (10 10, 20 20)"):
            feat = ogr.Feature(layer.GetLayerDefn())
            feat.SetGeometry(ogr.CreateGeometryFromWkt(wkt))
            layer.CreateFeature(feat)
        ds = None
        output = self.work / "grid.gpkg"
        self.run_cli("--vector", path, "--fid", 0, output)
        ds = ogr.Open(str(output))
        self.assertEqual(ds.GetLayer(0).GetExtent(), (0, 5, 0, 5))

    def test_vector_planetary_layer(self):
        path = self.vector_source({"mars": [(11, 2), (19, 9)]}, "IAU_2015:49901")
        ds = ogr.Open(str(path), 1)
        layer = ds.GetLayerByName("mars")
        layer.CreateFeature(ogr.Feature(layer.GetLayerDefn()))
        ds.CreateLayer("notes", geom_type=ogr.wkbNone)
        ds = None
        output = self.work / "grid.gpkg"
        self.run_cli("--vector", path, "--vector-layer", "mars", "--metadata", output)
        with closing(sqlite3.connect(output)) as con:
            record = dict(con.execute("SELECT key, value FROM mkgraticule_metadata"))
        self.assertEqual(record["extent"], "10 10 20 0")
        self.assertNotIn("fid", record)

    def test_vector_fresh_extent(self):
        path = self.vector_source({"sites": [(1, 1), (99, 9)]})
        with closing(sqlite3.connect(path)) as con:
            con.execute("UPDATE gpkg_contents SET max_x=9")
            con.commit()
        output = self.work / "grid.gpkg"
        self.run_cli("--vector", path, output)
        ds = ogr.Open(str(output))
        self.assertEqual(ds.GetLayer(0).GetExtent(), (0, 100, 0, 10))

    def test_vector_undefined_crs(self):
        path = self.vector_source({"sites": [(1, 1), (9, 9)]})
        with closing(sqlite3.connect(path)) as con:
            con.execute("UPDATE gpkg_geometry_columns SET srs_id=0")
            con.execute("UPDATE gpkg_contents SET srs_id=0")
            con.commit()
        log = self.run_cli("--vector", path, self.work / "grid.gpkg", success=False)
        self.assertIn("CRS", log)

    def test_vector_prefixed_path(self):
        path = self.vector_source({"sites": [(1, 1), (9, 9)]})
        original = path.read_bytes()
        for option, source in [("--vector", f"GPKG:{path}"), ("--vector", f"SQLITE:{path}"),
                               ("--raster", f"GPKG:{path}:sites"), ("--raster", f"GTI:{path}"),
                               ("--vector", f'GPKG:"{path}"'), ("--raster", f'GPKG:"{path}":sites'),
                               ("--raster", f"vrt://{path}"), ("--raster", f"vrt://{path}?bands=1")]:
            log = self.run_cli(option, source, path, success=False)
            self.assertIn("different from the input", log)
            self.assertEqual(path.read_bytes(), original)

    def test_vector_longitude_span(self):
        path = self.vector_source({"sites": [(-170, 1), (340, 9)]})
        log = self.run_cli("--vector", path, "--dry-run", self.work / "grid.gpkg")
        self.assertIn("more than 360", log)

    def test_vector_grid(self):
        path = self.vector_source({"sites": [(170, -1), (180.0001, 6)]})
        output = self.work / "grid.gpkg"
        options = ("-vector", path, "-g", 5, 5, "-r", 1, 1)
        self.assertIn("Estimated lines: 8", self.run_cli(*options, "--dry-run", output))
        self.assertFalse(output.exists())
        self.run_cli(*options, "--metadata", output)
        with closing(sqlite3.connect(output)) as con:
            record = dict(con.execute("SELECT key, value FROM mkgraticule_metadata"))
        self.assertEqual(record["extent"], "170 10 185 -5")
        self.assertEqual(record["mode"], "vector")
        self.assertEqual(record["vector_layer"], "sites")
        self.assertNotIn("raster_tolerance", record)

    def test_vector_layers_meters(self):
        path = self.vector_source({"other": [(0, 0)], "sites": [(1, -3), (199, 110)]}, 3857)
        output = self.work / "grid.gpkg"
        options = ("--vector", path, "-u", "meters", "-g", 100, 100, "-r", 10, 10)
        for extra in [(), ("--vector-layer", "missing"), ("-layer", "other")]:
            self.run_cli(*options, *extra, output, success=False)
        self.run_cli(*options, "-layer", "sites", "--layer", "lines", output)
        ds = ogr.Open(str(output))
        self.assertEqual(ds.GetLayerByName("lines").GetExtent(), (0, 200, -100, 200))

    def test_vector_polar(self):
        path = self.vector_source({"sites": [(-500000, -500000), (500000, 500000)]}, 3413)
        output = self.work / "polar.gpkg"
        log = self.run_cli("--vector", path, "--vector-layer", "sites", "-g", 45, 2,
                           "-r", 2, 0.5, "-nde", output)
        self.assertGreater(self.assert_counts(output, log)[1], 0)
        ds = ogr.Open(str(output))
        grid = ds.GetLayerByName("grid")
        self.assertEqual(sorted(f["lon"] for f in grid if f["lon"] is not None), list(range(-180, 180, 45)))

    def test_vector_invalid_layer(self):
        path = self.vector_source({"empty": []})
        output = self.work / "grid.gpkg"
        self.run_cli("--vector", path, output, success=False)
        path = self.work / "unknown.shp"
        ds = ogr.GetDriverByName("ESRI Shapefile").CreateDataSource(str(path))
        layer = ds.CreateLayer("unknown", None, ogr.wkbLineString)
        feat = ogr.Feature(layer.GetLayerDefn())
        feat.SetGeometry(ogr.CreateGeometryFromWkt("LINESTRING (1 1, 3 4)"))
        layer.CreateFeature(feat)
        ds = None
        self.assertIn("CRS", self.run_cli("--vector", path, output, success=False))
        self.assertFalse(output.exists())

    def test_vector_conflicts(self):
        path = self.vector_source({"sites": [(1, 1), (2, 2)]})
        output = self.work / "grid.gpkg"
        for extra in [("-srs", "EPSG:4326"), ("-e", 0, 5, 5, 0), ("-rtol", 0), ("-raster", path)]:
            log = self.run_cli("--vector", path, *extra, output, success=False)
            self.assertIn("--vector", log)
            self.assertNotIn("Traceback", log)
        self.run_cli("--vector", path, path, success=False)
        self.assertTrue(ogr.Open(str(path)))
        self.run_cli("--vector-layer", "sites", "-srs", "EPSG:4326", output, success=False)

    def test_raster_enclosing_grid(self):
        path = self.raster((21.5, 1, 0, 10.5, 0, -1))
        output = self.work / "enclosing.gpkg"
        options = ("--raster", path, "-g", 1, 1, "-r", 0.3, 0.3)
        log = self.run_cli(*options, "--dry-run", output)
        self.assertIn("Estimated lines: 24", log)
        self.assertFalse(output.exists())
        log = self.run_cli(*options, "--metadata", output)
        self.assertEqual(self.assert_counts(output, log), (24, 0))
        with closing(sqlite3.connect(output)) as con:
            record = dict(con.execute("SELECT key, value FROM mkgraticule_metadata"))
        self.assertEqual(record["extent"], "21 11 32 0")
        ds = ogr.Open(str(output))
        grid = ds.GetLayerByName("grid")
        self.assertCountEqual([f.GetGeometryRef().GetEnvelope() for f in grid],
                              [(x, x, 0, 11) for x in range(21, 33)] +
                              [(21, 32, y, y) for y in range(12)])

    def test_raster_smaller_than_one_cell(self):
        path = self.raster((-2.4, 0.01, 0, -0.1, 0, -0.01))
        output = self.work / "small.sqlite"
        self.run_cli("--raster", path, "-g", 0.5, 1, output)
        ds = ogr.Open(str(output))
        grid = ds.GetLayerByName("grid")
        self.assertEqual(grid.GetFeatureCount(), 4)
        self.assertEqual(grid.GetExtent(), (-2.5, -2, -1, 0))

    def test_raster_decimal_boundaries(self):
        # Floating-point noise at a grid multiple must not add a cell.
        path = self.raster((0.3, 0.06, 0, -0.3, 0, -0.06))
        output = self.work / "decimal.gpkg"
        self.run_cli("--raster", path, "-g", 0.1, 0.1, "-r", 0.05, 0.05, output)
        ds = ogr.Open(str(output))
        grid = ds.GetLayerByName("grid")
        self.assertEqual(grid.GetFeatureCount(), 14)
        for actual, expected in zip(grid.GetExtent(), (0.3, 0.9, -0.9, -0.3)):
            self.assertAlmostEqual(actual, expected)

    def tile(self, transform, width, height, crs="EPSG:4326"):
        path = self.work / "tile.vrt"
        ds = gdal.GetDriverByName("VRT").Create(str(path), width, height, 1)
        ds.SetGeoTransform(transform)
        srs = osr.SpatialReference()
        srs.SetFromUserInput(crs)
        ds.SetSpatialRef(srs)
        ds = None
        return path

    def raster_grid(self, path, *options, suffix="gpkg"):
        """Extent, features and vertices, with checks every raster grid must pass."""
        output = self.work / f"grid.{suffix}"
        plan = self.run_cli("--raster", path, *options, "--dry-run", output)
        self.run_cli("--raster", path, *options, "--metadata", output)
        with closing(sqlite3.connect(output)) as con:
            record = dict(con.execute("SELECT key, value FROM mkgraticule_metadata"))
        self.assertIn(f"Extent (xmin ymax xmax ymin): {record['extent']}\n", plan)
        extent = [float(v) for v in record["extent"].split()]
        self.assertLess(extent[0], extent[2])
        self.assertLess(extent[3], extent[1])
        ds = ogr.Open(str(output))
        lines = []
        for feature in ds.GetLayerByName("grid"):
            points = [p[:2] for p in feature.GetGeometryRef().GetPoints()]
            self.assertGreater(feature.GetGeometryRef().Length(), 0)
            lines.append((feature.items(), points))
        ds = None
        return extent, lines

    def test_raster_tolerance(self):
        # A pixel size rounded in the header puts the east edge at 60.000000024.
        path = self.tile((30, 0.00416666667, 0, 30, 0, -0.00416666667), 7200, 7200)
        output = self.work / "tile.gpkg"
        for extra, extent in [((), "30 30 60 0"), (("--raster-tolerance", 0), "30 30 65 -5")]:
            self.run_cli("--raster", path, "-g", 5, 5, "-r", 1, 1, *extra, "--metadata", output)
            with closing(sqlite3.connect(output)) as con:
                record = dict(con.execute("SELECT key, value FROM mkgraticule_metadata"))
            self.assertEqual(record["extent"], extent)
            self.assertEqual(record["raster_tolerance"], "0" if extra else "0.001")

    def test_raster_tolerance_scales_with_grid(self):
        # The same 0.0005 degree excess is noise for a 5 degree grid only.
        pixel = 30.0005 / 7200
        path = self.tile((30, pixel, 0, 30, 0, -pixel), 7200, 7200)
        for step, extent in [(5, "30 30 60 0"), (0.1, "30 30 60.1 -0.1"), (0.001, "30 30 60.001 -0.001")]:
            log = self.run_cli("--raster", path, "-g", step, step, "--dry-run", self.work / "tile.gpkg")
            self.assertIn(f"Extent (xmin ymax xmax ymin): {extent}\n", log)
        # An edge on the grid stays there even if the grid is finer than a pixel.
        path = self.raster((0, 1, 0, 10, 0, -1))
        log = self.run_cli("--raster", path, "-g", 0.05, 0.05, "--dry-run", self.work / "tile.gpkg")
        self.assertIn("Extent (xmin ymax xmax ymin): 0 10 10 0\n", log)

    def test_raster_tolerance_keeps_pixel_centers(self):
        # Both excesses are below 0.001 * 5 degrees. Two pixels must be enclosed,
        # while 0.45 pixels leave the center of the outer pixel inside.
        output = self.work / "tile.gpkg"
        for excess, extent in [(0.004, "55 5 65 -5"), (0.0009, "55 5 60 0")]:
            path = self.raster((60+excess-0.02, 0.002, 0, 0.02-excess, 0, -0.002))
            log = self.run_cli("--raster", path, "-g", 5, 5, "--dry-run", output)
            self.assertIn(f"Extent (xmin ymax xmax ymin): {extent}\n", log)
        # SRTM tiles reach half a pixel beyond their nominal degree cell.
        path = self.tile((138 - 1/7200, 1/3600, 0, 36 + 1/7200, 0, -1/3600), 3601, 3601)
        log = self.run_cli("--raster", path, "-g", 1, 1, "--dry-run", output)
        self.assertIn("Extent (xmin ymax xmax ymin): 138 36 139 35\n", log)
        path = self.tile((21.5, 1, 0, 10.5, 0, -1), 1, 1)
        log = self.run_cli("--raster", path, "-g", 1, 1, "--dry-run", output)
        self.assertIn("Extent (xmin ymax xmax ymin): 21 11 23 9\n", log)
        for value in (-0.1, 1.5, "nan"):
            self.assertIn("olerance", self.run_cli("--raster", path, "-rtol", value, output, success=False))

    def test_raster_tolerance_single_pixel(self):
        # Half a pixel is 0.001, the same as 0.1% of the grid spacing. Moving the
        # pixel changes which edge is close enough to the line at 10.
        for excess, low, high in [(0.0006, 9, 10), (0.001, 9, 11), (0.00101, 10, 11)]:
            with self.subTest(excess=excess):
                x = 10 + excess
                path = self.tile((x-0.002, 0.002, 0, 1, 0, -0.01), 1, 100)
                self.assertEqual(self.raster_grid(path, "-g", 1, 1)[0], [low, 1, high, 0])
                path = self.tile((0, 10, 0, 1000*x, 0, -2), 100, 1, "EPSG:3857")
                self.assertEqual(self.raster_grid(path, "-u", "meters", "-g", 1000, 1000)[0],
                                 [0, 1000*high, 1000, 1000*low])
        # The cap also holds where 0.1% of the spacing would allow more.
        for excess, low, high in [(0.00009, 5, 10), (0.00011, 10, 15)]:
            path = self.tile((10+excess-0.0002, 0.0002, 0, 10+excess, 0, -0.0002), 1, 1)
            self.assertEqual(self.raster_grid(path, "-g", 5, 5)[0], [low, high, high, low])
        # Both edges of a centered pixel reach the same line. Enclose the pixel.
        path = self.tile((9.999, 0.002, 0, 10.001, 0, -0.002), 1, 1)
        self.assertEqual(self.raster_grid(path, "-g", 1, 1)[0], [9, 11, 11, 9])

    def test_raster_tiny_pixels(self):
        # Edges 5 pixels from a grid line are far beyond half a pixel, however
        # small the pixels are compared with the grid spacing.
        for extra in ((), ("-rtol", 0)):
            path = self.tile((9.999999998, 4e-10, 0, 1, 0, -0.01), 10, 100)
            self.assertEqual(self.raster_grid(path, "-g", 5, 1, *extra)[0], [5, 1, 15, 0])
            path = self.tile((999999.9992, 0.0002, 0, 10000, 0, -100), 8, 100, "EPSG:3857")
            self.assertEqual(self.raster_grid(path, "-u", "meters", "-g", 1000000, 5000, "-r", 10000, 1000, *extra)[0],
                             [0, 10000, 2000000, 0])

    def test_raster_tolerance_without_visible_centers(self):
        # Only the outer 100 m of the raster lie on the disk, so the half-pixel
        # bounds do not exist. The outer edges still define a grid.
        path = self.raster((1737300, 1000, 0, 20000, 0, -2000),
                           "+proj=ortho +lat_0=0 +lon_0=0 +R=1737400 +units=m +type=crs")
        for extra in ((), ("-rtol", 0)):
            extent, lines = self.raster_grid(path, "-g", 5, 5, *extra, suffix="sqlite")
            self.assertEqual(extent, [85, 5, 90, 0])
            self.assertEqual(len(lines), 4)

    def test_raster_tolerance_keeps_full_turn(self):
        # A shifted globe snaps as a whole. Snapping both edges inward to
        # +/-179.995 would open a gap, so the raster bounds remain.
        output = self.work / "world.gpkg"
        for west, step, extent in [(-180.01, 30, "-180 90 180 -90"), (-180, 179.995, "-180 90 180 -90")]:
            path = self.raster((west, 36, 0, 90, 0, -18))
            log = self.run_cli("--raster", path, "-g", step, step, "--dry-run", output)
            self.assertIn(f"Extent (xmin ymax xmax ymin): {extent}\n", log)

    def test_raster_zero_has_no_sign(self):
        path = self.raster((1200, 10, 0, -700, 0, -10), "EPSG:3857")
        output = self.work / "zero.gpkg"
        options = ("--raster", path, "-u", "meters", "--metadata", output)
        self.assertIn("Extent (xmin ymax xmax ymin): 0 0 5000 -5000\n", self.run_cli(*options, "--dry-run"))
        self.run_cli(*options)
        with closing(sqlite3.connect(output)) as con:
            record = dict(con.execute("SELECT key, value FROM mkgraticule_metadata"))
        self.assertEqual(record["extent"], "0 0 5000 -5000")

    def test_decimal_labels(self):
        # Modulo arithmetic leaves noise near 1e-14 that must not reach labels.
        output = self.work / "labels.gpkg"
        self.run_cli("-srs", "EPSG:4326", "-e", -0.3, 0.3, 0.3, 0, "-g", 0.1, 0.1, "-r", 0.1, 0.1, output)
        ds = ogr.Open(str(output))
        grid = ds.GetLayerByName("grid")
        self.assertEqual([(f["lon_180"], f["lon_ew"], f["lon_360"], f["lon_360w"]) for f in grid if f["lat"] is None],
                         [("-0.3°", "0.3°W", "359.7°", "0.3°W"), ("-0.2°", "0.2°W", "359.8°", "0.2°W"),
                          ("-0.1°", "0.1°W", "359.9°", "0.1°W"), ("0°", "0°", "0°", "0°"),
                          ("0.1°", "0.1°E", "0.1°", "359.9°W"), ("0.2°", "0.2°E", "0.2°", "359.8°W"),
                          ("0.3°", "0.3°E", "0.3°", "359.7°W")])

    def test_raster_geographic(self):
        path = self.raster((172, 8, 0, 10, 0, -2))
        output = self.work / "grid.gpkg"
        log = self.run_cli("--raster", path, "--dry-run", output)
        self.assertIn("reference.tif", log)
        self.assertIn("Extent (xmin ymax xmax ymin): 170", log)
        self.assertFalse(output.exists())
        log = self.run_cli("-raster", path, "-g", 10, 10, "-r", 3, 3, "-m", 20, 20, "-meta", output)
        self.assertEqual(self.assert_counts(output, log), (13, 0))
        with closing(sqlite3.connect(output)) as con:
            record = dict(con.execute("SELECT key, value FROM mkgraticule_metadata"))
        self.assertEqual(record["raster"], path.name)
        self.assertEqual(record["mode"], "raster")
        self.assertEqual(record["extent"], "170 10 260 -10")
        ds = ogr.Open(str(output))
        layer = ds.GetLayerByName("grid")
        self.assertEqual(layer.GetExtent(), (170, 260, -10, 10))
        self.assertEqual(layer.GetSpatialRef().GetAuthorityCode(None), "4326")
        self.assertEqual([f["lon"] for f in layer if f["lon"] is not None], list(range(170, 261, 10)))

    def test_raster_geographic_limits(self):
        for xmin, west in ((-181, -180), (-1, 0)):
            path = self.raster((xmin, 36.2, 0, 91, 0, -18.2))
            output = self.work / "world.gpkg"
            self.run_cli("--raster", path, "-g", 30, 30, "-r", 5, 5, output)
            ds = ogr.Open(str(output))
            layer = ds.GetLayerByName("grid")
            self.assertEqual(layer.GetExtent(), (west, west + 360, -90, 90))
            self.assertEqual(layer.GetFeatureCount(), 20)
            ds = None

    def test_raster_continuous_longitude(self):
        for west, east in [(-190, -170), (-10, 190)]:
            path = self.raster((west, (east-west)/10, 0, 10, 0, -2))
            output = self.work / "crossing.gpkg"
            log = self.run_cli("-raster", path, "-g", 10, 10, output)
            self.assertNotIn("Raster extends beyond 360", log)
            ds = ogr.Open(str(output))
            layer = ds.GetLayerByName("grid")
            self.assertEqual(layer.GetExtent(), (west, east, -10, 10))
            self.assertEqual(layer.GetFeatureCount(), (east-west)//10 + 4)
            for f in layer:
                if f["lon"] is not None:
                    x = f.GetGeometryRef().GetX(0)
                    self.assertEqual(f["lon"], x + 360 if x < -180 else x)
                    signed = x if abs(x) <= 180 else (x + 180) % 360 - 180
                    self.assertEqual(f["lon_180"], f"{signed:g}°")
            ds = None

    def test_raster_longitude_attributes(self):
        path = self.raster((350, 2, 0, 10, 0, -2))
        expected = {
            350: (350, "-10°", "350°", "10°W"),
            355: (355, "-5°", "355°", "5°W"),
            360: (0, "0°", "0°", "0°"),
        }
        for suffix in ("gpkg", "sqlite"):
            output = self.work / f"wrapped.{suffix}"
            log = self.run_cli("--raster", path, "-g", 5, 5, output)
            self.assertEqual(log.count("WARNING: Raster extends beyond 360"), 1)
            ds = ogr.Open(str(output))
            grid = ds.GetLayerByName("grid")
            self.assertEqual(grid.GetExtent(), (350, 360, -10, 10))
            self.assertEqual(grid.GetFeatureCount(), 8)
            self.assertEqual({f.GetGeometryRef().GetX(0): (f["lon"], f["lon_180"], f["lon_360"], f["lon_ew"])
                              for f in grid if f["lon"] is not None}, expected)
            ds = None

    def test_raster_longitude_warning(self):
        # Even a tile between parallels now gets enclosing lines.
        for east, top, warn in [(360, 1, False), (362, 3, True), (362, 1, True)]:
            path = self.raster((350, (east-350)/10, 0, top, 0, -0.2))
            for extra in [("--dry-run",), ()]:
                log = self.run_cli("--raster", path, "-g", 5, 5, *extra, self.work / "seam.gpkg")
                self.assertEqual(log.count("WARNING: Raster extends beyond 360"), int(warn))

    def test_raster_longitude_limit(self):
        output = self.work / "limited.gpkg"
        for degree, crs in [(1, "EPSG:4326"), (math.radians(1)*1737400, "+proj=eqc +R=1737400 +units=m +type=crs")]:
            path = self.raster((0, 37*degree, 0, 10*degree, 0, -2*degree), crs)
            log = self.run_cli("--raster", path, "-g", 10, 10, "-r", 1, 1, output)
            self.assertEqual(log.count("WARNING: Raster extends beyond 360"), 1)
            ds = ogr.Open(str(output))
            grid = ds.GetLayerByName("grid")
            self.assertEqual(grid.GetFeatureCount(), 40)
            self.assertAlmostEqual(grid.GetExtent()[0], 0)
            self.assertAlmostEqual(grid.GetExtent()[1], 360*degree, places=5)
            ds = None
        path = self.raster((361, 1, 0, 10, 0, -2))
        output.write_bytes(b"original")
        log = self.run_cli("--raster", path, output, success=False)
        self.assertIn("No usable raster longitude range", log)
        self.assertEqual(output.read_bytes(), b"original")

    def test_raster_tolerance_at_longitude_limit(self):
        # Both pixel centers are past 360, but a sliver of the first pixel is usable.
        path = self.tile((359.99999, 0.0002, 0, 1, 0, -0.1), 2, 10)
        extent, lines = self.raster_grid(path, "-g", 1, 1)
        self.assertEqual(extent, [359, 1, 360, 0])
        self.assertCountEqual([(points[0], points[-1]) for _, points in lines],
                              [((x, 0), (x, 1)) for x in (359, 360)] +
                              [((359, y), (360, y)) for y in (0, 1)])

    def test_raster_rounded_signed_longitude(self):
        path = self.work / "world.vrt"
        ds = gdal.GetDriverByName("VRT").Create(str(path), 3600, 1800, 1)
        crs = osr.SpatialReference()
        crs.ImportFromEPSG(4326)
        ds.SetSpatialRef(crs)
        ds.SetGeoTransform((-180, 0.10001, 0, 90, 0, -0.1))
        ds = None
        log = self.run_cli("--raster", path, "-g", 30, 30, "--dry-run", self.work / "world.gpkg")
        self.assertNotIn("more than 360", log)
        self.assertIn("Estimated lines: 20", log)

    def test_raster_rounded_global_longitude(self):
        for radius, pixel, excess in [(1737400, 118, 0.00026), (3396190, 463, 230)]:
            with self.subTest(radius=radius):
                half = math.pi * radius
                width = round(2*half / pixel)
                path = self.work / "world.vrt"
                ds = gdal.GetDriverByName("VRT").Create(str(path), width, width//2, 1)
                crs = osr.SpatialReference()
                crs.SetFromUserInput(f"+proj=eqc +lon_0=180 +R={radius} +units=m +type=crs")
                ds.SetSpatialRef(crs)
                ds.SetGeoTransform((-half, (2*half + excess)/width, 0, half/2, 0, -half/(width//2)))
                ds = None
                log = self.run_cli("--raster", path, "-g", 30, 30, "--dry-run", self.work / "world.gpkg")
                self.assertNotIn("Raster extends beyond 360", log)
                self.assertIn("Estimated lines: 20", log)

    def test_raster_cylindrical_world_and_seams(self):
        degree = math.radians(1) * 1737400
        for center, west, trim in [(180, 0, 0), (0, 0, 0), (0, -180, 3), (0, 170, 0)]:
            with self.subTest(center=center, west=west, trim=trim):
                width = 20 if west == 170 else 360
                x = (west-center)*degree + trim
                y = 90*degree - trim
                path = self.raster((x, (width*degree-2*trim)/10, 0, y, 0, -2*y/10),
                                   f"+proj=eqc +lon_0={center} +R=1737400 +units=m +type=crs")
                output = self.work / "world.gpkg"
                dx = 10 if width == 20 else 30
                self.run_cli("-raster", path, "-g", dx, 30, "-r", 1, 1, output)
                ds = ogr.Open(str(output))
                grid = ds.GetLayerByName("grid")
                self.assertEqual(grid.GetFeatureCount(), 8 + width//dx)
                for feature in grid:
                    lo, hi, bottom, top = feature.GetGeometryRef().GetEnvelope()
                    if feature["lat"] is not None:
                        self.assertAlmostEqual(lo, x - trim, places=5)
                        self.assertAlmostEqual(hi, x + width*degree - trim, places=5)
                    else:
                        self.assertIn(feature["lon"], range(west, west+width+1, dx))
                        self.assertAlmostEqual(bottom, -y - trim, places=5)
                        self.assertAlmostEqual(top, y + trim, places=5)
                ds = None

    def test_raster_web_mercator_seams(self):
        degree = math.radians(1) * 6378137
        for west, east in [(170, 190), (185, 195), (-190, -170), (0, 360)]:
            with self.subTest(west=west, east=east):
                path = self.raster((west*degree, (east-west)*degree/10, 0, 500000, 0, -100000),
                                   "EPSG:3857")
                output = self.work / "web.gpkg"
                self.run_cli("--raster", path, "-g", 5, 2, "-r", 1, 1, output)
                ds = ogr.Open(str(output))
                grid = ds.GetLayerByName("grid")
                meridians = sorted((f.GetGeometryRef().GetEnvelope(), f["lon"])
                                   for f in grid if f["lon"] is not None)
                expected = range(west, east+1, 5)
                self.assertEqual(len(meridians), len(expected))
                for ((lo, hi, bottom, top), lon), x in zip(meridians, expected):
                    self.assertEqual(lon, x % 360 if x < -180 or x == 360 else x)
                    self.assertAlmostEqual(lo, x*degree, places=5)
                    self.assertAlmostEqual(hi, x*degree, places=5)
                    limit = 6378137 * math.asinh(math.tan(math.radians(6)))
                    self.assertAlmostEqual(bottom, -limit, places=5)
                    self.assertAlmostEqual(top, limit, places=5)
                parallels = [f for f in grid if f["lat"] is not None]
                self.assertCountEqual([f["lat"] for f in parallels], [-6, -4, -2, 0, 2, 4, 6])
                for f in parallels:
                    lo, hi, _, _ = f.GetGeometryRef().GetEnvelope()
                    self.assertAlmostEqual(lo, west*degree, places=5)
                    self.assertAlmostEqual(hi, east*degree, places=5)
                ds = None

    def test_raster_iau_axis_order(self):
        for code in (49911, 49912, 49916, 49917, 49921, 49922, 49951, 49952, 49966, 49967):
            with self.subTest(code=code):
                crs = osr.SpatialReference()
                crs.SetFromUserInput(f"IAU_2015:{code}")
                path = self.work / "mars.vrt"
                ds = gdal.GetDriverByName("VRT").Create(str(path), 10, 10, 1)
                ds.SetSpatialRef(crs)
                ds.SetGeoTransform((300000, 25000, 0, 700000, 0, -40000))
                ds = None
                output = self.work / "mars.gpkg"
                self.run_cli("-raster", path, "-g", 1, 1, output)
                ds = ogr.Open(str(output))
                grid = ds.GetLayerByName("grid")
                self.assertGreater(grid.GetFeatureCount(), 2)
                if code in (49911, 49912):
                    self.assertIn(7, [f["lon"] for f in grid])
                for f in grid:
                    xmin, xmax, ymin, ymax = f.GetGeometryRef().GetEnvelope()
                    if f["lon"] is not None:
                        self.assertGreater(ymax-ymin, xmax-xmin)
                        if code in (49911, 49912) and f["lon"] == 7:
                            self.assertAlmostEqual(xmin, math.radians(7)*3396190, places=4)
                            self.assertEqual(f["lon_ew"], "7°W" if code == 49911 else "7°E")
                    else:
                        self.assertGreater(xmax-xmin, ymax-ymin)
                ds = None

    def test_iau_westing_explicit_crs(self):
        output = self.work / "west.gpkg"
        self.run_cli("-srs", "IAU_2015:49911", "-e", 6, 11, 8, 9, "-g", 1, 1, output)
        ds = ogr.Open(str(output))
        meridian = next(f for f in ds.GetLayer(0) if f["lon"] == 7)
        xmin, xmax, ymin, ymax = meridian.GetGeometryRef().GetEnvelope()
        self.assertAlmostEqual(xmin, math.radians(7)*3396190, places=4)
        self.assertAlmostEqual(xmin, xmax)
        self.assertGreater(ymax, ymin)
        self.assertEqual(meridian["lon_ew"], "7°W")

    def test_raster_horizontal_crs_and_mercator_center(self):
        for crs, origin in (("EPSG:32654+5773", 500000),
                            ("+proj=utm +zone=54 +ellps=bessel +towgs84=-148,507,685 +units=m +type=crs", 500000),
                            ("EPSG:3857", 0)):
            with self.subTest(crs=crs):
                path = self.work / "reference.vrt"
                ref = osr.SpatialReference()
                ref.SetFromUserInput(crs)
                ds = gdal.GetDriverByName("VRT").Create(str(path), 10, 10, 1)
                ds.SetSpatialRef(ref)
                ds.SetGeoTransform((origin-50000, 10000, 0, 50000, 0, -10000))
                ds = None
                output = self.work / "grid.gpkg"
                log = self.run_cli("--raster", path, "-g", 0.1, 0.1, output)
                self.assertEqual(self.assert_counts(output, log), (22, 1))
                ds = ogr.Open(str(output))
                self.assertEqual(ds.GetLayerByName("grid").GetSpatialRef().GetAxesCount(), 2)
                ds = None

    def test_raster_pole_at_corner_and_equator_edge(self):
        for crs, scale in [("IAU_2015:30135", 100000),
                           ("+proj=eqc +R=1737400 +units=m +type=crs", math.radians(3)*1737400)]:
            with self.subTest(crs=crs):
                path = self.raster((0, scale, 0, 10*scale, 0, -scale), crs)
                output = self.work / "tile.gpkg"
                self.run_cli("-raster", path, "-g", 30, 30, "-r", 1, 0.1, output)
                ds = ogr.Open(str(output))
                grid = ds.GetLayerByName("grid")
                if crs.startswith("+proj=eqc"):
                    self.assertEqual(grid.GetFeatureCount(), 4)
                else:
                    lines = [f["row_no"] for f in grid]
                    self.assertGreaterEqual(len(lines), 3)
                    self.assertEqual(len(set(lines)), len(lines))
                ds = None

    def test_raster_partial_disk(self):
        path = self.raster((1727400, 2000, 0, 10000, 0, -2000),
                           "+proj=ortho +lat_0=0 +lon_0=0 +R=1737400 +units=m +type=crs")
        output = self.work / "limb.gpkg"
        log = self.run_cli("--raster", path, "-g", 0.1, 0.1, "-r", 0.01, 0.01, "--dry-run", output)
        # The visible limb spans 83.8497..90 degrees and +/-0.3298 latitude.
        self.assertIn("Estimated lines: 72", log)
        self.assertIn("Extent (xmin ymax xmax ymin): 83.8 0.4 90 -0.4", log)
        path = self.raster((1734400, 600, 0, 9000, 0, -600),
                           "+proj=ortho +lat_0=0 +lon_0=0 +R=1737400 +units=m +type=crs")
        self.run_cli("--raster", path, "-g", 7, 7, output)
        ds = ogr.Open(str(output))
        grid = ds.GetLayerByName("grid")
        self.assertIn(84, [f["lon"] for f in grid])
        self.assertLess(grid.GetExtent()[0], 1734400)
        self.assertLessEqual(grid.GetExtent()[1], 1737400.001)

    def test_raster_mercator_stops_before_poles(self):
        # The next multiple can be a pole, which Mercator places at infinity.
        half = math.pi * 6378137
        north = 6378137 * math.asinh(math.tan(math.radians(60.4)))
        for box, step, extent, lats in [
                ((-half, -half, half, half), 5, (-half, half, -half, half), range(-85, 86, 5)),
                ((0, 0, half/3, north), 30, (0, half/3, 0, north), [0, 30, 60])]:
            with self.subTest(step=step):
                west, south, east, top = box
                path = self.raster((west, (east-west)/10, 0, top, 0, (south-top)/10), "EPSG:3857")
                output = self.work / "mercator.gpkg"
                self.run_cli("--raster", path, "-g", step, step, "-r", 1, 1, output)
                ds = ogr.Open(str(output))
                grid = ds.GetLayerByName("grid")
                for actual, expected in zip(grid.GetExtent(), extent):
                    self.assertAlmostEqual(actual, expected, places=3)
                self.assertCountEqual([f["lat"] for f in grid if f["lat"] is not None], lats)
                ds = None

    def test_raster_mercator_near_pole_multiples(self):
        # Rounded grid steps can put a multiple just short of the pole.
        r = 6378137
        y = [r * math.asinh(math.tan(math.radians(lat))) for lat in (40, 88)]
        half = math.pi * r
        for box, step, south, north in [((-half, half), 7.49999999999, -half, half),
                                        ((-half, half), 8.1818181818, -half, half),
                                        (y, 90/39, None, y[1]), ((-y[1], -y[0]), 90/39, -y[1], None)]:
            with self.subTest(step=step, box=box):
                path = self.raster((-half/6, half/30, 0, box[1], 0, (box[0]-box[1])/10), "EPSG:3857")
                extent, lines = self.raster_grid(path, "-g", 5, step, "-r", 1, 1)
                ys = [p[1] for _, points in lines for p in points]
                if south is not None:
                    self.assertAlmostEqual(min(ys), south, places=3)
                if north is not None:
                    self.assertAlmostEqual(max(ys), north, places=3)
        # A multiple clearly away from the pole is an ordinary grid line.
        path = self.raster((0, 1e5, 0, y[1], 0, (y[0]-y[1])/10), "EPSG:3857")
        extent, lines = self.raster_grid(path, "-g", 5, 29.9997, "-r", 1, 1)
        self.assertAlmostEqual(extent[1], 89.9991)
        self.assertEqual(len([a for a, _ in lines if a["lat"] is not None]), 3)

    def test_raster_mercator_pole_threshold(self):
        r = 6378137
        half = math.pi * r
        low, high = [r * math.asinh(math.tan(math.radians(lat))) for lat in (70, 85)]
        for sign in (1, -1):
            with self.subTest(sign=sign):
                top = high if sign == 1 else -low
                path = self.tile((-half, 2*half/1000, 0, top, 0, (low-high)/1000), 1000, 1000, "EPSG:3857")
                extent, lines = self.raster_grid(path, "-g", 10, 89.999999, "-r", 1, 1)
                self.assertEqual(extent, [-180, 85, 180, 0] if sign == 1 else [-180, 0, 180, -85])
                self.assertAlmostEqual(max(sign*y for _, points in lines for x, y in points), high, places=3)

    def test_raster_near_pole_multiple_elsewhere(self):
        # Projections with a finite pole keep it, even as 89.99999999999999.
        q = 2 * 1737400 * math.tan(math.radians(1))
        path = self.raster((-q, q/5, 0, q, 0, -q/5), "+proj=stere +lat_0=90 +R=1737400 +units=m +type=crs")
        extent, _ = self.raster_grid(path, "-g", 30, 90/39, "-r", 1, 0.1)
        self.assertAlmostEqual(extent[1], 90)
        ds = ogr.Open(str(self.work / "grid.gpkg"))
        self.assertIn("collapsed", [f["point_role"] for f in ds.GetLayerByName("point")])

    def test_raster_pole_on_outline(self):
        # Tiles meeting at the south pole need only their own longitudes.
        q = 2 * 1737400 * math.tan(math.radians(1))
        for x, y, width, height, west, east in [
                (0, q, q, q, 0, 90), (0, 0, q, q, 90, 180), (-q, 0, q, q, -180, -90),
                (0, q, q, 2*q, 0, 180), (-q, q, q, 2*q, -180, 0), (-q, q, 2*q, q, -90, 90)]:
            with self.subTest(west=west, east=east):
                path = self.raster((x, width/10, 0, y, 0, -height/10),
                                   "+proj=stere +lat_0=-90 +R=1737400 +units=m +type=crs")
                output = self.work / "quadrant.gpkg"
                self.run_cli("--raster", path, "-g", 30, 1, "-r", 1, 0.1, output)
                ds = ogr.Open(str(output))
                grid = ds.GetLayerByName("grid")
                self.assertCountEqual([f["lon"] for f in grid if f["lon"] is not None],
                                      range(west, east+1, 30))
                self.assertCountEqual([f["lat"] for f in grid if f["lat"] is not None], [-89, -88, -87])
                ds = None

    def test_raster_pole_along_edge(self):
        # A tile on one side of the pole covers half a turn wherever the pole
        # falls on its edge. The far corner sets the outer latitude.
        r = 6371000
        for sign, center, side, row in [(1, -45, 1, 5199), (1, -45, 1, 3333), (-1, 0, -1, 1000),
                                        (-1, 45, 1, 7001), (1, 156.314935, -1, 4406)]:
            with self.subTest(sign=sign, center=center, side=side, row=row):
                pixel = 60.83
                path = self.tile((0 if side > 0 else -10000*pixel, pixel, 0, row*pixel, 0, -pixel), 10000, 10000,
                                 f"+proj=stere +lat_0={90*sign} +lon_0={center} +R={r} +units=m +type=crs")
                log = self.run_cli("--raster", path, "-g", 10, 1, "--dry-run", self.work / "side.gpkg")
                extent = next(line for line in log.splitlines() if line.startswith("Extent"))
                west, north, east, south = map(float, extent.split(":")[1].split())
                low = center if side > 0 else center - 180
                self.assertEqual(east - west, math.ceil((low + 180) / 10) * 10 - math.floor(low / 10) * 10)
                self.assertEqual((west - math.floor(low / 10) * 10) % 360, 0)
                reach = math.hypot(10000, max(row, 10000 - row)) * pixel
                outer = 90 - 2 * math.degrees(math.atan(reach / (2*r)))
                self.assertEqual([north, south] if sign > 0 else [-south, -north], [90, math.floor(outer)])

    def test_raster_small_tile_at_pole(self):
        # PROJ is accurate to centimetres here. Positions within that error of
        # the pole must not count as off the map, even in a 3 m tile.
        for pixels, pixel in [(10, 0.3), (10, 1)]:
            with self.subTest(pixel=pixel):
                path = self.tile((0, pixel, 0, pixels*pixel, 0, -pixel), pixels, pixels,
                                 "+proj=stere +lat_0=-90 +lon_0=0 +R=6371000 +units=m +type=crs")
                log = self.run_cli("--raster", path, "-g", 10, 1, "--dry-run", self.work / "small.gpkg")
                self.assertIn("Extent (xmin ymax xmax ymin): 0 -89 90 -90\n", log)

    def test_raster_pole_close_to_edge_endpoints(self):
        # On the west edge x=0, positive and negative y have longitudes 0 and 180.
        for width, height, top, north, extra in [(2000000, 2, 1, -30, ()), (2000, 1000, 1e6, -20, ("-rtol", 0))]:
            with self.subTest(width=width):
                path = self.tile((0, 2e6/width, 0, top, 0, -(top+1)/height), width, height, "IAU_2015:30135")
                extent, lines = self.raster_grid(path, "-g", 10, 5, "-r", 1, 1, *extra, suffix="sqlite")
                self.assertEqual(extent, [0, north, 180, -90])
                meridians = [points for a, points in lines if a["lon"] is not None]
                self.assertEqual(len(meridians), 19)
                for points, lon in zip(meridians, range(0, 181, 10)):
                    x, y = max(points, key=lambda p: math.hypot(*p))
                    self.assertAlmostEqual(math.degrees(math.atan2(x, y)), lon)

    def test_raster_wide_longitude_interval(self):
        # The cone leaves a gap of about 150 degrees behind this raster.
        path = self.raster((-4e6, 8e5, 0, 5e6, 0, -6e5),
                           "+proj=lcc +lat_1=30 +lat_2=60 +lat_0=45 +lon_0=90 +R=6371000 +units=m +type=crs")
        log = self.run_cli("--raster", path, "-g", 10, 10, "--dry-run", self.work / "cone.gpkg")
        self.assertIn("Extent (xmin ymax xmax ymin): -20 90 200 20", log)

    def test_raster_beyond_map_edge(self):
        # Sinusoidal x is R * longitude * cos(latitude). This raster meets the
        # 180 degree edge at latitude 56.6 and starts at longitude 117.9.
        path = self.raster((3e6, 2e5, 0, 2e6, 0, -1e5), "+proj=sinu +R=1737400 +units=m +type=crs")
        output = self.work / "edge.gpkg"
        self.run_cli("--raster", path, "-g", 5, 5, "-r", 1, 1, output)
        ds = ogr.Open(str(output))
        grid = ds.GetLayerByName("grid")
        self.assertCountEqual([f["lon"] for f in grid if f["lon"] is not None], range(115, 181, 5))
        self.assertCountEqual([f["lat"] for f in grid if f["lat"] is not None], range(30, 61, 5))
        # No line may continue on the opposite side of the map.
        self.assertGreater(grid.GetExtent()[0], 0)

    def test_raster_seam_side(self):
        # PROJ can draw both longitudes at the map edge on the same side. Every
        # line must stay on the side of the raster, and rounding stops at the edge.
        r = 1737400
        south, north = math.degrees(1e6/r), math.degrees(math.acos(3e6/(math.pi*r)))
        near = math.degrees(3e6 / (r*math.cos(math.radians(south))))
        self.assertTrue(30 < south < 35 and 55 < north < 60)
        for center, side, step in ((0, -1, 5), (0, 1, 7), (100, 1, 5), (100, -1, 7)):
            with self.subTest(center=center, side=side, step=step):
                path = self.raster((3e6 if side > 0 else -5e6, 2e5, 0, 2e6, 0, -1e5),
                                   f"+proj=sinu +lon_0={center} +R=1737400 +units=m +type=crs")
                extent, lines = self.raster_grid(path, "-g", step, 5, "-r", 1, 1)
                edge = center + side*180
                inner = (math.floor if side > 0 else math.ceil)((center + side*near) / step) * step
                self.assertEqual(extent, [min(edge, inner), 60, max(edge, inner), 30])
                meridians = [(a["lon"], p) for a, p in lines if a["lat"] is None]
                first = math.ceil(extent[0] / step)
                self.assertEqual(len(meridians), math.floor(extent[2] / step) - first + 1)
                for _, points in lines:
                    self.assertGreater(min(side*x for x, y in points), 0)
                    self.assertLess(max(math.dist(p, q) for p, q in zip(points, points[1:])), 90000)
                # Parallels reach the edge of the map, x = pi * R * cos(lat).
                for a, points in lines:
                    if a["lat"] is not None:
                        self.assertAlmostEqual(max(side*x for x, y in points),
                                               math.pi*r*math.cos(math.radians(a["lat"])), delta=0.001)

    def test_raster_modis_edge_tile(self):
        r = 6371007.181
        x, y = -math.radians(70)*r, math.radians(70)*r
        path = self.tile((x, math.radians(10)*r/2400, 0, y, 0, -math.radians(10)*r/2400), 2400, 2400,
                         f"+proj=sinu +R={r} +units=m +type=crs")
        extent, lines = self.raster_grid(path, "-g", 5, 5, "-r", 1, 1)
        self.assertEqual(extent, [-180, 70, -120, 60])
        self.assertLess(max(p[0] for _, points in lines for p in points), 0)

    def test_raster_whole_map_reaches_both_edges(self):
        # Mollweide x runs from -2 sqrt(2) R to 2 sqrt(2) R along the equator.
        half = 2 * math.sqrt(2) * 1737400
        path = self.raster((-half, half/5, 0, half/2, 0, -half/10),
                           "+proj=moll +lon_0=100 +R=1737400 +units=m +type=crs")
        extent, lines = self.raster_grid(path, "-g", 20, 30, "-r", 1, 1)
        self.assertEqual(extent, [-80, 90, 280, -90])
        equator = [points for a, points in lines if a["lat"] == 0]
        self.assertEqual(len(equator), 1)
        self.assertAlmostEqual(equator[0][0][0], -half, delta=0.001)
        self.assertAlmostEqual(equator[0][-1][0], half, delta=0.001)
        meridians = [points for a, points in lines if a["lat"] is None]
        self.assertEqual(len(meridians), 19)
        for points, x in ((meridians[0], -half), (meridians[-1], half)):
            self.assertAlmostEqual(max(points, key=lambda p: abs(p[0]))[0], x, delta=0.001)

    def test_raster_limb_peak_between_samples(self):
        # The limb of an orthographic disk peaks at 90 - |lat_0|, here 0.02
        # degrees past a grid line and close to a pixel center.
        r = 1737400
        for hemisphere, shift, extra in ((1, 0.025, ()), (1, -0.3, ("-rtol", 0)), (-1, 0.31, ())):
            with self.subTest(hemisphere=hemisphere, shift=shift):
                top = 1.49999999*r if hemisphere > 0 else -0.49999999*r
                path = self.tile(((shift-1)*r, 2*r/1000, 0, top, 0, -r/1001), 1000, 1001,
                                 f"+proj=ortho +lat_0={-29.98*hemisphere} +lon_0=0 +R=1737400 +units=m +type=crs")
                extent, _ = self.raster_grid(path, "-g", 5, 5, "-r", 1, 1, *extra)
                self.assertEqual(hemisphere * extent[1 if hemisphere > 0 else 3], 65)

    def test_raster_thin_limb_between_samples(self):
        # At y=0 the first column reaches 0.5 m inside the disk. Its center
        # is at acos(1 - 0.25/R) degrees west of the limb, within the 85..90 cell.
        for shear in (0, 1):
            with self.subTest(shear=shear):
                path = self.tile((1737399.5, 0.5, 0, 1501500, shear, -3000), 10, 1000,
                                 "+proj=ortho +lat_0=0 +lon_0=0 +R=1737400 +units=m +type=crs")
                extent, lines = self.raster_grid(path, "-g", 5, 5, "-r", 1, 1)
                self.assertEqual(extent, [85, 5, 90, -5])
                self.assertEqual(len(lines), 5)
                self.assertAlmostEqual(max(x for _, points in lines for x, y in points), 1737400)

    def test_raster_full_disk_bounds(self):
        # From 30 degrees north, the south limb is at -60 and one pole is visible.
        path = self.raster((-2e6, 4e5, 0, 2e6, 0, -4e5),
                           "+proj=ortho +lat_0=30 +lon_0=0 +R=1737400 +units=m +type=crs")
        self.assertEqual(self.raster_grid(path, "-g", 30, 10, "-r", 1, 1)[0], [-180, 90, 180, -60])

    def test_raster_limb_peak_inside(self):
        # The limb peaks at 90 - 30 = 60 degrees north, between the crossings
        # at 43.9 degrees on the left and right edges.
        r = 1737400
        path = self.raster((-0.6*r, 0.12*r, 0, 1.13*r, 0, -0.078*r),
                           "+proj=ortho +lat_0=-30 +lon_0=0 +R=1737400 +units=m +type=crs")
        output = self.work / "limb.gpkg"
        self.run_cli("--raster", path, "-g", 5, 5, "-r", 0.5, 0.5, "--metadata", output)
        with closing(sqlite3.connect(output)) as con:
            record = dict(con.execute("SELECT key, value FROM mkgraticule_metadata"))
        self.assertEqual(record["extent"], "-60 60 60 -10")
        ds = ogr.Open(str(output))
        self.assertGreater(ds.GetLayerByName("grid").GetExtent()[3], 0.9999*r)

    def test_raster_outside_projection_domain(self):
        path = self.raster((2000000, 1000, 0, 10000, 0, -1000),
                           "+proj=ortho +lat_0=0 +lon_0=0 +R=1737400 +units=m +type=crs")
        output = self.work / "outside.gpkg"
        output.write_bytes(b"original")
        for extra in [("--dry-run",), ()]:
            log = self.run_cli("--raster", path, *extra, output, success=False)
            self.assertIn("no usable coordinate extent", log)
            self.assertEqual(output.read_bytes(), b"original")
            self.assertFalse(list(self.work.glob(".mkgraticule-*")))

    def test_raster_rotated_meters(self):
        path = self.raster((-50, 100, 100, 1050, 100, -100), "EPSG:3857")
        output = self.work / "grid.sqlite"
        log = self.run_cli("--raster", path, "-u", "meters", "-g", 500, 500, output)
        self.assertEqual(self.assert_counts(output, log, meters=True), (12, 0))
        ds = ogr.Open(str(output))
        grid = ds.GetLayerByName("grid")
        self.assertCountEqual([f.GetGeometryRef().GetEnvelope() for f in grid],
                              [(x, x, 0, 2500) for x in range(-500, 2001, 500)] +
                              [(-500, 2000, y, y) for y in range(0, 2501, 500)])

    def test_raster_polar_complete_parallels(self):
        # VRT preserves the polar standard parallel in the CRS definition.
        path = self.work / "south.vrt"
        ds = gdal.GetDriverByName("VRT").Create(str(path), 100, 100, 1)
        crs = osr.SpatialReference()
        crs.SetFromUserInput("+proj=stere +lat_0=-90 +R=1737400 +units=m +type=crs")
        ds.SetSpatialRef(crs)
        ds.SetGeoTransform((-300000, 6000, 0, 300000, 0, -6000))
        ds = None
        output = self.work / "pole.gpkg"
        self.run_cli("--raster", path, "-g", 30, 2, "-r", 1, 0.1, output)
        ds = ogr.Open(str(output))
        grid = ds.GetLayerByName("grid")
        self.assertCountEqual([f["lat"] for f in grid if f["lat"] is not None], range(-88, -75, 2))
        for lat in (-80, -78, -76):
            with self.subTest(lat=lat):
                lengths = [f.GetGeometryRef().Length() for f in grid if f["lat"] == lat]
                radius = 2 * 1737400 * math.tan(math.radians(90 + lat) / 2)
                self.assertEqual(len(lengths), 1)
                self.assertAlmostEqual(lengths[0], 720 * radius * math.sin(math.radians(0.5)), delta=1)
        self.assertEqual(grid.GetFeatureCount(), 20)
        points = ds.GetLayerByName("point")
        self.assertCountEqual([f["point_role"] for f in points], ["collapsed", "center"])

    def test_raster_mollweide_seam(self):
        path = self.raster((-5000000, 1000000, 0, 2500000, 0, -500000),
                           "+proj=moll +lon_0=180 +R=1737400 +units=m +type=crs")
        output = self.work / "moll.gpkg"
        self.run_cli("--raster", path, "-g", 30, 30, "-r", 5, 5, output)
        ds = ogr.Open(str(output))
        grid = ds.GetLayerByName("grid")
        equator = [f.GetGeometryRef().GetPoints() for f in grid if f["lat"] == 0]
        self.assertTrue(equator)
        self.assertGreater(sum(abs(line[-1][0] - line[0][0]) for line in equator), 9000000)
        for line in equator:
            self.assertLess(max(abs(a[0] - b[0]) for a, b in zip(line, line[1:])), 150000)

    def test_raster_excludes_projection_center(self):
        path = self.raster((100000, 10000, 0, 50000, 0, -10000), "EPSG:3857")
        output = self.work / "offset.gpkg"
        log = self.run_cli("--raster", path, "-g", 0.1, 0.1, output)
        lines, points = self.assert_counts(output, log)
        self.assertGreater(lines, 0)
        self.assertEqual(points, 0)

    def test_raster_polar(self):
        path = self.raster((-500000, 100000, 0, 500000, 0, -100000), "EPSG:3413")
        output = self.work / "polar.gpkg"
        log = self.run_cli("-raster", path, "-g", 45, 2, "-r", 2, 0.5, "-nde", output)
        self.assertGreater(self.assert_counts(output, log)[1], 0)
        ds = ogr.Open(str(output))
        grid = ds.GetLayerByName("grid")
        self.assertEqual(sorted(f["lon"] for f in grid if f["lon"] is not None), list(range(-180, 180, 45)))
        self.assertGreater(max(map(abs, grid.GetExtent())), 500000)
        self.assertCountEqual([f["lat"] for f in grid if f["lat"] is not None], [82, 84, 86, 88])

    def test_raster_northing_first_polar_axes(self):
        for code, x0, y0, hemisphere, first_lon in [
            (32661, 2000000, 2000000, 1, 50),
            (32761, 2000000, 2000000, -1, 20),
            (5482, 5000000, 1000000, -1, -160),
        ]:
            with self.subTest(code=code):
                path = self.work / "ups.vrt"
                ds = gdal.GetDriverByName("VRT").Create(str(path), 100, 100, 1)
                crs = osr.SpatialReference()
                crs.ImportFromEPSG(code)
                ds.SetSpatialRef(crs)
                ds.SetGeoTransform((x0+100000, 8000, 0, y0+500000, 0, -6000))
                ds = None
                output = self.work / "ups.gpkg"
                self.run_cli("--raster", path, "-g", 10, 1, "-r", 1, 0.5, output)
                ds = ogr.Open(str(output))
                grid = ds.GetLayerByName("grid")
                meridians = [f for f in grid if f["lon"] is not None]
                self.assertCountEqual([f["lon"] for f in meridians], range(first_lon-10, first_lon+130, 10))
                for f in meridians:
                    angle = math.radians(f["lon"])
                    for x, y in f.GetGeometryRef().GetPoints():
                        self.assertAlmostEqual((x-x0)*math.cos(angle) + hemisphere*(y-y0)*math.sin(angle),
                                               0, places=5)
                parallels = [f for f in grid if f["lat"] is not None]
                self.assertCountEqual([f["lat"] for f in parallels], [hemisphere*i for i in range(80, 90)])
                arc = next(f for f in parallels if f["lat"] == hemisphere*85)
                radii = [math.hypot(x-x0, y-y0) for x, y in arc.GetGeometryRef().GetPoints()]
                self.assertTrue(radii)
                for radius in radii:
                    self.assertAlmostEqual(radius, 555457.391, delta=0.001)
                ds = None

    def test_south_polar_false_origin(self):
        output = self.work / "polar.gpkg"
        self.run_cli("-srs", "EPSG:5482", "-e", -180, -60, 180, -90, "-g", 30, 2, "-r", 1, 1, output)
        ds = ogr.Open(str(output))
        points = list(ds.GetLayerByName("point"))
        self.assertCountEqual([f["point_role"] for f in points], ["collapsed", "center"])
        for f in points:
            x, y = f.GetGeometryRef().GetPoint_2D()
            self.assertAlmostEqual(x, 5000000, places=5)
            self.assertAlmostEqual(y, 1000000, places=5)

    def test_polar_projection_center(self):
        for crs, pole in [("EPSG:3031", -90), ("EPSG:3413", 90)]:
            for raster in (False, True):
                with self.subTest(crs=crs, raster=raster):
                    if raster:
                        options = ["--raster", self.raster((-500000, 100000, 0, 500000, 0, -100000), crs)]
                    else:
                        options = ["-srs", crs, "-e", -180, max(pole, pole*0.8), 180, min(pole, pole*0.8)]
                    output = self.work / "pole.gpkg"
                    self.run_cli(*options, "-g", 30, 5, "-r", 1, 1, output)
                    ds = ogr.Open(str(output))
                    centers = [f for f in ds.GetLayerByName("point") if f["point_role"] == "center"]
                    self.assertEqual(len(centers), 1)
                    self.assertEqual(centers[0]["lat"], pole)
                    self.assertIsNone(centers[0]["lon"])
                    self.assertAlmostEqual(math.hypot(*centers[0].GetGeometryRef().GetPoint_2D()), 0, places=5)
                    ds = None

    def test_major_at_longitude_seam(self):
        for options in [("-srs", "EPSG:4326", "-e", 0, 10, 360, -10),
                        ("--raster", self.raster((0, 36, 0, 10, 0, -2)))]:
            output = self.work / "major.gpkg"
            self.run_cli(*options, "-g", 40, 5, "-m", 80, 5, "-r", 1, 1, output)
            ds = ogr.Open(str(output))
            types = {f.GetGeometryRef().GetX(0): f["grid_type"] for f in ds.GetLayer(0) if f["lon"] is not None}
            self.assertEqual([types[x] for x in (0, 40, 80, 360)], ["major", "minor", "major", "major"])
            ds = None

    def test_mars_planetocentric_latitude(self):
        target = osr.SpatialReference()
        target.SetFromUserInput("IAU_2015:49912")
        path = self.work / "mars.vrt"
        ds = gdal.GetDriverByName("VRT").Create(str(path), 10, 10, 1)
        ds.SetSpatialRef(target)
        ds.SetGeoTransform((0, 130000, 0, 1300000, 0, -130000))
        ds = None
        output = self.work / "mars.gpkg"
        # Compare both paths with the same PROJ version and latitude convention.
        heights = []
        for options in [("-srs", "IAU_2015:49912", "-e", 0, 20, 20, 0), ("-raster", path)]:
            self.run_cli(*options, "-g", 10, 10, output)
            ds = ogr.Open(str(output))
            line = next(f for f in ds.GetLayer(0) if f["lat"] == 10)
            heights.append(line.GetGeometryRef().GetY(0))
            ds = None
        self.assertAlmostEqual(*heights, places=5)

    @staticmethod
    def meridian_arc(a, inverse_flattening, latitude, planetocentric=False):
        """Distance from the equator along the ellipsoid, integrated without PROJ."""
        f = 1 / inverse_flattening
        e2 = f * (2 - f)
        phi = math.radians(latitude)
        if planetocentric:
            phi = math.atan(math.tan(phi) / (1 - e2))
        n = 1000  # Simpson's rule
        values = [(1 - e2 * math.sin(phi * i / n) ** 2) ** -1.5 for i in range(n + 1)]
        return a * (1 - e2) * phi / n / 3 * (
            values[0] + values[-1] + 4 * sum(values[1:-1:2]) + 2 * sum(values[2:-1:2]))

    def test_equidistant_cylindrical_meridian_arc(self):
        # Parallels must be at their true distance from the equator. Spherical
        # formulas put 60 degrees up to 25 km too far.
        mars, earth = (3396190, 169.894447223612), (6378137, 298.257223563)
        self.assertAlmostEqual(self.meridian_arc(*earth, 90), 10001965.729, places=3)
        self.assertAlmostEqual(self.meridian_arc(*mars, 60, True), 3550352.5, places=1)
        output = self.work / "arc.gpkg"
        for crs, ellipsoid, planetocentric in (("IAU_2015:49912", mars, True), ("IAU_2015:49911", mars, False),
                                               ("EPSG:4087", earth, False)):
            self.run_cli("-srs", crs, "-g", 30, 30, "-r", 10, 10, "-e", 0, 60, 60, -60, output)
            for latitude in (-60, -30, 0, 30, 60):
                with self.subTest(crs=crs, latitude=latitude):
                    points = self.read_parallel(output, latitude)[1].GetPoints()
                    expected = self.meridian_arc(*ellipsoid, latitude, planetocentric)
                    for point in points:
                        self.assertAlmostEqual(point[1], expected, delta=1e-3)
                    self.assertAlmostEqual(max(abs(p[0]) for p in points), ellipsoid[0] * math.pi / 3, delta=1e-3)

    def test_equidistant_cylindrical_rejects_old_proj(self):
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(4087)
        wkt = self.work / "no-identifiers.wkt"
        wkt.write_text(re.sub(r',\s*ID\["[^"]+",\d+\]', "", srs.ExportToWkt(["FORMAT=WKT2_2019"])), encoding="utf-8")
        # Entirely beyond 360 degrees, so computing the bounds first would
        # report the longitude range instead of the PROJ version.
        raster = self.tile((24000000, 1000, 0, 1000000, 0, -1000), 10, 10, "IAU_2015:49912")
        output = self.work / "grid.gpkg"
        output.write_bytes(b"original")
        with patch.object(self, "command", self.with_proj("9.8.0")):
            self.assertIn("longitude range", self.run_cli("--raster", raster, output, success=False))
        extent = ("-e", 0, 60, 60, 0)
        with patch.object(self, "command", self.with_proj("9.7.1")):
            for options in (("-srs", "IAU_2015:49912", *extent), ("-srs", "IAU_2015:49911", *extent),
                            ("-srs", "EPSG:4087", *extent), ("-srs", "+proj=eqc +a=3396190 +b=3376200", *extent),
                            ("-srs", wkt, *extent), ("--raster", raster)):
                for flags in ((), ("--dry-run",)):
                    with self.subTest(options=options, flags=flags):
                        log = self.run_cli(*options, "-g", 30, 30, "-r", 10, 10, *flags, output, success=False)
                        self.assertRegex(log, r"require PROJ >= 9\.8\.0 \(found [^)]*9\.7\.1\)")
                        # Without a version, conda can keep the old PROJ.
                        self.assertRegex(log, r'conda install -c conda-forge (gdal|r-sf) "proj>=9\.8\.0"')
                        self.assertEqual(output.read_bytes(), b"original")
                        self.assertFalse(list(self.work.glob(".mkgraticule-*")))

    def test_old_proj_check_is_limited_to_affected_grids(self):
        raster = self.tile((0, 1000, 0, 10000, 0, -1000), 10, 10, "IAU_2015:49912")
        output = self.work / "grid.gpkg"
        degrees = ("-g", 30, 30, "-r", 10, 10, "-e", 0, 60, 60, 0)
        meters = ("-u", "meters", "-g", 5000, 5000, "-r", 1000, 1000)
        for version, options in (
            # The same method on a sphere, another method, and grids without a conversion from degrees
            ("9.7.1", ("-srs", "IAU_2015:49910", *degrees)),
            ("9.7.1", ("-srs", "EPSG:32662", *degrees)),
            ("9.7.1", ("-srs", "IAU_2015:49912", *meters, "-e", 0, 10000, 10000, 0)),
            ("9.7.1", ("--raster", raster, *meters)),
            ("9.8.0", ("-srs", "IAU_2015:49912", *degrees)),
        ):
            with self.subTest(version=version, options=options), \
                 patch.object(self, "command", self.with_proj(version)):
                self.run_cli(*options, output)
                self.assertTrue(output.exists())
                output.unlink()

    def equidistant_cylindrical_wkt(self, method, crs="EPSG:4087", remark=None, name="Custom"):
        """WKT file without identifiers except those in the given METHOD.

        GDAL would replace a CRS that keeps the name of EPSG:4087 with the registered definition.
        """
        srs = osr.SpatialReference()
        srs.SetFromUserInput(crs)
        wkt = re.sub(r',\s*ID\["[^"]+",\d+\]', "", srs.ExportToWkt(["FORMAT=WKT2_2019"]))
        wkt, count = re.subn(r'METHOD\["Equidistant Cylindrical[^"]*"\]', lambda _: method, wkt)
        self.assertEqual(count, 1)
        wkt = re.sub(r'^PROJCRS\["[^"]*"', lambda _: f'PROJCRS["{name}"', wkt)
        if remark:
            wkt = f'{wkt[:-1]},REMARK["{remark}"]]'
        path = self.work / "method.wkt"
        path.write_text(wkt, encoding="utf-8")
        return path

    def test_old_proj_check_matches_method_as_proj_does(self):
        # PROJ accepts many spellings and identifiers for this method. One that
        # PROJ accepts but the check misses silently gives a wrong grid.
        options = ("-g", 30, 30, "-r", 10, 10, "-e", 0, 60, 60, 0)
        output = self.work / "grid.gpkg"
        folder = self.work / "new"
        for method, remark in (
            ('METHOD["Equidistant Cylindrical"]', None),
            ('METHOD["Equidistant  Cylindrical"]', None),
            ('METHOD["(Equi-distant/CYLINDRICAL.&,)_"]', None),
            ('METHOD["Equidistant Cylindrical (3D)"]', None),
            ('METHOD["Equidistant + Cylindrical"]', None),
            ('METHOD["Equidistant Cylindrical Height"]', None),
            ('METHOD["Equidistant Zone Cylindrical"]', None),
            ('METHOD["\u00e9quidistant Cylindrical"]', None),
            ('METHOD["Renamed",ID["EPSG",1028]]', None),
            ('METHOD["Renamed",ID["EPSG",01028]]', None),
            ('METHOD["Renamed",ID["EPSG",1028,"12.0"]]', None),
            ('METHOD["Renamed",ID["EPSG",1028],ID["X",123]]', None),
            ('METHOD["Renamed",ID["X",123],ID["EPSG",1028]]', None),
            ('METHOD["Renamed ""quoted""",ID["EPSG",1028]]', None),
            ('METHOD["Equidistant Cylindrical",ID["EPSG",9999]]', None),
            # The name and the identifier disagree. PROJ still uses the ellipsoid.
            ('METHOD["Equidistant Cylindrical",ID["EPSG",1029]]', None),
            ('METHOD["Equidistant Cylindrical",ID["EPSG",9823]]', None),
            ('METHOD["Equidistant Cylindrical (Spherical)",ID["EPSG",1028]]', None),
            # PROJ passes these names on as a PROJ string.
            ('METHOD["PROJ eqc"]', None),
            ('METHOD["PROJ eqc lat_ts=20"]', None),
            # Free text does not turn the ellipsoid into a sphere.
            ('METHOD["Equidistant Cylindrical"]', "Not +proj=eqc +R_A"),
        ):
            with self.subTest(method=method, remark=remark):
                wkt = self.equidistant_cylindrical_wkt(method, remark=remark)
                # The result shows how PROJ reads this method.
                self.run_cli("-srs", wkt, *options, output)
                self.assertAlmostEqual(self.read_parallel(output, 60)[1].GetY(0),
                                       self.meridian_arc(6378137, 298.257223563, 60), delta=1e-3)
                output.write_bytes(b"original")
                with patch.object(self, "command", self.with_proj("9.7.1")):
                    log = self.run_cli("-srs", wkt, *options, output, success=False)
                    self.assertIn("require PROJ >= 9.8.0", log)
                self.assertEqual(output.read_bytes(), b"original")
                self.assertFalse(list(self.work.glob(".mkgraticule-*")))
                output.unlink()
        with patch.object(self, "command", self.with_proj("9.7.1")):
            for flags in ((), ("--dry-run",)):
                log = self.run_cli("-srs", wkt, *options, *flags, folder / "grid.gpkg", success=False)
                self.assertIn("require PROJ >= 9.8.0", log)
                self.assertFalse(folder.exists())

    def test_old_proj_check_finds_method_in_any_crs(self):
        # The check must not depend on the CRS type, datum or grid files.
        base = self.equidistant_cylindrical_wkt('METHOD["Equidistant Cylindrical (3D)"]').read_text(encoding="utf-8")
        derived = self.work / "derived.wkt"
        metre = 'LENGTHUNIT["metre",1]'
        derived.write_text(
            f'DERIVEDPROJCRS["Derived",BASE{base[:base.index(",CS[")]}],'
            'DERIVINGCONVERSION["Same",METHOD["Affine parametric transformation",ID["EPSG",9624]],'
            f'PARAMETER["A0",0,{metre},ID["EPSG",8623]],PARAMETER["A1",1,SCALEUNIT["coefficient",1],ID["EPSG",8624]],'
            f'PARAMETER["A2",0,SCALEUNIT["coefficient",1],ID["EPSG",8625]],PARAMETER["B0",0,{metre},ID["EPSG",8639]],'
            'PARAMETER["B1",0,SCALEUNIT["coefficient",1],ID["EPSG",8640]],'
            'PARAMETER["B2",1,SCALEUNIT["coefficient",1],ID["EPSG",8641]]],'
            f'CS[Cartesian,2],AXIS["x",east],AXIS["y",north],{metre}]', encoding="utf-8")
        # Brackets and keywords inside a name are not part of the structure.
        quoted = self.equidistant_cylindrical_wkt(
            'METHOD["Renamed ],CS[",ID["EPSG",1028]]', name='A "" CONVERSION[ ],CS[ B')
        # PROJ uses the string in this remark instead of the method.
        srs = osr.SpatialReference()
        srs.SetFromUserInput("+proj=merc +ellps=WGS84")
        embedded = self.work / "embedded.wkt"
        embedded.write_text(srs.ExportToWkt(["FORMAT=WKT2_2019"])[:-1]
                            + ',REMARK["PROJ CRS string: +proj=eqc +ellps=WGS84"]]', encoding="utf-8")
        wgs84, clarke = (6378137, 298.257223563), (6378206.4, 294.978698213898)
        options = ("-g", 30, 30, "-r", 10, 10, "-e", 0, 60, 60, 0)
        output = self.work / "grid.gpkg"
        for name, crs, ellipsoid in (
            ("derived", derived, wgs84),
            ("keywords in names", quoted, wgs84),
            ("embedded PROJ string", embedded, wgs84),
            ("compound with a geoid height", "EPSG:4087+5773", wgs84),
            ("bound", "+proj=eqc +ellps=WGS84 +towgs84=0,0,0", wgs84),
            ("datum with grid shifts", "+proj=eqc +datum=NAD27", clarke),
        ):
            with self.subTest(name=name):
                self.run_cli("-srs", crs, *options, output)
                self.assertAlmostEqual(self.read_parallel(output, 60)[1].GetY(0),
                                       self.meridian_arc(*ellipsoid, 60), delta=1e-3)
                output.unlink()
                with patch.object(self, "command", self.with_proj("9.7.1")):
                    log = self.run_cli("-srs", crs, *options, output, success=False)
                self.assertIn("require PROJ >= 9.8.0", log)
                self.assertFalse(output.exists())
        # The longitude range is invalid, so this also shows that the check runs first.
        raster = self.work / "method.vrt"
        raster.write_text(f'<VRTDataset rasterXSize="10" rasterYSize="10"><SRS>{base}</SRS>'
                          '<GeoTransform>24000000,1000,0,1000000,0,-1000</GeoTransform>'
                          '<VRTRasterBand dataType="Byte" band="1"/></VRTDataset>', encoding="utf-8")
        ds = gdal.Open(str(raster))
        self.assertIn('"Equidistant Cylindrical (3D)"', ds.GetSpatialRef().ExportToWkt(["FORMAT=WKT2_2019"]))
        ds = None
        with patch.object(self, "command", self.with_proj("9.7.1")):
            self.assertIn("require PROJ >= 9.8.0", self.run_cli("--raster", raster, output, success=False))

    @staticmethod
    def wkt2(definition, remark=None):
        """WKT2 of a CRS, optionally with a PROJ string in its own remark."""
        srs = osr.SpatialReference()
        srs.SetFromUserInput(definition)
        wkt = srs.ExportToWkt(["FORMAT=WKT2_2019"])
        return f'{wkt[:-1]},REMARK["PROJ CRS string: {remark}"]]' if remark else wkt

    def bound_wkt(self, source, target="+proj=longlat +datum=WGS84 +lon_wrap=180"):
        """The structure that pyproj's BoundCRS writes. GDAL keeps the target's PROJ string in a remark."""
        shifts = "".join(f'PARAMETER["{axis}-axis translation",{value},ID["EPSG",{code}]],'
                         for axis, value, code in (("X", -87, 8605), ("Y", -98, 8606), ("Z", -121, 8607)))
        return (f'BOUNDCRS[SOURCECRS[{source}],TARGETCRS[{self.wkt2(target)}],ABRIDGEDTRANSFORMATION["To WGS 84",'
                f'METHOD["Geocentric translations (geog2D domain)",ID["EPSG",9603]],{shifts[:-1]}]]')

    @staticmethod
    def compound_wkt(horizontal, vertical="", remark=""):
        vertical, remark = (f',REMARK["PROJ CRS string: {text}"]' if text else "" for text in (vertical, remark))
        return (f'COMPOUNDCRS["Compound",{horizontal},VERTCRS["Height",VDATUM["Height"],CS[vertical,1],AXIS["up",up],'
                f'LENGTHUNIT["metre",1]{vertical}]{remark}]')

    def test_old_proj_check_reads_the_remark_of_the_projection(self):
        # A PROJ string replaces the method only in the projected CRS itself. Reading
        # the one of another CRS hid the 25 km error or blocked other projections.
        eqc, merc = "+proj=eqc +ellps=WGS84", "+proj=merc +ellps=WGS84"
        intl = self.wkt2("+proj=eqc +ellps=intl")
        # GDAL removes these spaces from a PROJ string, but not from an extension in WKT1.
        srs = osr.SpatialReference()
        srs.SetFromUserInput(merc)
        spaced = srs.ExportToWkt(["FORMAT=WKT1_GDAL"])[:-1] + ',EXTENSION["PROJ4","+proj = eqc"]]'
        self.assertIn('REMARK["PROJ CRS string: +proj = eqc"]', self.wkt2(spaced))
        expected = {
            self.bound_wkt(intl): True,
            self.bound_wkt(intl, "+proj=longlat +datum=WGS84 +over"): True,
            self.bound_wkt(self.wkt2("+proj=merc +ellps=intl")): False,
            self.bound_wkt(self.wkt2("+proj=merc +ellps=intl")).replace("+proj=longlat", "+proj=eqc"): False,
            self.bound_wkt(self.wkt2("+proj=eqc +ellps=intl", "+proj=merc +ellps=intl")): False,
            self.bound_wkt(self.wkt2("+proj=merc +ellps=intl", "+proj=eqc +ellps=intl")): True,
            self.bound_wkt(self.wkt2("ESRI:54002")): False,
            self.wkt2(eqc, merc): False,
            self.wkt2(merc, eqc): True,
            self.compound_wkt(self.wkt2(eqc), vertical=merc): True,
            self.compound_wkt(self.wkt2(eqc), remark=merc): True,
            self.compound_wkt(self.wkt2(merc), vertical=eqc): False,
            self.compound_wkt(self.wkt2(merc), remark=eqc): False,
            self.compound_wkt(self.wkt2(eqc, merc), vertical=eqc, remark=eqc): False,
            self.compound_wkt(self.wkt2(merc, eqc), vertical=merc, remark=merc): True,
            self.compound_wkt(self.bound_wkt(intl), vertical=merc): True,
            # Brackets and keywords inside a name are not part of the structure.
            self.compound_wkt(self.wkt2(eqc).replace(
                'PROJCRS["unknown"', 'PROJCRS["] ""REMARK["" TARGETCRS[ CONVERSION[ ],CS["'), vertical=merc): True,
            # PROJ allows spaces around the equals sign and uses the first projection.
            spaced: True,
            "+proj=merc +proj=eqc +ellps=WGS84 +over": False,
            # A string without a projection leaves the method in place.
            "EPSG:4087+5773": True,
            "+init=epsg:4087 +over": True,
        }
        self.assertEqual(dict(zip(expected, self.recognizes(expected))), expected)
        with osr.ExceptionMgr():
            for definition, answer in expected.items():
                srs = osr.SpatialReference()
                srs.SetFromUserInput(definition)
                if definition.startswith("BOUNDCRS["):
                    srs.SetFromUserInput(json.dumps(json.loads(srs.ExportToPROJJSON())["source_crs"]))
                elif srs.IsCompound():
                    srs.StripVertical()
                base = srs.CloneGeogCS()
                for crs in (srs, base):
                    crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                y = osr.CoordinateTransformation(base, srs).TransformPoint(0, 60)[1]
                with self.subTest(definition=definition):
                    # 60 degrees is near 6654 km here and 8363 km in Mercator.
                    self.assertEqual(y < 7e6 and "54002" not in definition and "(Spherical)" not in definition, answer)

    def test_old_proj_check_reads_embedded_proj_string(self):
        # GDAL keeps this PROJ string in the WKT. Its datum shift moves the grid
        # by about a metre, which must not hide the 25 km error of old PROJ versions.
        definition = "+proj=eqc +ellps=WGS84 +towgs84=1,2,3 +lon_wrap=180"
        srs = osr.SpatialReference()
        srs.SetFromUserInput(definition)
        text = srs.ExportToWkt(["FORMAT=WKT2_2019"])
        self.assertIn("+lon_wrap=180", text)
        wkt = self.work / "embedded.wkt"
        wkt.write_text(text, encoding="utf-8")
        raster = self.tile((0, 600000, 0, 6000000, 0, -600000), 10, 10, definition)
        bound = self.work / "bound.wkt"
        bound.write_text(self.bound_wkt(self.wkt2("+proj=eqc +ellps=intl")), encoding="utf-8")
        grid = ("-g", 30, 30, "-r", 10, 10)
        extent = ("-e", 0, 60, 60, 0)
        output = self.work / "grid.gpkg"
        self.run_cli("-srs", definition, *grid, *extent, output)
        self.assertAlmostEqual(self.read_parallel(output, 60)[1].GetY(0),
                               self.meridian_arc(6378137, 298.257223563, 60), delta=10)
        output.write_bytes(b"original")
        with patch.object(self, "command", self.with_proj("9.7.1")):
            for options in (("-srs", definition, *extent), ("-srs", wkt, *extent, "--dry-run"), ("--raster", raster),
                            ("-srs", bound, *extent), ("-srs", bound, *extent, "--dry-run")):
                with self.subTest(options=options):
                    self.assertIn("require PROJ >= 9.8.0", self.run_cli(*options, *grid, output, success=False))
                    self.assertEqual(output.read_bytes(), b"original")
            self.run_cli("-srs", definition.replace("eqc", "merc"), *grid, *extent, output)
            self.assertNotEqual(output.read_bytes(), b"original")

    def test_recognizes_equidistant_cylindrical(self):
        # Evenly spaced parallels, as old PROJ versions give for the ellipsoid
        even = self.equidistant_cylindrical_wkt('METHOD["PROJ eqc R_A"]').read_text(encoding="utf-8")
        # Datum shifts, large offsets and a derived sphere do not change the projection.
        expected = {
            even: True,
            "+proj=eqc +datum=OSGB36 +over": True,
            "+proj=eqc +datum=NAD27 +over": True,
            "+proj=eqc +ellps=intl +towgs84=-87,-98,-121 +over": True,
            "+proj=eqc +ellps=clrk66 +towgs84=-8,160,176 +lon_wrap=180": True,
            "+proj=eqc +ellps=WGS84 +towgs84=0,0,0 +R_A": True,
            "+ellps=WGS84 +towgs84=0,0,0 +proj=eqc +R_V": True,
            "+proj=eqc +ellps=WGS84 +lat_0=-55 +lat_ts=-67 +x_0=7112309662751 +y_0=9148586816844": True,
            "+proj=merc +ellps=WGS84 +towgs84=1,2,3 +over": False,
            "+proj=moll +datum=OSGB36 +over": False,
            "+proj=ob_tran +o_proj=eqc +o_lon_p=0 +o_lat_p=60 +ellps=WGS84 +over": False,
            # This scale puts 60 degrees north, but not 30, where Equidistant Cylindrical has it.
            "+proj=merc +ellps=WGS84 +k=0.7956848834032088": False,
            # The tested points are on the far side of the globe.
            "+proj=ortho +ellps=WGS84 +lat_0=-90": False,
        }
        self.assertEqual(dict(zip(expected, self.recognizes(expected))), expected)

    def test_recognizes_equidistant_cylindrical_without_test_conversion(self):
        # A failed test conversion says nothing about the method, so EPSG 1028
        # must still be recognized and other projections must stay usable.
        expected = {"EPSG:4087": True, "IAU_2015:49912": True, "EPSG:32631": False,
                    "+proj=ortho +ellps=WGS84 +lat_0=-90": False}
        for identifiers in ('ID["X",1],ID["EPSG",1028]', 'ID["EPSG",01028]'):
            path = self.equidistant_cylindrical_wkt(f'METHOD["Renamed",{identifiers}]')
            expected[path.read_text(encoding="utf-8")] = True
        for failure in self.conversion_failures:
            with self.subTest(failure=failure):
                self.assertEqual(dict(zip(expected, self.recognizes(expected, failure))), expected)

    def test_old_proj_check_ignores_other_methods(self):
        # Blocking these would stop grids that the check is not meant for.
        utm = osr.SpatialReference()
        utm.ImportFromEPSG(32631)
        misleading = self.work / "utm.wkt"
        misleading.write_text(
            utm.ExportToWkt(["FORMAT=WKT2_2019"])[:-1].replace("WGS 84 / UTM zone 31N", "Equidistant Cylindrical")
            .replace("UTM zone 31N", "Equidistant-Cylindrical")
            .replace('ID["EPSG",32631]', 'ID["EPSG",1028]')
            .replace('METHOD["Transverse Mercator",ID["EPSG",9807]]', 'METHOD["Transverse Mercator",ID["X",1028]]')
            + ',REMARK["METHOD[""Equidistant Cylindrical"",ID[""EPSG"",1028]] +proj=eqc"]]', encoding="utf-8")
        for text in ('CONVERSION["Equidistant-Cylindrical"', 'METHOD["Transverse Mercator",ID["X",1028]]', ',ID["EPSG",1028],'):
            self.assertIn(text, misleading.read_text(encoding="utf-8"))
        output = self.work / "grid.gpkg"
        for name, crs in (
            ("spherical name", ('METHOD["Equidistant Cylindrical (Spherical)"]',)),
            ("spherical identifier", ('METHOD["Equidistant Cylindrical (Spherical)",ID["EPSG",1029]]',)),
            ("old spherical identifier", ('METHOD["Equidistant Cylindrical (Spherical)",ID["EPSG",9823]]',)),
            ("sphere", ('METHOD["Equidistant-Cylindrical"]', "IAU_2015:49910")),
            ("sphere with a PROJ method", ('METHOD["PROJ eqc"]', "IAU_2015:49910")),
            ("other PROJ method", ('METHOD["PROJ eqdc lat_1=20 lat_2=60"]',)),
            ("spherical code", "ESRI:54002"),
            ("sphere radius", "+proj=eqc +ellps=WGS84 +R=6371000"),
            ("conic", "+proj=eqdc +ellps=WGS84 +lat_1=20 +lat_2=60"),
            # On their central meridian, these match the spacing of Equidistant Cylindrical.
            ("sinusoidal", "+proj=sinu +ellps=WGS84 +lon_0=10"),
            ("equidistant conic", "ESRI:102031"),
            ("text outside METHOD", misleading),
        ):
            with self.subTest(name=name), patch.object(self, "command", self.with_proj("9.7.1")):
                if isinstance(crs, tuple):
                    crs = self.equidistant_cylindrical_wkt(*crs)
                self.run_cli("-srs", crs, "-g", 5, 30, "-r", 5, 10, "-e", 0, 60, 5, 0, output)
                self.assertTrue(output.exists())
                output.unlink()

    def test_sphere_derived_from_ellipsoid(self):
        # The sphere setting changes positions by kilometres, so the saved CRS
        # must keep it.
        formats = ["sqlite", "gpkg"]
        if importlib.util.find_spec("pyarrow"):
            formats.append("parquet")
        options = ("-g", 30, 30, "-r", 10, 10, "-e", 0, 60, 60, 0)
        a, f = 6378137, 1 / 298.257223563
        b, e = a * (1 - f), math.sqrt(f * (2 - f))
        authalic = math.sqrt((a * a + b * b * math.atanh(e) / e) / 2)
        # GDAL keeps these strings as written, so the check must accept any order.
        for crs, radius in (("+proj=eqc +ellps=WGS84 +R_A", authalic),
                            ("+ellps=WGS84 +proj=eqc +R_V", (a * a * b) ** (1 / 3))):
            for ext in formats:
                with self.subTest(crs=crs, ext=ext):
                    output = self.work / f"grid.{ext}"
                    self.run_cli("-srs", crs, *options, "-y", output)
                    saved, line = self.read_parallel(output, 60)
                    self.assertAlmostEqual(line.GetY(0), radius * math.pi / 3, delta=0.01)
                    base = saved.CloneGeogCS()
                    for srs in (saved, base):
                        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                    y = osr.CoordinateTransformation(base, saved).TransformPoint(0, 60)[1]
                    self.assertAlmostEqual(y, line.GetY(0), delta=1e-3)
            # Old PROJ versions stay blocked, because R could save a CRS that does not match.
            output = self.work / "old.gpkg"
            with patch.object(self, "command", self.with_proj("9.7.1")):
                self.assertIn("require PROJ >= 9.8.0", self.run_cli("-srs", crs, *options, output, success=False))
            self.assertFalse(output.exists())

    def test_legacy_iau_projected_wkt(self):
        for authority in ("IAU2000", "IAU_2000", "IAU_2009"):
            wkt = ('PROJCS["Moon EQC",GEOGCS["Moon",DATUM["Moon",SPHEROID["Moon",1737400,0]],'
                   'PRIMEM["Reference_Meridian",0],UNIT["degree",0.0174532925199433],'
                   f'AUTHORITY["{authority}","30100"]],PROJECTION["Equirectangular"],'
                   'PARAMETER["central_meridian",0],PARAMETER["standard_parallel_1",0],UNIT["metre",1]]')
            prj = self.work / "moon.prj"
            prj.write_text(wkt, encoding="utf-8")
            vrt = self.work / "moon.vrt"
            vrt.write_text(f'<VRTDataset rasterXSize="10" rasterYSize="10"><SRS>{wkt}</SRS>'
                           '<GeoTransform>0,35000,0,350000,0,-35000</GeoTransform>'
                           '<VRTRasterBand dataType="Byte" band="1"/></VRTDataset>', encoding="utf-8")
            for options in [("-srs", prj, "-e", 0, 10, 10, 0), ("-raster", vrt)]:
                with self.subTest(authority=authority, mode=options[0]):
                    output = self.work / "moon.gpkg"
                    self.run_cli(*options, "-g", 5, 5, output)
                    ds = ogr.Open(str(output))
                    layer = ds.GetLayerByName("grid")
                    self.assertEqual(len(layer), 8 if options[0] == "-raster" else 6)
                    line = next(f for f in layer if f["lon"] == 5)
                    self.assertAlmostEqual(line.GetGeometryRef().GetX(0), math.radians(5)*1737400, places=5)
                    ds = None

    def test_raster_orthographic_disk(self):
        path = self.raster((-1800000, 360000, 0, 1800000, 0, -360000),
                           "+proj=ortho +lat_0=0 +lon_0=0 +R=1737400 +units=m +type=crs")
        output = self.work / "disk.gpkg"
        log = self.run_cli("-raster", path, "-g", 30, 30, "-r", 2, 2, output)
        self.assertEqual(self.assert_counts(output, log)[0], 12)
        ds = ogr.Open(str(output))
        for feature in ds.GetLayerByName("grid"):
            for x, y in feature.GetGeometryRef().GetPoints():
                self.assertLessEqual(math.hypot(x, y), 1737400.001)

    def test_raster_projected_antimeridian(self):
        path = self.raster((-300000, 60000, 0, 300000, 0, -60000),
                           "+proj=eqc +lon_0=180 +R=1737400 +units=m +type=crs")
        output = self.work / "moon.gpkg"
        log = self.run_cli("--raster", path, "-g", 5, 5, "-r", 1, 1, output)
        self.assertEqual(self.assert_counts(output, log)[0], 10)
        ds = ogr.Open(str(output))
        grid = ds.GetLayerByName("grid")
        self.assertEqual(sorted(f["lon"] for f in grid if f["lon"] is not None), [170, 175, 180, 185, 190])
        limit = math.radians(10) * 1737400
        for actual, expected in zip(grid.GetExtent(), (-limit, limit, -limit, limit)):
            self.assertAlmostEqual(actual, expected, places=5)

    def test_raster_conflicts_and_invalid_georeferencing(self):
        output = self.work / "existing.gpkg"
        output.write_bytes(b"original")
        for options in (("-srs", "EPSG:4326"), ("-e", 0, 10, 10, 0), ("-mesh", "a.obj"),
                        ("-f", "ply"), ("--lat-orig", 10)):
            log = self.run_cli("-raster", "missing.tif", *options, output, success=False)
            self.assertIn("--raster", log)
            self.assertNotIn("Traceback", log)
            if options[0] in ("-srs", "-e"):
                self.assertIn("Use either --raster or -srs with optional -e", log)
        path = self.raster(None)
        self.assertIn("geotransform", self.run_cli("-raster", path, output, success=False))
        path = self.raster((0, 1, 0, 10, 0, -1), None)
        self.assertIn("CRS", self.run_cli("--raster", path, output, success=False))
        self.assertEqual(output.read_bytes(), b"original")

    def test_srs_aliases(self):
        snapshots = []
        for index, alias in enumerate(("-s", "-srs", "--srs")):
            with self.subTest(alias=alias):
                output = self.work / f"alias{index}.gpkg"
                log = self.grid(output, alias, "IAU_2015:49900", "--metadata")
                self.assertEqual(self.assert_counts(output, log), (6, 0))
                with closing(sqlite3.connect(output)) as con:
                    record = dict(con.execute("SELECT key, value FROM mkgraticule_metadata"))
                self.assertEqual(record["srs"], "IAU_2015:49900")
                self.assertEqual(record["skipfailures"], "false")
                ds = ogr.Open(str(output))
                layer = ds.GetLayerByName("grid")
                snapshots.append([(f.GetField("lat"), f.GetField("lon"),
                                   bytes(f.GetGeometryRef().ExportToWkb())) for f in layer])
                ds = None
        self.assertEqual(len(snapshots), 3)
        self.assertEqual(snapshots[0], snapshots[1])
        self.assertEqual(snapshots[1], snapshots[2])

    def test_srs_alias_requires_value(self):
        output = self.work / "existing.gpkg"
        for flags in (("-s",), ("-srs",), ("--srs",), ("-s", "-p"),
                      ("-s", "-srs", "IAU_2015:30100"), ("-s", "--skipfailures")):
            with self.subTest(flags=flags):
                output.write_bytes(b"original")
                log = self.run_cli("-g", 5, 5, "-r", 1, 1, "-e", 0, 10, 10, 0,
                                   output, *flags, success=False)
                self.assertRegex(log, "expected one argument|Missing CRS value")
                self.assertNotIn("Traceback", log)
                self.assertNotIn("Calls:", log)
                self.assertEqual(output.read_bytes(), b"original")
                self.assertFalse(list(self.work.glob(".mkgraticule-*")))

        # The old "-s output.gpkg" spelling now lacks an output argument;
        # never guess that -s meant skip-failures or touch that file.
        log = self.run_cli("-s", output, success=False)
        self.assertIn("required", log)
        self.assertNotIn("Traceback", log)
        self.assertNotIn("Calls:", log)
        self.assertEqual(output.read_bytes(), b"original")

    def test_srs_required_for_2d_output(self):
        cases = (("grid.gpkg", ()), ("grid.sqlite", ()), ("grid.parquet", ()), ("grid", ()),
                 ("grid.ply", ("-f", "gpkg")),
                 ("grid.gpkg", ("-f", "spatialite")),
                 ("grid.gpkg", ("-u", "meters")),
                 ("grid.gpkg", ("-srs", "")), ("grid.gpkg", ("--srs", " ")),
                 ("grid.gpkg", ("-s", " ")))
        for index, (name, flags) in enumerate(cases):
            for dry_run in (False, True):
                with self.subTest(flags=flags, name=name, dry_run=dry_run):
                    output = self.work / f"missing{index}-{dry_run}" / name
                    log = self.run_cli("-g", 5, 5, "-r", 1, 1, "-e", 0, 10, 10, 0,
                                       *flags, *(["--dry-run"] if dry_run else []), output, success=False)
                    self.assertIn("-s/-srs/--srs is required for 2D output", log)
                    self.assertFalse(output.parent.exists())
        output = self.work / "existing.gpkg"
        output.write_bytes(b"original")
        for flags in ((), ("--dry-run",)):
            log = self.run_cli(*flags, output, success=False)
            self.assertIn("-s/-srs/--srs is required for 2D output", log)
            self.assertEqual(output.read_bytes(), b"original")
        self.assertFalse(list(self.work.glob(".mkgraticule-*")))

    def assert_counts(self, output, log, meters=False):
        ds = ogr.Open(str(output))
        self.assertIsNotNone(ds)
        layer = ds.GetLayerByName("grid")
        self.assertIsNotNone(layer)
        count = layer.GetFeatureCount()
        empty = 0
        fields = ("y", "x") if meters else ("lat", "lon")
        directions = dict.fromkeys(fields, 0)
        for feature in layer:
            geometry = feature.GetGeometryRef()
            empty += int(geometry is None or geometry.IsEmpty())
            for field in fields:
                directions[field] += int(feature.GetField(field) is not None)
        points = ds.GetLayerByName("point")
        point_count = points.GetFeatureCount() if points is not None else 0
        self.assertIn(f"Saved line features: {count} (empty: {empty})", log)
        self.assertIn(f"Saved point features: {point_count}", log)
        labels = ("Northing (y)", "Easting (x)") if meters else ("latitude", "longitude")
        for field, label in zip(fields, labels):
            self.assertIn(f"Saved {label} lines: {directions[field]}", log)
        return count, point_count

    def test_geopackage_and_metadata_opt_in(self):
        output = self.work / "grid.gpkg"
        log = self.grid(output, "-m", 10, 10)
        self.assertEqual(self.assert_counts(output, log), (6, 0))
        with closing(sqlite3.connect(output)) as con:
            self.assertEqual(con.execute("SELECT count(*) FROM sqlite_master WHERE name='mkgraticule_metadata'").fetchone()[0], 0)
            self.assertEqual(con.execute("SELECT DISTINCT grid_type FROM grid ORDER BY grid_type").fetchall(), [("major",), ("minor",)])
            self.assertTrue(con.execute("SELECT lat_ns FROM grid WHERE lat=10").fetchone()[0])
        log = self.grid(output, "--metadata")
        self.assertEqual(self.assert_counts(output, log), (6, 0))
        with closing(sqlite3.connect(output)) as con:
            record = dict(con.execute("SELECT key, value FROM mkgraticule_metadata"))
            self.assertEqual(record["version"], "2.6.0")
            self.assertIn("Moon", record["crs_wkt"])
            self.assertEqual(record["format"], "gpkg")
            self.assertEqual(record["layer"], "grid")
            self.assertEqual(record["grid"], "5 5")
            self.assertEqual(record["res"], "1 1")
            self.assertEqual(record["extent"], "0 10 10 0")
            self.assertEqual(record["major"], "")
            self.assertEqual(record["no_duplicate_endpoint"], "false")
            self.assertTrue({"input_mesh", "origin", "far_scale", "batch_size", "tube_radius", "tube_segments", "color", "dry_run", "yes", "qview"}.isdisjoint(record))
            for key in ("grid", "res", "extent", "command", "created_utc"):
                self.assertTrue(record[key])
        self.assertFalse(list(self.work.glob(".mkgraticule-*")))

    def test_shared_default_settings(self):
        for units, options, extent, grid, resolution, srs in (
            ("degrees", ("-srs", "IAU_2015:30100"), (0, 1, 1, 0), "5 5", "0.1 0.1", "IAU_2015:30100"),
            ("meters", ("-u", "meters", "-srs", "IAU_2015:30135"),
             (0, 1000, 1000, 0), "5000 5000", "100 100", "IAU_2015:30135"),
        ):
            with self.subTest(units=units):
                output = self.work / units
                log = self.run_cli("--metadata", "-e", *extent, *options, output)
                saved = output.with_suffix(".gpkg")
                self.assertEqual(self.assert_counts(saved, log, meters=units == "meters"), (2, 0))
                with closing(sqlite3.connect(saved)) as con:
                    record = dict(con.execute("SELECT key, value FROM mkgraticule_metadata"))
                for key, expected in {"grid": grid, "res": resolution, "srs": srs,
                                      "units": units, "format": "gpkg", "layer": "grid",
                                      "major": "", "override_lat_orig": "", "override_lat_sp": "",
                                      "override_lat_sp2": "", "no_duplicate_endpoint": "false"}.items():
                    self.assertEqual(record[key], expected, key)
                ds = ogr.Open(str(saved))
                for feature in ds.GetLayerByName("grid"):
                    self.assertEqual(feature.GetGeometryRef().GetPointCount(), 11)
                ds = None

    def test_reprojection_controls(self):
        output = self.work / "projected.gpkg"
        output.write_bytes(b"original")
        options = ("-srs", "IAU_2015:30165", "-g", 60, 40, "-r", 10, 10,
                   "-e", -180, 80, 180, -80)
        self.run_cli(*options, output, success=False)
        self.assertEqual(output.read_bytes(), b"original")
        nonempty_counts = []
        for flags in (("-skipf",), ("-skipf", "-p"),
                      ("--skipfailures",), ("--skipfailures", "-p")):
            log = self.run_cli(*options, *flags, "--metadata", output)
            self.assert_counts(output, log)
            ds = ogr.Open(str(output))
            nonempty = sum(feature.GetGeometryRef() is not None and not feature.GetGeometryRef().IsEmpty()
                           for feature in ds.GetLayerByName("grid"))
            nonempty_counts.append(nonempty)
            self.assertGreater(nonempty, 0)
            self.assertLess(nonempty, 12)
            ds = None
            with closing(sqlite3.connect(output)) as con:
                record = dict(con.execute("SELECT key, value FROM mkgraticule_metadata"))
            self.assertEqual(record["skipfailures"], "true")
            self.assertEqual(record["partial_reprojection"], "true" if "-p" in flags else "false")
        self.assertGreater(nonempty_counts[1], nonempty_counts[0])
        self.assertEqual(nonempty_counts[:2], nonempty_counts[2:])

    def test_metadata_effective_projection_parameters(self):
        output = self.work / "grid.gpkg"
        crs = "IAU_2015:30175"
        reference = osr.SpatialReference()
        reference.SetFromUserInput(crs)
        defaults = tuple(reference.GetNormProjParm(key) for key in ("latitude_of_origin", "standard_parallel_1", "standard_parallel_2"))
        for overrides, expected in (((), defaults), (("-lo", 5, "-ls", 25, "-ls2", 55), (5, 25, 55))):
            self.grid(output, "-meta", "-srs", crs, *overrides)
            with closing(sqlite3.connect(output)) as con:
                record = dict(con.execute("SELECT key, value FROM mkgraticule_metadata"))
            for name, value in zip(("latitudeoffalseorigin", "latitudeof1ststandardparallel", "latitudeof2ndstandardparallel"), expected):
                self.assertEqual(float(record["crs_parameter_" + name]), value)
            self.assertEqual(record["override_lat_orig"], "5" if overrides else "")

    def test_custom_crs_and_wkt_file_inputs(self):
        definition = "+proj=lcc +lat_0=0 +lat_1=20 +lat_2=60 +lon_0=0 +R=1737400 +units=m +no_defs"
        target = osr.SpatialReference()
        target.SetFromUserInput(definition)
        wkt = target.ExportToWkt(["FORMAT=WKT2_2019", "MULTILINE=YES"])
        cases = [("PROJ", definition, target), ("WKT2", wkt, target),
                 ("WKT1", target.ExportToWkt(["FORMAT=WKT1_ESRI"]), target)]
        for pairs in (1, 3):
            quoted = wkt.replace('PROJCRS["', 'PROJCRS["' + 'quoted ""[name]"" ' * pairs, 1)
            cases.append((f"WKT2 with {pairs} escaped quote pairs", quoted, target))
        for suffix in (".wkt", ".prj"):
            path = self.work / ("custom projection" + suffix)
            path.write_text(wkt, encoding="utf-8")
            cases.append((suffix, str(path), target))
        planetary = osr.SpatialReference()
        planetary.SetFromUserInput("IAU_2015:30175")
        path = self.work / "moon lambert.wkt"
        path.write_text(planetary.ExportToWkt(["FORMAT=WKT2_2019"]), encoding="utf-8")
        cases.append(("IAU WKT file", str(path), planetary))
        for index, (name, srs_input, reference) in enumerate(cases):
            with self.subTest(input=name):
                output = self.work / f"grid{index}.gpkg"
                alias = ("-s", "-srs", "--srs")[index % 3]
                log = self.grid(output, alias, srs_input, "--metadata")
                self.assertEqual(self.assert_counts(output, log), (6, 1))
                ds = ogr.Open(str(output))
                layer = ds.GetLayerByName("grid")
                actual = layer.GetSpatialRef().Clone()
                expected = reference.Clone()
                actual.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                expected.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                self.assertTrue(actual.IsSame(expected))
                geographic = expected.CloneGeogCS()
                geographic.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                x, y, _ = osr.CoordinateTransformation(geographic, expected).TransformPoint(0, 10)
                feature = next(feature for feature in layer if feature.GetField("lat") == 10)
                point = feature.GetGeometryRef().GetPoint(0)
                self.assertAlmostEqual(point[0], x, places=4)
                self.assertAlmostEqual(point[1], y, places=4)
                ds = None
                with closing(sqlite3.connect(output)) as con:
                    self.assertEqual(con.execute("SELECT count(*) FROM gpkg_spatial_ref_sys WHERE srs_id IN (9001, 9122)").fetchone()[0], 0)

    def test_size_confirmation_does_not_create_directory(self):
        output = self.work / "nested" / "grid.gpkg"
        self.grid(output, "-r", 0.01, 0.01, success=False)
        self.assertFalse(output.parent.exists())

    @unittest.skipUnless(importlib.util.find_spec("pyarrow"), "GeoParquet tests require PyArrow")
    def test_geoparquet_polar(self):
        import pyarrow.parquet as pq

        path = self.work / "moon.parquet"
        args = ("-srs", "IAU:30135", "-g", 30, 1, "-r", 10, 1, "-e", -180, -60, 180, -90)
        log = self.run_cli(*args, "--metadata", path)
        self.assertIn("Saved line features: 43", log)
        self.assertIn("Saved point features: 2", log)
        self.assertEqual(list(self.work.iterdir()), [path])
        with pq.ParquetFile(path) as file:
            md = file.metadata.metadata
            self.assertEqual(json.loads(md[b"mkgraticule_metadata"])["format"], "geoparquet")
            geo = json.loads(md[b"geo"])
            self.assertEqual(geo["version"], "2.0.0")
            self.assertEqual(geo["primary_column"], "geometry")
            col = geo["columns"]["geometry"]
            self.assertEqual(col["encoding"], "WKB")
            self.assertCountEqual(col["geometry_types"], ["LineString", "Point"])
            i = file.schema.names.index("geometry")
            self.assertEqual(file.schema.column(i).physical_type, "BYTE_ARRAY")
            logical = json.loads(file.schema.column(i).logical_type.to_json())
            self.assertEqual(logical["Type"], "Geometry")
            self.assertEqual(json.loads(logical["crs"]), col["crs"])
            self.assertEqual(col["crs"]["id"], {"authority": "IAU", "code": 30135, "version": 2015})
            rows = file.read().to_pylist()
        self.assertEqual(len(rows), 45)
        self.assertEqual([row["source_layer"] for row in rows], ["grid"] * 43 + ["point"] * 2)
        self.assertCountEqual([row["point_role"] for row in rows[-2:]], ["collapsed", "center"])
        self.assertIsNone(rows[0]["grid_type"])
        self.assertEqual(rows[0]["lat_ns"], "89°S")
        reference = self.work / "moon.gpkg"
        self.run_cli(*args, reference)
        ds = ogr.Open(str(reference))
        for row in rows:
            feature = ds.GetLayerByName(row["source_layer"]).GetFeature(row["source_fid"])
            self.assertEqual(bytes(feature.GetGeometryRef().ExportToWkb()), row["geometry"])
            self.assertEqual(feature.items(), {k: row[k] for k in feature.keys()})

    @unittest.skipUnless(importlib.util.find_spec("pyarrow"), "GeoParquet tests require PyArrow")
    def test_geoparquet_lines(self):
        import pyarrow.parquet as pq

        target = self.work / "meters"
        path = target.with_suffix(".parquet")
        args = ("-f", "geoparquet", "-u", "meters", "-srs", "EPSG:3857",
                "-e", -100, 100, 100, -100, "-g", 100, 100, "-r", 50, 50, "-l", "custom")
        self.assertIn("Format: geoparquet", self.run_cli(*args, "--dry-run", target))
        self.assertFalse(path.exists())
        self.run_cli(*args, target)
        with pq.ParquetFile(path) as file:
            self.assertNotIn(b"mkgraticule_metadata", file.metadata.metadata)
            col = json.loads(file.metadata.metadata[b"geo"])["columns"]["geometry"]
            self.assertEqual(col["geometry_types"], ["LineString"])
            self.assertEqual(col["bbox"], [-100, -100, 100, 100])
            self.assertEqual(col["crs"]["id"]["code"], 3857)
            self.assertEqual(file.read()["source_layer"].to_pylist(), ["custom"] * 6)
        before = path.read_bytes()
        self.grid(path, "-srs", "INVALID:999999", success=False)
        self.assertEqual(path.read_bytes(), before)

    @unittest.skipUnless(importlib.util.find_spec("pyarrow"), "GeoParquet tests require PyArrow")
    def test_geoparquet_raster(self):
        import pyarrow.parquet as pq

        raster = self.raster((21.5, 1, 0, 10.5, 0, -1))
        path = self.work / "raster.parquet"
        self.run_cli("--raster", raster, "-g", 1, 1, "-m", 5, 5, path)
        with pq.ParquetFile(path) as file:
            col = json.loads(file.metadata.metadata[b"geo"])["columns"]["geometry"]
            self.assertEqual(col["crs"]["id"]["code"], 4326)
            self.assertEqual(col["bbox"], [21, 0, 32, 11])
            self.assertEqual(file.metadata.num_rows, 24)
            self.assertEqual(set(file.read()["grid_type"].to_pylist()), {"major", "minor"})

    @unittest.skipUnless(importlib.util.find_spec("pyarrow"), "GeoParquet tests require PyArrow")
    def test_geoparquet_custom_projection(self):
        import pyarrow.parquet as pq

        path = self.work / "custom.parquet"
        self.grid(path, "-srs", "IAU_2015:30175", "-lo", 5, "-ls", 25, "-ls2", 55, "--metadata")
        with pq.ParquetFile(path) as file:
            md = file.metadata.metadata
            crs = json.loads(md[b"geo"])["columns"]["geometry"]["crs"]
            self.assertNotIn("id", crs)
            for definition in (json.dumps(crs), json.loads(md[b"mkgraticule_metadata"])["crs_wkt"]):
                saved = osr.SpatialReference()
                saved.SetFromUserInput(definition)
                self.assertIsNone(saved.GetAuthorityCode(None))
                self.assertAlmostEqual(saved.GetNormProjParm("standard_parallel_1"), 25)

    @unittest.skipUnless(importlib.util.find_spec("pyarrow"), "GeoParquet tests require PyArrow")
    def test_projection_override_coordinates(self):
        import pyarrow.parquet as pq

        cases = (
            ("IAU_2015:30180", "-lo", 60, "natural origin", "+proj=laea +lat_0=60 +R=1737400"),
            ("IAU_2015:30185", "-lo", 10, "false origin", "+proj=aea +lat_0=10 +lat_1=20 +lat_2=60 +R=1737400"),
            ("EPSG:3035", "-lo", 60, "natural origin",
             "+proj=laea +lat_0=60 +lon_0=10 +x_0=4321000 +y_0=3210000 +ellps=GRS80"),
            ("EPSG:3031", "-ls", -75, "standard parallel", "+proj=stere +lat_0=-90 +lat_ts=-75 +datum=WGS84"),
            ("EPSG:32631", "-lo", 5, "natural origin",
             "+proj=tmerc +lat_0=5 +lon_0=3 +k=0.9996 +x_0=500000 +datum=WGS84"),
        )
        for code, flag, value, name, proj in cases:
            with self.subTest(code=code):
                path = self.work / "override.parquet"
                bottom = -80 if code == "EPSG:3031" else 30
                self.run_cli("-srs", code, flag, value, "-e", 0, bottom + 20, 20, bottom,
                             "-g", 10, 10, "-r", 5, 5, path)
                with pq.ParquetFile(path) as file:
                    col = json.loads(file.metadata.metadata[b"geo"])["columns"]["geometry"]
                    params = col["crs"]["conversion"]["parameters"]
                    self.assertEqual([p["value"] for p in params if p["name"] == "Latitude of " + name], [value])
                    row = next(r for r in file.read().to_pylist() if r["lat"] == bottom and r["source_layer"] == "grid")
                target = osr.SpatialReference()
                target.SetFromUserInput(proj + " +units=m +type=crs")
                source = target.CloneGeogCS()
                source.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                expected = osr.CoordinateTransformation(source, target).TransformPoint(0, bottom)
                actual = ogr.CreateGeometryFromWkb(row["geometry"]).GetPoint_2D(0)
                for got, want in zip(actual, expected):
                    self.assertAlmostEqual(got, want, delta=1e-5)

    def read_parallel(self, path, latitude):
        if path.suffix == ".parquet":
            import pyarrow.parquet as pq

            with pq.ParquetFile(path) as file:
                crs = json.loads(file.metadata.metadata[b"geo"])["columns"]["geometry"]["crs"]
                saved = osr.SpatialReference()
                saved.SetFromUserInput(json.dumps(crs))
                row = next(r for r in file.read().to_pylist() if r["source_layer"] == "grid" and r["lat"] == latitude)
                return saved, ogr.CreateGeometryFromWkb(row["geometry"])
        ds = ogr.Open(str(path))
        grid = ds.GetLayerByName("grid")
        line = next(f.GetGeometryRef().Clone() for f in grid if f["lat"] == latitude)
        return grid.GetSpatialRef().Clone(), line

    def test_spherical_projection_on_ellipsoid(self):
        formats = ["gpkg", "sqlite"]
        if importlib.util.find_spec("pyarrow"):
            formats.append("parquet")
        for code, lat0 in (("EPSG:9311", None), ("EPSG:9311", 40), ("IGNF:MILLER", None)):
            requested = osr.SpatialReference()
            requested.SetFromUserInput(code)
            if lat0 is not None:
                definition = json.loads(requested.ExportToPROJJSON())
                del definition["id"]
                for param in definition["conversion"]["parameters"]:
                    if param["name"] == "Latitude of natural origin":
                        param["value"] = lat0
                requested.SetFromUserInput(json.dumps(definition))
                self.assertEqual(requested.GetNormProjParm("latitude_of_center"), lat0)
            base = requested.CloneGeogCS()
            base.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            expected = osr.CoordinateTransformation(base, requested)
            for ext in formats:
                with self.subTest(code=code, lat0=lat0, ext=ext):
                    path = self.work / f"grid.{ext}"
                    override = () if lat0 is None else ("-lo", lat0)
                    self.run_cli("-srs", code, *override, "-g", 10, 10, "-r", 5, 5,
                                 "-e", -120, 50, -80, 20, "-y", path)
                    saved, line = self.read_parallel(path, 20)
                    actual = osr.CoordinateTransformation(base, saved)
                    for i, lon in enumerate(range(-120, -79, 5)):
                        point = line.GetPoint_2D(i)
                        for transform in (expected, actual):
                            x, y, _ = transform.TransformPoint(lon, 20)
                            self.assertAlmostEqual(point[0], x, delta=1e-5)
                            self.assertAlmostEqual(point[1], y, delta=1e-5)

    def test_spherical_projection_on_sphere_gpkg(self):
        for code, method in (("EPSG:3408", "Lambert Azimuthal Equal Area (Spherical)"),
                             ("ESRI:102038", "Orthographic (Spherical)")):
            for override in ((), ("-lo", 80)):
                with self.subTest(code=code, override=override):
                    path = self.work / "sphere.gpkg"
                    self.run_cli("-srs", code, *override, "-g", 10, 10, "-r", 5, 5,
                                 "-e", -80, 80, -60, 60, "-y", path)
                    saved, line = self.read_parallel(path, 60)
                    if override:
                        self.assertIsNone(saved.GetAuthorityCode(None))
                        self.assertIsNone(saved.GetAuthorityName(None))
                    else:
                        self.assertEqual(f"{saved.GetAuthorityName(None)}:{saved.GetAuthorityCode(None)}", code)
                    conversion = json.loads(saved.ExportToPROJJSON())["conversion"]
                    self.assertEqual(conversion["method"]["name"], method)
                    if override:
                        origin = next(p for p in conversion["parameters"] if p["name"] == "Latitude of natural origin")
                        self.assertEqual(origin["value"], 80)
                    base = saved.CloneGeogCS()
                    base.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                    transform = osr.CoordinateTransformation(base, saved)
                    for i, lon in enumerate(range(-80, -59, 5)):
                        x, y, _ = transform.TransformPoint(lon, 60)
                        self.assertAlmostEqual(line.GetX(i), x, delta=1e-5)
                        self.assertAlmostEqual(line.GetY(i), y, delta=1e-5)

    def test_spherical_projection_moon_gpkg(self):
        path = self.work / "moon.gpkg"
        self.run_cli("-srs", "IAU_2015:30180", "-lo", 60, "-g", 10, 10, "-r", 5, 5,
                     "-e", 0, 80, 20, 60, path)
        saved, line = self.read_parallel(path, 60)
        self.assertIsNone(saved.GetAuthorityName(None))
        self.assertIsNone(saved.GetAuthorityCode(None))
        self.assertEqual(saved.GetInvFlattening(), 0)
        self.assertEqual(saved.GetNormProjParm("latitude_of_center"), 60)
        self.assertAlmostEqual(line.GetY(0), 0, delta=1e-5)

    def test_orthographic_spherical(self):
        cases = [("gpkg", 90), ("gpkg", 84), ("sqlite", 84)]
        if importlib.util.find_spec("pyarrow"):
            cases.append(("parquet", 84))
        for ext, lat0 in cases:
            with self.subTest(ext=ext, lat0=lat0):
                path = self.work / f"north{lat0}.{ext}"
                override = () if lat0 == 90 else ("-lo", lat0)
                self.run_cli("-srs", "ESRI:102035", *override, "-g", 10, 10, "-r", 5, 5,
                             "-e", 0, 90, 20, 60, path)
                saved, line = self.read_parallel(path, 60)
                self.assertEqual(saved.GetAuthorityCode(None), "102035" if lat0 == 90 else None)
                base = saved.CloneGeogCS()
                base.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                transform = osr.CoordinateTransformation(base, saved)
                # Spherical orthographic uses the WGS 84 semi-major axis as its radius.
                radius = 6378137
                phi, origin = math.radians(60), math.radians(lat0)
                for index, lon in ((0, 0), (line.GetPointCount() - 1, 20)):
                    lam = math.radians(lon)
                    x = radius * math.cos(phi) * math.sin(lam)
                    y = radius * (math.cos(origin) * math.sin(phi)
                                  - math.sin(origin) * math.cos(phi) * math.cos(lam))
                    for actual in (line.GetPoint_2D(index), transform.TransformPoint(lon, 60)):
                        self.assertAlmostEqual(actual[0], x, delta=1e-5)
                        self.assertAlmostEqual(actual[1], y, delta=1e-5)

    def test_geographic_grad_preserves_output(self):
        path = self.work / "existing.gpkg"
        path.write_bytes(b"original")
        log = self.run_cli("-srs", "EPSG:4807", "-g", 10, 10, "-r", 5, 5, "-e", 0, 60, 20, 40,
                           "-y", path, exit_code=1)
        self.assertIn("Use a degree-based geographic CRS or a projected CRS", log)
        self.assertEqual(path.read_bytes(), b"original")
        self.assertEqual(list(self.work.iterdir()), [path])

    def test_geographic_grad_dry_run(self):
        path = self.work / "preview.gpkg"
        log = self.run_cli("-srs", "EPSG:4807", "--dry-run", path, exit_code=1)
        self.assertIn("Geographic output CRS must use degrees", log)
        self.assertFalse(list(self.work.iterdir()))

    def test_geographic_grad_raster(self):
        raster = self.raster((0, 2, 0, 60, 0, -2), "EPSG:4807")
        path = self.work / "raster.gpkg"
        for flags in ((), ("--dry-run",)):
            with self.subTest(flags=flags):
                log = self.run_cli("--raster", raster, "-g", 10, 10, "-r", 5, 5, *flags, path, exit_code=1)
                self.assertIn("Geographic output CRS must use degrees", log)
                self.assertFalse(path.exists())
                self.assertFalse(list(self.work.glob(".mkgraticule-*")))

    def test_geographic_degree_spelling(self):
        wkt = ('GEOGCS["Custom sphere",DATUM["Custom",SPHEROID["Sphere",1737400,0]],'
               'PRIMEM["Greenwich",0],UNIT["Degree",0.0174532925199433]]')
        path = self.work / "degrees.gpkg"
        log = self.run_cli("-srs", wkt, "-g", 10, 10, "-r", 5, 5, "-e", 0, 60, 20, 40, path)
        self.assertEqual(self.assert_counts(path, log), (6, 0))

    def test_projection_override_grad(self):
        path = self.work / "paris.gpkg"
        self.run_cli("-srs", "EPSG:27572", "-lo", 45, "-g", 1, 1, "-r", 0.5, 0.5,
                     "-e", 0, 50, 4, 46, path)
        ds = ogr.Open(str(path))
        srs = ds.GetLayerByName("grid").GetSpatialRef()
        self.assertAlmostEqual(srs.GetNormProjParm("latitude_of_origin"), 45)
        self.assertAlmostEqual(srs.GetProjParm("latitude_of_origin"), 50)
        center = next(iter(ds.GetLayerByName("point")))
        self.assertEqual(center["lat"], 45)
        self.assertEqual(center["lat_ns"], "45°N")
        self.assertAlmostEqual(center.GetGeometryRef().GetY(), 2200000, places=5)
        # Inverse projection returns grads relative to the Paris prime meridian.
        base = srs.CloneGeogCS()
        base.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        inverse = osr.CoordinateTransformation(srs, base)
        line = next(f for f in ds.GetLayerByName("grid") if f["lat"] == 46)
        lon, lat, _ = inverse.TransformPoint(*line.GetGeometryRef().GetPoint_2D(0))
        self.assertAlmostEqual(lon * 0.9, 0)
        self.assertAlmostEqual(lat * 0.9, 46)

    @unittest.skipUnless(importlib.util.find_spec("pyarrow"), "GeoParquet tests require PyArrow")
    def test_projection_override_mixed_units(self):
        import pyarrow.parquet as pq

        # Keep the base CRS and origin in degrees, with a distinct unit for each parallel.
        crs = osr.SpatialReference()
        crs.SetFromUserInput("+proj=lcc +lat_0=5 +lat_1=18 +lat_2=45 +R=1737400 +type=crs")
        wkt = crs.ExportToWkt(["FORMAT=WKT2_2019"])
        degree = 'ANGLEUNIT["degree",0.0174532925199433]'
        for parallel, value, replacement in (
            ("1st", 18, '20,ANGLEUNIT["grad",0.0157079632679489]'),
            ("2nd", 45, '0.7853981633974483,ANGLEUNIT["radian",1]'),
        ):
            prefix = f'PARAMETER["Latitude of {parallel} standard parallel",'
            self.assertIn(prefix + str(value) + "," + degree, wkt)
            wkt = wkt.replace(prefix + str(value) + "," + degree, prefix + replacement)
        definition = self.work / "mixed.wkt"
        definition.write_text(wkt, encoding="utf-8")
        path = self.work / "mixed.parquet"
        self.run_cli("-srs", definition, "-lo", 10, "-ls", 27, "-ls2", 60,
                     "-g", 5, 5, "-e", 0, 10, 10, 0, path)
        with pq.ParquetFile(path) as file:
            saved = json.loads(file.metadata.metadata[b"geo"])["columns"]["geometry"]["crs"]
        target = osr.SpatialReference()
        target.SetFromUserInput(json.dumps(saved))
        proj = dict(token.split("=", 1) for token in target.ExportToProj4().split() if "=" in token)
        for key, angle in (("+lat_0", 10), ("+lat_1", 27), ("+lat_2", 60)):
            self.assertAlmostEqual(float(proj[key]), angle)

    def definition(self, name, text):
        path = self.work / name
        path.write_text(text, encoding="utf-8")
        return path

    def changed(self, code, **changes):
        """WKT2 of a CRS with other values for some parameters, or without them if None."""
        wkt = self.wkt2(code)
        for name, value in changes.items():
            name = name.replace("_", " ")
            pattern = rf'PARAMETER\["{name}",([^,]+)((?:,(?:\w+)\[[^\[\]]*\])*)\],'
            wkt, count = re.subn(pattern, lambda m: "" if value is None else f'PARAMETER["{name}",{value}{m[2]}],', wkt)
            self.assertEqual(count, 1, name)
        return wkt

    def assert_saved_position(self, output, latitude, expected=None, delta=1e-3):
        """Compare the grid with the saved CRS and with an independent result."""
        saved, line = self.read_parallel(output, latitude)
        base = saved.CloneGeogCS()
        base.SetAngularUnits("degree", math.pi / 180)
        for srs in (saved, base):
            srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        xy = osr.CoordinateTransformation(base, saved).TransformPoint(self.first_longitude(output, latitude), latitude)
        for got, want in zip(line.GetPoint_2D(0), xy):
            self.assertAlmostEqual(got, want, delta=delta)
        for got, want in zip(line.GetPoint_2D(0), expected or ()):
            self.assertAlmostEqual(got, want, delta=delta)
        return saved

    @staticmethod
    def first_longitude(output, latitude):
        return -71 if latitude == 7 else 10

    def test_saved_crs_keeps_proj_string_options(self):
        # WKT1 cannot hold these options. Without them the saved CRS put the grid up to
        # 40,075 km away, because GeoPackage files from R had only WKT1.
        radius = 6378137
        authalic = self.definition("authalic.wkt", self.wkt2("+proj=eqc +ellps=WGS84 +R_A").replace("+R_A", "R_A"))
        self.assertIn(" R_A", authalic.read_text(encoding="utf-8"))
        formats = ["gpkg", "sqlite"]
        if importlib.util.find_spec("pyarrow"):
            formats.append("parquet")
        for crs, expected in (
            ("+proj=eqc +lon_0=-175 +ellps=WGS84 +over",
             (radius * math.radians(185), self.meridian_arc(6378137, 298.257223563, 50))),
            (authalic, (6371007.1809 * math.radians(10), 6371007.1809 * math.radians(50))),
        ):
            for ext in formats:
                with self.subTest(crs=crs, ext=ext):
                    output = self.work / f"options.{ext}"
                    self.run_cli("-srs", crs, "-g", 10, 10, "-r", 5, 5, "-e", 10, 60, 20, 50, "-y", output)
                    self.assert_saved_position(output, 50, expected)
        # A raster passes its CRS on in the same way.
        raster = self.tile((20600000, 100000, 0, 6500000, 0, -100000), 10, 10, "+proj=eqc +lon_0=-175 +ellps=WGS84 +over")
        output = self.work / "raster.gpkg"
        self.run_cli("--raster", raster, "-g", 10, 10, "-r", 5, 5, output)
        saved = self.read_parallel(output, 50)[0]
        self.assertIn("+over", saved.ExportToProj4())

    def test_grid_uses_base_crs_of_projection(self):
        # R read another CRS of the definition, split the ellipsoid name at its comma
        # or took a prime meridian in grads for degrees. Each moved the grid.
        radius = 6378388 * (1 - 1 / 297) ** (1 / 3)
        sphere = (radius * math.radians(-71), radius * math.radians(7))
        # With a datum shift, PROJ converts positions through geocentric coordinates, and
        # the geodetic latitude becomes a geocentric one on the sphere. The shift itself
        # must not move the grid, because its lines follow the datum of this CRS.
        geocentric = (sphere[0], radius * math.atan((1 - 1 / 297) ** 2 * math.tan(math.radians(7))))
        for crs, latitude, expected in (
            ("+proj=eqc +ellps=intl +towgs84=-87,-98,-121 +R_V", 7, geocentric),
            ("+proj=eqc +ellps=intl +R_V", 7, sphere),
            ("+proj=eqc +ellps=intl +towgs84=-87,-98,-121 +over", 7,
             (6378388 * math.radians(-71), self.meridian_arc(6378388, 297, 7))),
            (self.bound_wkt(self.wkt2("+proj=eqc +ellps=intl"), "EPSG:4326"), 7,
             (6378388 * math.radians(-71), self.meridian_arc(6378388, 297, 7))),
            # Longitudes count from Paris, so the datum does not matter.
            ("+proj=eqc +ellps=WGS84 +pm=paris", 50,
             (6378137 * math.radians(10), self.meridian_arc(6378137, 298.257223563, 50))),
        ):
            with self.subTest(crs=crs):
                output = self.work / "base.gpkg"
                extent = (-71, 8, -70, 7) if latitude == 7 else (10, 51, 11, 50)
                self.run_cli("-srs", crs, "-g", 1, 1, "-r", 0.5, 0.5, "-e", *extent, "-y", output)
                line = self.read_parallel(output, latitude)[1]
                for got, want in zip(line.GetPoint_2D(0), expected):
                    self.assertAlmostEqual(got, want, delta=1e-3)
                if "paris" not in crs:
                    self.assert_saved_position(output, latitude)

    def test_projection_rejects_unusable_definition(self):
        # PROJ collapses, ignores or misplaces these without an error.
        eqc, mercator = self.wkt2("EPSG:4087"), 'METHOD["Mercator (variant B)"'
        method = 'METHOD["Equidistant Cylindrical"'
        self.assertIn(method, eqc)
        antarctic = self.wkt2("EPSG:3031").replace("Polar Stereographic (variant B)", "polar stereographic (variant b)")
        new_zealand = self.wkt2("EPSG:27200").replace("New Zealand Map Grid", "new zealand map grid")
        # GDAL would replace a changed definition that keeps a registered name or identifier.
        origin = {code: self.changed(f"EPSG:{code}", Latitude_of_natural_origin=30).replace('PROJCRS["WGS 84', 'PROJCRS["x')
                  .replace(f'ID["EPSG",{code}]', 'ID["X",1]') for code in (3857, 3395)}
        one, two = "Latitude_of_1st_standard_parallel", "Latitude_of_2nd_standard_parallel"
        sp_range, lo_range = "Allowed: -90 < --lat-sp < 90", "Allowed: -90 < --lat-orig < 90"
        opposite = "--lat-sp and --lat-sp2 that are not opposite"
        cases = {
            # The definition itself
            ("+proj=eqc +lat_ts=90 +ellps=WGS84",): "Allowed: -90 < +lat_ts < 90",
            ("+proj=eqc +lat_ts=90 +ellps=WGS84 +over",): "Allowed: -90 < +lat_ts < 90",
            ("+proj=cea +lat_ts=-90 +ellps=WGS84",): "Allowed: -90 < +lat_ts < 90",
            ("+proj=merc +lat_0=30 +ellps=WGS84",): "PROJ ignores",
            ("+proj=moll +lat_0=30 +ellps=WGS84",): "PROJ ignores",
            ("+proj=lcc +lat_1=20 +lat_2=60 +lat_0=-90 +ellps=WGS84",): "Allowed: -90 < +lat_0 <= 90",
            (origin[3857],): "PROJ ignores",
            (origin[3395],): "PROJ cannot convert",
            (eqc.replace(method, mercator),): "different projections",
            ("+proj=murd2 +lat_1=30 +lat_2=60 +lat_0=-45 +ellps=WGS84",): "Allowed: -45 < +lat_0",
            ("+proj=murd2 +lat_1=-30 +lat_2=-60 +lat_0=46 +ellps=WGS84",): "Allowed: +lat_0 < 45",
            ("+proj=pconic +lat_1=30 +lat_2=60 +lat_0=-45 +ellps=WGS84",): "Allowed: -45 < +lat_0",
            ("EPSG:2985",): "PROJ cannot convert",
            # PROJ would use the pole of the standard parallel, not the one in the string.
            ("+proj=stere +lat_0=90 +lat_ts=-70 +ellps=WGS84",): "+lat_0=90 becomes +lat_0=-90",
            ("+proj=stere +lat_0=-90 +lat_ts=70 +ellps=WGS84",): "+lat_0=-90 becomes +lat_0=90",
            ("+proj=stere +lat_0=90N +lat_ts=70S +ellps=WGS84",): "+lat_0=90N becomes +lat_0=-90",
            ("+proj=stere +lat_0=90 +lat_ts=-70 +ellps=WGS84 +over",): "+lat_0=90 becomes +lat_0=-90",
            (str(self.definition("stere.prj", "+proj=stere +lat_0=90 +lat_ts=-70 +ellps=WGS84\n")),):
                "+lat_0=90 becomes +lat_0=-90",
            ("+proj=stere +lat_0=45 +lat_ts=70 +ellps=WGS84",): "ignores +lat_ts=70",
            ("+proj=stere +lat_ts=70 +ellps=WGS84",): "ignores +lat_ts=70",
            # PROJ alone reads this as one standard parallel, but as a CRS it has a second one at 0 degrees.
            ("+proj=lcc +lat_1=30 +ellps=WGS84",): "adds +lat_2=0",
            ("+proj=omerc +lat_0=20 +lonc=3 +gamma=10 +ellps=WGS84",): "adds +alpha=0",
            # PROJ also reads angles such as 30N, so the limits apply to them too.
            ("+proj=merc +lat_0=30N +ellps=WGS84",): "PROJ ignores",
            ("+proj=moll +lat_0=30d30 +ellps=WGS84",): "PROJ ignores",
            ("+proj=moll +lat_0=0.5r +ellps=WGS84",): "PROJ ignores",
            ("+proj=merc +lat_0=abc +ellps=WGS84",): "cannot read the angle +lat_0=abc",
            ("+proj=eqc +lat_ts=90S +ellps=WGS84 +over",): "Allowed: -90 < +lat_ts < 90",
            ("+proj=pconic +lat_1=30N +lat_2=60N +lat_0=45S +ellps=WGS84",): "Allowed: -45 < +lat_0",
            # PROJ drops +geoc from the first two without an error and cannot convert the others.
            ("+proj=eqc +ellps=WGS84 +geoc +R_A",): "planetocentric",
            ("+proj=eqc +datum=WGS84 +geoc +R_A",): "planetocentric",
            ("+proj=eqc +datum=WGS84 +geoc +over",): "planetocentric",
            ("+proj=eqc +ellps=WGS84 +geoc +lon_wrap=180",): "planetocentric",
            ("+proj=eqc +datum=WGS84 +geoc +nadgrids=@null",): "planetocentric",
            # Each projection with its limits
            ("EPSG:4087", "-ls", 90): sp_range,
            ("EPSG:6933", "-ls", -90): sp_range,
            ("EPSG:3388", "-ls", 90): sp_range,
            ("EPSG:3031", "-ls", 75): "Allowed: -90 <= --lat-sp < 0",
            ("EPSG:3031", "-ls", 0): "Allowed: -90 <= --lat-sp < 0",
            ("EPSG:3413", "-ls", -70): "Allowed: 0 < --lat-sp <= 90",
            ("EPSG:5041", "-lo", 80): "Allowed: --lat-orig = -90 or 90",
            ("EPSG:5041", "-lo", 89.999999999): "Allowed: --lat-orig = -90 or 90",
            ("IAU_2015:30175", "-lo", -90): "Allowed: -90 < --lat-orig <= 90",
            ("IAU_2015:30175", "-ls2", 90): "Allowed: -90 < --lat-sp, --lat-sp2 < 90",
            ("IAU_2015:30175", "-ls", -60): opposite,
            ("IAU_2015:30185", "-ls", -60): opposite,
            ("EPSG:2062", "-lo", 0): lo_range + ", except 0",
            ("EPSG:8441", "-lo", 0): lo_range + ", except 0",
            ("EPSG:3078", "-lo", 90): lo_range,
            ("EPSG:6244", "-lo", 90): lo_range,
            ("EPSG:6244", "-lo", -90): lo_range,
            ("EPSG:27200", "-lo", -40): "Allowed: --lat-orig = -41",
            ("EPSG:3395", "-lo", 7): "Allowed: --lat-orig = 0",
            # PROJ reads these method names as the same projections.
            (eqc.replace(method, method.lower().replace("method", "METHOD")), "-ls", 90): sp_range,
            (eqc.replace(method, 'METHOD["Renamed"'), "-ls", 90): sp_range,
            (antarctic, "-ls", 75): "Allowed: -90 <= --lat-sp < 0",
            (new_zealand, "-lo", -40): "Allowed: --lat-orig = -41",
            # PROJ rounds the first value to 90 and rejects the others only when it converts.
            ("EPSG:4087", "-ls", 89.9999999999): sp_range,
            ("IAU_2015:30175", "-ls", -59.999999998): opposite,
            ("EPSG:3078", "-lo", 89.99999999): "PROJ cannot convert",
            # 100 grads are 90 degrees.
            (self.wkt2("EPSG:4087").replace('standard parallel",0,ANGLEUNIT["degree",0.0174532925199433]',
                                           'standard parallel",0,ANGLEUNIT["grad",0.0157079632679489]')
             .replace('PROJCRS["WGS 84', 'PROJCRS["x').replace('ID["EPSG",4087]', 'ID["X",1]'), "-ls", 90): sp_range,
            # A missing latitude would silently be 0.
            (self.changed("EPSG:2154", **{two: None}), "-lo", 40): "lacks Latitude of 2nd standard parallel",
            (self.changed("EPSG:2154", **{one: None}), "-lo", 40): "lacks Latitude of 1st standard parallel",
            (self.changed("EPSG:2154", Latitude_of_false_origin=None), "-ls", 40): "lacks Latitude of false origin",
            (self.changed("EPSG:3031", Latitude_of_standard_parallel=None), "-ls", -70): "compatible parameter",
        }
        for (case, message), log in zip(cases.items(), self.projection_errors(cases), strict=True):
            with self.subTest(case=case):
                self.assertIn(message, log)

    def test_unusable_projection_preserves_output(self):
        # A dry run must report the problem too, and a real run must not touch the file.
        output = self.work / "grid.gpkg"
        output.write_bytes(b"original")
        degrees = ("-g", 1, 1, "-r", 0.5, 0.5, "-e", 10, 51, 11, 50)
        for options, message in (
            (("-srs", "+proj=eqc +lat_ts=90 +ellps=WGS84", *degrees), "Allowed: "),
            (("-srs", "+proj=eqc +lat_ts=90 +ellps=WGS84", "-e", 0, 9000, 9000, 0, "-u", "meters"), "Allowed: "),
            (("-srs", "EPSG:4087", "-ls", 90, *degrees), "Allowed: "),
            (("-srs", "EPSG:2985", *degrees), "PROJ cannot convert"),
            (("-srs", "+proj=stere +lat_0=90 +lat_ts=-70 +ellps=WGS84", *degrees), "+lat_0=90 becomes +lat_0=-90"),
            (("-srs", "+proj=eqc +datum=WGS84 +geoc +over", *degrees), "planetocentric"),
        ):
            for extra in ((), ("--dry-run",)):
                with self.subTest(options=options, extra=extra):
                    self.assertIn(message, self.run_cli(*options, "-y", *extra, output, success=False))
                    self.assertEqual(output.read_bytes(), b"original")

    def test_projection_accepts_usable_definition(self):
        # These checks must not stop definitions that work.
        compound = self.compound_wkt(self.wkt2("+proj=eqc +ellps=WGS84"), vertical="+proj=longlat +ellps=WGS84 +over")
        bound = self.bound_wkt(self.wkt2("+proj=eqc +ellps=intl"))
        cases = [
            ("+proj=eqc +lat_ts=30 +lat_0=10 +ellps=WGS84",), ("+proj=merc +lat_0=0 +ellps=WGS84",),
            ("+proj=lcc +lat_1=-20 +lat_2=-60 +lat_0=-90 +ellps=WGS84",), ("+proj=stere +lat_0=90 +ellps=WGS84",),
            ("+proj=laea +lat_0=30d30 +ellps=WGS84 +over",), ("+proj=moll +lat_0=0 +ellps=WGS84",),
            ("+init=epsg:4087",), ("EPSG:27200",), ("EPSG:31300",), ("EPSG:3204",), ("IGNF:ATIGBONNE",), ("ESRI:54023",),
            ("EPSG:27200", "-lo", -41), ("EPSG:32600", "-lo", 0), ("EPSG:6244", "-lo", 10), ("EPSG:3031", "-ls", -90),
            ("IAU_2015:30175", "-lo", 90), ("EPSG:4087", "-ls", 89), ("IAU_2015:30180", "-lo", -90),
            ("EPSG:5041", "-lo", -90), (compound, "-ls", 60), (bound, "-ls", 60), ("EPSG:4087+5773", "-ls", 60),
            # A perspective view shows only a small area around its centre.
            ("+proj=nsper +h=10000 +lat_0=50 +lon_0=10 +R=6371000",), ("+proj=nsper +h=10000 +lat_0=50N +lon_0=10W +R=6371000",),
            ("+proj=pconic +lat_1=30d30 +lat_2=60 +R=1737400",), ("+proj=murd2 +lat_1=30N +lat_2=60N +ellps=WGS84",),
            ("+proj=ccon +lat_1=0.5r +R=6371000",), ("+proj=moll +lat_0=0N +ellps=WGS84",),
            ("+proj=stere +lat_0=90 +lat_ts=70 +ellps=WGS84",), ("+proj=stere +lat_0=90S +lat_ts=70S +ellps=WGS84 +over",),
            ("+proj=stere +lat_0=90 +lat_ts=0 +ellps=WGS84",), ("+proj=stere +lat_0=0 +lat_ts=0 +ellps=WGS84",),
            ("+proj=stere +lat_0=45 +ellps=WGS84",), ("+proj=lcc +lat_1=30 +lat_0=10 +ellps=WGS84",),
            ("+proj=lcc +lat_1=30 +lat_0=30 +ellps=WGS84",), ("+init=epsg:3031 +lat_ts=-80",),
            ("+proj=eqc +ellps=WGS84 +geoc",), ("IAU_2015:49912",), ("IAU_2015:49912", "-ls", 30),
        ]
        for case, log in zip(cases, self.projection_errors(cases), strict=True):
            with self.subTest(case=case):
                self.assertEqual(log, "")
        output = self.work / "grid.gpkg"
        # This view from a height of 10 km ends about 3 degrees from its centre.
        height, radius = 10000, 6371000
        self.run_cli("-srs", f"+proj=nsper +h={height} +lat_0=50 +lon_0=10 +R={radius}", "-g", 1, 1, "-r", 0.5, 0.5,
                     "-e", 10, 51, 11, 50, "-y", output)
        angle = math.radians(1)
        y = height * radius * math.sin(angle) / (radius + height - radius * math.cos(angle))
        for got, want in zip(self.read_parallel(output, 51)[1].GetPoint_2D(0), (0, y)):
            self.assertAlmostEqual(got, want, delta=1e-3)
        # A remark of another CRS says nothing about this projection, so the parallel applies.
        ellipsoid = (6378137, 298.257223563)
        x = self.parallel_radius(*ellipsoid, 60) * math.radians(10)
        self.run_cli("-srs", compound, "-ls", 60, "-g", 10, 10, "-r", 5, 5, "-e", 10, 60, 20, 50, "-y", output)
        line = self.read_parallel(output, 50)[1]
        self.assertAlmostEqual(line.GetX(0), x, delta=1e-3)

    @staticmethod
    def parallel_radius(a, rf, latitude):
        """Radius of a parallel, the x scale of an Equidistant Cylindrical CRS with that standard parallel."""
        e2 = (2 - 1 / rf) / rf
        phi = math.radians(latitude)
        return a * math.cos(phi) / math.sqrt(1 - e2 * math.sin(phi) ** 2)

    def test_projection_override_identifiers(self):
        # A changed projection is no longer the registered CRS. Software that trusts the
        # identifier or the name would use the original latitude or even the other pole.
        formats = ["gpkg", "sqlite"]
        if importlib.util.find_spec("pyarrow"):
            formats.append("parquet")
        def remark(code):
            return f'{self.wkt2(code)[:-1]},REMARK["custom example"]]'

        for code, crs, override, latitude, misleading, base in (
            ("IAU_2015:30135", "IAU_2015:30135", ("-lo", 90), 50, "South Polar", "30100"),
            ("EPSG:4087", "EPSG:4087", ("-ls", 60), 50, "World Equidistant", "4326"),
            ("EPSG:5041", "EPSG:5041", ("-lo", -90), -60, "UPS North", "4326"),
            # The identifier is not the last entry of these definitions.
            ("IAU_2015:30135", remark("IAU_2015:30135"), ("-lo", 90), 50, "South Polar", "30100"),
            ("EPSG:4087", self.compound_wkt(remark("EPSG:4087")), ("-ls", 60), 50, "World Equidistant", "4326"),
        ):
            for ext in formats:
                with self.subTest(crs=crs, ext=ext):
                    output = self.work / f"custom.{ext}"
                    extent = (10, latitude + 10, 20, latitude)
                    self.run_cli("-srs", crs, *override, "-g", 10, 10, "-r", 5, 5, "-e", *extent, "-y", output)
                    saved = self.assert_saved_position(output, latitude)
                    self.assertIsNone(saved.GetAuthorityCode(None))
                    self.assertEqual(saved.GetAuthorityCode("GEOGCS"), base)
                    texts = [saved.ExportToWkt(["FORMAT=WKT2_2019"])]
                    if ext == "gpkg":
                        with closing(sqlite3.connect(output)) as con:
                            row = con.execute(
                                "SELECT s.srs_id, srs_name, organization, organization_coordsys_id, definition, "
                                "definition_12_063 FROM gpkg_spatial_ref_sys s "
                                "JOIN gpkg_geometry_columns g ON s.srs_id = g.srs_id").fetchone()
                        self.assertNotIn(str(row[0]), code)
                        self.assertNotIn(row[2].upper(), ("EPSG", "IAU", "IAU_2015"))
                        self.assertNotIn(str(row[3]), code)
                        texts += [row[1], row[4], row[5]]
                    for text in texts:
                        self.assertNotIn(misleading, text)
                        self.assertNotRegex(text, rf'(?:ID|AUTHORITY)\["(?:EPSG|IAU)","?{code.split(":")[1]}\b')
        # Without an override the identifier stays.
        output = self.work / "registered.gpkg"
        self.run_cli("-srs", "EPSG:4087", "-g", 10, 10, "-r", 5, 5, "-e", 10, 60, 20, 50, output)
        self.assertEqual(self.read_parallel(output, 50)[0].GetAuthorityCode(None), "4087")

    def test_projection_override_pole_axes(self):
        # Each axis names the meridian along which it leaves the pole, so the axes change with the pole.
        for code, latitude in (("IAU_2015:30135", 90), ("EPSG:5041", -90), ("EPSG:5042", 90), ("EPSG:5482", 90)):
            with self.subTest(code=code):
                output = self.work / "axes.gpkg"
                side = latitude // 90
                extent = (10, 60, 20, 50) if side > 0 else (10, -50, 20, -60)
                self.run_cli("-srs", code, "-lo", latitude, "-g", 10, 10, "-r", 5, 5, "-e", *extent, "-y", output)
                saved = self.assert_saved_position(output, side * 50)
                axes = re.findall(r"(north|south),MERIDIAN\[([-\d.]+)", saved.ExportToWkt(["FORMAT=WKT2_2019"]))
                self.assertEqual([direction for direction, _ in axes], ["south" if side > 0 else "north"] * 2)
                base = saved.CloneGeogCS()
                base.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                saved.SetAxisMappingStrategy(osr.OAMS_AUTHORITY_COMPLIANT)
                transform = osr.CoordinateTransformation(base, saved)
                pole = transform.TransformPoint(0, latitude)
                for i, (_, meridian) in enumerate(axes):
                    point = transform.TransformPoint(float(meridian), side * 89)
                    self.assertGreater(point[i] - pole[i], 1000)
                    self.assertAlmostEqual(point[1 - i], pole[1 - i], delta=1e-3)

    def test_finds_options_that_qgis_can_ignore(self):
        # QGIS 3.44 takes these CRSs for registered ones if the rest matches, and displaces the grid.
        over, sphere = "+proj=merc +ellps=WGS84 +over", "+proj=eqc +lat_ts=30 +ellps=WGS84 +R_lat_a=40"
        srs = osr.SpatialReference()
        srs.SetFromUserInput(over)
        plain = self.wkt2("+proj=eqc +ellps=WGS84")
        named = plain.replace('PROJCRS["unknown"', 'PROJCRS["+proj=eqc +R_A +over"')
        expected = {
            over: "+over",
            sphere: "+R_lat_a=40",
            "+proj=eqc +ellps=WGS84 +R_A +over": "+R_A +over",
            "+init=epsg:4087 +R_A": "+R_A",
            self.wkt2(over): "+over",
            self.wkt2(over).replace("+over", "over"): "+over",
            srs.ExportToWkt(["FORMAT=WKT1_GDAL"]): "+over",
            json.dumps(json.loads(srs.ExportToPROJJSON())): "+over",
            str(self.definition("over.prj", over + "\n")): "+over",
            self.compound_wkt(self.wkt2(over)): "+over",
            self.bound_wkt(self.wkt2("+proj=eqc +ellps=intl +R_V")): "+R_V",
            "+proj=merc +ellps=WGS84 +pm=paris": "+pm",
            "+proj=merc +datum=WGS84 +pm=10 +lon_wrap=180": "+pm",
            # These do not move the grid in QGIS or give it nothing to ignore.
            "+proj=eqc +ellps=WGS84": "",
            "+proj=eqc +ellps=WGS84 +lon_wrap=180": "",
            "+proj=eqc +R=6371007.1809": "",
            # GDAL drops +over here, so the grid and the saved CRS do not use it either.
            "+init=epsg:4087 +over": "",
            "EPSG:27572": "",
            "EPSG:9311": "",
            "IAU_2015:30110": "",
            # Names and remarks of other CRSs are only text.
            named: "",
            f'{plain[:-1]},REMARK["Not the PROJ CRS string: +proj=eqc +R_A +over"]]': "",
            self.compound_wkt(plain, vertical=over, remark=over): "",
            self.bound_wkt(self.wkt2("+proj=eqc +ellps=intl"), "+proj=longlat +datum=WGS84 +over"): "",
        }
        self.assertEqual(dict(zip(expected, self.ignored_by_qgis(expected), strict=True)), expected)

    def test_warns_about_qgis_once(self):
        # Users open the file in QGIS without reading the manual. One message per run is enough.
        degrees = ("-g", 10, 10, "-r", 5, 5, "-e", 170, 60, 200, 50)
        crs = "+proj=merc +ellps=WGS84 +over"
        raster = self.tile((18000000, 400000, 0, 7000000, 0, -40000), 10, 10, crs)
        for options, count in (
            (("-srs", crs, *degrees), 1),
            (("-srs", crs, *degrees, "--dry-run"), 1),
            (("-srs", crs, "-u", "meters", "-g", 1000, 1000, "-r", 1000, 1000, "-e", 0, 9000, 9000, 0), 1),
            (("--raster", raster, "-g", 5, 5), 1),
            (("-srs", "+proj=merc +ellps=WGS84", *degrees), 0),
        ):
            with self.subTest(options=options):
                output = self.work / "warn.gpkg"
                log = self.run_cli(*options, "-y", output)
                self.assertEqual(log.count("WARNING: QGIS can"), count)
                self.assertEqual("ignore +over" in log, count == 1)

    def test_planetocentric_base_crs(self):
        # +geoc gives planetocentric latitudes. Reading them as geodetic moved the grid by 21 km.
        output = self.work / "geocentric.gpkg"
        self.run_cli("-srs", "+proj=eqc +ellps=WGS84 +geoc", "-g", 10, 10, "-r", 5, 5, "-e", 0, 60, 20, 50, output)
        y = self.read_parallel(output, 50)[1].GetY(0)
        self.assertAlmostEqual(y, self.meridian_arc(6378137, 298.257223563, 50, planetocentric=True), delta=1e-3)

    def test_planetocentric_projection_center(self):
        for crs, origin, ratio in (
            ("+proj=laea +lat_0=30 +ellps=WGS84 +geoc", 30, 1 - 1 / 298.257223563),
            ("IAU_2015:49982", 40, 3376200 / 3396190),
        ):
            with self.subTest(crs=crs):
                output = self.work / "center.gpkg"
                self.run_cli("-srs", crs, "-g", 10, 10, "-r", 5, 5, "-e", -10, 50, 10, 20, "-y", output)
                ds = ogr.Open(str(output))
                center = next(iter(ds.GetLayerByName("point")))
                x, y = center.GetGeometryRef().GetPoint_2D(0)
                self.assertAlmostEqual(x, 0, delta=1e-3)
                self.assertAlmostEqual(y, 0, delta=1e-3)
                expected = math.degrees(math.atan(ratio ** 2 * math.tan(math.radians(origin))))
                self.assertAlmostEqual(center["lat"], expected, places=8)
                ds = None

    def test_latitude_type_message(self):
        # -lo and -e can use different latitude types on the same ellipsoid.
        output = self.work / "grid.gpkg"
        for crs, expected in (("IAU_2015:49982", "planetocentric"), ("EPSG:3035", "geodetic"),
                              ("IAU_2015:30180", None), ("IAU_2015:49902", None)):
            with self.subTest(crs=crs):
                log = self.run_cli("-srs", crs, "-e", 0, 50, 10, 30, "--dry-run", output)
                notes = [line for line in log.splitlines() if line.startswith("[INFO] Ellipsoidal base CRS.")]
                self.assertEqual(len(notes), int(expected is not None))
                if expected:
                    self.assertIn("Grid and -e use " + expected, notes[0])
                    self.assertIn("PROJ uses geodetic latitudes", notes[0])
        log = self.run_cli("-srs", "IAU_2015:49982", "-u", "meters", "-e", 0, 10000, 10000, 0, "--dry-run", output)
        self.assertIn("Grid and -e use metres.", log)

    def test_planetocentric_latitude_reaches_the_ground(self):
        # A parallel must be at its planetocentric latitude when other software reads the saved CRS.
        formats = ["gpkg", "sqlite"]
        if importlib.util.find_spec("pyarrow"):
            formats.append("parquet")
        earth, mars = (6378137, 298.257223563), (3396190, 169.894447223612)
        for crs, ellipsoid, geographic in (
            ("+proj=longlat +ellps=WGS84 +geoc", earth, True), ("IAU_2015:49902", mars, True),
            ("+proj=eqc +ellps=WGS84 +geoc", earth, False), ("+proj=laea +lat_0=30 +ellps=WGS84 +geoc", earth, False),
            ("IAU_2015:49912", mars, False),
        ):
            a, rf = ellipsoid
            geodetic = osr.SpatialReference()
            geodetic.SetFromUserInput(f"+proj=longlat +a={a} +rf={rf}")
            expected = math.degrees(math.atan(math.tan(math.radians(50)) / (1 - 1 / rf) ** 2))
            for ext in formats:
                with self.subTest(crs=crs, ext=ext):
                    output = self.work / f"ground.{ext}"
                    self.run_cli("-srs", crs, "-g", 10, 10, "-r", 5, 5, "-e", 10, 60, 20, 50, "-y", output)
                    saved, line = self.read_parallel(output, 50)
                    if geographic:
                        self.assertEqual(line.GetPoint_2D(0), (10, 50))
                    for srs in (saved, geodetic):
                        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                    lon, lat, _ = osr.CoordinateTransformation(saved, geodetic).TransformPoint(*line.GetPoint_2D(0))
                    self.assertAlmostEqual(lon, 10, places=8)
                    self.assertAlmostEqual(lat, expected, places=8)
        # A raster in such a CRS has the same latitudes.
        raster = self.tile((0, 1, 0, 60, 0, -1), 20, 20, "IAU_2015:49902")
        output = self.work / "raster.gpkg"
        self.run_cli("--raster", raster, "-g", 10, 10, "-r", 5, 5, output)
        self.assertEqual(self.read_parallel(output, 50)[1].GetY(0), 50)
        log = self.run_cli("-srs", "IAU_2015:49902", "-lo", 10, "-g", 10, 10, "-y", output, success=False)
        self.assertIn("require a projected target CRS", log)

    def test_conic_latitude_limits(self):
        # Beyond these latitudes PROJ returns huge coordinates or the opposite side of the map without an error.
        # The apex of Murdoch II is where its textbook radius sqrt(cos(d))*cot(m) - tan(lat - m) becomes zero.
        apex = {(a, b): (a + b) / 2 + math.degrees(math.atan(
            math.sqrt(math.cos(math.radians((b - a) / 2))) / math.tan(math.radians((a + b) / 2))))
            for a, b in ((30, 60), (60, 30), (-30, -60), (0, 60))}
        self.assertAlmostEqual(apex[30, 60], 89.5034, places=4)
        conic = "+proj={} +lat_1={} +lat_2={} +ellps=WGS84".format
        cases = []
        for a, b, low, high in ((30, 60, -45, 90), (60, 30, -45, 90), (-30, -60, -90, 45), (0, 60, -60, 90), (30, 90, -30, 90)):
            crs = conic("pconic", a, b)
            cases += [((crs, low + (low > -90) * 0.001, high - (high < 90) * 0.001), True)]
            cases += [((crs, low, 50), False), ((crs, low - 0.001, 50), False)] if low > -90 else [
                ((crs, -50, high), False), ((crs, -50, high + 0.001), False)]
        for (a, b), top in apex.items():
            crs, side = conic("murd2", a, b), math.copysign(1, a + b)
            singular = (a + b) / 2 - side * 90
            for end, valid in ((top - side * 0.001, True), (top + side * 0.001, False), (side * 90, False)):
                cases.append(((crs, *sorted((0, end))), valid))
            for end, valid in ((singular + side * 0.001, True), (singular, False), (singular - side * 0.001, False)):
                cases.append(((crs, *sorted((side * 10, end))), valid))
        for latitude, low, high in ((45, -45, 90), (-45, -90, 45), (90, 0, 90), (-90, -90, 0)):
            crs = f"+proj=ccon +lat_1={latitude} +ellps=WGS84"
            cases += [((crs, low + (low > -90) * 0.001, high - (high < 90) * 0.001), True),
                      ((crs, low, 10) if latitude > 0 else (crs, -10, high), False)]
        # The same limits for other ways to write an angle
        cases += [((conic("pconic", "30N", "60d0'N"), -44.999, 90), True), ((conic("pconic", "30N", "60d0'N"), -45.001, 90), False)]
        # Other conics use the latitude itself and have no such limit.
        cases += [((conic(name, 30, 60), -90, 90), True) for name in ("murd1", "murd3", "euler", "vitk1", "tissot")]
        for (case, valid), error in zip(cases, self.latitude_errors([case for case, _ in cases]), strict=True):
            with self.subTest(case=case):
                self.assertEqual("outside the usable latitudes" not in error and not error, valid, error)

    def test_conic_latitude_limits_cli(self):
        output = self.work / "grid.gpkg"
        output.write_bytes(b"original")
        crs = "+proj=pconic +lat_1=30 +lat_2=60 +ellps=WGS84"
        grid = ("-g", 15, 15, "-r", 5, 5)
        # PROJ reports no failure, so the options for failed lines cannot help.
        for extra in ((), ("--dry-run",), ("-skipf",), ("-skipf", "-p")):
            with self.subTest(extra=extra):
                log = self.run_cli("-srs", crs, *grid, "-e", 0, 30, 30, -45, *extra, "-y", output, success=False)
                self.assertIn("-45 < latitude <= 90", log)
                self.assertEqual(output.read_bytes(), b"original")
        self.assertIn("outside the usable latitudes", self.run_cli("-srs", crs, *grid, "-y", output, success=False))
        self.assertEqual(output.read_bytes(), b"original")
        # A metre grid is not projected.
        self.run_cli("-srs", crs, "-u", "meters", "-g", 1000, 1000, "-r", 1000, 1000, "-e", 0, 9000, 9000, 0, "-y", output)
        # A usable range gives the textbook position, also from a raster.
        raster = self.tile((0, 200000, 0, 5000000, 0, -200000), 10, 10, crs)
        for options in (("-srs", crs, "-e", 0, 60, 30, 30), ("--raster", raster)):
            with self.subTest(options=options):
                self.run_cli(*options, *grid, "-y", output)
                line = self.read_parallel(output, 45)[1]
                scale, angle = 6378137 * math.cos(math.radians(15)), math.sin(math.radians(45))
                for index in range(line.GetPointCount()):
                    x, y = line.GetPoint_2D(index)
                    # cot(45) - tan(45 - 45) = 1 and the radius of the equator is cot(45) + tan(45) = 2.
                    self.assertAlmostEqual(math.hypot(x, 2 * scale - y), scale, delta=1e-3)
                if options[0] == "-srs":
                    self.assertAlmostEqual(x, scale * math.sin(math.radians(30) * angle), delta=1e-3)
        far = self.tile((0, 1000000, 0, -20000000, 0, -40000000), 10, 10, crs)
        output.write_bytes(b"original")
        self.run_cli("--raster", far, *grid, "-y", output, success=False)
        self.assertEqual(output.read_bytes(), b"original")

    def test_recognizes_proj_string(self):
        wkt = self.wkt2("+proj=laea +lat_0=30 +ellps=WGS84 +over")
        srs = osr.SpatialReference()
        srs.SetFromUserInput(wkt)
        expected = {
            "+proj=laea +lat_0=30 +R=1737400": True,
            "+ellps=WGS84 +R_V +lat_0=30 +proj=laea": True,
            "  +proj = laea +lat_0=30": True,
            # Brackets in a title do not make this a WKT definition.
            "+title=[abc] +proj=laea +lat_0=30": True,
            "+title={abc} +proj=laea +lat_0=30": True,
            "+init=epsg:4087": True,
            "+init=epsg:4087 +over": True,
            str(self.definition("string.prj", "+proj=laea +lat_0=30 +ellps=WGS84\n")): True,
            "EPSG:4087": False,
            "IAU_2015:30180": False,
            "urn:ogc:def:crs:EPSG::4087": False,
            # These contain a PROJ string, which a separate check handles.
            wkt: False,
            srs.ExportToWkt(["FORMAT=WKT1_GDAL"]): False,
            json.dumps(json.loads(srs.ExportToPROJJSON())): False,
            str(self.definition("remark.wkt", wkt)): False,
            str(self.definition("a+proj=x.wkt", wkt)): False,
        }
        self.assertEqual(dict(zip(expected, self.recognizes_proj_string(expected), strict=True)), expected)

    def test_projection_override_rejects_proj_string(self):
        # A PROJ string can state the latitude itself. PROJ also ignored the override
        # for strings that WKT2 cannot fully express, while the log reported it as applied.
        output = self.work / "grid.gpkg"
        output.write_bytes(b"original")
        options = ("-g", 10, 10, "-r", 5, 5, "-e", 0, 60, 20, 40, "-y")
        for crs, override, extra in (
            ("+proj=laea +lat_0=30 +R=1737400", ("-lo", 45), ()),
            ("+proj=lcc +lat_1=30 +lat_2=60 +R=1737400", ("-ls2", 45), ("--dry-run",)),
            ("+init=epsg:4087 +over", ("-ls", 60), ()),
            (self.definition("string.prj", "+proj=laea +lat_0=30 +ellps=WGS84\n"), ("-lo", 45), ()),
        ):
            with self.subTest(crs=crs, extra=extra):
                log = self.run_cli("-srs", crs, *override, *options, *extra, output, success=False)
                self.assertIn("cannot be combined with a PROJ string", log)
                self.assertEqual(output.read_bytes(), b"original")

    def test_projection_override_rejects_wkt_with_proj_string(self):
        # PROJ reads the string in the remark, so changing only the WKT parameter has no effect.
        output = self.work / "grid.gpkg"
        output.write_bytes(b"original")
        for option in ("+R_V", "+over", "+lon_wrap=180"):
            with self.subTest(option=option):
                crs = osr.SpatialReference()
                crs.SetFromUserInput(f"+proj=laea +lat_0=30 +ellps=WGS84 {option}")
                definition = self.work / "remark.wkt"
                definition.write_text(crs.ExportToWkt(["FORMAT=WKT2_2019"]), encoding="utf-8")
                log = self.run_cli("-srs", definition, "-lo", 45, "-g", 10, 10, "-r", 5, 5,
                                   "-e", 0, 60, 20, 40, "-y", output, success=False)
                self.assertIn("have no effect on this CRS", log)
                self.assertIn(option, log)
                self.assertEqual(output.read_bytes(), b"original")
                self.assertIn("have no effect on this CRS", self.run_cli(
                    "-srs", definition, "-lo", 45, "--dry-run", output, success=False))

    def test_projection_override_fixed_origin(self):
        for code, value, ext in (("IAU_2015:30135", -80, "gpkg"), ("IAU_2015:30190", 20, "sqlite"),
                                 ("EPSG:3857", 7, "gpkg"), ("EPSG:3395", 7, "gpkg")):
            with self.subTest(code=code):
                output = self.work / ("grid." + ext)
                output.write_bytes(b"original")
                log = self.run_cli("-srs", code, "-lo", value, "-g", 30, 10, "-r", 10, 10,
                                   "-e", -180, -60, 180, -90 if value < 0 else -80, "-y", output, success=False)
                self.assertIn("--lat-orig", log)
                self.assertEqual(output.read_bytes(), b"original")
                self.assertFalse(list(self.work.glob(".mkgraticule-*")))

    @unittest.skipUnless(importlib.util.find_spec("pyarrow"), "GeoParquet tests require PyArrow")
    def test_geoparquet_exact_bounds(self):
        import pyarrow.parquet as pq

        path = self.work / "world.parquet"
        self.run_cli("-srs", "EPSG:3857", "-g", 30, 10, "-r", 10, 10, "-e", -180, 80, 180, -80, "-skipf", path)
        with pq.ParquetFile(path) as file:
            col = json.loads(file.metadata.metadata[b"geo"])["columns"]["geometry"]
            coords = [pt for wkb in file.read()["geometry"].to_pylist() if wkb
                      for pt in ogr.CreateGeometryFromWkb(wkb).GetPoints()]
        x, y = zip(*coords)
        self.assertEqual(col["bbox"], [min(x), min(y), max(x), max(y)])

    def test_spatialite(self):
        output = self.work / "grid.sqlite"
        log = self.grid(output, "--metadata")
        self.assertEqual(self.assert_counts(output, log), (6, 0))
        with closing(sqlite3.connect(output)) as con:
            self.assertEqual(con.execute("SELECT value FROM mkgraticule_metadata WHERE key='version'").fetchone()[0], "2.6.0")
        self.assert_spatialite_crs(output, ["grid"], "IAU_2015", 30100)

    def assert_spatialite_crs(self, output, layers, authority, code):
        with closing(sqlite3.connect(output)) as con:
            rows = con.execute(
                "SELECT f_table_name, auth_name, auth_srid, srtext FROM geometry_columns "
                "JOIN spatial_ref_sys USING (srid) ORDER BY f_table_name"
            ).fetchall()
        self.assertEqual([row[0] for row in rows], layers)
        expected = osr.SpatialReference()
        expected.SetFromUserInput(f"{authority}:{code}")
        for _, name, auth_srid, wkt in rows:
            self.assertEqual((name.upper(), auth_srid), (authority, code))
            self.assertTrue(wkt.startswith(("GEOGCRS[", "GEODCRS[", "PROJCRS[")), wkt)
            saved = osr.SpatialReference()
            saved.ImportFromWkt(wkt)
            self.assertTrue(saved.IsSame(expected), wkt)
            self.assertEqual(saved.GetAuthorityCode(None), str(code))

    def test_spatialite_polar_crs(self):
        output = self.work / "moon30135.sqlite"
        log = self.run_cli("-srs", "IAU:30135", "-g", 30, 1, "-r", 10, 1,
                           "-e", -180, -60, 180, -90, output)
        self.assertEqual(self.assert_counts(output, log), (43, 2))
        self.assert_spatialite_crs(output, ["grid", "point"], "IAU_2015", 30135)
        # QGIS's SpatiaLite provider can report zero features if the extents are lost.
        with closing(sqlite3.connect(output)) as con:
            self.assertEqual(con.execute(
                "SELECT f_table_name, row_count FROM geometry_columns_statistics "
                "WHERE extent_min_x IS NOT NULL ORDER BY f_table_name"
            ).fetchall(), [("grid", 43), ("point", 2)])
        # SpatiaLite's legacy SRID inspection functions cannot parse WKT2 alone.
        ds = gdal.OpenEx(str(output), gdal.OF_VECTOR)
        rows = ds.ExecuteSQL(
            "SELECT SridIsProjected(srid), SridGetAxis_1_Name(srid), SridGetSpheroid(srid) "
            "FROM geometry_columns WHERE f_table_name = 'grid'"
        )
        try:
            row = rows.GetNextFeature()
            self.assertEqual(row.GetField(0), 1)
            self.assertTrue(row.GetField(1))
            self.assertIn("Moon", row.GetField(2))
        finally:
            ds.ReleaseResultSet(rows)

    def test_spatialite_meter_crs(self):
        output = self.work / "meters.sqlite"
        self.run_cli("-u", "meters", "-srs", "IAU_2015:30135", "-e", -100, 100, 100, -100,
                     "-g", 100, 100, "-r", 50, 50, output)
        self.assert_spatialite_crs(output, ["grid"], "IAU_2015", 30135)

    def test_spatialite_epsg_crs(self):
        output = self.work / "earth.sqlite"
        self.grid(output, "-srs", "EPSG:4326")
        self.assert_spatialite_crs(output, ["grid"], "EPSG", 4326)

    def test_spatialite_custom_projection(self):
        output = self.work / "custom.sqlite"
        self.grid(output, "-srs", "IAU_2015:30175", "-lo", 5, "-ls", 25, "-ls2", 55)
        with closing(sqlite3.connect(output)) as con:
            name, wkt = con.execute(
                "SELECT auth_name, srtext FROM geometry_columns JOIN spatial_ref_sys USING (srid)"
            ).fetchone()
        self.assertNotEqual(name.upper(), "IAU_2015")
        self.assertTrue(wkt.startswith("PROJCRS["))
        saved = osr.SpatialReference()
        saved.ImportFromWkt(wkt)
        self.assertIsNone(saved.GetAuthorityCode(None))
        self.assertAlmostEqual(saved.GetNormProjParm("standard_parallel_1"), 25)

    def test_format_override_default_extension(self):
        for name in ("grid", "grid.db"):
            output = self.work / name
            log = self.grid(output, "-f", "spatialite")
            saved = Path(str(output) + ".spatialite")
            self.assertFalse(output.exists())
            self.assertEqual(self.assert_counts(saved, log), (6, 0))

    def test_invalid_crs_preserves_existing_output(self):
        output = self.work / "grid.gpkg"
        self.grid(output)
        before = output.read_bytes()
        self.grid(output, "-srs", "INVALID:999999", success=False)
        self.assertEqual(output.read_bytes(), before)
        self.assertFalse(list(self.work.glob(".mkgraticule-*")))

    def test_dry_run_does_not_write_or_prompt(self):
        output = self.work / "nested" / "grid.gpkg"
        log = self.grid(output, "--dry-run", "--metadata", "-q", "-r", 0.01, 0.01)
        self.assertEqual(self.grid(output, "-dry", "-meta", "-q", "-r", 0.01, 0.01), log)
        self.assertIn("Metadata: enabled", log)
        self.assertIn("Estimated lines:", log)
        self.assertIn("No files were written.", log)
        self.assertFalse(output.parent.exists())
        output = self.work / "grid.gpkg"
        output.write_bytes(b"keep this file")
        log = self.grid(output, "--dry-run")
        self.assertIn("Existing output would be replaced.", log)
        self.assertEqual(output.read_bytes(), b"keep this file")
        self.grid(output, "--dry-run", "-srs", "INVALID:999999", success=False)
        self.assertEqual(output.read_bytes(), b"keep this file")

    def test_endpoint_deduplication(self):
        output = self.work / "grid.gpkg"
        log = self.grid(output, "-e", -180, 10, 180, 0, "-g", 90, 5,
                        "-r", 10, 1, "-nde")
        self.assertEqual(self.assert_counts(output, log), (7, 0))
        # A step that does not reach xmax has no duplicate endpoint to remove.
        log = self.grid(output, "--dry-run", "-e", -180, 10, 180, 0, "-g", 100, 5,
                        "-r", 10, 1, "-nde")
        self.assertIn("Estimated lines: 7", log)
        log = self.grid(output, "-e", -180, 10, 180, 0, "-g", 100, 5,
                        "-r", 10, 1, "-nde")
        self.assertEqual(self.assert_counts(output, log), (7, 0))

    def test_polar_output_counts(self):
        output = self.work / "grid.gpkg"
        log = self.grid(output, "-srs", "IAU_2015:30135", "-e", -180, -80, 180, -90,
                        "-g", 90, 5, "-r", 10, 1, "-nde")
        lines, points = self.assert_counts(output, log)
        self.assertGreater(lines, 0)
        self.assertGreater(points, 0)
        self.assertIn("Saved latitude lines: 2", log)

    def test_meter_grid_and_empty_extent_preserves_output(self):
        output = self.work / "grid.gpkg"
        log = self.run_cli("-u", "meters", "-srs", "IAU_2015:30135", "-e", -100, 100, 100, -100,
                           "-g", 100, 100, "-r", 50, 50, "-skipf", "-p", "--metadata", output)
        self.assertIn("-skipf", log)
        self.assertIn("ignored with -u meters", log)
        self.assertEqual(self.assert_counts(output, log, meters=True), (6, 0))
        before = output.read_bytes()
        self.run_cli("-u", "meters", "-srs", "IAU_2015:30135", "-e", 1, 2, 2, 1,
                     "-g", 100, 100, output, success=False)
        self.assertEqual(output.read_bytes(), before)
        self.run_cli("--dry-run", "-u", "meters", "-srs", "IAU_2015:30135", "-e", 1, 2, 2, 1,
                     "-g", 100, 100, output, success=False)

    def test_sqlite_journal_blocks_replacement(self):
        output = self.work / "grid.gpkg"
        self.grid(output)
        before = output.read_bytes()
        journal = Path(str(output) + "-journal")
        journal.write_bytes(b"occupied")
        self.grid(output, success=False)
        self.assertEqual(output.read_bytes(), before)
        self.assertEqual(journal.read_bytes(), b"occupied")


class PythonCLI(SharedCLI):
    conversion_failures = ("error", math.nan, math.inf, -math.inf)

    def recognizes(self, definitions, failure=None):
        """Whether each CRS is Equidistant Cylindrical, optionally with a failing test conversion."""
        class Failing:
            def __init__(self, *crs):
                pass

            def TransformPoint(self, *point):
                if failure == "error":
                    raise RuntimeError("conversion failure")
                return failure, failure, failure

        result = []
        conversion = osr.CoordinateTransformation if failure is None else Failing
        with osr.ExceptionMgr(), patch.object(osr, "CoordinateTransformation", conversion):
            for definition in definitions:
                srs = osr.SpatialReference()
                srs.SetFromUserInput(definition)
                result.append(_cli._is_equidistant_cylindrical(srs))
        return result

    def recognizes_proj_string(self, inputs):
        return [_cli._read_proj_string(text) is not None for text in inputs]

    @staticmethod
    def read_crs(definition):
        srs = osr.SpatialReference()
        srs.SetFromUserInput(definition)
        return srs

    def ignored_by_qgis(self, definitions):
        with osr.ExceptionMgr():
            return [" ".join(_cli._ignored_by_qgis(self.read_crs(definition))) for definition in definitions]

    def latitude_errors(self, cases):
        """The error for each CRS and latitude range, or an empty string."""
        errors = []
        with osr.ExceptionMgr():
            for definition, south, north in cases:
                try:
                    _cli._check_grid_latitudes(self.read_crs(definition), south, north)
                    errors.append("")
                except RuntimeError as error:
                    errors.append(str(error))
        return errors

    def projection_errors(self, cases):
        """The error for each CRS with an optional latitude override, or an empty string."""
        keys = {"-lo": "lat_orig", "-ls": "lat_sp", "-ls2": "lat_sp2"}
        errors = []
        with osr.ExceptionMgr():
            for definition, *override in cases:
                srs = osr.SpatialReference()
                srs.SetFromUserInput(definition)
                try:
                    _cli._check_proj_string(srs, definition)
                    _cli._check_projection(srs)
                    if override:
                        srs, _ = _cli._override_projection_latitude_parameters(srs, **{keys[override[0]]: float(override[1])})
                    _cli._check_transformation(_cli._grid_geographic_crs(srs), srs)
                    errors.append("")
                except RuntimeError as error:
                    errors.append(str(error))
        return errors

    def with_proj(self, version):
        """Command that runs this CLI while osr reports another PROJ version."""
        major, minor, micro = version.split(".")
        return [sys.executable, "-c", (
            "import runpy; from osgeo import osr; "
            f"osr.GetPROJVersionMajor = lambda: {major}; "
            f"osr.GetPROJVersionMinor = lambda: {minor}; "
            f"osr.GetPROJVersionMicro = lambda: {micro}; {self.run_main}")]

    def test_legacy_iau_wkt(self):
        for authority in ("IAU2000", "IAU_2000", "IAU_2009"):
            wkt = ('GEOGCS["Moon",DATUM["Moon",SPHEROID["Moon",1737400,0]],'
                   'PRIMEM["Reference_Meridian",0],UNIT["degree",0.0174532925199433],'
                   f'AUTHORITY["{authority}","30100"]]')
            prj = self.work / "moon.prj"
            prj.write_text(wkt, encoding="utf-8")
            vrt = self.work / "moon.vrt"
            vrt.write_text(f'<VRTDataset rasterXSize="10" rasterYSize="10"><SRS>{wkt}</SRS>'
                           '<GeoTransform>0,1,0,10,0,-1</GeoTransform>'
                           '<VRTRasterBand dataType="Byte" band="1"/></VRTDataset>', encoding="utf-8")
            for options in [("-srs", prj, "-e", 0, 10, 10, 0), ("-raster", vrt)]:
                with self.subTest(authority=authority, mode=options[0]):
                    output = self.work / "legacy.gpkg"
                    log = self.run_cli(*options, "-g", 5, 5, output)
                    self.assertEqual(self.assert_counts(output, log), (6, 0))
                    ds = ogr.Open(str(output))
                    layer = ds.GetLayerByName("grid")
                    self.assertEqual(layer.GetExtent(), (0, 10, 0, 10))
                    self.assertEqual(layer.GetSpatialRef().GetSemiMajor(), 1737400)
                    ds = None


class PythonPackage(PythonCLI, unittest.TestCase):
    command = [sys.executable, "-m", "mkgraticule_planet"]
    run_main = "runpy.run_module('mkgraticule_planet', run_name='__main__')"


class PythonStandalone(PythonCLI, unittest.TestCase):
    command = [sys.executable, str(ROOT / "standalone/mkgraticule_planet.py")]
    run_main = "runpy.run_path('standalone/mkgraticule_planet.py', run_name='__main__')"


@unittest.skipUnless(R_COMMAND, "Rscript not found; set MKGRATICULE_R_COMMAND to enable R integration tests")
class RStandalone(SharedCLI, unittest.TestCase):
    command = (R_COMMAND or []) + [str(ROOT / "standalone/mkgraticule_planet.R")]

    def with_proj(self, version, reported=None, probe=None):
        """Command that runs the script while sf behaves like and reports another PROJ version.

        probe replaces the result of the PROJ check with an R expression.
        """
        expression = ('sf_extSoftVersion <- function() '
                      f'replace(sf::sf_extSoftVersion(), "PROJ", "{reported or version}"); ')
        if probe is None and tuple(map(int, version.split("."))) < (9, 8, 0):
            probe = "cbind(0, 6378137 * pts[, 2] * pi / 180)"
        if probe is not None:
            expression += ('sf_project <- function(from, to, pts, ...) '
                           f'if (identical(to, "+proj=eqc +ellps=WGS84")) {probe} '
                           'else sf::sf_project(from, to, pts, ...); ')
        return R_COMMAND + ["-e", expression + 'source("standalone/mkgraticule_planet.R")']

    conversion_failures = ('stop("conversion failure")', "NULL", "matrix(numeric(0), 0, 2)", "matrix(0, 2, 2)",
                           "matrix(NA_real_, 5, 2)", "matrix(NaN, 5, 2)", "matrix(Inf, 5, 2)", "matrix(-Inf, 5, 2)")

    def recognizes(self, definitions, failure=None):
        """Whether each CRS is Equidistant Cylindrical, optionally with a failing test conversion."""
        path = self.work / "definitions.txt"
        path.write_text("\n".join(definitions) + "\n", encoding="utf-8")
        # Load the functions without running main().
        expression = ('eval(parse(text = head(readLines("standalone/mkgraticule_planet.R", encoding = "UTF-8"), -1))); '
                      + (f"sf_project <- function(...) {failure}; " if failure else "")
                      + f'for (x in readLines("{path.as_posix()}", encoding = "UTF-8")) '
                      'cat("recognized:", is_equidistant_cylindrical(st_crs(x)), "\\n")')
        with patch.object(self, "command", R_COMMAND + ["-e", expression]):
            log = self.run_cli()
        return [value == "TRUE" for value in re.findall(r"recognized: (TRUE|FALSE)", log)]

    def evaluate(self, lines, expression):
        """Evaluate an R expression for x, each line split at tabs, without running main()."""
        path = self.work / "lines.txt"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        script = ('eval(parse(text = head(readLines("standalone/mkgraticule_planet.R", encoding = "UTF-8"), -1))); '
                  f'for (x in strsplit(readLines("{path.as_posix()}", encoding = "UTF-8"), "\t", fixed = TRUE)) '
                  f'cat("result:", gsub("\n", " ", {expression}), "\n")')
        with patch.object(self, "command", R_COMMAND + ["-e", script]):
            return [text.strip() for text in re.findall(r"^result:(.*)$", self.run_cli(), re.MULTILINE)]

    def ignored_by_qgis(self, definitions):
        return self.evaluate(definitions, 'paste(ignored_by_qgis(st_crs(x)), collapse = " ")')

    def latitude_errors(self, cases):
        """The error for each CRS and latitude range, or an empty string."""
        return self.evaluate(["\t".join([definition, repr(south), repr(north)]) for definition, south, north in cases], """tryCatch({
            check_grid_latitudes(st_crs(x[1]), as.numeric(x[2]), as.numeric(x[3]))
            ""
        }, error = conditionMessage)""")

    def recognizes_proj_string(self, inputs):
        return [text == "TRUE" for text in self.evaluate(inputs, "!is.null(read_proj_string(x))")]

    def projection_errors(self, cases):
        """The error for each CRS with an optional latitude override, or an empty string."""
        keys = {"-lo": "lat_orig", "-ls": "lat_sp", "-ls2": "lat_sp2"}
        lines = ["\t".join([definition, *(f"{keys[o[0]]}\t{o[1]!r}" for o in [override] if o)])
                 for definition, *override in cases]
        return self.evaluate(lines, """tryCatch({
            crs <- st_crs(x[1])
            check_proj_string(crs, x[1])
            check_projection(crs)
            if (length(x) > 1) {
              override <- setNames(list(as.numeric(x[3])), x[2])
              crs <- do.call(override_projection_latitude_parameters, c(list(crs), override))$crs
            }
            check_transformation(st_crs(infer_geo_crs_from_srs(x[1])), crs)
            ""
        }, error = conditionMessage)""")

    def test_old_proj_check_survives_failed_conversion(self):
        # Only an unusual method name needs the test conversion.
        wkt = self.equidistant_cylindrical_wkt('METHOD["Renamed",ID["EPSG",01028]]')
        output = self.work / "grid.gpkg"
        output.write_bytes(b"original")
        command = self.with_proj("9.7.1")
        command[-1] = ('sf_project <- function(from, to, pts, ...) if (nrow(pts) == 5) stop("conversion failure") '
                       'else if (identical(to, "+proj=eqc +ellps=WGS84")) cbind(0, 6378137 * pts[, 2] * pi / 180) '
                       'else sf::sf_project(from, to, pts, ...); source("standalone/mkgraticule_planet.R")')
        with patch.object(self, "command", command):
            for flags in ((), ("--dry-run",)):
                log = self.run_cli("-srs", wkt, "-g", 30, 30, "-r", 10, 10, "-e", 0, 60, 60, 0,
                                   *flags, output, success=False)
                self.assertIn("require PROJ >= 9.8.0", log)
        self.assertEqual(output.read_bytes(), b"original")

    def test_proj_check_uses_loaded_library(self):
        # sf reports the PROJ version it was built with, not the one in use.
        output = self.work / "grid.gpkg"
        options = ("-srs", "IAU_2015:49912", "-g", 30, 30, "-r", 10, 10, "-e", 0, 60, 60, 0, output)
        with patch.object(self, "command", self.with_proj("9.7.1", reported="9.8.0")):
            self.assertIn("require PROJ >= 9.8.0", self.run_cli(*options, success=False))
        self.assertFalse(output.exists())
        with patch.object(self, "command", self.with_proj("9.8.0", reported="9.7.1")):
            self.run_cli(*options)

    def test_proj_check_stops_on_unexpected_result(self):
        # Only the ellipsoidal result shows that PROJ is safe to use. Any other
        # value must stop, without blaming a PROJ version that was not identified.
        output = self.work / "grid.gpkg"
        output.write_bytes(b"original")
        options = ("-srs", "EPSG:4087", "-g", 30, 30, "-r", 10, 10, "-e", 0, 60, 60, 0)
        for probe, reason in (
            ("cbind(0, NA_real_)", "returned: NA "), ("cbind(0, NaN)", "returned: NaN "),
            ("cbind(0, Inf)", "returned: Inf "), ("cbind(0, -Inf)", "returned: -Inf "),
            ("cbind(0, 0)", "returned: 0 "), ("NULL", "returned: no result "),
            ("numeric(0)", "returned: NA "), ("matrix(numeric(0), 0, 2)", "returned: NA "),
            ('stop("probe failure")', "returned: probe failure "),
        ):
            with self.subTest(probe=probe), patch.object(self, "command", self.with_proj("9.8.0", probe=probe)):
                for flags in ((), ("--dry-run",)):
                    log = self.run_cli(*options, *flags, output, success=False)
                    self.assertIn("Cannot verify the PROJ formulas", log)
                    self.assertIn(reason, log)
                    self.assertNotIn("require PROJ >= 9.8.0", log)
                    self.assertEqual(output.read_bytes(), b"original")
        self.assertFalse(list(self.work.glob(".mkgraticule-*")))
        with patch.object(self, "command", self.with_proj("9.8.0", probe="cbind(0, 6654072.819490511)")):
            self.run_cli(*options, output)
        self.assertAlmostEqual(self.read_parallel(output, 60)[1].GetY(0), 6654072.8195, places=3)

    def test_spatialite_prj_preserves_epsg(self):
        crs = osr.SpatialReference()
        crs.ImportFromEPSG(3031)
        prj = self.work / "polar.prj"
        prj.write_text(crs.ExportToWkt(["FORMAT=WKT1_ESRI"]), encoding="utf-8")
        output = self.work / "polar.sqlite"
        self.run_cli("-srs", prj, "-g", 90, 10, "-r", 10, 10, "-e", -180, -60, 180, -90, output)
        ds = ogr.Open(str(output))
        self.assertEqual(ds.GetLayerByName("grid").GetSpatialRef().GetAuthorityCode(None), "3031")

    def test_spatialite_invalid_point_srid(self):
        output = self.work / "broken.sqlite"
        output.write_bytes(b"original")
        expression = """
            st_write <- function(obj, dsn, layer, ...) {
                sf::st_write(obj, dsn, layer = layer, ...)
                if (layer == "point") {
                    con <- dbConnect(SQLite(), dsn)
                    on.exit(dbDisconnect(con))
                    dbExecute(con, "UPDATE geometry_columns SET srid=0 WHERE f_table_name='point'")
                }
            }
            source("standalone/mkgraticule_planet.R")
        """
        with patch.object(self, "command", R_COMMAND + ["-e", expression]):
            log = self.run_cli("-srs", "IAU:30135", "-g", 90, 10, "-r", 10, 10,
                               "-e", -180, -60, 180, -90, output, success=False)
        self.assertIn("SRID", log)
        self.assertEqual(output.read_bytes(), b"original")

    def test_geoparquet_missing_arrow(self):
        expression = ('requireNamespace <- function(package, ...) '
                      'if (package == "arrow") FALSE else base::requireNamespace(package, ...); '
                      'source("standalone/mkgraticule_planet.R")')
        output = self.work / "nested" / "grid.parquet"
        with patch.object(self, "command", R_COMMAND + ["-e", expression]):
            for flags in ((), ("--dry-run",)):
                self.assertIn("requires arrow", self.grid(output, *flags, success=False))
                self.assertFalse(output.parent.exists())

    def test_without_terminal_information(self):
        output = self.work / "grid.gpkg"
        with patch.dict(os.environ, {"TERM": "", "COLUMNS": ""}):
            log = self.grid(output)
        self.assertEqual(self.assert_counts(output, log), (6, 0))

    def test_write_and_replacement_failure_preserve_output(self):
        output = self.work / "grid.gpkg"
        for setup, message in (
            ('st_write <- function(obj, dsn, ...) { writeLines("partial", dsn); stop("simulated write failure") }',
             "Error in st_write"),
            ('file.rename <- function(from, to) FALSE', "existing output is unchanged. Close applications using it"),
        ):
            output.write_bytes(b"original")
            expression = setup + '; source("standalone/mkgraticule_planet.R")'
            with patch.object(self, "command", R_COMMAND + ["-e", expression]):
                log = self.grid(output, success=False)
            self.assertIn(message, log)
            self.assertEqual(output.read_bytes(), b"original")
            self.assertFalse(list(self.work.glob(".mkgraticule-*")))


@unittest.skipUnless(os.name == "nt", "Windows file sharing semantics")
class WindowsOutputLocking(unittest.TestCase):
    setUp = SharedCLI.setUp
    run_cli = SharedCLI.run_cli
    grid = SharedCLI.grid

    def test_locked_output_is_preserved(self):
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_file = kernel32.CreateFileW
        create_file.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        create_file.restype = wintypes.HANDLE
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL
        commands = [PythonPackage.command, PythonStandalone.command]
        if R_COMMAND:
            commands.append(RStandalone.command)
        for index, command in enumerate(commands):
            with self.subTest(command=command):
                self.command = command
                output = self.work / f"locked{index}.gpkg"
                self.grid(output)
                before = output.read_bytes()
                # Allow readers and writers but deny deletion/rename, as a GIS app can.
                handle = create_file(str(output), 0x80000000, 0x3, None, 3, 0x80, None)
                self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
                try:
                    log = self.grid(output, success=False)
                    self.assertIn("existing output is unchanged. Close applications using it", log)
                    self.assertEqual(output.read_bytes(), before)
                    self.assertFalse(list(self.work.glob(".mkgraticule-*")))
                finally:
                    close_handle(handle)


class PythonSafety(unittest.TestCase):
    setUp = SharedCLI.setUp
    run_cli = SharedCLI.run_cli
    assert_counts = SharedCLI.assert_counts
    command = PythonPackage.command

    def test_spatialite_invalid_point_srid(self):
        output = self.work / "broken.sqlite"
        output.write_bytes(b"original")
        update = _cli._update_output_crs

        def corrupt(path, *args):
            with closing(sqlite3.connect(path)) as con, con:
                con.execute("UPDATE geometry_columns SET srid=0 WHERE f_table_name='point'")
            update(path, *args)

        argv = "mkgraticule -srs IAU:30135 -g 90 10 -r 10 10 -e -180 -60 180 -90".split()
        with patch.object(sys, "argv", argv + [str(output)]), patch.object(_cli, "_update_output_crs", corrupt):
            with self.assertRaisesRegex(RuntimeError, "SRID"):
                _cli.main()
        self.assertEqual(output.read_bytes(), b"original")

    def test_geoparquet_missing_arrow(self):
        output = self.work / "nested" / "grid.parquet"
        for flags in ([], ["--dry-run"]):
            argv = ["mkgraticule", "-srs", "EPSG:4326", "-e", "0", "10", "10", "0", *flags, str(output)]
            with patch.object(sys, "argv", argv), patch.dict(sys.modules, {"pyarrow": None}):
                with self.assertRaisesRegex(RuntimeError, "requires pyarrow") as error:
                    _cli.main()
            self.assertIn("conda update -c conda-forge mkgraticule-planet gdal\n", str(error.exception))
            self.assertIn('python -m pip install "pyarrow>=21"', str(error.exception))
            self.assertFalse(output.parent.exists())

    def test_declined_confirmation_does_not_create_directory(self):
        output = self.work / "nested" / "grid.gpkg"
        with patch.object(sys, "argv", ["mkgraticule", "-srs", "IAU_2015:30100", "-r", "0.01", "0.01", str(output)]), \
             patch.object(sys.stdin, "isatty", return_value=True), \
             patch.object(_cli, "_ask_yes_no", return_value=False):
            with self.assertRaises(SystemExit) as error:
                _cli.main()
        self.assertEqual(error.exception.code, 1)
        self.assertFalse(output.parent.exists())

    def test_skipped_reprojection_counts(self):
        output = self.work / "grid.gpkg"
        for flags in (("-skipf",), ("-skipf", "-p")):
            log = self.run_cli("-srs", "+proj=ortho +lat_0=0 +lon_0=0 +R=1737400 +units=m +no_defs",
                               "-g", 60, 40, "-r", 10, 10, "-e", -180, 80, 180, -80, *flags, output)
            self.assert_counts(output, log)
            ds = ogr.Open(str(output))
            nonempty = sum(feature.GetGeometryRef() is not None and not feature.GetGeometryRef().IsEmpty()
                           for feature in ds.GetLayerByName("grid"))
            self.assertLess(nonempty, 12)
            ds = None

    def test_standalone_is_identical(self):
        subprocess.run([sys.executable, ROOT / "scripts/build_standalone.py", "--check"], check=True)

    def test_failure_after_partial_write_preserves_output(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            output = Path(directory) / "grid.gpkg"
            output.write_bytes(b"original")
            def fail(args, staged):
                Path(staged).write_bytes(b"incomplete")
                raise RuntimeError("simulated write failure")
            with patch.object(sys, "argv", ["mkgraticule", "-srs", "IAU_2015:30100", str(output)]), patch.object(_cli, "_run", side_effect=fail):
                with self.assertRaisesRegex(RuntimeError, "simulated write failure"):
                    _cli.main()
            self.assertEqual(output.read_bytes(), b"original")
            self.assertEqual(list(Path(directory).iterdir()), [output])

    def test_replacement_failure_preserves_output(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            output = Path(directory) / "grid.gpkg"
            output.write_bytes(b"original")
            def generate(args, staged):
                Path(staged).write_bytes(b"complete")
            with patch.object(sys, "argv", ["mkgraticule", "-srs", "IAU_2015:30100", str(output)]), \
                 patch.object(_cli, "_run", side_effect=generate), \
                 patch.object(_cli, "_inspect_output", return_value=({}, "WKT")), \
                 patch.object(os, "replace", side_effect=PermissionError("locked")):
                with self.assertRaisesRegex(RuntimeError, "existing output is unchanged.*Close applications using it"):
                    _cli.main()
            self.assertEqual(output.read_bytes(), b"original")
            self.assertEqual(list(Path(directory).iterdir()), [output])


class PLYTests:
    setUp = SharedCLI.setUp
    run_cli = SharedCLI.run_cli

    def make_mesh(self):
        mesh = self.work / "octahedron.obj"
        mesh.write_text("v 1 0 0\nv -1 0 0\nv 0 1 0\nv 0 -1 0\nv 0 0 1\nv 0 0 -1\n"
                        "f 1 3 5\nf 3 2 5\nf 2 4 5\nf 4 1 5\n"
                        "f 3 1 6\nf 2 3 6\nf 4 2 6\nf 1 4 6\n")
        return mesh

    def test_ply_output_and_metadata(self):
        mesh = self.make_mesh()
        output = self.work / "grid.ply"
        for tube in (False, True):
            extra = ["-trad", "0.01"] if tube else []
            self.run_cli("-mesh", mesh, "-g", 90, 45, "-r", 30, 20, "-e", -180, 80, 180, -80,
                         "--metadata", *extra, output)
            header, body = output.read_text().split("end_header\n", 1)
            self.assertIn("comment mkgraticule version=\"2.6.0\"", header)
            self.assertIn('comment mkgraticule grid="90 45"', header)
            for key in ("srs", "crs_wkt", "major", "layer", "qview", "yes", "dry_run"):
                self.assertNotIn(f"comment mkgraticule {key}=", header)
            elements = [int(line.split()[2]) for line in header.splitlines() if line.startswith("element ")]
            self.assertTrue(all(count > 0 for count in elements))
            self.assertEqual(sum(elements), len(body.splitlines()))

    def test_ply_dry_run_and_failure_preserve_output(self):
        mesh = self.work / "bad.obj"
        mesh.write_text("not a mesh")
        output = self.work / "grid.ply"
        output.write_bytes(b"original")
        with patch.dict(os.environ, {"MPLBACKEND": "Agg", "RGL_USE_NULL": "true"}):
            log = self.run_cli("--dry-run", "-q", "-mesh", mesh, output)
            self.assertIn("ray casting are not performed", log)
            self.assertNotIn("Quick View", log)
            self.assertEqual(output.read_bytes(), b"original")
            log = self.run_cli("-q", "-mesh", mesh, output, success=False)
            self.assertNotIn("Quick View", log)
            self.assertEqual(output.read_bytes(), b"original")

    def test_ply_quick_view_headless_preserves_edges_and_tubes(self):
        mesh = self.make_mesh()
        output = self.work / "grid.ply"
        with patch.dict(os.environ, {"MPLBACKEND": "Agg", "RGL_USE_NULL": "true"}):
            for flags in ((), ("-trad", "0.01")):
                with self.subTest(flags=flags):
                    options = ("-mesh", mesh, "-g", 90, 45, "-r", 30, 20,
                               "-e", -180, 80, 180, -80, *flags)
                    self.run_cli(*options, output)
                    expected = output.read_bytes()
                    log = self.run_cli("-q", *options, output)
                    self.assertRegex(log, r"WARNING: (?:-q/--qview (?:requires matplotlib|needs an interactive matplotlib backend)"
                                          r"|Quick View failed: PLY Quick View)")
                    self.assertNotIn("Quick View window opened", log)
                    self.assertEqual(output.read_bytes(), expected)

    def test_ply_surface_offsets_and_batches(self):
        mesh = self.make_mesh()
        output = self.work / "grid.ply"
        for options, offset in (((), 0), (("-odist", "0.1"), 0.1), (("-ofrac", "0.1"), 0.1)):
            self.run_cli("-mesh", mesh, "-g", 90, 45, "-r", 30, 20, "-e", -180, 80, 180, -80,
                         "-rbatch", 7, *options, output)
            header, body = output.read_text().split("end_header\n", 1)
            count = int(next(line.split()[2] for line in header.splitlines() if line.startswith("element vertex ")))
            for row in body.splitlines()[:count]:
                point = [float(value) for value in row.split()[:3]]
                radius = sum(value * value for value in point) ** 0.5
                original = [value * (radius - offset) / radius for value in point]
                self.assertAlmostEqual(sum(abs(value) for value in original), 1, places=5)
            self.assertNotIn("comment mkgraticule", header)

    def test_ply_option_validation_and_no_writes(self):
        mesh = self.make_mesh()
        output = self.work / "grid.ply"
        output.write_bytes(b"original")
        for flags in (("-odist", 0, "-ofrac", 0), ("-tseg", 2), ("-rbatch", 0),
                      ("-prgb", "256,0,0"), ("-rscale", 0), ("-trad", -1), ("-u", "meters")):
            self.run_cli("--dry-run", "-mesh", mesh, *flags, output, success=False)
            self.assertEqual(output.read_bytes(), b"original")

    def test_ply_shifted_origin_and_default_extension(self):
        mesh = self.make_mesh()
        origin = (1.2, -0.4, 0.7)
        lines = []
        for line in mesh.read_text().splitlines():
            if line.startswith("v "):
                point = [float(value) + shift for value, shift in zip(line.split()[1:], origin)]
                line = "v " + " ".join(map(str, point))
            lines.append(line)
        mesh.write_text("\n".join(lines) + "\n")
        output = self.work / "grid"
        self.run_cli("--format", "ply", "--input-mesh", mesh, "--ray-orig", *origin,
                     "-g", 90, 45, "-r", 30, 20, "-e", -180, 80, 180, -80, output)
        saved = Path(str(output) + ".ply")
        self.assertFalse(output.exists())
        header, body = saved.read_text().split("end_header\n", 1)
        count = int(next(line.split()[2] for line in header.splitlines() if line.startswith("element vertex ")))
        for row in body.splitlines()[:count]:
            point = [float(value) - shift for value, shift in zip(row.split()[:3], origin)]
            self.assertAlmostEqual(sum(abs(value) for value in point), 1, places=5)

    def test_ply_closed_lines_endpoint_and_tube_topology(self):
        mesh = self.make_mesh()
        output = self.work / "grid.ply"
        for tube in (False, True):
            for nde in (False, True):
                with self.subTest(tube=tube, nde=nde):
                    flags = (["-trad", "0.01"] if tube else []) + (["-nde"] if nde else [])
                    self.run_cli("-mesh", mesh, "-g", 90, 22, "-r", 37, 11, "-e", 17, 57, 377, 13,
                                 "-prgb", "40,50,60", *flags, output)
                    header, body = output.read_text().split("end_header\n", 1)
                    n = int(next(line.split()[2] for line in header.splitlines() if line.startswith("element vertex ")))
                    rows = [row.split() for row in body.splitlines()]
                    vertices = [tuple(map(float, row[:3])) for row in rows[:n]]
                    self.assertTrue(all(math.isfinite(value) for vertex in vertices for value in vertex))
                    self.assertEqual(n, (408 if nde else 450) if tube else (50 if nde else 55))
                    elements = []
                    for row in rows[n:]:
                        ids = tuple(map(int, row[1:4] if tube else row[:2]))
                        self.assertTrue(all(0 <= index < n for index in ids))
                        self.assertEqual(len(set(ids)), len(ids))
                        elements.append(ids)
                        if not tube:
                            self.assertEqual(list(map(int, row[2:])), [40, 50, 60])
                    if tube:
                        edge_use = {}
                        for a, b, c in elements:
                            for edge in ((a, b), (b, c), (c, a)):
                                key = tuple(sorted(edge))
                                edge_use[key] = edge_use.get(key, 0) + 1
                        self.assertTrue(all(count == 2 for count in edge_use.values()), "Tube surfaces must be closed, including end caps")
                        self.assertTrue(all(list(map(int, row[3:])) == [40, 50, 60] for row in rows[:n]))
                    else:
                        self.assertIn((9, 0), elements, "Full-360 latitude lines must close")


@unittest.skipUnless(PLY_AVAILABLE, "PLY dependencies not installed")
class PythonPLY(PLYTests, unittest.TestCase):
    command = PythonPackage.command


@unittest.skipUnless(R_COMMAND, "Rscript not found")
class RPLY(PLYTests, unittest.TestCase):
    command = (R_COMMAND or []) + [str(ROOT / "standalone/mkgraticule_planet.R")]

    def test_ply_quick_view_renders_centerlines_in_rgl(self):
        result = subprocess.run(R_COMMAND + [str(ROOT / "tests/test_ply_quick_view.R")], cwd=ROOT,
                                text=True, capture_output=True, timeout=60)
        if result.returncode == 77:
            self.skipTest("rgl is not installed")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @classmethod
    def setUpClass(cls):
        result = subprocess.run(R_COMMAND + ["-e", "quit(status=if (requireNamespace('Rvcg', quietly=TRUE)) 0 else 1)"],
                                capture_output=True, timeout=60)
        if result.returncode:
            if os.environ.get("MKGRATICULE_REQUIRE_PLY") == "1":
                raise RuntimeError("CI requires Rvcg; R PLY tests must not be skipped.")
            raise unittest.SkipTest("Rvcg is not installed")


if __name__ == "__main__":
    unittest.main()
