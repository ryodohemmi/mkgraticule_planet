# Output fields

## GeoParquet

[GeoParquet](usage.md#single-file-geoparquet) combines the fields below in one
table. The pair `source_layer` and `source_fid` identifies a feature.
IDs start at 1 within each layer. The default names are `grid` and `point`.
With `-l moon`, they become `moon` and `moon_point`.

The `geometry` column contains WKB lines followed by any points. Point rows
have a null `grid_type`. Line rows have a null `point_role` when the column
is present. A grid without points omits `point_role`.

## Main graticule layer

| Field      | Description |
| ---------- | ----------- |
| fid        | feature id |
| lat        | latitude value |
| lon        | longitude value |
| lat_90     | latitude label (-90° … 90°) |
| lat_ns     | latitude label (90°S … 90°N) |
| lon_180    | longitude label (-180° … 180°) |
| lon_ew     | longitude label (180°W … 180°E) |
| lon_360    | longitude label (0° … 360°) |
| lon_360e   | longitude label (0° … 360°E) |
| lon_360w   | longitude label (0° … 360°W) |
| grid_type  | `"major"` / `"minor"` when `--major` is used (otherwise NULL) |

For [raster degree grids](usage.md#raster-grids), a meridian at 360° has
`lon=0`. Longitudes below −180° are wrapped into the signed range in the
attributes. The geometry retains the raster coordinates up to 360°.
For example, a meridian at 350° has `lon=350`, `lon_180=-10°` and
`lon_360=350°`.

## Metre grid layer (`-u meters`)

| Field      | Description |
| ---------- | ----------- |
| fid        | feature id |
| x          | easting of a vertical line, in projected metres (NULL for horizontal lines) |
| y          | northing of a horizontal line, in projected metres (NULL for vertical lines) |
| grid_type  | `"major"` / `"minor"` when `--major` is used (otherwise NULL) |

## Companion point layer (`point`)

| Field      | Description |
| ---------- | ----------- |
| fid        | feature id |
| lat        | latitude value, when applicable |
| lon        | longitude value, when applicable |
| lat_90     | latitude label (-90° … 90°) |
| lat_ns     | latitude label (90°S … 90°N) |
| lon_180    | longitude label (-180° … 180°) |
| lon_ew     | longitude label (180°W … 180°E) |
| lon_360    | longitude label (0° … 360°) |
| lon_360e   | longitude label (0° … 360°E) |
| lon_360w   | longitude label (0° … 360°W) |
| point_role | point role: `collapsed` or `center` |
