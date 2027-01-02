# Projected CRS and planetary CRS

## Projected CRS considerations

Some projected coordinate systems (e.g., polar stereographic) have **limited valid domains**.
If a near-global geographic extent is requested, reprojection may fail.

- Default behavior: **abort** with a message suggesting to restrict the extent with `-e`
- Recommended approach: restrict the geographic extent to the valid projection domain (e.g., `-e -180 -60 180 -90` for south polar views)
- To force output anyway (skip features that fail reprojection): `-skipf/--skipfailures`
- Optionally enable partial reprojection: `-p/--partial-reprojection`

For projected + near-global requests, restricting the extent with `-e` is usually the best solution.  
Combining `-skipf` with `-p` can sometimes produce partial output near projection domain limits.

For projections with a singular center, the tool also writes a companion point layer (`point`).  
This layer can contain:

- `collapsed` points for graticule features that collapse to a single point in the projected CRS
- `center` points for projection-center label points

This makes it possible to label features such as `90°S`, `90°N`, or a projection-center graticule label in QGIS even when the corresponding line geometry is not visible.

!!! info
    These domain limits do not apply to [`-u meters`](metre-grids.md), which writes lines directly in the projected CRS without reprojection.

### Dateline handling

If the longitude span is approximately **360°** (e.g. `-180..180` or `0..360`), duplicate endpoint meridians can be generated.

To drop the duplicate endpoint meridian while keeping the minimum longitude endpoint:

- `-180..180` → keep `-180`, drop `180`
- `0..360` → keep `0`, drop `360`

```sh
mkgraticule ... -nde
```

## Planetary CRS

The `-srs` option (also `-s` and `--srs`) accepts any coordinate reference system supported by GDAL / PROJ.
For 2D output, a [reference raster](usage.md#raster-grids), [vector layer](usage.md#vector-grids) or Python kernel can also supply the CRS. PLY uses
input mesh coordinates and does not require this option.
In both Python and R, this includes authority codes, custom PROJ strings, WKT
strings, and paths to CRS definition files (`.wkt` or `.prj`). Quote paths that
contain spaces, for example `-srs "CRS definitions/moon.wkt"`. These files contain
CRS WKT, rather than geometry WKT such as `POINT(...)`.

Planetary coordinate systems typically follow the **IAU 2015 cartographic coordinate system definitions**.
Many IAU CRS definitions can be browsed at <https://spatialreference.org/>.

Example codes:

- `IAU_2015:30100` — Moon
- `IAU_2015:49900` — Mars
- `IAU_2015:40100` — Phobos

!!! warning "PROJ 9.8.0 or newer for Equidistant Cylindrical"
    Degree grids in an Equidistant Cylindrical CRS on a non-spherical ellipsoid,
    such as `IAU_2015:49912` (Mars) or `EPSG:4087`, stop with an error if PROJ is
    older than 9.8.0. Grids made with those PROJ versions must be regenerated.
    See [PROJ version](installation.md#proj-version-for-equidistant-cylindrical-grids) for the affected CRSs and update commands.

### Sphere options in R GeoPackages

!!! warning "Regenerate affected GeoPackages"
    GeoPackages written by the R script v2.4.1 or earlier lost some options of
    PROJ strings. The grid coordinates are correct, but the saved CRS does not
    match them, so the grid is displaced from other data. **Regenerate these
    files with the R script v2.5.0 or later.** Updating PROJ does not fix them.

The affected options are those that WKT can only keep as a PROJ string:

- **Sphere options** — `+R_A`, `+R_V`, `+R_a`, `+R_g`, `+R_h`, `+R_C`, `+R_lat_a`
  and `+R_lat_g`, as in `+proj=moll +ellps=WGS84 +R_A`. In tests with `+R_A` and
  `+R_V` on WGS84, the northing difference at 50°N was about 6 to 26 km in the
  Equidistant Cylindrical, Mollweide, Mercator and Sinusoidal projections.
- **Longitude options** — `+over` moves positions past the 180° meridian of the map
  by a whole map width, about 40,075 km on WGS84. `+lon_wrap` was lost too, but the
  tested positions did not change.

The issue affected degree and metre grids from `-srs`, WKT files that contain such
a PROJ string, `--raster` and `--vector`. Other options, projections and parameters can give
different offsets. The issue was confirmed in v1.2.1, v2.3.1, v2.4.0 and v2.4.1
for the sphere options, and in v2.4.1 for `+over`.

From v2.5.0, R writes the complete definition in the `definition_12_063` column.
GDAL 3.13 reads it. Software that reads only the `definition` column does not see
these options. SpatiaLite and GeoParquet files from R, and all files
from Python, are not affected.

CRSs given by an authority code, such as `IAU_2015:49910` or `EPSG:4087`, are
not affected. Neither is a radius given directly, such as `+R=6371000`.

### CRSs that QGIS can mistake for registered ones

!!! warning "QGIS can show the grid in the wrong place"
    QGIS can take a saved CRS for a registered one if the parameters that it
    compares match, and then ignore the rest. The file is correct, but QGIS displaces
    the grid. From v2.5.0, Python and R print a warning for such CRSs, also with
    `--dry-run`. The Python API returns it in `warnings`.

The warning covers projected CRSs with these options:

| Option | Result in QGIS 3.44.8 on WGS84 |
| --- | --- |
| `+R_A`, `+R_V` and the other `+R_...` options | `+proj=eqc` was read as `EPSG:4087` and `+proj=merc` as `EPSG:3395`, about 6 and 26 km off at 50°N with `+R_A` |
| `+over` | The same CRSs, about 40,075 km off past the 180° meridian |
| `+pm`, in a CRS without a code | The same CRSs, about 260 km off at the equator with `+pm=paris` |

- The warning does not mean that QGIS will misread the file. `+proj=moll +R_A`, which matches no registered CRS, was read correctly.
- GeoPackage, SpatiaLite and GeoParquet files were all affected, from both Python and R. Other QGIS versions and other software were not tested.
- `+lon_wrap` was ignored too, but did not change the position in tests with six projections, so it gives no warning.

What you can do:

- Check the layer CRS in QGIS. A registered code such as `EPSG:4087` means that the options were ignored.
- **Sphere options** — If a fixed radius suits your data, give it directly, such as `+proj=eqc +R=6371007.1809`. QGIS read this correctly. It is not always equivalent, for example together with `+towgs84`.
- **`+over`** — Leave it out if the grid stays within 180° of the central meridian.
- **`+pm`** — Use a CRS code with this prime meridian if one exists, such as `EPSG:27572`.

### Planetocentric latitudes

!!! warning "Regenerate affected Python grids"
    Python v2.3.0 to v2.4.1 misplaced the parallels of grids in **geographic** CRSs with
    planetocentric latitudes on a flattened body, such as `IAU_2015:49902` (Mars). The
    line labelled 50°N was at 50.33°, about 20 km off. **Regenerate these grids with
    v2.5.0 or later.** R, projected CRSs such as `IAU_2015:49912`, and bodies defined
    as a sphere are not affected.

In a CRS with planetocentric latitudes, such as `IAU_2015:49912` or a PROJ string with
`+geoc`, the grid labels and the degree extent (`-e`) use planetocentric latitudes.
For these ellipsoidal projections, PROJ interprets the latitude of origin (`-lo`)
and the standard parallels (`-ls`, `-ls2`) as **geodetic (planetographic) latitudes**,
even when the input coordinates use planetocentric latitudes. On a sphere the two
latitude types coincide.

For a projected CRS with an ellipsoidal base, the CLI reports the latitude
conventions for the grid and the projection parameters, including on a dry run.
In the Python API, set `verbose=True` to see this message.

For example, on Mars, `-srs IAU_2015:49977 -lo 40 -ls 30 -ls2 60` gives the
following positions on a planetocentric grid.

| Projection parameter | Geodetic latitude supplied to PROJ | Planetocentric latitude on the grid |
| --- | ---: | ---: |
| Origin (`-lo`) | 40°N | 39.667°N |
| First standard parallel (`-ls`) | 30°N | 29.708°N |
| Second standard parallel (`-ls2`) | 60°N | 59.706°N |

The projection center of `IAU_2015:49982`, with its origin at
40°, is therefore labelled 39.667°. In v2.4.1 and earlier, Python and R placed this center
point about 20 km off, while the grid lines were correct.

GeoPackage and SpatiaLite files store the CRS as WKT. For a projected CRS without a
code, such as `+proj=eqc +ellps=WGS84 +geoc`, WKT cannot record that the latitudes are
planetocentric. The grid is still in the right place, but software that converts it
back to latitudes gets geodetic ones, such as 50.189° for the 50° line on WGS84.
GeoParquet and IAU codes keep this information.

### Datum and prime meridian options in R

!!! warning "Regenerate affected R grids"
    The R script v2.4.1 or earlier placed the grid lines of some PROJ strings and
    bound CRSs on another datum or prime meridian. **Regenerate these grids in
    every output format with the R script v2.5.0 or later.** Python is not affected.

- `+towgs84` with an option listed above moved the grid by the datum shift. With
  `+proj=eqc +ellps=intl +towgs84=-87,-98,-121 +R_V`, the grid was about 190 m off.
- `+pm=paris` moved meridians by about 0.26°. CRS codes with this meridian, such as
  `EPSG:27572`, are not affected.
- `+geoc`, which gives planetocentric latitudes, was ignored for the grid lines. On
  WGS84 this moved the 50° parallel by about 21 km.
