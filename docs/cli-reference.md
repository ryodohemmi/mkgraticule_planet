# CLI reference

```text
mkgraticule [options] outfile
```

`mkgraticule_planet` and `python -m mkgraticule_planet` are equivalent. The standalone scripts take the same options (the R script supports the options marked in the *R* column). Run `--help` for the authoritative list of your installed version.

## General

| Option | Default | R | Description |
| ------ | ------- | - | ----------- |
| `outfile` | — | ✓ | Output filename. Without an extension, the selected format supplies one (default `.gpkg`). |
| `-f`, `--format` | auto | ✓ | `gpkg`, `spatialite`, [`geoparquet`](usage.md#single-file-geoparquet) or `ply`. Auto-detected from the extension if omitted. |
| `-l`, `--layer` | `grid` | ✓ | Output layer name (the companion point layer is `point`, or `<layer>_point` when `-l` is set). |
| `-v`, `--version` | — | ✓ | Show the version and exit. |
| `-h`, `--help` | — | ✓ | Show help and exit. |
| `-dry`, `--dry-run` | off | ✓ | Validate and show settings and estimated 2D output size without writing or asking for confirmation. PLY checks options and mesh path only. |
| `-meta`, `--metadata` | off | ✓ | Record generation settings in a SQLite table, Parquet file metadata or PLY header comments. |

Existing files are replaced automatically after successful generation and
validation. See [output safety and generation records](usage.md#output-safety-and-generation-records).
For a feature and default-value comparison, see [Python and R](implementation-comparison.md).

## Grid definition

| Option | Default | R | Description |
| ------ | ------- | - | ----------- |
| `-s`, `-srs`, `--srs` | none | ✓ | Target CRS as an IAU/EPSG code, PROJ/WKT string, or `.wkt`/`.prj` file. Required for 2D output unless using a raster, vector layer or kernel. |
| `-raster`, `--raster PATH` | none | ✓ | [Use the raster CRS and round its bounds outward to the grid](usage.md#raster-grids). Exclusive with `-srs`, `-e`, projection overrides, mesh and kernel inputs. |
| `-vector`, `--vector PATH` | none | ✓ | [Use a vector layer's CRS and bounding box](usage.md#vector-grids). Exclusive with raster options, `-srs`, `-e`, projection overrides, mesh and kernel inputs. |
| `-layer`, `--vector-layer NAME` | auto for a single layer | ✓ | Input layer for `--vector`. Required for multiple layers. `--layer` names the output layer. |
| `-fid`, `--fid ID` | all features | ✓ | Select a single OGR feature ID in the `--vector` layer. Includes all parts of a multipart feature. |
| `-rtol`, `--raster-tolerance FRACTION` | `0.001` | ✓ | With `--raster`, keep a bound on a grid line it passes by at most this fraction of the grid spacing (`0` to `1`) and half a pixel. With `0`, only the allowance for numerical errors remains. See [Raster grids](usage.md#raster-grids). |
| `-e`, `--extent ulx uly lrx lry` | `-180 90 180 -90` | ✓ | Extent in degrees (`xmin ymax xmax ymin`). Use the grid's latitude type, [planetocentric or planetographic](projected-crs.md#planetocentric-latitudes). With `-u meters`, specify projected metres or use `--raster` or `--vector`. |
| `-g`, `--grid xstep ystep` | `5 5` (`-u meters`: `5000 5000`) | ✓ | Grid size in degrees (metres with `-u meters`). |
| `-r`, `--res xres yres` | `0.1 0.1` (`-u meters`: `100 100`) | ✓ | Sampling spacing used to polygonize lines, in degrees (metres with `-u meters`). Recommended range: see [Output size check](#output-size-check). |
| `-m`, `--major xmajor ymajor` | none | ✓ | Major interval; must be a natural-number multiple of the grid step. Sets `grid_type` to `major`/`minor`. |
| `-u`, `--units` | `degrees` | ✓ | `degrees` or `meters`. See [Metre-based grids](metre-grids.md). |
| `-nde`, `--no-duplicate-endpoint` | off | ✓ | Drop the duplicate endpoint meridian for ~360° longitude spans. |

## Projection and reprojection

| Option | Default | R | Description |
| ------ | ------- | - | ----------- |
| `-lo`, `--lat-orig` | none | ✓ | Override latitude of origin / false origin / natural origin (degrees). Exclusive with a PROJ string in `-srs`. |
| `-ls`, `--lat-sp` | none | ✓ | Override the (1st) standard parallel (degrees). Exclusive with a PROJ string in `-srs`. |
| `-ls2`, `--lat-sp2` | none | ✓ | Override the 2nd standard parallel (degrees). Exclusive with a PROJ string in `-srs`. |
| `-skipf`, `--skipfailures` | off | ✓ | Skip features that fail reprojection. |
| `-p`, `--partial-reprojection` | off | ✓ | Allow partial reprojection near projection-domain limits. |

### Latitude overrides

Use these options with a projected target CRS. Values are in degrees from
−90 to 90. Python and R convert each value to the angular unit of the
corresponding WKT parameter. For example, `-srs EPSG:27572 -lo 45` sets a
45° origin, recorded as 50 grads. The projection must define the requested
parameter. Use `-ls` for a single standard parallel.

For ellipsoidal projections, PROJ interprets the origin (`-lo`) and standard
parallels (`-ls`, `-ls2`) as **geodetic (planetographic) latitudes**. If your
grid uses planetocentric latitudes, use those for the degree extent (`-e`)
and convert them to geodetic latitudes before setting these three options.
See the [Mars example](projected-crs.md#planetocentric-latitudes).

Use these options when `-srs` is a CRS code or a WKT definition. If `-srs` is a
PROJ string or a file that contains one, set the latitude in the string instead,
such as `-srs "+proj=laea +lat_0=45 +R=1737400"`. From v2.5.0, combining the two
stops with an error. This includes `+init=`; use the code itself, such as
`-srs EPSG:4087`. A projected CRS in WKT or PROJJSON that stores a PROJ string,
such as one with `+R_V`, `+over` or `+lon_wrap`, is also rejected because PROJ
reads that string instead of the changed parameter. WKT2 stores it in the
`REMARK` of the projected CRS. Remarks of other CRSs, such as the vertical CRS
of a compound CRS, do not matter.

The output CRS is a custom CRS: from v2.5.0, its name starts with `Custom` and it
has no code of the original projected CRS. The base geographic CRS keeps its code.

From v2.5.0, a latitude that the projection cannot use also stops with an error
that shows the allowed values, which are listed below. The check uses the
projection that PROJ reads from the definition, so the spelling of the method
name does not matter.

| Projection | Supported latitude overrides |
| --- | --- |
| Lambert azimuthal equal area, transverse Mercator | `-lo` for the latitude of origin |
| Albers equal area, equidistant conic | `-lo` for the origin, `-ls` and `-ls2` for the two standard parallels, which must not be opposite (such as −30 and 30) |
| Lambert conformal conic (2SP) | As above, but `-ls` and `-ls2` must be between −90 and 90 (exclusive), and `-lo` must not be the pole opposite the cone |
| Lambert conformal conic (1SP), Laborde oblique Mercator | `-lo` between −90 and 90 (exclusive), except 0 |
| Hotine oblique Mercator, Colombia Urban | `-lo` between −90 and 90 (exclusive) |
| Krovak | `-lo` above −90 |
| Bonne | `-lo`, except 0 |
| Equidistant cylindrical, Lambert cylindrical equal area | `-ls` between −90 and 90 (exclusive) |
| Polar stereographic (variant A) | `-lo` must be −90 or 90. The other sign moves the projection to the other pole |
| Polar stereographic (variant B) | `-ls` for the standard parallel, in the same hemisphere as the CRS and not 0 |
| Mercator (variant A), Mercator (Spherical), Popular Visualisation Pseudo Mercator | `-lo` must be 0 |
| Mercator (variant B) | `-ls` between −90 and 90 (exclusive) |
| New Zealand Map Grid, Transverse Mercator Zoned Grid System | None; the projection fixes its latitude of origin (−41 and 0) |

For other projections, check the target WKT2 definition for the latitude of
origin or projection center (`-lo`) and the first or second standard parallel
(`-ls`, `-ls2`). The CLI rejects missing parameters, invalid fixed origins,
geographic CRSs and combinations with `--raster` or `--vector`. For example, use
`-srs EPSG:3031 -ls -75` to set the Antarctic standard parallel to 75°S.

### Latitudes in the CRS definition

From v2.5.0, Python and R also check the definition given by `-srs` or
`--raster`, including in `--dry-run`. They stop with an error in these cases:

- The standard parallel of `eqc`, `cea` or `wag3` is ±90, which collapses the grid
  into a line.
- The latitude of origin has no effect in PROJ, such as `+lat_0=30` with
  `+proj=merc` or `+proj=moll`.
- The latitude of origin of a Lambert conformal conic projection is the pole
  opposite the cone.
- The latitude of origin of the Colombia Urban projection is ±90.
- PROJ would read a PROJ string as another projection. With `+proj=stere`, this happens
  if `+lat_0` and `+lat_ts` have opposite signs at a pole, or if `+lat_ts` is given for
  an origin that is not a pole. `+proj=lcc +lat_1=30` also needs `+lat_0`, or PROJ adds
  a second standard parallel at 0°. `+proj=omerc +gamma=...` also needs `+alpha`.
- A PROJ string combines `+geoc` with a datum shift (`+towgs84`, `+nadgrids`) or with
  options such as `+R_A`, `+over` and `+lon_wrap`. PROJ drops `+geoc` or cannot convert.
- The name and the EPSG identifier of a WKT `METHOD` mean different projections.
- PROJ rejects the definition or has no operation for its method (degree grids only).

Angles in a PROJ string can also have the other forms that PROJ reads, such as `30N`,
`30d30` or `0.5r`.

### Usable latitudes of some conic projections

From v2.5.0, Python and R stop with an error if a degree grid in `murd2`, `pconic`
or `ccon` leaves the usable latitudes. PROJ gives no error there, but returns huge
coordinates or the opposite side of the map. `-skipf` and `-p` therefore cannot skip
these lines. Restrict the latitudes with `-e`. The default extent from −90 to 90
always leaves the usable range. Grids with `-u meters` are not affected.

The central parallel is the mean of `+lat_1` and `+lat_2`, or `+lat_1` for `ccon`.

| Projection | Usable latitudes with a northern central parallel | Example |
| --- | --- | --- |
| `pconic`, `ccon` | More than 90° south of the central parallel is unusable, and so is exactly 90° | `+lat_1=30 +lat_2=60`: −45 < latitude ≤ 90 |
| `murd2` | As above, and not beyond the apex of the cone just before the pole | `+lat_1=30 +lat_2=60`: −45 < latitude ≤ 89.5034 |

With a southern central parallel, the limits are mirrored. Coordinates just inside
the limit follow the projection formula but can be very large.

### Other limits of PROJ

These cases do not stop with an error:

- `rouss` is an approximation that gets worse with distance from its origin, without
  a clear limit. With `+lat_0=45`, it differed from `+proj=stere` by about 5 m at 1°
  and 490 m at 10°. Near a pole the coordinates are meaningless. Use `+proj=stere`.
- `lcca` is also an approximation. It differed from `+proj=lcc` by about 90 m at 10°
  with `+lat_0=30`, and from `+proj=stere` by about 2.8 km at 10° with `+lat_0=90`.
- PROJ 9.9 cannot convert correctly **from** `lcca` with a southern `+lat_0`, `ccon`
  with a southern `+lat_1`, or `imw_p` with a standard parallel at or near 90°N. The
  grid coordinates follow the projection, but software that converts the grid to
  another CRS can show it in the wrong place or not at all. For `lcca`, use
  `+proj=lcc` instead.

## Output size check

| Option | Default | R | Description |
| ------ | ------- | - | ----------- |
| `-y`, `--yes` | off | ✓ | Answer yes to the confirmation below. Required when stdin is not a terminal. |

For each axis, `-r` should satisfy `floor <= res <= step/2`, where the floor is 0.1 degrees, or 10 m with `-u meters`. If `step/2` is smaller than the floor, the floor is relaxed to `step/2`.

| Situation | Behaviour |
| --------- | --------- |
| `res` below the floor, or estimated output above 100 MB | Warning with the estimated size, then `Continue? [y/N]`. Only `y`/`yes` (any case) continues; `n`/`no`, end of input, or any other final answer stops with exit status 1 and writes nothing. Invalid answers are asked again. An existing output file is left untouched. |
| Same, but stdin is not a terminal | Stops with exit status 1 unless `-y/--yes` is given. |
| `res` above `step/2` | A note is printed and the command continues. |
| PLY output | Not checked. |
| `--dry-run` | No confirmation; estimated 2D size is shown without generating output. |

The estimate is `vertices × 16 bytes` (2D coordinates in WKB). It is approximate: it counts geometry only and ignores the spatial index, so the real file is usually somewhat larger, and it is an upper bound on the vertex count because lines that collapse to a point are still counted.

## Quick View

| Option | Default | R | Description |
| ------ | ------- | - | ----------- |
| `-q`, `--qview` | off | ✓ | Open a window showing the whole grid after the file is written. See [Quick View](quick-view.md). |

## PLY options (Python and R)

These options are grouped separately in `--help`. See [3D PLY](ply.md).

The shared options use the same names and defaults. R uses Rvcg and does not
require Python. `--ray-slow` allows large jobs in Python; R accepts it as
a compatibility flag and reports that it is ignored by the Rvcg accelerator.

| Option | Default | Description |
| ------ | ------- | ----------- |
| `-mesh`, `--input-mesh` | — | Input OBJ/mesh shape model (required for PLY output). |
| `-rorig`, `--ray-orig X Y Z` | `0 0 0` | Lat/lon origin in mesh coordinates for ray casting. |
| `-rscale`, `--ray-scale` | `3.0` | Ray start distance as a multiple of the mesh radius. |
| `-odist`, `--offset-distance` | `0` | Absolute outward offset applied to fitted vertices. |
| `-ofrac`, `--offset-fraction` | `0` | Outward offset as a fraction of the mesh radius. Mutually exclusive with `-odist`. |
| `-rbatch`, `--ray-batch` | `200000` | Ray-casting batch size. |
| `--ray-engine` | `auto` | Python mesh PLY engine. `auto` tries Embree, bundled Rust, then `trimesh`/`rtree`. Select an engine with `embree`, `rust` or `trimesh`. |
| `-rslow`, `--ray-slow` | off | Allow large jobs to use the `trimesh`/`rtree` intersector. |
| `-prgb`, `--ply-rgb R,G,B` | `255,255,255` | Colour of the output. |
| `-trad`, `--tube-rad` | `0` | If > 0, write a tube mesh instead of edge primitives. |
| `-tseg`, `--tube-seg` | `8` | Radial segments of the tube cross-section. |

The previous long option names (`--mesh`, `--origin`, `--far-scale`, `--batch-size`, `--allow-slow-raycast`, `--color`, `--tube-radius`, `--tube-segments`, `-ofract`) remain accepted as compatibility aliases.

## Compatibility between options

| Combination | Result |
| ----------- | ------ |
| Geographic output CRS with angular units other than degrees, supplied by `-srs`, `--raster` or `--vector` | Error, including with `--dry-run` |
| `-u meters` with a geographic CRS, or a projected CRS not in metres | Error |
| `-u meters` without `-e` | Error |
| `-u meters` with PLY output | Error |
| `-q` with PLY output | Preview the graticule centerlines in 3D after saving (requires matplotlib for Python or `rgl` for R). |
| `-r` below the floor / output above 100 MB | Confirmation (see [Output size check](#output-size-check)) |
| `-nde`, `-skipf`, `-p` with `-u meters` | Ignored (notice printed) |

## SPICE text kernel options (Python)

| Option | Default | Effect |
| ------ | ------- | ------ |
| `-k`, `--kernel` *file* | — | Add a local text kernel. Repeat to load in the given order. |
| `-kgen`, `--kernel-generic` | Off | Load the bundled constants first. |
| `-b`, `--body` *name or ID* | — | Select the body. Required for kernel generation. |
| `--list-bodies` | Off | Print IDs and radii in km. Omit the output path. |
| `--kernel-info` | Off | Print loaded files and selected body radii. Omit the output path. |
| `--ellipsoid` | Native | `triaxial`, `biaxial`, `volume-equivalent`, or `mean-radius`. |
| `--projection` | Geographic | PROJ conversion on the kernel ellipsoid for 2D output. |
| `--latitude-type` | Planetocentric for kernel PLY, geodetic for kernel 2D | `planetocentric` or `planetographic`. |
| `--coordinate-unit` | km | Length unit for kernel PLY. Use `m` for metres. |

See [SPICE text kernels](kernels.md) for coordinate definitions and supported syntax.
