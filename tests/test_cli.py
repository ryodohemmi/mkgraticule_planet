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

    def test_raster_geographic(self):
        path = self.raster((172, 8, 0, 10, 0, -2))
        output = self.work / "grid.gpkg"
        log = self.run_cli("--raster", path, "--dry-run", output)
        self.assertIn("reference.tif", log)
        self.assertIn("Extent (xmin ymax xmax ymin): 172", log)
        self.assertFalse(output.exists())
        log = self.run_cli("-raster", path, "-g", 10, 10, "-r", 3, 3, "-m", 20, 20, "-meta", output)
        self.assertEqual(self.assert_counts(output, log), (11, 0))
        with closing(sqlite3.connect(output)) as con:
            record = dict(con.execute("SELECT key, value FROM mkgraticule_metadata"))
        self.assertEqual(record["raster"], path.name)
        self.assertEqual(record["mode"], "raster")
        self.assertEqual(record["extent"], "172 10 252 -10")
        ds = ogr.Open(str(output))
        layer = ds.GetLayerByName("grid")
        self.assertEqual(layer.GetExtent(), (172, 252, -10, 10))
        self.assertEqual(layer.GetSpatialRef().GetAuthorityCode(None), "4326")
        self.assertEqual([f["lon"] for f in layer if f["lon"] is not None], list(range(180, 251, 10)))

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
        # No longitude beyond 360 is a multiple of 5 in these tiles.
        # Only the last tile has a parallel that crosses the seam.
        for east, top, warn in [(360, 1, False), (362, 3, False), (362, 1, True)]:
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
                        self.assertAlmostEqual(lo, x, places=5)
                        self.assertAlmostEqual(hi, x + width*degree - 2*trim, places=5)
                    else:
                        self.assertIn(feature["lon"], range(west, west+width+1, dx))
                        self.assertAlmostEqual(bottom, -y, places=5)
                        self.assertAlmostEqual(top, y, places=5)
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
                    self.assertAlmostEqual(bottom, -500000, places=5)
                    self.assertAlmostEqual(top, 500000, places=5)
                parallels = [f for f in grid if f["lat"] is not None]
                self.assertCountEqual([f["lat"] for f in parallels], [-4, -2, 0, 2, 4])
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
                self.assertEqual(self.assert_counts(output, log), (18, 1))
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

    def test_raster_partial_disk_and_empty_clip(self):
        path = self.raster((1727400, 2000, 0, 10000, 0, -2000),
                           "+proj=ortho +lat_0=0 +lon_0=0 +R=1737400 +units=m +type=crs")
        output = self.work / "limb.gpkg"
        log = self.run_cli("--raster", path, "-g", 0.1, 0.1, "-r", 0.01, 0.01, "--dry-run", output)
        self.assertNotIn("Extent (xmin ymax xmax ymin): -180", log)
        self.assertNotIn("GB (approximate", log)
        output.write_bytes(b"original")
        path = self.raster((1734400, 600, 0, 9000, 0, -600),
                           "+proj=ortho +lat_0=0 +lon_0=0 +R=1737400 +units=m +type=crs")
        log = self.run_cli("--raster", path, "-g", 7, 7, output, success=False)
        self.assertIn("smaller -g", log)
        self.assertNotIn("WinError", log)
        self.assertEqual(output.read_bytes(), b"original")
        self.assertFalse(list(self.work.glob(".mkgraticule-*")))

    def test_raster_rotated_meters(self):
        path = self.raster((0, 100, 100, 1000, 100, -100), "EPSG:3857")
        output = self.work / "grid.sqlite"
        log = self.run_cli("--raster", path, "-u", "meters", "-g", 500, 500, output)
        self.assertEqual(self.assert_counts(output, log, meters=True), (6, 0))
        ds = ogr.Open(str(output))
        for feature in ds.GetLayerByName("grid"):
            points = feature.GetGeometryRef().GetPoints()
            self.assertGreaterEqual(len(points), 2)
            for x, y in points:
                self.assertLessEqual(abs(x-1000) + abs(y-1000), 1000.000001)

    def test_raster_polar_disconnected_parallels(self):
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
        for lat, total_m in [(-80, 1515342), (-78, 521689)]:
            with self.subTest(lat=lat):
                lengths = [f.GetGeometryRef().Length() for f in grid if f["lat"] == lat]
                self.assertEqual(len(lengths), 4)
                self.assertAlmostEqual(sum(lengths), total_m, delta=1)
        self.assertEqual(grid.GetFeatureCount(), 25)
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
        self.assertLessEqual(max(map(abs, grid.GetExtent())), 500000.001)
        arcs = [f.GetGeometryRef().Length() for f in grid if f["lat"] == 84]
        self.assertEqual(len(arcs), 4)
        self.assertAlmostEqual(min(arcs), max(arcs), delta=1e-5)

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
                self.assertCountEqual([f["lon"] for f in meridians], range(first_lon, first_lon+120, 10))
                for f in meridians:
                    angle = math.radians(f["lon"])
                    for x, y in f.GetGeometryRef().GetPoints():
                        self.assertAlmostEqual((x-x0)*math.cos(angle) + hemisphere*(y-y0)*math.sin(angle),
                                               0, places=5)
                parallels = [f for f in grid if f["lat"] is not None]
                self.assertCountEqual([f["lat"] for f in parallels], [hemisphere*i for i in range(81, 90)])
                # Clipped endpoints can lie on chords between sampled vertices.
                arc = next(f for f in parallels if f["lat"] == hemisphere*85)
                radii = [math.hypot(x-x0, y-y0) for x, y in arc.GetGeometryRef().GetPoints()[1:-1]]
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
                    self.assertEqual(len(layer), 6)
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
        self.assertEqual(self.assert_counts(output, log)[0], 6)
        ds = ogr.Open(str(output))
        grid = ds.GetLayerByName("grid")
        self.assertEqual(sorted(f["lon"] for f in grid if f["lon"] is not None), [175, 180, 185])
        self.assertLessEqual(max(map(abs, grid.GetExtent())), 300000.001)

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
            self.assertEqual(record["version"], "2.3.0")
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
            self.assertEqual(con.execute("SELECT value FROM mkgraticule_metadata WHERE key='version'").fetchone()[0], "2.3.0")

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
            self.assertIn("comment mkgraticule version=\"2.3.0\"", header)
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
