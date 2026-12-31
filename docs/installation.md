# Installation

## Python implementation

### Option 1: conda install (recommended)

```sh
conda install -c conda-forge mkgraticule-planet
```

When conda selects v2.4.0 build 1 or later, it also installs PyArrow 21 or
later for [GeoParquet output](#geoparquet-output).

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

!!! note
    GDAL does not provide pre-built wheels on PyPI, so `pip install` cannot resolve the GDAL dependency reliably. Installing via conda is recommended.

The Conda package includes the Rust and `trimesh`/`rtree` engines for Python mesh PLY. Install `embreex` with pip in the same environment to make Embree available to `--ray-engine auto`.

Starting with v2.1.1, the Conda package includes Matplotlib for [Quick View](quick-view.md) (`-q/--qview`). The viewer requires an interactive display.

### Option 2: Use standalone scripts directly

The [`standalone/`](https://github.com/ryodohemmi/mkgraticule_planet/tree/main/standalone) directory contains self-contained single-file scripts for both Python and R. No package installation is required beyond the runtime libraries -- just download or clone and run.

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
conda create -n myenv -c conda-forge gdal "proj>=9.8.0" trimesh rtree
conda activate myenv

# R
conda create -n rsf -c conda-forge r-base r-sf r-rsqlite r-dbi "proj>=9.8.0" "r-arrow>=21" r-jsonlite r-rvcg r-rgl
conda activate rsf
```

The R command covers 2D output, GeoParquet, PLY and Quick View. On Apple Silicon,
conda-forge has no `r-rvcg` package. Omit it there and run
`install.packages("Rvcg")` in R if you need PLY output.

An equivalent environment file for Python PLY workflows is available at [`docs/setup/phobos-latlon-grid.yml`](https://github.com/ryodohemmi/mkgraticule_planet/blob/main/docs/setup/phobos-latlon-grid.yml):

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

### Option 3: Install from source (for development)

```sh
git clone https://github.com/ryodohemmi/mkgraticule_planet.git
cd mkgraticule_planet
conda create -n myenv -c conda-forge gdal "proj>=9.8.0" trimesh rtree
conda activate myenv
pip install -e .
```

For a compact summary of conda download size and post-install environment size for both implementations, see [Conda environment size](setup/conda-env-size-summary-2026-03-17.md).

## PROJ version for Equidistant Cylindrical grids

Degree grids in an Equidistant Cylindrical CRS (EPSG method 1028) on a
non-spherical ellipsoid require PROJ 9.8.0 or newer in both Python and R.
Examples are `IAU_2015:49911`, `49912`, `49916`, `49917`, `39911`, `39916` and
`EPSG:4087`. The same applies to PROJ strings, WKT and raster CRSs that use this
method. Earlier PROJ versions use spherical formulas and can misplace
coordinates by up to about 25 km on Earth and Mars, and by thousands of
kilometres on Jupiter and Saturn, so v2.4.1 and later stop with an error.
CRSs on a sphere, such as `IAU_2015:49910`, and `-u meters` grids work with
earlier versions.

The Conda package requires PROJ 9.8.0 or newer from v2.4.1. In an older
environment, `conda update mkgraticule-planet` alone may stay at v2.4.0 build 0,
which does not check the PROJ version. Check with
`conda list "mkgraticule-planet|proj"`. If either version is too old, create a new
environment as shown above, or request the version explicitly:

```sh
conda install -c conda-forge "mkgraticule-planet>=2.4.1"
```

For the standalone scripts, request PROJ in their environment. `conda update`
without a version can leave the old PROJ in place.

```sh
# Python
conda install -c conda-forge gdal "proj>=9.8.0"

# R
conda install -c conda-forge r-sf "proj>=9.8.0"
```

## GeoParquet output

The conda-forge package supports [single-file GeoParquet](usage.md#single-file-geoparquet)
out of the box from v2.4.0 build 1.

In an existing environment, conda may keep build 0 without PyArrow when
older packages such as GDAL are installed. Check with `conda list pyarrow`.
If PyArrow is missing, create a new environment as shown above, or update
both packages with `conda update -c conda-forge mkgraticule-planet gdal`.

- **Standalone Python or pip installation** — Install PyArrow with `conda install -c conda-forge "pyarrow>=21"` or `python -m pip install "pyarrow>=21"`. When installing from source, `python -m pip install ".[geoparquet]"` includes PyArrow.
- **R** — `conda install -c conda-forge "r-arrow>=21" r-jsonlite` or `install.packages(c("arrow", "jsonlite"))` in R. Use Arrow 21 or newer with Parquet and Zstandard support.

## R PLY output

The standalone R script supports PLY output using Rvcg, without a Python runtime.
PLY Quick View also needs rgl. The [fresh environment command](#option-2-use-standalone-scripts-directly)
includes both. To add them to an existing R environment:

```sh
conda install -c conda-forge r-rvcg r-rgl
```

Or run `install.packages(c("Rvcg", "rgl"))` in R, for example on Apple Silicon. Rvcg is optional for 2D GIS output and is
not loaded during `--dry-run`. See [3D PLY](ply.md) for examples.

## Experimental Rust engine (v2.0)

Conda builds starting with v2.1.0 bundle the Rust backend on Linux x86-64
(`linux-64`, including x86-64 WSL), Windows x86-64 (`win-64`), macOS Intel
(`osx-64`), and macOS Apple Silicon (`osx-arm64`). Use the commands below to
install v2.1.1 and select Rust for mesh-based PLY output.

```sh
conda install -c conda-forge mkgraticule-planet=2.1.1
mkgraticule shape-grid.ply -mesh phobos.obj --ray-engine rust
```

On other Conda platforms such as `linux-aarch64`, an unpinned install can
still select v2.0.1. Follow the [source build](#source-builds) instructions
to enable Rust on those platforms.

### v2.0.1 on Linux x86-64

For the published v2.0.1 Conda package, install the separate Rust release
package into the same environment on Linux x86-64 (including WSL). It provides
`mkgraticule-ray`, the executable used by the Rust backend.

```sh
conda install "https://github.com/ryodohemmi/mkgraticule_planet/releases/download/v2.0.1/mkgraticule-planet-rust-2.0.1-h9bf148f_0.conda"
mkgraticule-ray --version
```

### Source builds

For a source build, run this command from the repository root with Cargo available.

```sh
cargo install --locked --offline --path rust
```

Add Cargo's binary directory to `PATH` if needed and run `mkgraticule-ray --version`.
Use `--ray-engine rust` to select the backend for mesh PLY output. See
[validation](v2-validation.md) for the build and test environments.
