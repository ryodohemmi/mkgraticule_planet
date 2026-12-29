# Development and tests

Create a conda environment with the same dependencies as GitHub Actions:

```sh
conda env create -f tests/environment.yml
conda activate mkgraticule-tests
python -m pip install --no-deps --no-build-isolation -e .
python -m unittest discover -s tests -v
```

The suite runs the package CLI, standalone Python script and standalone R script
against small temporary datasets. It checks GeoPackage/SpatiaLite output,
CRS and labels, shared defaults, major/minor classification, endpoint de-duplication, polar point
layers, enclosing raster grids (including rotated and projected rasters),
metre grids, saved counts, metadata opt-in, dry runs and preservation of
existing output on failure. Both 2D formats require an explicit nonblank CRS,
including dry runs and format overrides; missing CRS tests check that no output
directories are created and existing output is preserved. PLY tests run without
`-srs`. Python tests also cover partial write/replacement
failures, projection skips and standalone source parity. Shared Python/R PLY tests
check edge/tube output, sampled surface points, offsets, batches and invalid options.
Headless Quick View tests verify that `-q` preserves PLY output and skips the
preview on dry runs and failed writes. The Python API test also checks that the
preview receives the centerline geometry after the final PLY file is in place.
Matplotlib and R `rgl` tests render centerlines of different lengths without a GUI.
The R test checks that the scene records separate line segments at equal XYZ scale.
R tests also simulate partial-write and replacement failures to verify that the
original file survives and staging directories are removed.
Custom PROJ, WKT1/WKT2 strings and WKT/PRJ files are checked for CRS and coordinate
accuracy. On Windows, a real file lock verifies output preservation and the retry
message for all three CLIs; this platform-specific test is skipped on Linux.
Shared tests compare all three CRS aliases, reject missing CRS values without
tracebacks, and exercise both `-skipf` and `--skipfailures` with and without `-p`.

R tests are skipped if `Rscript` is unavailable. To use R from a different conda
environment, set `MKGRATICULE_R_COMMAND` to a JSON array of command arguments:

```sh
export MKGRATICULE_R_COMMAND='["conda", "run", "--no-capture-output", "-n", "rsf", "Rscript"]'
python -m unittest discover -s tests -v
```

GitHub Actions runs the full suite on Linux and Windows on pushes to `main` and pull requests,
with Python 3.11, 3.12 and 3.13 and R in conda-forge environments (six combinations).
The workflow matrix selects the Python versions; the environment file sets only
the minimum version for local test environments.
CI requires R tests and sets
`MKGRATICULE_REQUIRE_PLY=1` to fail if Python PLY dependencies, Rvcg or `rgl` are unavailable, and checks
the installed command entry points. The suite
does not exercise interactive Quick View windows or every OS/GDAL combination.

On Windows, conda-forge KernSmooth build `2.23_27-r45h7b60e98_0` could
fail to load as sf loads classInt and KernSmooth, depending on where
Windows loads the DLLs. The rebuilt build `_1` fixes this, so CI no longer
loads KernSmooth from a CRAN snapshot. CI logs the selected KernSmooth path.
To discard a cached CI environment, change the date in
`cache-environment-key` in `.github/workflows/tests.yml`.
[Upstream issue](https://github.com/conda-forge/r-base-feedstock/issues/428),
[rebuild](https://github.com/conda-forge/r-kernsmooth-feedstock/pull/26).

### Weekly dependency compatibility checks

The same six configurations run every Monday at 03:17 UTC (12:17 JST) on the
default branch. Scheduled runs use `tests/environment-compatibility.yml` and
resolve dependencies afresh from conda-forge with the cache disabled. This
environment treats PROJ 9.9.0, R 4.5.3, and sf 1.1.3 as minimum versions.
These minimums prevent the solver from selecting an older stack that lacks
the tested IAU CRS support.

Push and pull request runs use `tests/environment.yml`, pin those three
versions, and retain the environment cache. To run the weekly compatibility
check manually, open **Actions > Tests > Run workflow** and enable
**fresh_environment**. A manual run with the option unchecked uses the
pinned environment and cache.

Every run logs the Python, Python-linked GDAL/PROJ, R and sf versions, sf's
external library versions, and the complete conda package list before testing.
This checks compatibility with versions the solver can install together for
each OS/Python combination. It does not guarantee testing the newest upstream
major release: conda-forge availability and other dependencies can constrain
the selected versions. Test failures still require investigation and fixes;
the workflow does not update users' environments or publish releases.

Scheduled checks become active when the workflow is merged into the default
branch; no additional secrets or external services are required. For failure
emails, check your GitHub **Settings > Notifications > System > Actions** settings,
enable **Email**, and optionally select **Only notify for failed workflows**.
See [GitHub's Actions notification settings](https://docs.github.com/en/subscriptions-and-notifications/how-tos/managing-github-actions-notifications).
Scheduled-workflow notifications go to the user who last changed the cron
schedule, subject to their notification settings.

GitHub may delay scheduled runs. In public repositories it also automatically
disables schedules after 60 days without repository activity. If disabled, open
the **Tests** workflow in **Actions** and re-enable it. Do not rely on manual runs
alone as a guarantee against this inactivity rule. See
[GitHub's schedule documentation](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule).


Generate the standalone Python script after package changes with
`python scripts/build_standalone.py`. Use `--check` to check parity.

The scientific and distribution workflow exercises the core kernel tests,
CSPICE comparison, Rust unit tests, end-to-end reference tests and package
installation. The original workflow retains the Python/R integration matrix.
See [validation](v2-validation.md) for reproduction.

Build and test the platform-specific Conda package with its bundled Rust backend
using the conda-forge build settings.

```sh
conda install -c conda-forge conda-build conda-forge-pinning
conda-build conda -m "$CONDA_PREFIX/conda_build_config.yaml" --no-anaconda-upload -c conda-forge
```

The Conda package CI jobs build and test it on Linux,
Windows, Apple Silicon and Intel macOS. The package tests run the bundled
executable by its installed path and generate a Rust-backed PLY.
Use `conda build rust/recipe` to build the standalone backend for existing
installations.

When updating the conda-forge feedstock for a release, use the platform-specific
recipe and replace the local source path with the release archive URL and its
SHA-256. Configure the intended target platforms and rerender the feedstock.
If the feedstock cross-compiles Apple Silicon builds, configure its build
platform mapping and use the native Apple Silicon CI job to exercise the
installed package. [Conda-forge cross-compilation guide](https://conda-forge.org/docs/how-to/advanced/cross-compilation/).
