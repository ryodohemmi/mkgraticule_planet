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
For 2D output, a [reference raster](usage.md#raster-grids) or Python kernel can also supply the CRS. PLY uses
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
