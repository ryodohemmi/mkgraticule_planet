# Python API

~~~python
from pathlib import Path
from mkgraticule_planet import get_body_radii, list_bodies, mkgraticule

moon = mkgraticule(Path("moon.gpkg"), srs="IAU_2015:30100", grid=(5, 5), res=(0.1, 0.1))
mesh = mkgraticule("phobos-fitted.ply", input_mesh="phobos.obj", grid=(10, 10), ray_engine="auto")
phobos = mkgraticule("phobos-reference.ply", kernel_generic=True, body="PHOBOS", grid=(10, 10))

assert get_body_radii(401, kernel_generic=True) == (13.0, 11.4, 9.1)
print(phobos.output_path, phobos.vertex_count)
~~~

~~~text
mkgraticule(outfile, *, srs=None, raster=None, vector=None, vector_layer=None, fid=None,
            raster_tolerance=None,
            format=None, grid=None, res=None, extent=None,
            major=None, units="degrees", layer=None, no_duplicate_endpoint=False,
            skipfailures=False, partial_reprojection=False, lat_orig=None,
            lat_sp=None, lat_sp2=None, input_mesh=None, origin=(0, 0, 0),
            far_scale=3, batch_size=200000, allow_slow_raycast=False,
            ray_engine=None, offset_distance=None, offset_fraction=None,
            tube_radius=0, tube_segments=8, color=(255, 255, 255),
            kernel=None, kernel_generic=False, body=None, ellipsoid=None,
            projection=None, coordinate_unit=None, latitude_type=None,
            metadata=False, dry_run=False, yes=False, qview=False, verbose=False)
~~~

For ellipsoidal projections, PROJ interprets `lat_orig`, `lat_sp` and `lat_sp2`
as geodetic (planetographic) latitudes in degrees. On a planetocentric grid,
the degree `extent` and grid labels still use planetocentric latitudes.
See the [Mars example](projected-crs.md#planetocentric-latitudes).

For a [vector grid](usage.md#vector-grids), use
`mkgraticule("grid.gpkg", vector=Path("geology.gpkg"), vector_layer="faults")`.
The layer supplies both CRS and bounds. Specify `vector_layer` for a multi-layer
dataset. Pass `fid=17` to use only the feature with OGR ID 17, including all its parts. Use `layer` to name the output layer. Leave `raster_tolerance` unset.

For a [raster grid](usage.md#raster-grids), use
`mkgraticule("moon.gpkg", raster=Path("moon.tif"), grid=(1, 1))`.
The raster supplies the CRS and outer pixel bounds. Omit `srs` and `extent`.
From v2.3.1, each bound rounds outward to the nearest multiple of the grid
spacing. Lines span the enclosing grid even outside the raster outline.
A bound stays on a grid line it passes by at most `raster_tolerance` times the
grid spacing (`None` selects `0.001` for rasters) and half a pixel. With `raster_tolerance=0`,
only a small allowance for floating-point and coordinate transformation
errors remains.

Use a `.parquet` filename or `format="geoparquet"` for [single-file GeoParquet](usage.md#single-file-geoparquet).
Paths accept strings or `pathlib.Path`. Grid, resolution, extent, origin,
and RGB values accept sequences. Their order and units match the
[CLI reference](cli-reference.md). `kernel` accepts a path or an ordered
sequence of paths. See [SPICE text kernels](kernels.md) for kernel precedence
and coordinate conventions.

`GraticuleResult.output_path` includes any inferred extension.
`feature_counts` reports saved 2D features. PLY reports `vertex_count`
with either `edge_count` or `face_count`. `ray_engine` reports the
effective mesh backend. Inapplicable counts and engines are `None`. Dry
runs return the plan and metadata without counts. The remaining fields
are `output_format`, `elapsed_seconds`, `timings`, `metadata`, and
`warnings`. `metadata=True` also saves the record in the output file.
SQLite, GeoParquet and PLY store record values as text. The result exposes structured
kernel provenance and mesh counts.

Invalid settings raise `ValueError`. File access may raise `OSError`, and
generation failures, including a CRS or latitude that PROJ cannot use, may raise
`RuntimeError`. Use `yes=True` to approve large outputs. `verbose=True` enables console output. `qview=True` opens
[Quick View](quick-view.md) after a successful write, with a 3D centerline preview for PLY.

`get_body_radii(body, *, kernel=None, kernel_generic=False)` returns the
effective ordered radii in kilometres. `list_bodies(*, kernel=None,
kernel_generic=False)` maps NAIF IDs to names or `None` for bodies with
valid radii in the selected kernels.
