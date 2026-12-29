"""Integration tests shared by the package, standalone Python and R CLIs."""
from contextlib import closing
import importlib.util
import json
import math
import os
from pathlib import Path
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

    def run_cli(self, *options, success=True):
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        result = subprocess.run(self.command + list(map(str, options)), cwd=ROOT,
                                env=env, text=True, encoding="utf-8", errors="replace",
                                capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
        if success:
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
        cases = (("grid.gpkg", ()), ("grid.sqlite", ()), ("grid", ()),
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
            self.assertEqual(record["version"], "2.3.1")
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

    def test_spatialite(self):
        output = self.work / "grid.sqlite"
        log = self.grid(output, "--metadata")
        self.assertEqual(self.assert_counts(output, log), (6, 0))
        with closing(sqlite3.connect(output)) as con:
            self.assertEqual(con.execute("SELECT value FROM mkgraticule_metadata WHERE key='version'").fetchone()[0], "2.3.1")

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


class PythonStandalone(PythonCLI, unittest.TestCase):
    command = [sys.executable, str(ROOT / "standalone/mkgraticule_planet.py")]


@unittest.skipUnless(R_COMMAND, "Rscript not found; set MKGRATICULE_R_COMMAND to enable R integration tests")
class RStandalone(SharedCLI, unittest.TestCase):
    command = (R_COMMAND or []) + [str(ROOT / "standalone/mkgraticule_planet.R")]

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
            self.assertIn("comment mkgraticule version=\"2.3.1\"", header)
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
