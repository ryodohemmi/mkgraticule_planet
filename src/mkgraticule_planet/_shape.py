"""Geometry of a body-fixed reference ellipsoid. Kernel lengths are kilometres."""
import math

import numpy as np
from osgeo import osr


def effective_axes(radii, method, spatial):
    a, b, c = radii
    if method in (None, "triaxial"):
        if not spatial and a != b:
            raise ValueError("A triaxial body requires an explicit 2D --ellipsoid approximation")
        return radii
    if method == "biaxial":
        return ((a + b) / 2, (a + b) / 2, c)
    if method == "mean-radius":
        radius = sum(radii) / 3
    elif method == "volume-equivalent":
        radius = math.prod(radii) ** (1 / 3)
    else:
        raise ValueError(f"Unknown ellipsoid method {method!r}")
    return (radius,) * 3


def kernel_crs(name, axes, projection):
    a, _, c = (v * 1000 for v in axes)
    if c > a:
        raise ValueError(
            "The polar radius exceeds the effective equatorial radius and cannot define a 2D kernel CRS. "
            "Use --ellipsoid mean-radius or --ellipsoid volume-equivalent."
        )
    geog = osr.SpatialReference()
    geog.SetGeogCS(name, name, name, a, 0 if a == c else a / (a - c), "Reference meridian")
    if not projection:
        return geog.ExportToWkt(["FORMAT=WKT2_2019"])
    tokens = projection.split()
    # Accept a single conversion on the kernel ellipsoid. Pipelines, grids,
    # datum overrides and PROJ database references can replace that ellipsoid.
    keys = [token.partition("=")[0] for token in tokens]
    allowed = {"+proj", "+lat_0", "+lat_1", "+lat_2", "+lat_ts", "+lon_0",
               "+k", "+k_0", "+x_0", "+y_0", "+zone", "+south", "+units"}
    if (keys.count("+proj") != 1 or set(keys) - allowed or len(set(keys)) != len(keys)
            or any(t.startswith("+units=") and t != "+units=m" for t in tokens)):
        raise ValueError("Use a single metre projection with kernel-defined ellipsoid and datum")
    result = osr.SpatialReference()
    result.ImportFromProj4(f"{projection} +a={a:.17g} +b={c:.17g} +type=crs")
    if not result.IsProjected():
        raise ValueError("--projection requires a projected CRS conversion")
    result.CopyGeogCSFrom(geog)
    result.SetProjCS(f"{name} / {result.GetAttrValue('PROJECTION')}")
    return result.ExportToWkt(["FORMAT=WKT2_2019"])


def ellipsoid_points(directions, axes, latitude_type):
    axes = np.asarray(axes)
    if latitude_type == "planetographic":
        return directions * axes**2 / np.linalg.norm(directions * axes, axis=1)[:, None]
    return directions / np.linalg.norm(directions / axes, axis=1)[:, None]
