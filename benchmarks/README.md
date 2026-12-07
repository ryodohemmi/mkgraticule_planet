# Reproduce validation

Use the Python dependencies from `tests/environment.yml` plus SpiceyPy 8.4.0,
`embreex`, `scipy`, `plyfile` and `psutil`. Build the experimental engine and
place the release binary on PATH.

~~~sh
cargo build --manifest-path rust/Cargo.toml --release --locked --offline
export PATH="$PWD/rust/target/release:$PATH"
export PYTHONPATH="$PWD/src"
python -m unittest discover -s tests/reference -v
python benchmarks/validate_spice.py src/mkgraticule_planet/data/generic_kernels/pck/pck00011.tpc
~~~

Provide the unmodified baseline source separately. The harness exercises
both engines already present in that source, the corresponding v2 engines
and Rust with one or more threads. It compares each final PLY after timing
three full CLI invocations. It samples aggregate process-tree RSS every
10 ms. CLI stage timings include any lazy acceleration structure setup in
the surface calculation and Rust's input and output transfer.

~~~sh
mkdir v1
git archive 91e2d8982e3aa4c067ab93186d3658b67f1064ee | tar -x -C v1
python -c "import trimesh; trimesh.creation.icosphere(subdivisions=3).export('sphere.obj')"
python benchmarks/benchmark_ray_engines.py sphere.obj --baseline-root v1 --output sphere.json --batch 200000
python benchmarks/benchmark_ray_engines.py ryugu.obj --baseline-root v1 --output ryugu.json \
    --grid 45 --res 6 --batch 64 --tube-radius .001
python benchmarks/validate_ply_outputs.py reference.ply candidate.ply
~~~

The Ryugu benchmark used the NAIF/PDS file
[`ryugu_shape_spc_200k_v20200323.bds`](https://naif.jpl.nasa.gov/pub/naif/pds/pds4/hyb2/hyb2_spice/spice_kernels/dsk/ryugu_shape_spc_200k_v20200323.bds).
Extract its first DSK segment with SpiceyPy `dasopr`, `dlabfs`, `dskz02`,
`dskv02`, and `dskp02`. Write OBJ vertices and face indices in original order
with NumPy formats `v %.17g %.17g %.17g` and `f %d %d %d`. Indices are
one-based. See the validation records for checksums.

The PLY comparator uses `plyfile`, reports the precision declared by the
PLY properties and compares vertices in deterministic graticule order.
It checks edge or face indices, winding and attributes, and reports connected
components, duplicate/degenerate geometry, bounds, length or area, and
coordinate errors. A different vertex ordering requires establishing a
correspondence before using this comparator. Default tolerance is
`2e-9 + 5e-7 × model scale` in PLY units, covering decimal serialization and
roughly a few float32 rounding steps at unit scale. Use `--absolute 0 --relative 0`
for comparisons requiring exact equality at the declared PLY precision.
