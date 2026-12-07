# v2.0 validation

## SPICE text kernels

Reference tests used SpiceyPy 8.4.0 and CSPICE N0067. All 95 radius
triples in `pck00011.tpc` matched exactly. The other numeric values were
compared at a relative tolerance of `2e-15`. The maximum observed relative
difference over all 528 numeric variables was `1.95e-16`. The published
table contributed 692 verified names and aliases and 539 verified preferred
names. Synthetic cases checked load precedence, typed values, case
sensitivity, body mappings and masking. The local reader rejects
unterminated assignments that CSPICE N0067 accepts at EOF.

| Kernel | Pool variables | String variables | Radius triples |
| --- | ---: | ---: | ---: |
| Generic `pck00011.tpc` | 528 | 0 | 95 |
| Hayabusa2 `ryugu_v10.tpc` | 8 | 1 | 1 |
| Hayabusa2 `hyb2_ryugu_v01.tf` | 6 | 2 | 0 |
| Hayabusa2 `hyb2_v17.tf` | 119 | 46 | 0 |
| Generic `naif0012.tls` | 5 | 0 | 0 |
| Hayabusa2 `hyb2_lidar_v03.ti` | 29 | 16 | 0 |
| Hayabusa2 `hyb2_20230214_v01.tsc` | 10 | 0 | 0 |

Loading the seven files as an ordered set yielded 703 variables, including
96 exact radius triples. The maximum relative difference among the
compared numeric values was `8.39e-16`. The SCLK and LSK retained 29 date
tokens in total.

The LSK test compared its numeric constants and verified that 28 date
tokens were retained. CSPICE converts those tokens to seconds. The test
does not assert equivalence of converted date values. The native and
CSPICE-derived Phobos radii produced equal CRS definitions, feature
attributes and line geometries in GeoPackage and SpatiaLite, plus matching
final Edge and Tube PLY. Separate analytic tests check the sphere, biaxial
and triaxial equations, both latitude conventions and the unit conversion.

## Mesh PLY compatibility

The baseline is v1.4.0 at commit `91e2d8982e3aa4c067ab93186d3658b67f1064ee`.
Both the 1,280-face synthetic sphere and the 196,608-face Ryugu model passed
v1 versus v2, v2 versus Rust and v1 versus Rust comparisons for Edge and
Tube. Sampled coordinates had zero error at the declared PLY coordinate
precision. Connectivity, winding, colour, component count and degenerate
face count matched. The synthetic integration tests also cover open and
shifted geometry, ray misses, offsets, and different thread counts. The
existing whole-body PLY geometry includes coincident polar points. The
Ryugu output retained the baseline's 120 zero-length edges and 96
degenerate tube faces.

An initial Ryugu Tube run found up to 1.4 m of ring-position error even
though Edge coordinates matched. Rust now returns the selected triangle
index. Python reconstructs the intersection with the same plane operation
as the Embree intersector, which preserves the tube frames at coincident
polar samples on these inputs. The original comparison tolerance remained
in force. Rust remains experimental because the test models and conditions
cover a limited portion of possible mesh geometry.

## End-to-end performance

These are medians of three CLI runs in WSL2 on an Intel Core i7-1355U.
Python was 3.13.1, Rust 1.100.1 in release mode, trimesh 4.12.2,
embreex 4.4.0, and NumPy 2.2.1. The Ryugu job used a 45° grid,
6° sampling, 579 rays, batches of 64, and a 0.001 fractional offset.

| Engine | Ryugu Edge (s) | Ryugu Tube (s) |
| --- | ---: | ---: |
| v1 Embree | 1.26 | 1.56 |
| v1 trimesh/rtree | 13.76 | 18.05 |
| v2 Embree | 1.90 | 1.85 |
| v2 trimesh/rtree | 17.72 | 18.52 |
| v2 Rust, 1 thread | 2.15 | 1.86 |
| v2 Rust, 4 threads | 1.75 | 1.80 |

Rust reduced wall time by about 10× versus the v2 trimesh/rtree run on this
Ryugu job. v1 Embree had the shortest wall time on both Ryugu modes.
`auto` still selects Embree first. The results directory records timing
samples, total process-tree peak RSS, output hashes and individual PLY
comparisons. See the [benchmark instructions](https://github.com/ryodohemmi/mkgraticule_planet/tree/main/benchmarks)
for reproduction and the DSK source.

## Distribution

The Python package is noarch. The optional Conda backend recipe builds
a separate `mkgraticule-planet-rust` binary. Wheel and sdist use the same
manifest and third-party notices as Conda. The local build and verification
results do not establish availability in the public feedstock.

The WSL2 Python and R regression suite passed. On native Windows x86-64,
all 78 Python and R regression tests passed, including the
file-lock case for the package, standalone Python, and standalone R.
Windows Rust also matched a trimesh Tube PLY on a synthetic sphere.

The native Windows test used Conda R 4.5.3, sf 1.1.3, GDAL 3.13.3 and
PROJ 9.9.0. The Conda build of KernSmooth failed to load with a MinGW
pseudo-relocation error. sf loads it through classInt. The tests ran with
the official Windows build of KernSmooth 2.23-27 in a temporary
`R_LIBS_USER` ahead of the Conda library.
[Upstream report](https://github.com/conda-forge/r-base-feedstock/issues/428)
and [Windows package](https://cran.r-project.org/bin/windows/contrib/4.5/KernSmooth_2.23-27.zip).

The Rust build and unit test passed on the GitHub Actions macOS 26 ARM64
runner. The packaged release archive and non-Rust functionality on macOS
remain to be verified. Full mission
frame/time calculations are outside text-reader coverage.

The hosted checks passed for commit `3e847d3`. This includes the six
Windows and Ubuntu Python/R matrix jobs, all seven scientific and
distribution jobs, and the Read the Docs build.
[Python and R regression run](https://github.com/ryodohemmi/mkgraticule_planet/actions/runs/47773605790)
and [scientific and distribution run](https://github.com/ryodohemmi/mkgraticule_planet/actions/runs/47773606042).
