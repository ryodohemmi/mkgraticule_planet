# mkgraticule_planet
[![conda-forge](https://img.shields.io/conda/vn/conda-forge/mkgraticule-planet?label=conda-forge)](https://anaconda.org/conda-forge/mkgraticule-planet)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.18864189.svg)](https://doi.org/10.5281/zenodo.18864189)
[![Licence](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)

Create planetary-scale graticules with multi-format labels for any **GDAL/PROJ-supported CRS** — exported as **GeoPackage**, **SpatiaLite**, or fitted **3D PLY**.

A Python library and CLI for generating graticules from a CRS, georeferenced raster, shape mesh or SPICE text kernels.

## Quick start (conda-forge, recommended)

Install the Python CLI from conda-forge and generate a Moon graticule:

```sh
conda install -c conda-forge mkgraticule-planet
mkgraticule -g 10 10 -srs IAU_2015:30100 moon_graticule.gpkg
```

Standalone Python and R scripts are also available for environments with the
required runtime libraries already installed, including setups without conda.
See [Installation](#installation) for environment setup and standalone usage.

Full documentation: https://mkgraticule-planet.readthedocs.io/

## Raster grids in v2.3.1

Python and R use the raster CRS and round the outer pixel bounds out to the
nearest multiples of the grid spacing. A raster spanning 21.5° to 31.5° with
`-g 1 1` gets all 12 meridians from 21° through 32°. Parallels run from
21° to 32°. This replaces the footprint clipping in v2.3.0. A bound past a
grid line by at most 0.1% of the spacing and half a pixel stays on that line
(`--raster-tolerance`).

```sh
mkgraticule --raster moon.tif --dry-run moon.gpkg
mkgraticule -raster moon.tif -g 1 1 -q moon.gpkg
Rscript standalone/mkgraticule_planet.R --raster moon.tif -g 1 1 moon-r.gpkg
```

Use `-r` for line sampling resolution. Omit `-srs` and `-e` with `--raster`.
Degree grids stop at 360° longitude. For a 350° to 370° raster, the grid
covers 350° to 360° and the CLI warns about the omitted portion.
See [Raster grids](docs/usage.md#raster-grids) for projected and polar examples.

## New in v2.1

`-q` / `--qview` opens a 3D view of the graticule centerlines after saving a
PLY file in Python or R. The v2.1.1 Conda package includes Matplotlib for
Quick View and the experimental Rust engine for mesh-based PLY output.

~~~sh
conda install -c conda-forge mkgraticule-planet=2.1.1
mkgraticule -q shape-grid.ply -mesh phobos.obj --ray-engine rust
~~~

See the [Quick View guide](docs/quick-view.md) for plotting setup
and [Rust engine installation](docs/installation.md#experimental-rust-engine-v20)
for other installation methods.

## New in v2.0

These examples require v2.0 or later.

~~~sh
mkgraticule phobos.ply -kgen --body PHOBOS
mkgraticule phobos.gpkg -kgen --body PHOBOS --ellipsoid biaxial --projection "+proj=eqc +lon_0=180"
~~~

~~~python
from mkgraticule_planet import mkgraticule

result = mkgraticule("phobos.ply", kernel_generic=True, body=401, grid=(10, 10))
~~~

Kernel generation works offline with the bundled NAIF PCK or local `-k` files.
Standalone Python supports the kernel and mesh CLI. Standalone R supports
CRS and mesh generation using its own R stack. See the [Python API](docs/python-api.md),
[kernel guide](docs/kernels.md), [validation](docs/v2-validation.md) and
[third-party notices](THIRD_PARTY_NOTICES.md).

## Table of Contents

- [Quick start (conda-forge, recommended)](#quick-start-conda-forge-recommended)
- [Features](#features)
- [Installation](#installation)
- [Python and R implementations](#python-and-r-implementations)
- [Design notes](#design-notes)
  - [Degree-based graticules in projected CRSs](#degree-based-graticules-in-projected-crss)
  - [Comparison with QGIS and sf](#comparison-with-qgis-and-sf)
  - [QGIS 4.x compatibility](#qgis-4x-compatibility)
  - [Planetary CRS caveats in QGIS 4.x](#planetary-crs-caveats-in-qgis-4x)
- [Why Shapefile and GeoJSON export are not supported](#why-shapefile-and-geojson-export-are-not-supported)
- [Usage](#usage)
  - [Preview and generation records](#preview-and-generation-records)
- [Projected CRS considerations](#projected-crs-considerations)
- [Planetary CRS](#planetary-crs)
- [QGIS examples](#qgis-examples)
- [Output fields](#output-fields)
- [3D PLY fitted to an OBJ shape model](#3d-ply-fitted-to-an-obj-shape-model)
- [Acknowledgement](#acknowledgement)
- [AI usage disclosure](#ai-usage-disclosure)
- [Citation](#citation)
- [License](#license)

## Features

* Supports **IAU 2015 planetary coordinate systems**
  * QGIS-friendly output suitable for map production: label fields allow immediate graticule labeling, and CRS metadata ([`definition_12_063`](https://www.geopackage.org/spec/#gpkg_spatial_ref_sys_cols_crs_wkt)) ensures that IAU coordinate systems are correctly recognized when the GeoPackage is loaded in QGIS (GeoPackage only).
* Generates degree-based latitude/longitude graticules even when the output CRS is a metre-based projected CRS
* GeoPackage and SpatiaLite output
* Fitted 3D PLY (Python or R) output for OBJ/mesh shape models
* Optional metre-based mode `-u/--units meters`: writes a planar easting/northing grid directly in a metre-based projected CRS (no reprojection)
* Quick View `-q/--qview`: opens a window showing the whole grid right after the file is written
* Compatible with **GDAL 3.x**
* Two CLI implementations for GIS and fitted 3D output:
  * Python version for [GDAL](https://github.com/OSGeo/gdal)-centric workflows (conda-forge / standalone)
  * R version for [sf (Simple Features for R)](https://github.com/r-spatial/sf/)-centric workflows (standalone only)
* Multiple graticule label styles
* Optional major/minor classification via `-m/--major` (`grid_type = major|minor`, otherwise NULL)
* Safer handling for projected CRS with limited domains:
  * abort on projected + near-global extent unless `-skipf/--skipfailures` is used
  * optional `-p/--partial-reprojection` for partial output near projection-domain limits
* Override Lambert Conic Conformal projection parameters via `-lo` (latitude of origin), `-ls` (1st standard parallel), and `-ls2` (2nd standard parallel), allowing customization of the target CRS defaults
* Optional endpoint de-duplication for 360° longitude spans: `-nde/--no-duplicate-endpoint`
* Automatic companion point layer (`point`) for projected CRS:
  * collapsed graticule features at projection singularities
  * projection-center label points
* Point-role classification in the companion point layer via `point_role` (`collapsed` / `center`)

Latitude labels:

* `lat_90` → -90° to 90°
* `lat_ns` → 90°S to 90°N

Longitude labels:

* `lon_180` → -180° to 180°
* `lon_ew` → 180°W to 180°E
* `lon_360` → 0° to 360°
* `lon_360e` → 0° to 360°E
* `lon_360w` → 0° to 360°W

## Installation

### Python implementation

#### Option 1: conda install (recommended)

```sh
conda install -c conda-forge mkgraticule-planet
```

Or install directly into a new dedicated environment:

```sh
conda create -y -n myenv mkgraticule-planet -c conda-forge
conda activate myenv
```

With conda 4.4 or newer (Dec 2017), the shorter `channel::package` form is also valid:

```sh
conda create -y -n myenv conda-forge::mkgraticule-planet
conda activate myenv
```

> **Note:** GDAL does not provide pre-built wheels on PyPI, so `pip install` cannot
> resolve the GDAL dependency reliably. Installing via conda is recommended.

The Conda package includes the Rust and `trimesh`/`rtree` engines for Python mesh PLY. Install `embreex` with pip in the same environment to make Embree available to `--ray-engine auto`.

Starting with v2.1.1, the Conda package includes Matplotlib for [Quick View](docs/quick-view.md) (`-q/--qview`). The viewer requires an interactive display.

#### Option 2: Use standalone scripts directly

The [`standalone/`](/standalone/) directory contains self-contained single-file scripts for both Python and R. No package installation is required beyond the runtime libraries -- just download or clone and run.

These work in any environment where GDAL (Python) or sf (R) is already available:

- **Your existing conda environment** with `gdal` (Python), plus `trimesh rtree` and an Embree binding for Python PLY output, or `r-base r-sf r-rsqlite r-dbi` (R)
- **OSGeo4W Shell** bundled with QGIS (GDAL is pre-installed)
- Any other setup with the required libraries

```sh
# Clone and run
git clone https://github.com/ryodohemmi/mkgraticule_planet.git
python standalone/mkgraticule_planet.py --help
Rscript standalone/mkgraticule_planet.R --help
```

Or download a single file directly:

```sh
# Python
curl -O https://raw.githubusercontent.com/ryodohemmi/mkgraticule_planet/main/standalone/mkgraticule_planet.py
python mkgraticule_planet.py --help

# R
curl -O https://raw.githubusercontent.com/ryodohemmi/mkgraticule_planet/main/standalone/mkgraticule_planet.R
Rscript mkgraticule_planet.R --help
```

If you need to set up a fresh conda environment:

```sh
# Python
conda create -n myenv -c conda-forge gdal trimesh rtree
conda activate myenv

# R
conda create -n rsf -c conda-forge r-base r-sf r-rsqlite r-dbi
conda activate rsf
```

An equivalent environment file for Python PLY workflows is available at [`docs/setup/phobos-latlon-grid.yml`](docs/setup/phobos-latlon-grid.yml):

```sh
conda env create -f docs/setup/phobos-latlon-grid.yml
conda activate phobos-latlon-grid
```

For shape-model PLY, the default engine order is Embree, bundled Rust, then `trimesh`/`rtree`. Install `embreex` with pip for Embree acceleration, or select an installed Rust engine explicitly with `--ray-engine rust`.

```sh
pip install embreex
```

`pyembree` is also available from conda-forge, but its package builds may lag behind current Python versions:

```sh
conda install -c conda-forge pyembree
```

#### Option 3: Install from source (for development)

```sh
git clone https://github.com/ryodohemmi/mkgraticule_planet.git
cd mkgraticule_planet
conda create -n myenv -c conda-forge gdal trimesh rtree
conda activate myenv
pip install -e .
```

For a compact summary of conda download size and post-install environment size for both implementations, see [docs/setup/conda-env-size-summary-2026-03-17.md](docs/setup/conda-env-size-summary-2026-03-17.md).

## Python and R implementations

Two CLI implementations are available:

* **Python / GDAL**: the conda-forge package (recommended), or [`mkgraticule_planet.py`](/standalone/mkgraticule_planet.py) for standalone use
* **R / sf**: [`mkgraticule_planet.R`](/standalone/mkgraticule_planet.R) for standalone use

Both Python and R support fitted 3D PLY output for OBJ/mesh shape models. R uses the optional Rvcg package and does not require Python.

For feature differences and default values, see the
[Python and R comparison on Read the Docs](https://mkgraticule-planet.readthedocs.io/en/latest/implementation-comparison/).

## Design notes

### Degree-based graticules in projected CRSs

Unlike QGIS's built-in [**Vector creation - Create grid (Vector > Research Tools > Create Grid)**](https://docs.qgis.org/latest/en/docs/user_manual/processing_algs/qgis/vectorcreation.html#create-grid), which defines grid spacing in the map units of the output CRS, `mkgraticule_planet` defines meridians and parallels in degrees in geographic coordinates and then reprojects them. It can therefore create a true degree-based latitude/longitude graticule directly in a metre-based projected CRS, in addition to supporting IAU 2015 planetary coordinate systems. (When a planar metre-based grid is what you want, `-u meters` provides one; see [Metre-based grids](#metre-based-grids--u-meters).)

This distinction matters because QGIS's on-the-fly reprojection affects how layers are rendered in a project, but does not rewrite their stored coordinates. When a vector layer is imported into a database such as a GeoPackage, QGIS uses the source layer's CRS as the default output CRS rather than adopting the CRS of other layers already stored in the destination. A degree-based graticule may therefore appear correctly over metre-based projected data in the QGIS map canvas while remaining stored in angular coordinates, unless it is explicitly reprojected during export or import. `mkgraticule_planet` avoids this extra and potentially error-prone step by defining the graticule spacing in degrees and writing its geometries already transformed into the requested projected CRS. See the QGIS documentation on [on-the-fly reprojection](https://docs.qgis.org/latest/en/docs/training_manual/vector_analysis/reproject_transform.html) and [database layer imports](https://docs.qgis.org/latest/en/docs/user_manual/introduction/browser.html#importing-a-vector-layer).

### Comparison with QGIS and sf

For the rationale behind the graticule-generation workflow and a comparison with QGIS-native projected-grid tools and `sf::st_graticule()`, see [docs/design/comparison-with-qgis-and-sf.md](docs/design/comparison-with-qgis-and-sf.md).

### QGIS 4.x compatibility

GeoPackage output from `mkgraticule_planet` has been tested for normal operation through QGIS 3.44. The files are expected to remain readable in [QGIS 4.0](https://changelog.qgis.org/en/version/4.0/) and later, but they have not yet been fully validated with these releases. QGIS 4.0 was released on 6 March 2026.

### Planetary CRS caveats in QGIS 4.x

Planetary users should take particular care with CRS transformations and distance-related workflows in QGIS 4.x. The public QGIS issue tracker documents [clipping and graticule/grid failures during reprojection between lunar IAU CRSs](https://github.com/qgis/QGIS/issues/63048). Recent merged QGIS changes also explicitly address [hard-coded WGS 84 assumptions in non-Earth projects](https://github.com/qgis/QGIS/pull/65000), [invalid distance and area results for spherical planetary bodies](https://github.com/qgis/QGIS/pull/66467), and [spurious attempts to transform non-Earth CRSs to EPSG:4326](https://github.com/qgis/QGIS/pull/66468). Accordingly, use a metre-based projected map CRS whenever possible and verify reprojection results. The QGIS documentation distinguishes [ellipsoidal measurements from Cartesian (planimetric) measurements](https://docs.qgis.org/latest/en/docs/user_manual/map_views/map_view.html#measuring) and notes that some measurement workflows do not transform data to the project CRS before measuring. When the map view uses a geographic CRS in degrees, prefer ellipsoidal measurements and keep **Planimetric measurements** disabled; use Cartesian measurements only with a suitable projected CRS.

## Why Shapefile and GeoJSON export are not supported

`mkgraticule_planet` does not support direct Shapefile or GeoJSON export by design.

Shapefile is still widely supported, but it is an old multi-file format with strict field-name limits, fragile character encoding behavior, file-size constraints, and weak self-contained metadata handling. These issues are especially undesirable for planetary GIS data, where the coordinate reference system should be preserved clearly and unambiguously. If Shapefile output is required for legacy software, export a GeoPackage first and convert it with GDAL/OGR:

For background on Shapefile limitations, see [Switch from Shapefile](http://switchfromshapefile.org/).

```sh
ogr2ogr -f "ESRI Shapefile" output_shapefile input.gpkg
```

That conversion may lose or degrade metadata, field names, encoding information, or CRS handling depending on the target software.

GeoJSON is also not supported as a primary output format because RFC 7946 GeoJSON is defined for geographic coordinates in WGS 84 / CRS84, and support for alternative coordinate reference systems was removed from the specification. That is a poor fit for planetary coordinate systems based on IAU definitions: writing Mars, Moon, or other planetary coordinates as ordinary GeoJSON could incorrectly imply Earth-based WGS 84 coordinates, or produce non-standard GeoJSON that different software may interpret inconsistently.

For this reason, the 2D GIS outputs focus on formats that preserve CRS information more explicitly: GeoPackage (`.gpkg`) for most users and SpatiaLite (`.sqlite`) for SQLite-based spatial workflows.

## Usage

For 2D output, supply `-s` / `-srs` / `--srs`, a reference raster, or Python kernel options.
There is no default CRS. If an older Moon command omitted it, add
`-srs IAU_2015:30100`; for other bodies, specify the intended CRS. PLY uses the
input mesh coordinate system and does not require `-srs`.

All three CRS options take a value and have the same meaning. The former `-s`
skip-failures flag is now **`-skipf`**; replace old skip-failures uses of `-s`
with `-skipf` or `--skipfailures`. The long option `--skipfailures` is unchanged.

### Preview and generation records

```sh
# Check settings and approximate size without creating files or opening Quick View.
mkgraticule --dry-run -g 10 10 -srs IAU_2015:30100 moon.gpkg

# Optionally store the generation settings inside the output.
mkgraticule --metadata -g 10 10 -srs IAU_2015:30100 moon.gpkg
```

Both options are also available in the standalone Python and R scripts. Metadata
recording is off by default. With `--metadata`, GeoPackage and SpatiaLite store a
`mkgraticule_metadata` key/value table; PLY stores header comments.
See [output safety and generation records](docs/usage.md#output-safety-and-generation-records).

Existing output files are still replaced automatically, including all their layers.
Generation and read-back validation finish in a temporary directory beside the
destination before replacement, so a failed generation leaves the existing file
intact. The final 2D summary reports saved feature counts read from the output,
including a separate count of empty line geometries.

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

When running standalone scripts from a cloned repository, use the files in `standalone/`:

Output filenames may be specified either with or without the `.gpkg` extension. If the extension is omitted, it is added automatically.

The output format is auto-detected from the file extension:

| Extension | Format |
| --------- | ------ |
| `.gpkg` (default) | GeoPackage |
| `.sqlite` / `.sqlite3` / `.spatialite` | SpatiaLite |
| `.ply` | Fitted 3D PLY (Python or R) |

To override auto-detection, use `-f/--format`:

```sh
python mkgraticule_planet.py -f spatialite ... out.db
```

The `-e` option specifies the geographic extent in the order: `xmin ymax xmax ymin` ("ullr" style). With `-u meters` it is given in projected metres instead.

### Basic example

> **Note:** Examples are provided in two forms:
> - **(conda)** — use the `mkgraticule` command after `conda install -c conda-forge mkgraticule-planet`.
>   `mkgraticule_planet` is also available as a compatibility alias.
> - **(standalone)** — run the single-file script directly with `python mkgraticule_planet.py ...`
>   or `Rscript mkgraticule_planet.R ...`.
>
> R has no conda-forge package yet, so only the standalone form is shown for R.

#### Python / GDAL (conda)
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
#### Python / GDAL (standalone)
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
#### R / sf (standalone)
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
### Major/minor graticules
#### Python / GDAL (conda)
```sh
mkgraticule -g 10 10 \
            -m 30 30 \
            -srs IAU_2015:40100 \
            -e -180 90 180 -90 \
            phobos_graticule.gpkg
```
If `-m/--major` is set: `grid_type` will be `"major"` or `"minor"`.
If omitted: `grid_type` is NULL.
#### Python / GDAL (standalone)
```sh
python mkgraticule_planet.py -g 10 10 \
                             -m 30 30 \
                             -srs IAU_2015:40100 \
                             -e -180 90 180 -90 \
                             phobos_graticule.gpkg
```
#### R / sf (standalone)
```sh
Rscript mkgraticule_planet.R -g 10 10 \
                             -m 30 30 \
                             -srs IAU_2015:40100 \
                             -e -180 90 180 -90 \
                             phobos_graticule.gpkg
```

### Metre-based grids (`-u meters`)

By default, `-g`, `-r`, `-m` and `-e` are in degrees. With `-u meters` (default: `-u degrees`) they are interpreted as metres in the projected output CRS, and an easting/northing grid is written directly in that CRS, without reprojection. This is a planar grid similar to QGIS's Create Grid, not a degree-based graticule.

- Requires a projected CRS with metre units.
- Supply `-e` in projected metres (`xmin ymax xmax ymin`) or use `--raster` to derive the CRS and round the bounds outward to the grid.
- Grid lines are placed at integer multiples of the step (anchored at 0) and span the extent.
- Defaults are `-g 5000 5000` and `-r 100 100` (metres). Lines are sampled at the `-r` spacing; see [Output size check](#output-size-check) for the recommended range.
- Output fields are `x`, `y` and `grid_type` (see [Output fields](#output-fields)); no companion point layer is written.
- Not available for PLY output. `-nde` (and, in Python, `-skipf` and `-p`) have no effect.

#### Python / GDAL (conda)
```sh
mkgraticule -u meters \
            -srs IAU_2015:30135 \
            -g 100000 100000 \
            -m 500000 500000 \
            -e -500000 500000 500000 -500000 \
            moon_south_pole_grid_100km.gpkg
```
#### Python / GDAL (standalone)
```sh
python mkgraticule_planet.py -u meters \
                             -srs IAU_2015:30135 \
                             -g 100000 100000 \
                             -m 500000 500000 \
                             -e -500000 500000 500000 -500000 \
                             moon_south_pole_grid_100km.gpkg
```
#### R / sf (standalone)
```sh
Rscript mkgraticule_planet.R -u meters \
                             -srs IAU_2015:30135 \
                             -g 100000 100000 \
                             -m 500000 500000 \
                             -e -500000 500000 500000 -500000 \
                             moon_south_pole_grid_100km.gpkg
```

### Output size check

Keep `-r` within `0.1 <= res <= step/2` degrees (`10 <= res <= step/2` metres with `-u meters`) for each axis. If `-r` is below the lower bound, or the estimated output exceeds 100 MB, the command prints a warning with the estimated output size and asks `Continue? [y/N]`. Only `y`/`yes` continues; `n`/`no` stops without writing anything (exit status 1) and leaves an existing output file untouched. If `-r` is above `step/2`, only a note is printed.

- Both Python and R default to `-g 5 5` / `-r 0.1 0.1` in degrees and `-g 5000 5000` / `-r 100 100` with `-u meters`.
- When standard input is not a terminal (scripts, CI), the command stops instead of asking. Pass `-y/--yes` to continue without asking.
- The estimate is approximate and counts geometry only (about 16 bytes per vertex).
- PLY output is not checked.

```sh
mkgraticule -g 10 10 -r 0.05 0.05 -srs IAU_2015:30100 moon_fine.gpkg
# WARNING: xres=0.05 is below the recommended lower bound 0.1 degrees; ...
#   Estimated output: ~4.3 MB (270,056 vertices in 56 lines; approximate, geometry only).
# Continue? [y/N]:
```

### Quick View (`-q`)

Add `-q/--qview` to open a window showing the whole grid right after the output file is written. Close the window to finish the command.

```sh
mkgraticule -q -g 10 10 -srs IAU_2015:30100 moon_graticule.gpkg
```

- Python: uses [Matplotlib](https://matplotlib.org/), included in Conda builds starting with v2.1.1. If Matplotlib or an interactive display is unavailable, the command prints a warning and keeps the output file.
- R: uses base graphics (a window on Windows, macOS and X11).
- For PLY, rotate and zoom the graticule centerlines after saving an edge or tube file. R uses the optional `rgl` package for this 3D view. See the [Quick View guide](docs/quick-view.md) for examples and setup.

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

### Dateline handling

If the longitude span is approximately **360°** (e.g. `-180..180` or `0..360`), duplicate endpoint meridians can be generated.

To drop the duplicate endpoint meridian while keeping the minimum longitude endpoint:

- `-180..180` → keep `-180`, drop `180`

- `0..360` → keep `0`, drop `360`

```sh
mkgraticule ... -nde
```

## Planetary CRS

The `-srs` option accepts any coordinate reference system supported by GDAL / PROJ.
Both Python and R accept IAU/EPSG codes, PROJ/WKT strings, and `.wkt` / `.prj` CRS definition files.

Planetary coordinate systems typically follow the **IAU 2015 cartographic coordinate system definitions**.
Many IAU CRS definitions can be browsed at:

https://spatialreference.org/

Example codes:

- `IAU_2015:30100` — Moon
- `IAU_2015:49900` — Mars
- `IAU_2015:40100` — Phobos

## QGIS examples

### Phobos example (with major/minor classification)

Example global graticule for **Phobos**, generated using major/minor classification.

Command:

```sh
mkgraticule -srs IAU_2015:40100 \
            -g 10 10 -m 30 30 \
            phobos_grid10x10
```

![Phobos graticule example](docs/phobos_graticule_example.png)

### Moon south polar stereographic example

Example graticule generated for the **Moon south polar stereographic projection**  
(`IAU_2015:30135`).

Because polar stereographic projections have a **limited valid domain**,  
the geographic extent is restricted to the south polar region.  
The `-nde` option is used to remove the duplicate endpoint meridian.

For this type of projection, the tool also writes a companion point layer (`point`), which can be used to display labels such as `90°S` at the projection center in QGIS.

Command:

```sh
mkgraticule -srs IAU_2015:30135 \
            -g 10 1 -m 30 2 \
            -e -180 -80 180 -90 -nde \
            moon_south_pole_graticule.gpkg
```

![Moon graticule example](docs/moon_graticule_example.png)

### Earth Mollweide example

Example global graticule for the **Earth** using the **World Mollweide projection**  
(`ESRI:54009`).

This example shows that the tool can also be used with non-IAU coordinate reference systems supported by GDAL / PROJ.

Command:

```sh
mkgraticule -srs ESRI:54009 \
            -g 30 10 \
            -m 90 30 \
            -e -180 90 180 -90 \
            earth_mollweide_graticule.gpkg
```

![Earth graticule example](docs/earth_graticule_example.png)

## Output fields

### Main graticule layer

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

### Metre grid layer (`-u meters`)

| Field      | Description |
| ---------- | ----------- |
| fid        | feature id |
| x          | easting of a vertical line, in projected metres (NULL for horizontal lines) |
| y          | northing of a horizontal line, in projected metres (NULL for vertical lines) |
| grid_type  | `"major"` / `"minor"` when `--major` is used (otherwise NULL) |

### Companion point layer (`point`)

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

## 3D PLY fitted to an OBJ shape model

Both implementations support these options. For R, install `Rvcg` and run
`Rscript standalone/mkgraticule_planet.R` with the same grid and PLY options.
See the [3D PLY guide](https://mkgraticule-planet.readthedocs.io/en/latest/ply/)
for R setup, examples and backend details.

PLY output ray-casts latitude/longitude samples onto the input mesh. It assumes the mesh is centered on `--ray-orig` / `-rorig` and uses `+X = lon 0`, `+Y = lon 90E`, and `+Z = north`.

The existing grid options are reused:

- `-g xstep ystep`: meridian and parallel spacing in degrees
- `-r xres yres`: longitude sampling for parallels and latitude sampling for meridians
- `-e xmin ymax xmax ymin`: longitude/latitude range to fit

Examples below use the short PLY aliases. Use `--offset-distance` / `-odist` for an absolute outward offset, or `--offset-fraction` / `-ofrac` for an offset relative to the mesh radius; these two offset options are mutually exclusive.

For mesh PLY, Python defaults to `--ray-engine auto`, which tries Embree, then the Rust engine bundled with the Conda package, then `trimesh`/`rtree`. An independently installed Rust executable can be selected with `--ray-engine rust`. Large `trimesh` jobs stop before ray casting because the engine can allocate very large candidate arrays on irregular shape models. Pass `--ray-slow` / `-rslow` to allow that engine on large jobs.

### Python / GDAL (conda)
```sh
mkgraticule -f ply \
            -mesh phobos_shape.obj \
            -g 10 10 \
            -r 1 1 \
            -e 0 90 360 -90 \
            -odist 0.005 \
            phobos_graticule_3d.ply
```

### Python / GDAL (standalone)
```sh
python mkgraticule_planet.py -f ply \
                             -mesh phobos_shape.obj \
                             -g 10 10 \
                             -r 1 1 \
                             -e 0 90 360 -90 \
                             -odist 0.005 \
                             -trad 0.001 \
                             phobos_graticule_3d.ply
```

`--tube-rad` / `-trad` writes a colored tube mesh instead of PLY edge primitives. PLY-specific command-line options are grouped separately in `--help`.

### Phobos MeshLab render example

The image below shows a 30-degree fitted PLY tube graticule rendered in MeshLab on top of [`phobos_g_296m_spc_obj_0000n00000_v004.obj`](https://sbmt.jhuapl.edu/shared-files/files/).

```sh
python standalone/mkgraticule_planet.py \
  -mesh phobos_g_296m_spc_obj_0000n00000_v004.obj \
  -g 30 30 \
  -odist 0.005 \
  -trad 0.02 \
  -tseg 8 \
  -prgb 40,40,40 \
  phobos_latlon_30deg_tube_r002_o005.ply
```

![Phobos fitted 3D PLY graticule rendered in MeshLab](docs/phobos_ply_example.png)

## Acknowledgement

This project was inspired by the GDAL sample script:

https://github.com/OSGeo/gdal/blob/master/swig/python/gdal-utils/osgeo_utils/samples/mkgraticule.py

The R implementation was developed as an `sf`-based companion workflow for the same `mkgraticule_planet` concept.

## AI usage disclosure

Generative AI coding assistants (OpenAI Codex and Anthropic Claude Code) were
used to help write, refactor, test and debug the code in this repository.
The author made the design decisions, reviewed and tested all AI-assisted
changes, and takes full responsibility for the software.

## Citation

If you use this software in your research, please cite:

Hemmi, R. (2026). *mkgraticule_planet*. Zenodo.  
https://doi.org/10.5281/zenodo.18864189

## License

Apache-2.0 License. See [LICENSE](/LICENSE) for details.
