# Python and R implementations

Both implementations generate 2D planetary GIS grids. Defaults for options
supported by both implementations are kept aligned with Python. Both include
reprojection controls and fitted PLY output. The implementations do not promise
identical binary output or identical geometries near projection-domain limits.

| Capability | Python / GDAL | R / sf |
| ---------- | ------------- | ------ |
| Public API | `mkgraticule()` in the package | CLI |
| SPICE text kernels and analytic PLY | Package and standalone Python | — |
| Optional Rust mesh backend | Experimental, requires `mkgraticule-ray` | — |
| GeoPackage / SpatiaLite | Yes | Yes; GeoPackage [keeps options such as `+R_A` and `+over`](projected-crs.md#sphere-options-in-r-geopackages) from v2.5.0 |
| [Single-file GeoParquet 2.0.0](usage.md#single-file-geoparquet) | PyArrow ≥ 21 | arrow ≥ 21 and jsonlite |
| 2D target CRS | `-srs`, `--raster`, `--vector` or kernel | `-srs`, `--raster` or `--vector` |
| [Vector layer bounds](usage.md#vector-grids) | Round outward to the grid | Round outward to the grid |
| [Raster bounds](usage.md#raster-grids) | Round outward to the grid | Round outward to the grid |
| Degree-based graticules and projected metre grids | Yes | Yes |
| Degree grids in ellipsoidal [Equidistant Cylindrical](installation.md#proj-version-for-equidistant-cylindrical-grids) CRSs | PROJ ≥ 9.8.0 | PROJ ≥ 9.8.0 |
| Latitude/longitude labels, major/minor classification | Yes | Yes |
| Full-360° endpoint de-duplication (`-nde`) | Yes | Yes |
| Projection latitude parameter overrides | Yes | Yes |
| Collapsed-feature and projection-center point layer | Yes | Yes |
| Quick View (`-q`) | Matplotlib for 2D and PLY, included in Conda from v2.1.1 | Base graphics for 2D, optional `rgl` for PLY |
| Preview (`--dry-run`) | Yes; PLY checks options and mesh path only | Same |
| Optional generation records (`--metadata`) | SQLite table / Parquet metadata / PLY comments | SQLite table / Parquet metadata / PLY comments |
| Preserve previous output if generation fails | Yes | Yes |
| Counts read back from saved 2D output | Yes | Yes |
| Skip failed features (`-skipf`) | Yes | Yes |
| Partial reprojection (`-p`) | Yes | Yes |
| Near-global, limited-domain projection guard | Yes | Yes |
| Fitted 3D PLY, mesh ray casting, tubes | Yes | Yes |
| PLY ray backend | Embree, bundled Rust, then trimesh/rtree in auto mode | Rvcg / VCGLIB |
| Degree-mode default `-g` | `5 5` | `5 5` |
| Degree-mode default `-r` | `0.1 0.1` | `0.1 0.1` |
| Metre-mode default `-g` | `5000 5000` | `5000 5000` |
| Metre-mode default `-r` | `100 100` | `100 100` |
| Installation | conda-forge package or standalone | Standalone |
| Main 2D dependencies | GDAL, numpy | sf, DBI, RSQLite |
| Additional PLY dependencies | trimesh, rtree, optional embreex | Rvcg |

R runs natively and does not invoke Python. R's `-skipf` drops empty transformed
features; GDAL/Python may retain some as empty geometries. Both report the actual
saved counts, and `-p` explicitly enables partial reprojection. The backend-choice
flag `--ray-slow` applies to Python's fallback; R accepts it for compatibility but
always uses the Rvcg accelerator.

See the [CLI reference](cli-reference.md) for the complete option list,
[Usage](usage.md#output-safety-and-generation-records) for output safety and
records, and [Development](development.md) for the shared integration tests.
