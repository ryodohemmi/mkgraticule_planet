"""Compare the actual serialized 2D/3D outputs against CSPICE reference radii."""
import sys
from pathlib import Path
import tempfile
import unittest

import numpy as np
from osgeo import ogr, osr
import spiceypy as spice

from mkgraticule_planet import mkgraticule

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks"))
from validate_ply_outputs import compare


class ReferenceGrid(unittest.TestCase):
    def test_final_outputs(self):
        pck = ROOT / "src/mkgraticule_planet/data/generic_kernels/pck/pck00011.tpc"
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            with spice.KernelPool(str(pck)):
                axes = spice.bodvrd("PHOBOS", "RADII", 3)[1]
            ref = work / "reference.tpc"
            ref.write_text("\\begindata\nBODY401_RADII = (" + " ".join(map(str, axes)) + ")\n")
            common = dict(body="PHOBOS", grid=(10,10), res=(2,2), extent=(-10,20,10,0))
            for tube in (0,.01):
                opts = dict(**common, tube_radius=tube, color=(17,65,200))
                mkgraticule(work/"native.ply", kernel_generic=True, **opts)
                mkgraticule(work/"spice.ply", kernel=ref, **opts)
                report = compare(work/"spice.ply", work/"native.ply", 0, 0)
                self.assertTrue(report["passed"], report)
            for ext in ("gpkg", "sqlite"):
                native = work / f"native.{ext}"
                reference = work / f"spice.{ext}"
                mkgraticule(native, kernel_generic=True, ellipsoid="biaxial", **common)
                # Independent GDAL CRS built directly from double-precision CSPICE radii.
                geo = osr.SpatialReference()
                a = (axes[0] + axes[1]) * 500
                c = axes[2] * 1000
                geo.SetGeogCS("PHOBOS", "PHOBOS", "PHOBOS", a, a / (a - c), "Reference meridian")
                mkgraticule(reference, srs=geo.ExportToWkt(), **{k:v for k,v in common.items() if k!="body"})
                with ogr.Open(str(native)) as left, ogr.Open(str(reference)) as right:
                    l, r = left.GetLayerByName("grid"), right.GetLayerByName("grid")
                    self.assertTrue(l.GetSpatialRef().IsSame(r.GetSpatialRef()))
                    self.assertEqual(l.GetFeatureCount(),r.GetFeatureCount())
                    for lhs,rhs in zip(l,r,strict=True):
                        self.assertEqual(lhs.items(),rhs.items())
                        self.assertEqual(lhs.GetGeometryRef().ExportToWkb(),rhs.GetGeometryRef().ExportToWkb())
