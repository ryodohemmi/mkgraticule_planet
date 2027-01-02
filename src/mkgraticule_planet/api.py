"""Public, non-interactive planetary graticule generation."""
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence
import argparse


@dataclass
class GraticuleResult:
    output_path: Path
    output_format: str
    feature_counts: dict[str, int] | None = None
    vertex_count: int | None = None
    edge_count: int | None = None
    face_count: int | None = None
    ray_engine: str | None = None
    elapsed_seconds: float = 0.0
    timings: dict[str, float] = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def mkgraticule(
    outfile: str | Path, *, srs: str | Path | None = None, raster: str | Path | None = None,
    vector: str | Path | None = None, vector_layer: str | None = None, fid: int | None = None,
    raster_tolerance: float | None = None, format: str | None = None,
    grid: Sequence[float] | None = None, res: Sequence[float] | None = None,
    extent: Sequence[float] | None = None, major: Sequence[float] | None = None,
    units: str = "degrees", layer: str | None = None, no_duplicate_endpoint: bool = False,
    skipfailures: bool = False, partial_reprojection: bool = False,
    lat_orig: float | None = None, lat_sp: float | None = None, lat_sp2: float | None = None,
    input_mesh: str | Path | None = None, origin: Sequence[float] = (0, 0, 0),
    far_scale: float = 3, batch_size: int = 200000, allow_slow_raycast: bool = False,
    ray_engine: str | None = None, offset_distance: float | None = None,
    offset_fraction: float | None = None, tube_radius: float = 0, tube_segments: int = 8,
    color: Sequence[int] = (255, 255, 255), kernel: str | Path | Sequence[str | Path] | None = None,
    kernel_generic: bool = False, body: str | int | None = None, ellipsoid: str | None = None,
    projection: str | None = None, coordinate_unit: str | None = None,
    latitude_type: str | None = None, metadata: bool = False, dry_run: bool = False,
    yes: bool = False, qview: bool = False, verbose: bool = False,
) -> GraticuleResult:
    """Generate one graticule. A dry run returns the plan without writing a file.

    vector uses the bounding box of vector_layer (required for multiple layers).
    fid selects one OGR feature, including all parts of a multipart geometry.
    For 2D output, raster supplies the CRS and bounds to round out to the grid.
    A bound stays on a grid line it passes by at most raster_tolerance times the
    grid spacing and half a pixel.
    Distances for mesh PLY use mesh units. Kernel PLY defaults to kilometres
    and planetocentric latitude. Use yes=True to approve large outputs.
    """
    args = argparse.Namespace(**locals())
    from ._cli import _execute, _validate
    args.outfile = str(outfile)
    args.srs = None if srs is None else str(srs)
    args.vector = None if vector is None else str(vector)
    args.raster = None if raster is None else str(raster)
    args.input_mesh = None if input_mesh is None else str(input_mesh)
    args.grid_given, args.res_given, args.extent_given = (v is not None for v in (grid, res, extent))
    args.grid = (5, 5) if grid is None else grid
    args.res = (.1, .1) if res is None else res
    args.extent = (-180, 90, 180, -90) if extent is None else extent
    if offset_distance is not None and offset_fraction is not None:
        raise ValueError("Choose either offset_distance or offset_fraction")
    args.offset_distance = offset_distance or 0
    args.offset_fraction = offset_fraction or 0
    args.invocation = "API"
    args.command = ""
    _validate(args)
    return _execute(args)
