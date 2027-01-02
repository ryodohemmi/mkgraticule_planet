# Changelog

All notable changes to this project will be documented in this file.

## [2.6.0] - Unreleased

### Added

- Python and R accept `-vector` / `--vector` to derive the CRS and enclosing
  grid from a vector layer. Select the input with `-layer` / `--vector-layer`.
  Use `-fid` / `--fid` to select a single feature. The Python API accepts
  `vector`, `vector_layer` and `fid`. Output layer names still
  use `-l` / `--layer` or the API's `layer` argument.

### Fixed

- Reject output paths matching a reference dataset supplied with a GDAL
  `GPKG:`, `SQLITE:`, `GTI:` or `vrt://` prefix, including quoted GeoPackage subdatasets.
- Warn when a longitude span wider than 360° is reduced to one cycle.

## [2.5.0] - 2027-01-01

### Changed

**These changes can affect existing commands and scripts.** They apply to Python, R and the Python API.

- **Latitude options and PROJ strings** — `-lo`, `-ls` and `-ls2` now stop with an error when `-srs` is a PROJ string, given directly, with `+init=` or in a file. This includes combinations that worked in earlier versions. CRS codes, and WKT that does not store a PROJ string, still accept these options.
- **CRS of the output** — With `-lo`, `-ls` or `-ls2`, the output CRS is now a custom CRS without the name and code of the original projected CRS. Its name starts with `Custom`. Earlier GeoPackages could keep the original code, so `IAU_2015:30135 -lo 90` was still identified as a south polar CRS. The coordinates were correct in GDAL. **Regenerate these GeoPackages if your software identifies CRSs by code.**
- **Checks of the CRS definition** — A definition with a latitude that PROJ ignores or that collapses the grid now stops with an error, even without `-lo`, `-ls` or `-ls2`. The same applies to a WKT `METHOD` whose name and EPSG identifier disagree, and to a PROJ string that PROJ would read as another projection. See [Latitudes in the CRS definition](docs/cli-reference.md#latitudes-in-the-crs-definition).
- **Usable latitudes of `murd2`, `pconic` and `ccon`** — Degree grids that leave the usable latitudes of these projections now stop with an error. This includes the default extent, so these projections need `-e`. See [Usable latitudes of some conic projections](docs/cli-reference.md#usable-latitudes-of-some-conic-projections).

#### Migration

| Earlier command | Use instead |
| --- | --- |
| `-srs "+proj=laea +lat_0=30 +R=1737400" -lo 45` | `-srs "+proj=laea +lat_0=45 +R=1737400"` |
| `-srs "+proj=lcc +lat_0=0 +lat_1=20 +lat_2=60 +R=1737400" -ls 25 -ls2 55` | `-srs "+proj=lcc +lat_0=0 +lat_1=25 +lat_2=55 +R=1737400"` |
| `-srs "+init=epsg:4087" -ls 60` | `-srs EPSG:4087 -ls 60` |
| `-srs moon.prj -lo 45`, where the file contains a PROJ string | Change `+lat_0` in the file and use `-srs moon.prj` |
| `-srs "+proj=merc +lat_0=30 +datum=WGS84"` (PROJ ignores `+lat_0`) | `-srs "+proj=merc +datum=WGS84"` |
| `-srs "+proj=stere +lat_0=90 +lat_ts=-70 +R=1737400"` (PROJ uses the south pole) | `+lat_ts=70` for the north pole, or `+lat_0=-90` for the grid that earlier versions wrote |
| `-srs "+proj=lcc +lat_1=30 +R=1737400"` (PROJ adds `+lat_2=0`) | Add `+lat_0=30` for one standard parallel, or `+lat_2=0` for the grid that earlier versions wrote |
| `-srs "+proj=pconic +lat_1=30 +lat_2=60 +R=1737400"` without `-e` | Add `-e` with latitudes above −45, such as `-e -180 90 180 -40` |
| `-srs IAU_2015:30135 -lo 90`, if other software needs a CRS code | `-srs IAU_2015:30130`, the registered north polar CRS |

Except for the changed extent and the two rows with a choice, the replacements give the same coordinates as the earlier commands in v2.4.1. They do not if the PROJ string contains an option such as `+R_V`, `+over` or `+lon_wrap`, because earlier versions ignored the new latitude there. In the Python API, `lat_orig`, `lat_sp` and `lat_sp2` follow the same rules. Combining them with a PROJ string raises `ValueError`, and a CRS or latitude that cannot be used raises `RuntimeError`.

### Added

- Python and R now warn when QGIS can mistake the output CRS for a registered one and show the grid in the wrong place. This concerns projected CRSs with `+R_A` and similar sphere options, `+over`, or `+pm` without a CRS code. The saved CRS is correct. The warning also appears with `--dry-run`, and the Python API returns it in `warnings`. See [CRSs that QGIS can mistake for registered ones](docs/projected-crs.md#crss-that-qgis-can-mistake-for-registered-ones).

### Fixed

- Python now puts parallels at the right latitude in geographic CRSs with planetocentric latitudes on a flattened body, such as `IAU_2015:49902` (Mars). From v2.3.0 to v2.4.1, the 50°N line was at 50.33°, about 20 km off. **Regenerate these grids.** R and projected CRSs such as `IAU_2015:49912` are not affected. See [Planetocentric latitudes](docs/projected-crs.md#planetocentric-latitudes).
- Python and R now put the projection center point in the right place in projected CRSs with planetocentric latitudes on a flattened body, such as `IAU_2015:49982` (Mars). In v2.4.1 and earlier, it was about 20 km off there. The label now shows the planetocentric latitude too (39.667° for an origin at 40° geodetic). The grid lines were correct. **Regenerate these files if you use the center point.**
- GeoPackages now keep planetocentric latitudes in geographic CRSs without a code, such as `+proj=longlat +ellps=WGS84 +geoc`. Files from earlier R versions were read as geodetic, about 21 km off at 50° on WGS84. **Regenerate them.**
- Python and R now stop when PROJ would silently use another projection than the PROJ string in `-srs`. `+proj=stere +lat_0=90 +lat_ts=-70` was projected from the south pole, and `+proj=lcc +lat_1=30` used a second standard parallel at 0°. **Regenerate grids made with such strings.**
- Python and R no longer write lines of `murd2`, `pconic` and `ccon` grids at huge coordinates or on the opposite side of the map. With `+proj=pconic +lat_1=30 +lat_2=60`, this happened at and south of 45°S. **Regenerate grids that cross these limits.**
- Python and R no longer ignore `-lo`, `-ls` and `-ls2` silently for PROJ strings with options such as `+R_V`, `+over` or `+lon_wrap`, or for WKT that stores such a string. Earlier versions reported the new latitude but used the original one. These combinations now stop with an error. **Regenerate grids made with them.**
- Python and R now stop when a CRS cannot use the latitude given by `-lo`, `-ls` or `-ls2`, and show the allowed values. Earlier versions could write a collapsed grid (`EPSG:4087 -ls 90`), ignore the value (`EPSG:27200 -lo -40`), move the projection to the opposite pole (`EPSG:3031 -ls 75`) or write meaningless coordinates (`EPSG:6244 -lo 90`). See [Latitude overrides](docs/cli-reference.md#latitude-overrides).
- Python and R no longer write grids from definitions such as `+proj=eqc +lat_ts=90`, which collapses the grid into a line, or `+proj=merc +lat_0=30`, where PROJ ignores the latitude. `--dry-run` finds these and definitions that PROJ cannot convert. See [Latitudes in the CRS definition](docs/cli-reference.md#latitudes-in-the-crs-definition).
- GeoPackages written by the R script now keep PROJ options that WKT can only store as a PROJ string, such as `+R_A`, `+R_V` and `+over`. Earlier versions saved a CRS that did not match the grid coordinates. The grid was displaced from other data by about 6 to 26 km at 50°N in tests with sphere options on WGS84, and by about 40,075 km past the 180° meridian with `+over`. **Regenerate GeoPackages made with these options in the R script v2.4.1 or earlier.** SpatiaLite and GeoParquet output from R, and all Python output, were not affected. See [Sphere options in R GeoPackages](docs/projected-crs.md#sphere-options-in-r-geopackages).
- The R script now uses the base CRS of the projection itself. Earlier versions could apply a datum shift to the grid for `+towgs84` combined with `+over`, `+lon_wrap` or a sphere option (about 190 m in a test), misplaced meridians by about 0.26° with `+pm=paris`, and read latitudes as geodetic with `+geoc` (about 21 km at 50° on WGS84). `+proj=eqc +ellps=intl +R_V` stopped with an error. **Regenerate affected R grids in every output format.** See [Datum and prime meridian options in R](docs/projected-crs.md#datum-and-prime-meridian-options-in-r).

## [2.4.1] - 2027-01-01

### Changed

- The Conda package now requires PROJ 9.8.0 or newer.
- The documented commands for a fresh environment now request PROJ 9.8.0 or newer. The R command also installs arrow, jsonlite, Rvcg and rgl, so GeoParquet, PLY and Quick View work without further setup.
- When PyArrow is missing or older than 21, the Python error message now shows how to install or update it with conda or pip.

### Fixed

- Python and R now stop before creating a degree grid in an ellipsoidal Equidistant Cylindrical CRS (EPSG method 1028) when PROJ is older than 9.8.0. The check also applies to `--raster` and `--dry-run`, and an existing output file is left unchanged.
  - This is a preventive check for an upstream issue. mkgraticule_planet relies on PROJ for coordinate transformations through GDAL (Python) and sf (R). Before version 9.8.0, PROJ silently applied spherical formulas to this ellipsoidal projection. [PROJ 9.8.0](https://github.com/OSGeo/PROJ/releases/tag/9.8.0) added the ellipsoidal formulas ([OSGeo/PROJ#4656](https://github.com/OSGeo/PROJ/pull/4656)).
  - For the Earth and Mars CRSs listed below, positions can be off by up to about 25 km. Errors can be larger with custom projection parameters, and reach thousands of kilometres on strongly flattened planets such as Jupiter and Saturn. For example, the 60° parallel in `IAU_2015:49912` was at a northing of 3573793.4 m instead of 3550352.5 m.
  - Whether an existing grid is affected depends on the PROJ version used to make it, not on the mkgraticule_planet version or implementation. **Regenerate affected grids made with PROJ older than 9.8.0.**
  - Every CRS that uses this method on a non-spherical ellipsoid is affected, including PROJ strings, WKT and raster CRSs. Examples are `IAU_2015:49911`, `49912`, `49916`, `49917`, `39911` and `39916`, the corresponding CRSs of other flattened bodies such as `IAU_2015:59912` (Jupiter) and `69912` (Saturn), `EPSG:4087`, `ESRI:54001` and `IGNF:GEOPORTALFXX`. GDAL replaces the deprecated `EPSG:4088` and `EPSG:32663` with `EPSG:4087` by default, so they are affected too.
  - CRSs on a sphere, such as `IAU_2015:49910`, and grids made with `-u meters` are not affected.
  - Generation records do not include the PROJ version. If you do not know which version made a grid, regenerate it with PROJ 9.8.0 or newer.

### Known issues

- GeoPackages written by the R script lose PROJ options that derive a sphere from an ellipsoid, such as `+R_A` and `+R_V`. The grid coordinates are correct, but the saved CRS does not match them, so the grid is displaced from other data. In tests with `+R_A` and `+R_V` on WGS84, the northing difference at 50°N was about 6 to 26 km. **Updating PROJ does not fix this.** Use SpatiaLite or GeoParquet output in R, or use Python. This also affects v2.4.0 and earlier. See [Sphere options in R GeoPackages](docs/projected-crs.md#sphere-options-in-r-geopackages).

## [2.4.0] - 2026-12-31

### Added

- Python and R write [GeoParquet 2.0.0](https://geoparquet.org/releases/v2.0.0/) with `.parquet` or `-f geoparquet`. One file holds grid lines and optional point features, their source layers and feature IDs, and the CRS in PROJJSON. `--metadata` adds the generation record to the file metadata.

### Fixed

- Python and R now reject geographic output CRSs with angular units other than degrees, including those supplied by `--raster`. Earlier versions stored degree values in the CRS's native units, so a line labeled 40°N in EPSG:4807 was at 36°N. **Regenerate these grids from v2.3.1 or earlier** using a degree-based geographic CRS or a projected CRS.
- Python now applies latitude overrides to the intended projection parameters. Earlier versions could silently use the original latitude even when the log reported the override. **Regenerate affected grids made with Python v2.3.1 or earlier** in either of these cases.
  - You used `-lo` with Lambert Azimuthal Equal Area, Albers Equal Area, Azimuthal Equidistant (including Modified Azimuthal Equidistant), Equidistant Conic, Bonne or Orthographic (Spherical).
  - You used `-ls` with Polar Stereographic (variant B).
- Python and R now preserve the projection method and radius for Orthographic (Spherical) (`ESRI:102035`), Lambert Azimuthal Equal Area (Spherical) (`EPSG:9311`, including `EPSG:2163` when GDAL maps it to `EPSG:9311`) and Miller (`IGNF:MILLER` and `IGNF:WGS84MILLGP`). This affects spherical projections defined on a non-spherical ellipsoid. **Regenerate the following grids made with v2.3.1 or earlier.**
  - **Python** — Regenerate grids for all three methods, even without `-lo`. The coordinates could differ from the requested projection.
  - **R** — Regenerate SpatiaLite grids for all three methods, all Miller GeoPackages, and Orthographic (Spherical) or Lambert Azimuthal Equal Area (Spherical) GeoPackages made with `-lo`. The saved CRS could disagree with the coordinates.
- For `EPSG:3408`, `EPSG:3409`, `ESRI:102038`, `ESRI:103879` and `ESRI:103880`, which use these methods on a sphere, GeoPackages written with `-lo` now omit the original CRS identifier. This identifier change alone does not require regeneration. **Regenerate `EPSG:3408` and `EPSG:3409` grids made with `-lo` in Python v2.3.1 or earlier**, because those versions ignored the requested latitude. GeoPackages for IAU CRSs such as `IAU_2015:30180` still keep the original identifier.
- Python and R now convert `-lo`, `-ls` and `-ls2` from degrees to each projection parameter's angular unit. **Regenerate grids made with the R script in v2.3.1 or earlier** if you used these overrides with parameters in grads or other non-degree units. For example, `-srs EPSG:27572 -lo 45` now sets the origin to 50 grads (45°). The earlier R script used 45 grads (40.5°).
- Python and R now position degree-based grid lines and label the projection center in degrees when the underlying geographic CRS uses grads. Regenerate these projected grids from v2.3.1 or earlier in either implementation, even if the saved latitude of origin was correct.
- Python and R reject invalid `-lo` values for polar stereographic (variant A) and Mercator projections with a fixed equatorial origin. For grids made with such values, check the intended projection and regenerate the output with valid parameters. The saved CRS could disagree with the coordinates.
- SpatiaLite export now stops before replacing the destination if any layer lacks a valid SRID. Importing a projection file without a CRS identifier preserves an existing EPSG definition.
- SpatiaLite output preserves IAU 2015 CRS identifiers and WKT2 for QGIS, including the auxiliary CRS information. A modified projection no longer claims the original authority code.

## [2.3.1] - 2026-12-30

### Changed

- Python and R now round raster bounds outward to the nearest grid lines in degrees or projected metres. Lines span the enclosing grid without clipping to the raster. For example, a raster spanning 21.5° to 31.5° with `-g 1 1` gets meridians from 21° through 32°. Dry runs and generation records use the rounded extent.
- Raster grids retain the existing latitude, longitude and projection limits. A regional raster extending past 360° now triggers the longitude warning even when it lies between two parallels.
- For nonlinear projections, both implementations search the outline of the usable part of the raster, including the limb of a partially visible disk, for the outermost latitudes and longitudes. Generation stops if no part of the raster has valid geographic coordinates.
- Mercator raster grids stop at the raster edge where rounding would come within 0.000001° of a pole, including that threshold. Raster tiles with a pole on their edge or corner get only their own longitudes.
- On maps cut open 180° from the central meridian, such as sinusoidal and Mollweide, raster grids stay on the raster's side of the cut and reach the edge of the map. Raster areas beyond that edge no longer extend the grid.
- Add `-rtol` / `--raster-tolerance` in Python and R and `raster_tolerance=` in the Python API. A raster bound stays on a grid line it passes by at most this fraction of the grid spacing (default 0.001) and half a pixel, so a rounded pixel size no longer adds a row or column. Setting the fraction to `0` retains only the allowance for numerical errors.

### Fixed

- R longitude labels no longer show floating-point noise for decimal grid steps (for example `0.300000000000011°E`). They now match Python.
- Raster previews and generation records show `0` instead of `-0`.

## [2.3.0] - 2026-12-29

### Added

- Use `-raster` / `--raster` in Python and R or `raster=` in the Python API to derive a 2D grid's CRS and extent from a georeferenced raster. Degree and metre grids are clipped to the outer pixel edges, including rotated footprints. Generation records include the raster name, size and geotransform.

### Fixed

- Respect latitude and longitude axis order on west-positive IAU projections and use the CRS longitude direction for east/west labels. This also applies to explicit `-srs` grids.
- Python now writes the projection center to the `point` layer for Mercator grids such as EPSG:3857, including grids created with `-srs` alone. This matches the existing R output.
- Both CLIs place polar stereographic center points at the pole, including when the CRS specifies a standard parallel. Python also joins clipped arcs that meet at the start of a closed parallel.
- Classify the 360° meridian as a major line whenever the 0° meridian is major.
- Python preserves planetocentric latitude when projecting explicit IAU grids such as `-srs IAU_2015:49912`. R can read projected WKT with legacy IAU identifiers using the embedded geographic definition.

## [2.2.0] - 2026-12-09

### Changed

- Mesh PLY generation with `--ray-engine auto` tries Embree, a compatible bundled Rust executable, then trimesh/rtree. The log and PLY metadata report the engine used.
- Group the Python CLI help for kernel inputs and mesh PLY, and list the Rust engine in the message for oversized trimesh jobs.
- Speed up PLY generation by assembling polylines and tube geometry in NumPy and writing ASCII rows in batches. Benchmark runs wrote to WSL's ext4 `/tmp` and used eight Rust threads. The first samples can include lazy imports and cache warm-up. The PLY output timing includes ASCII formatting and file writes, which were measured together.

## [2.1.1] - 2026-12-09

### Changed

- Install Matplotlib with the Conda package so Python Quick View is available on systems with an interactive display.
- Add 2D and 3D examples to the [Quick View guide](docs/quick-view.md).

## [2.1.0] - 2026-12-09

### Added

- Use `-q` / `--qview` to rotate and zoom the graticule centerlines after saving an edge or tube PLY file. Python and R both support this view, and Python also supports kernel-derived ellipsoid PLY. Python uses optional Matplotlib, and R uses optional `rgl` for 3D. If the viewer is unavailable, the command warns and keeps the saved PLY. [Quick View guide](docs/quick-view.md)

### Changed

- The v2.1.0 `mkgraticule-planet` Conda package bundles the experimental Rust ray engine. Use `--ray-engine rust` for mesh-based PLY generation after installing the package. The project's GitHub Actions workflows build the Conda package and test Rust PLY generation natively on Linux and Windows x86-64, macOS Apple Silicon, and macOS Intel. [Rust engine installation](docs/installation.md#experimental-rust-engine-v20)

## [2.0.1] - 2026-12-07

### Changed

- Allow newer PROJ, R and sf versions in weekly and manual compatibility checks.
- Name the zero-longitude origin of kernel-derived WKT `Reference meridian`.

### Fixed

- Explain how to select a spherical 2D CRS when the effective polar radius exceeds the equatorial radius.

## [2.0.0] - 2026-12-07

### Added

- Public `mkgraticule()` API with structured results and the same generation path as the CLI.
- Native SPICE text-kernel reader, bundled NAIF PCK and verified body name/ID data.
- Kernel-derived 2D CRS and analytic ellipsoid PLY output.
- Experimental Rust mesh backend and independent SPICE and PLY validation tools.

### Migration

Existing v1.4 CRS and mesh commands retain their syntax and defaults. Kernel
grids use `--kernel` or `--kernel-generic` with `--body`. Analytic PLY defaults
to kilometres. Mesh PLY uses input units. The standalone Python script is
generated from package sources. R retains its existing feature set.

## [1.4.0] - 2026-10-27

### Changed
- **CLI compatibility change:** `-s` now takes a CRS value and is equivalent to `-srs` and `--srs`. The former `-s` skip-failures flag has moved to `-skipf`; replace old skip-failures uses with `-skipf` or the unchanged `--skipfailures`. Python and R do not guess the meaning from whether a value is supplied.
- **CLI compatibility change:** `-s` / `-srs` / `--srs` is now required for all 2D GeoPackage and SpatiaLite output, including `--dry-run`. The previous implicit Moon CRS (`IAU_2015:30100`) has been removed in Python and R. Existing Moon commands that omitted it must add `-srs IAU_2015:30100`; other bodies must specify their intended CRS. Missing or blank values stop before output creation or replacement. PLY continues to use input mesh coordinates and does not require `-srs`.

## [1.3.2] - 2026-10-25

### Fixed
- Read only the CRS node's own authority identifier in R, so custom PROJ/WKT definitions do not mistake nested unit identifiers such as EPSG:9122 for a geographic CRS.

### Changed
- Expand GitHub Actions coverage to Linux and Windows with Python 3.11, 3.12 and 3.13, retaining required R and PLY integration tests.
- Explicitly document `.wkt` / `.prj` CRS file inputs in both CLIs' `-srs` help and the documentation.

## [1.3.1] - 2026-10-25

### Added
- Implemented `-s/--skipfailures`, `-p/--partial-reprojection` and the near-global limited-domain guard in R.
- Added native R fitted 3D PLY output using optional Rvcg, including edge/tube output, ray origins, offsets, colours, batches, dry runs, metadata and failed-output protection. Python is not required by the R implementation.

### Changed
- Align shared R CLI defaults with Python: degree-mode `-g` now defaults to `5 5`, and `-r` defaults to `0.1 0.1` instead of `0.5 0.1`. Metre-mode defaults remain `5000 5000` / `100 100`. To retain the previous R sampling spacing, pass `-r 0.5 0.1` explicitly.
- Match Python's default output-extension handling when the supplied filename has an unrecognized suffix.
- Lead the README with conda-forge installation and a quick-start example, and link to the detailed Python/R comparison on Read the Docs.
- Document the implemented Python/R features and backend differences, with shared output and option tests.

## [1.3.0] - 2026-10-25

### Added
- Added `--dry-run` to Python and R: validate settings and show the generation plan and approximate 2D output size without writing files, asking for confirmation or opening Quick View. Python PLY validates CLI options and the input mesh path without loading the mesh or ray casting.
- Added opt-in `--metadata`: generation settings, version, UTC time and command arguments are recorded in a `mkgraticule_metadata` key/value table for GeoPackage/SpatiaLite, or header comments for Python PLY. The effective CRS WKT is included for 2D output.
- Added shared Python/R integration tests and GitHub Actions CI, including standalone source parity, output formats, labels, CRS, polar points, dry runs, metadata, PLY and failure protection.
- Added Python/R feature and default-value comparison tables and development documentation.

### Changed
- Generate output in a temporary directory on the destination filesystem and replace existing output only after generation and validation succeed. Existing files are still overwritten automatically; failed generation preserves the previous file.
- Report actual saved 2D feature counts by reading the written output, with separate line/point counts and an explicit empty-line count. Outputs with no non-empty lines are rejected.
- Keep the previous output intact and show an actionable message when replacement is denied (for example, an output open in QGIS). Output-size confirmation happens before creating output directories.
- Use a common plain-text metadata value format in Python and R, select settings by output type, and record actual CRS projection parameters separately from requested overrides.
- Updated the package, standalone scripts, conda recipe and citation metadata to `1.3.0`.

### Fixed
- Fall back to the R display width when terminal width information is unavailable, including non-interactive CI environments.

## [1.2.1] - 2026-10-08

### Changed
- Raised the minimum Python version from 3.9 to 3.11 to follow conda-forge's `python_min` (CFEP-25): `requires-python`, the Python classifiers, the conda recipe and the PLY environment file are updated. The standalone scripts are unchanged apart from their version.
- Updated Python package, standalone Python script, standalone R script, conda recipe, and citation metadata to `1.2.1`.

## [1.2.0] - 2026-10-07

### Added
- Added `-q/--qview` (Quick View): opens a window showing the whole grid right after the output file is written. The Python implementation uses matplotlib, which is an optional dependency (`conda install matplotlib`, or the `quickview` extra when installing from source with `pip install -e .[quickview]`); the R script uses base graphics.
- Added `-u/--units {degrees,meters}` (default `degrees`). With `-u meters`, `-g/-r/-m/-e` are interpreted as projected metres and an easting/northing grid is written directly in the output CRS without reprojection. It requires a projected CRS whose linear unit is the metre and an explicit `-e`. The defaults become `-g 5000 5000` and `-r 100 100`. Output fields are `x`, `y` and `grid_type`.
- Added an output-size check for `-r`: the recommended range is `0.1 <= res <= step/2` degrees (`10 <= res <= step/2` metres with `-u meters`). Below the lower bound, or when the estimated output exceeds 100 MB, a warning with the estimated size is printed and `Continue? [y/N]` is asked; only `y`/`yes` continues and otherwise nothing is written (exit status 1). Values above `step/2` only print a note. When stdin is not a terminal the command stops, and the new `-y/--yes` option continues without asking. PLY output is not checked.
- Added a readthedocs documentation site (MkDocs) built from `docs/`.

### Changed
- Updated Python package, standalone Python script, standalone R script, conda recipe, and citation metadata to `1.2.0`.
- Normalized the line endings of `src/mkgraticule_planet/_cli.py` to LF so it is byte-identical to `standalone/mkgraticule_planet.py`.

### Notes
- `-q` and `-u meters` are not available for PLY output.

## [1.1.1] - 2026-05-26

### Changed
- Added shorter PLY command-line aliases and updated README examples to use them.
- Kept the previous PLY option names as compatibility aliases.
- Made absolute and fractional PLY offsets mutually exclusive.
- Report unknown option-looking tokens before argparse can reinterpret short-option typos.
- Updated Python package and standalone script versions to `1.1.1`.

## [1.1.0] - 2026-05-26

### Added
- Added Python-only fitted 3D PLY output for OBJ/mesh shape models.
- Added PLY-specific CLI options for mesh input, ray origin, offsets, colors, and tube meshes.
- Added a conda environment file for Python PLY workflows.
- Documented why Shapefile and GeoJSON are not direct output formats.

### Changed
- Updated Python package and standalone Python script version to `1.1.0`.
- Added `trimesh` and `rtree` as packaged Python dependencies; Embree via `embreex` or `pyembree` is documented as the recommended fast path.
- Added a fail-fast guard for large PLY ray-casting jobs when Embree is unavailable.

### Notes
- The R standalone script remains a 2D GeoPackage/SpatiaLite implementation; fitted 3D PLY output is Python-only.

## [1.0.1] - 2026-05-13

### Added
- Added `mkgraticule` as the preferred installed CLI command.

### Changed
- Kept `mkgraticule_planet` available as a compatibility alias.

## [0.4.0] - 2026-03-27
### Added
- Added an R implementation of `mkgraticule_planet` alongside the existing Python script.

### Changed
- Changed the project license from MIT to Apache-2.0.

### Notes
- For changes prior to `v0.4.0`, see the GitHub Releases page.
