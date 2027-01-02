# Usage

GeoPackage, SpatiaLite and GeoParquet output require a CRS, including for `--dry-run`.
Use `-s` / `-srs` / `--srs`, a reference raster or vector layer, or [Python kernel options](kernels.md).
Missing or blank CRS values stop
before creating directories or replacing output. To retain the previous Moon
CRS, add `-srs IAU_2015:30100` to older commands. For other bodies, specify the
intended CRS. PLY uses input mesh coordinates and does not require `-srs`.

All three CRS aliases take a value. The old `-s` skip-failures flag has moved to
`-skipf`; update old commands to use `-skipf` or the unchanged `--skipfailures`.
The program never guesses the old meaning of `-s` from the presence of a value.

## Vector grids

Use a vector layer as a template for a GeoPackage, SpatiaLite or GeoParquet grid.
Python and R use the layer CRS and the axis-aligned bounding box in that CRS.
They round the bounds outward to the grid spacing and draw complete lines across
the grid. Polygon boundaries and holes do not clip the lines.

~~~bash
mkgraticule -vector craters.shp -g 5 5 --dry-run grid.gpkg
mkgraticule --vector geology.gpkg --vector-layer faults --layer graticule --metadata grid.gpkg
mkgraticule -vector geology.gpkg -layer units -fid 17 --metadata unit17.gpkg
Rscript standalone/mkgraticule_planet.R -vector polar.gpkg -layer sites -u meters -g 10000 10000 grid.gpkg
~~~

- Supply the exact input layer name with `-layer` / `--vector-layer` if the dataset
  contains multiple layers. **`-l` / `--layer` names the output layer.**
- The layer needs a geographic or projected CRS and a finite bounding box with
  positive width and height. For a single point or a horizontal or vertical line,
  supply `-srs` and `-e` instead. Use a different file for output.
- The same [projection and longitude limits](#raster-coverage-limits) apply as for
  raster grids. Longitudes are taken as stored. Points at −179° and 179° span
  358°, while 179° and 181° span 2°. No shortest-arc inference is applied.
- Use `-u meters` for a projected CRS in metres. Omit `-srs`, `-e`, projection
  overrides, raster, mesh and kernel inputs. Vector bounds allow only numerical
  rounding errors. There is no pixel tolerance.
- Without `-fid`, the grid covers the combined bounds of all nonempty geometries.
  If the longitude span exceeds 360°, the grid is limited to one cycle.
- Use `-fid` / `--fid` to select one feature by its non-negative OGR feature ID
  in the input layer. IDs can start at 0 or 1 and may have gaps. Use the ID
  reported by the driver, not a row number or an attribute named `id`.
  A MultiPolygon is one feature, so its bounds include all its parts.
  A missing ID, empty geometry or zero-width or zero-height box is an error.
- `--metadata` records the input basename, layer and selected ID as `vector`,
  `vector_layer` and (when requested) `fid`. Python scans actual geometries for
  whole-layer bounds to avoid stale cached extents. R reads the layer into
  memory with sf even when selecting a single feature.

## Raster grids

Use a georeferenced raster as a template for a GeoPackage, SpatiaLite or GeoParquet grid.
Both CLIs read the raster dimensions, affine geotransform and CRS. The footprint
follows the outer pixel edges, including rotation and shear. Pixel values, masks
and NoData have no effect on the lines.

**Changed in v2.3.1.** Python and R generate the smallest grid-aligned
rectangle enclosing those bounds in the grid's units. Lines extend across
the full rectangle, including the corners outside a rotated raster.
Version 2.3.0 clipped the lines to the raster outline.

```sh
mkgraticule --raster moon.tif --dry-run moon.gpkg
mkgraticule -raster moon.tif -g 1 1 -r 0.1 0.1 -m 5 5 --metadata -q moon.gpkg
Rscript standalone/mkgraticule_planet.R --raster moon.tif -g 1 1 moon.sqlite

# For a polar stereographic raster in metres, use a 10 km planar grid
mkgraticule --raster south_pole.tif -u meters -g 10000 10000 polar.gpkg
```

For the [CR1 orthomosaic near the lunar south pole](https://jlpeda.jaxa.jp/en/product/archive/detail_14/index.html),
use 1° spacing between meridians and 0.01° between parallels:

```sh
mkgraticule -raster cr1_roi_sfs_1m-ORTHO.tif -g 1 0.01 cr1.gpkg
```

![QGIS view of a gold graticule extending beyond the rectangular CR1 lunar orthomosaic](cr1_raster_grid.png)

In QGIS, the grid extends beyond the image because `-raster` rounds the
longitude and latitude bounds outward to the requested intervals.
Orthomosaic by [Hemmi & Inoue (2025)](https://doi.org/10.5281/zenodo.17153447),
described in [Hemmi et al. (2025)](https://doi.org/10.3847/PSJ/ae10a4).

- Choose either `--raster` or `-srs` with an optional `-e`. Mesh inputs, kernel
  options and projection parameter overrides conflict with raster input.
  GDAL must report a geographic or projected CRS and an invertible affine
  transform. A compound CRS supplies its horizontal component. A bound CRS
  supplies its source grid. Warp GCP-only or RPC-only imagery to a
  georeferenced grid first.
- Grid lines fall at multiples of `-g` measured from zero. For each axis,
  round the lower bound down to `floor(min / step) * step` and the upper
  bound up to `ceil(max / step) * step`. A bound already on a grid line
  stays there. Even a raster inside one cell gets the surrounding lines.
- A bound that passes a grid line by at most 0.1% of the grid spacing also
  stays on that line. A tile ending at 60.0005° gets a grid up to 60° with
  `-g 5 5`, 60.1° with `-g 0.1 0.1` and 60.001° with `-g 0.001 0.001`.
  The excess may never be more than half a pixel, so all pixel centers stay
  inside the grid. Change the fraction with `--raster-tolerance FRACTION`
  (0 to 1, default 0.001). Setting the fraction to `0` disables this tolerance.
  A small allowance remains for floating-point and coordinate transformation
  errors. For example, with `-g 1 1 -rtol 0`, an eastern edge at
  1.0000000001° on a 10-pixel tile starting at 0° still gives a grid ending at 1°.
  If a raster is one pixel wide or high and a grid line runs through the
  middle of that pixel, the grid extends to the next line on both sides.
- With longitude 21.5° to 31.5°, latitude 0.5° to 10.5° and `-g 1 1`,
  the output has 12 meridians from 21° through 32° and 12 parallels from
  0° through 11°. Each meridian spans 0° to 11° and each parallel spans
  21° to 32°. The same rule applies to projected metres with `-u meters`.
  The `-r` option controls vertex spacing. Explicit `-srs -e` bounds keep
  their previous behavior.
- Degree grids stop at 360° longitude. A 350° to 370° raster gets lines only
  from 350° to 360°. A 0° to 370° raster gets the original 0° to 360° grid
  once. Neither case wraps the excess onto 0° to 10°. Both CLIs warn when
  the raster extends beyond 360°, including in
  `--dry-run`. A raster lying entirely at or beyond 360° has no usable width
  and generation stops. Latitude stays within ±90°.
- The 360° edge remains at 360° in the geometry and carries `lon=0`.
  Regional rasters crossing −180° retain their continuous coordinates.
  For example, an east-positive grid at −190° has `lon=170` and the
  label 170°E. A west-positive IAU grid labels positive longitude 7° as
  7°W. See [Output fields](output-fields.md) for the label conventions.
- Geographic, equirectangular and Mercator grids follow the raster's longitude
  placement across map seams. Grid lines stay on their grid coordinates
  even if a global map was rounded to whole pixels. For an unrotated global
  raster, rounding alone does not trigger the longitude warning if all four
  edges are within half a pixel of the expected bounds. The longitude range
  can be 0° to 360° or −180° to 180°. The latitude range is −90° to 90°.
- For other projections, the program inverse-projects positions along the
  outline of the raster and searches between them for the outermost latitudes
  and longitudes, then rounds outward in degrees before projecting the lines.
  A footprint containing a projected pole uses
  all longitudes. A tile with the pole on its edge or corner uses only the
  longitudes it covers. Projection gaps can split a line into several
  features with the same `row_no`. Use a finer `-r` for strongly curved lines.
- Sinusoidal, Mollweide, Robinson, conic and similar maps are cut open 180°
  from the central meridian. The grid stays on the raster's side of the cut
  and stops at the edge of the map. For a central meridian of 0°, a raster at
  the left edge starts at −180° and one at the right edge ends at 180°, even
  if the spacing does not divide 180. A whole map with central meridian 100°
  runs from −80° to 280°.
- `--dry-run` shows the rounded extent and estimates lines before projection.
  `--metadata` records this extent together with the original raster filename,
  dimensions and six GDAL transform coefficients.

### Raster coverage limits

- Geographic bounds for nonlinear projections come from a numerical search
  along the outline of the usable part of the raster, including the limb of
  a partially visible disk. The search assumes that this part is a single
  area without holes. Maps with further cuts, such as Interrupted Goode
  Homolosine, can fall outside that assumption. Raster areas beyond the edge
  of the map are ignored. If no position can be inverse-projected, generation
  stops. If only the outer half of the outermost pixels is usable, the
  tolerance is not applied.
- Only projectable segments are written. A line crossing the limb of a disk
  can stop up to one sampling interval (`-r`) short of it.
- The pole and longitude limits can truncate an outer interval if the
  spacing does not divide the limit evenly. If rounding would exceed one
  longitude cycle, the unrounded longitude bounds are retained.
- Mercator places the poles at infinity. If a latitude bound would round to
  within 0.000001° of a pole, the meridians stop at the raster edge instead.
  A global Web Mercator
  raster with `-g 5 5` gets parallels from −85° to 85°.
- For a raster wider than 360°, the grid covers at most one longitude cycle.
  For example, a −10° to 370° raster uses 0° to 360°, omitting both the
  portion west of 0° and the portion east of 360°.
- In cylindrical equal-area projections, no grid is drawn more than 180°
  from the central meridian. For a spherical map with radius R, central
  meridian 0°, standard parallel 0°, zero false easting and X from 0 to 2πR,
  the right half of the raster remains empty.

## Output safety and generation records

Existing output files are replaced automatically, including any other layers in
the file. Output is first generated in a temporary directory on the destination
filesystem, closed, and (for 2D GIS output) read back for validation. Only then is
the destination replaced. Errors during generation, metadata recording or
replacement leave the previous output intact. Temporary files are cleaned up on
normal completion or handled errors. Enough disk space for both the old and new
files is required. SQLite journal files at the destination block replacement;
close applications using that output and retry. This does not coordinate concurrent
writers or provide recovery from a process kill or power loss.

The 2D summary shows **saved latitude/longitude lines** (or northing/easting lines),
**saved line features**, **empty line geometries**, and **saved point features**.
These are counted from the written output. Collapsed lines are in the point layer;
features skipped during reprojection are absent from the saved counts. Empty line
features, if present, are included in the saved totals and reported separately.
An output with no non-empty grid lines is treated as a failure.

### Preview without writing (`--dry-run`)

```sh
mkgraticule --dry-run -g 10 10 -r 0.5 0.5 -srs IAU_2015:30100 moon.gpkg
Rscript standalone/mkgraticule_planet.R --dry-run -g 10 10 -srs IAU_2015:30100 moon.gpkg
```

Validates the options and CRS and shows the format, effective CRS, extent, units,
grid spacing, sampling spacing, major intervals, estimated line/vertex counts and
approximate geometry size. It also reports whether an existing output would be
replaced and whether metadata recording is enabled. It creates no directories or
files, asks no confirmation questions, and opens no Quick View window, even with
`-q`. Invalid settings still produce a nonzero exit status.

The estimate is before reprojection and excludes attributes, indexes and storage
overhead. It cannot predict which features will collapse or fail reprojection.
Python's near-global projection-domain check applies to manually specified extents.
For PLY, an existing
input mesh path and valid CLI options are required, but the mesh is not loaded,
ray casting is not performed, and output geometry/size are not estimated.

### Optional generation records (`--metadata`)

```sh
mkgraticule --metadata -g 10 10 -m 30 30 -srs IAU_2015:30100 moon.gpkg
```

Off by default. With `--metadata`, GeoPackage and SpatiaLite contain a plain
SQLite table named `mkgraticule_metadata` with `key` and `value` text columns.
GeoParquet stores the same record as a JSON object under the file metadata
key `mkgraticule_metadata`. The required CRS information is always written.
The record includes the tool version, implementation, UTC timestamp, original
command arguments, output format, CRS, effective grid/resolution/extent/major
settings, projection parameter overrides and endpoint de-duplication setting.
The effective output CRS is also stored as `crs_wkt`, so a custom or file-based
CRS can be recovered. Python and R use the same value format: scalars are plain
text, numeric lists are space-separated, booleans are `true`/`false`, and an unset
option is an empty string. `format` is, for example, `gpkg`, and `grid` is `10 10`.
Only settings relevant to the output are included; 2D output has no PLY-specific
settings or display/confirmation flags. Both implementations record their degree-mode
reprojection switches. `no_duplicate_endpoint` is `false` for metre grids, where
the switch has no effect.

`override_lat_orig`, `override_lat_sp` and `override_lat_sp2` record explicit CLI
overrides. Actual projection parameters, including CRS defaults, are recorded
separately as `crs_parameter_<name>`. Names are lowercased WKT parameter names with
non-alphanumeric characters removed: Lambert's first standard parallel is, for
example, `crs_parameter_latitudeof1ststandardparallel`. Values use the units declared
in `crs_wkt`. Command arguments are stored as shell-quoted text for reference.
`mkgraticule_metadata` cannot be used as the grid layer name when recording is enabled.

```sql
SELECT key, value FROM mkgraticule_metadata ORDER BY key;
```

PLY output from both implementations records settings, including mesh path, ray origin, offsets and tube
parameters, in `comment mkgraticule key=value` header lines (values are JSON-escaped
text to keep comments on one line). PLY coordinates are
in the input mesh coordinate system; no geographic output CRS is recorded.
The mesh contents are not embedded, so keep the source mesh to reproduce the
result. Command records include local paths supplied on the command line.

After installation, the recommended command is:

```sh
mkgraticule --help
```

For compatibility, the longer command is also available:

```sh
mkgraticule_planet --help
```

You can also run via `python -m`:

```sh
python -m mkgraticule_planet --help
```

When running standalone scripts from a cloned repository, use the files in `standalone/`.

Output filenames may be specified either with or without the `.gpkg` extension. If the extension is omitted, it is added automatically.

The output format is auto-detected from the file extension:

| Extension | Format |
| --------- | ------ |
| `.gpkg` (default) | GeoPackage |
| `.sqlite` / `.sqlite3` / `.spatialite` | SpatiaLite |
| `.parquet` | [GeoParquet 2.0.0](https://geoparquet.org/releases/v2.0.0/) with lines and points in one file |
| `.ply` | Fitted 3D PLY (Python or R) |

To override auto-detection, use `-f/--format`:

```sh
python mkgraticule_planet.py -f spatialite ... out.db
```

The `-e` option specifies the geographic extent in the order: `xmin ymax xmax ymin` ("ullr" style). With `-u meters` it is given in projected metres instead (see [Metre-based grids](metre-grids.md)).

All options are listed in the [CLI reference](cli-reference.md).

### Single-file GeoParquet

Use `.parquet` or `-f geoparquet` to write [GeoParquet 2.0.0](https://geoparquet.org/releases/v2.0.0/).
Install the [Arrow dependencies](installation.md#geoparquet-output) for the implementation you use.

```sh
mkgraticule -srs IAU:30135 moon.parquet -g 30 1 -e -180 -60 180 -90
Rscript standalone/mkgraticule_planet.R -srs IAU:30135 moon-r.parquet -g 30 1 -e -180 -60 180 -90
```

Each command writes one file with 43 lines and two coincident points at the
lunar south pole. Filter on `source_layer` to select `grid` or `point`.
The [field guide](output-fields.md#geoparquet) explains how the attributes
are combined. In QGIS, select both geometry types when prompted to load
the lines and points separately. See [QGIS compatibility](design/notes.md#qgis-4x-compatibility).

The exporter stages a temporary GeoPackage beside the destination, builds the
Arrow table in memory and checks the Parquet row count before replacing the
destination. Allow space for both files during export.

### Opening SpatiaLite files in QGIS

In QGIS 3.44, open **Data Source Manager → SpatiaLite**, create a connection to
the `.sqlite` file and leave **Also list tables with no geometry** unchecked.
Click **Connect** to list the grid and its companion point layer, if present.
This filter also hides the optional `mkgraticule_metadata` table.

If you open the file directly, select just `grid` and `point` if present.
With a custom layer name, select `<name>` and `<name>_point` instead.
QGIS may also list SpatiaLite's `data_licenses` and
`KNN2` tables. Leave these in the database.

## Basic example

!!! note
    Examples are provided in two forms:

    - **conda** — use the `mkgraticule` command after `conda install -c conda-forge mkgraticule-planet`. `mkgraticule_planet` is also available as a compatibility alias.
    - **standalone** — run the single-file script directly with `python mkgraticule_planet.py ...` or `Rscript mkgraticule_planet.R ...`.

    R has no conda-forge package yet, so only the standalone form is shown for R.

=== "Python / GDAL (conda)"

    ```sh
    # Moon
    mkgraticule -g 10 10 \
                -r 0.2 0.2 \
                -srs IAU_2015:30100 \
                -e -180 90 180 -90 \
                moon_graticule.gpkg

    # Mars
    mkgraticule -g 15 15 \
                -r 0.5 0.5 \
                -srs IAU_2015:49900 \
                mars_graticule.gpkg
    ```

=== "Python / GDAL (standalone)"

    ```sh
    # Moon
    python mkgraticule_planet.py -g 10 10 \
                                 -r 0.2 0.2 \
                                 -srs IAU_2015:30100 \
                                 -e -180 90 180 -90 \
                                 moon_graticule.gpkg

    # Mars
    python mkgraticule_planet.py -g 15 15 \
                                 -r 0.5 0.5 \
                                 -srs IAU_2015:49900 \
                                 mars_graticule.gpkg
    ```

=== "R / sf (standalone)"

    ```sh
    # Moon
    Rscript mkgraticule_planet.R -g 10 10 \
                                 -r 0.2 0.2 \
                                 -srs IAU_2015:30100 \
                                 -e -180 90 180 -90 \
                                 moon_graticule.gpkg

    # Mars
    Rscript mkgraticule_planet.R -g 15 15 \
                                 -r 0.5 0.5 \
                                 -srs IAU_2015:49900 \
                                 mars_graticule.gpkg
    ```

## Major/minor graticules

=== "Python / GDAL (conda)"

    ```sh
    mkgraticule -g 10 10 \
                -m 30 30 \
                -srs IAU_2015:40100 \
                -e -180 90 180 -90 \
                phobos_graticule.gpkg
    ```

=== "Python / GDAL (standalone)"

    ```sh
    python mkgraticule_planet.py -g 10 10 \
                                 -m 30 30 \
                                 -srs IAU_2015:40100 \
                                 -e -180 90 180 -90 \
                                 phobos_graticule.gpkg
    ```

=== "R / sf (standalone)"

    ```sh
    Rscript mkgraticule_planet.R -g 10 10 \
                                 -m 30 30 \
                                 -srs IAU_2015:40100 \
                                 -e -180 90 180 -90 \
                                 phobos_graticule.gpkg
    ```

With `-m/--major`, `grid_type` is `"major"` or `"minor"`. In degree grids,
0° and 360° represent the same meridian and both receive the major label,
even when the major interval does not divide 360° evenly.
If omitted: `grid_type` is NULL.

## Metre-based grids, Quick View and the output size check

Optional modes and safeguards are described on their own pages:

- [Metre-based grids (`-u meters`)](metre-grids.md): a planar easting/northing grid written directly in a metre-based projected CRS.
- [Quick View (`-q`)](quick-view.md): a window showing the whole grid right after the file is written.
- [Output size check](cli-reference.md#output-size-check): a yes/no confirmation, with an estimated file size, when `-r` is below its recommended lower bound or the output would exceed 100 MB (`-y/--yes` skips it).

See the [kernel guide](kernels.md) for kernel-derived CRS and analytic PLY examples.
