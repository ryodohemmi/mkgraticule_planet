# Rust design for OBJ-to-PLY generation

The Python optimization already reduces the dense Phobos tube case from 46.22 s to 10.22 s. On the 1,310,720-face synthetic OBJ, mesh loading takes 1.85 s of the 3.32 s edge run. Tube output on the same mesh takes 8.77 s, including 1.87 s for loading and 3.26 s for ASCII serialization and writing. The measurements support testing the Python tube frame calculation and the OBJ fast path separately.

Each reported value is the median of three WSL runs. Output took place on ext4 under `/tmp`, with eight Rust threads. The first observations can include lazy imports and cache warm-up. The ASCII output interval includes both formatting and file writing. The two costs were measured together.

## Proposed interface

- Keep argument parsing, validation, engine selection, output planning and metadata in Python. A Rust subprocess using the standard library reads supported OBJ inputs. Python uses the existing mesh loader for other formats and for OBJ features the Rust parser explicitly reports as unsupported. Syntax and I/O errors propagate to the CLI.
- Start with OBJ vertices and triangular faces. Test relative indices, triangulation, merged vertices and multi-object handling against trimesh before enabling each feature. Preserve the processed vertex and face order and winding used for normals and nearest-hit tie breaking.
- Send validated options and a staging path to the Rust process. Rust returns mesh, hit and output counts through a framed reply. Python generates the existing metadata comments and sends them in a second message. Include the cost of framing, validation and the round trip in measurements. Rust writes the header and ASCII geometry to the staged file. Python replaces the destination after successful completion, then opens Quick View when requested.
- The header needs final element counts before the first geometry row. Buffering geometry uses memory proportional to vertex and face counts and may retain the mesh and preview arrays at the same time. Compare peak resident memory with a counting pass followed by streaming output, or with an on-disk body spool followed by assembly of the staged file. A second pass adds computation and a spool adds I/O.
- With Quick View enabled, Rust returns the ordered centerlines separately using a versioned binary response with XYZ coordinates and line offsets. Python supplies those arrays to the existing viewer, including line breaks and closures. Without Quick View, the response contains only the summary.
- Keep Rust dependency-free and retain offline compilation. Add an OBJ worker mode alongside the current ray protocol so existing engine selection and fallback remain available.

## Numerical compatibility

Reconstruct hits with the same plane-line intersection as trimesh, including its normalized direction, face-normal convention, validity threshold and arithmetic order. Test pole samples, repeated endpoints, open meshes, offsets and tube frames. Preserve vertex and face order, cap winding, colours, metadata and ASCII precision. Use byte equality within each platform as the initial acceptance criterion with timestamps fixed. Any later tolerance would require a separate decision and explicit coordinate and topology criteria.

## Expected impact

The estimates below hold the intersection and geometry costs at their measured levels. The dense Phobos tube spends 4.56 s in tube geometry, about 45% of total runtime. On the 1.31M-face case, reconstructing intersections with `planes_lines` costs about 0.33 s. Moving those operations to Rust could reduce either cost. The figures also exclude new overhead from metadata communication and buffering or making a second pass for PLY output.

| Case | Optimized Python | Illustrative Rust target | Assumption |
| --- | ---: | ---: | --- |
| Synthetic 1.31M faces, edge | 3.32 s | about 2.2 s | Halve OBJ load time and eliminate about 0.2 s of mesh transfer |
| Synthetic 1.31M faces, tube | 8.77 s | about 6.0 s | Halve OBJ load and ASCII output time and eliminate about 0.2 s of mesh transfer |
| Phobos, 0.05° sampling, tube | 10.22 s | about 7.6 s | Halve ASCII output time |

## Measurements before implementation

1. Prototype tube frame transport in Rust. Time the point-by-point loop on Phobos and the larger case, and compare complete tube PLY bytes, including pole transitions and caps. Use the result to compare a smaller change, speeding up frame transport in Python or moving only that stage to Rust, with a full port.
2. Check Rust ASCII formatting byte-for-byte against Python's `%.9f`, including halfway values, `-0.000000000` and large coordinates. Measure formatting and file writing separately.
3. Prototype OBJ loading on real shape models. Compare elapsed time, peak memory and the processed vertex and face arrays with trimesh, including vertex welding, face order and winding.
4. Prototype the `planes_lines` reconstruction in Rust. Test bitwise equality for points and validity masks with the same operation order and FMA contraction disabled. Include near-parallel rays and polar samples.

Measure metadata communication, staging and the optional Quick View response end to end before using the estimates to decide whether to port the full pipeline.
