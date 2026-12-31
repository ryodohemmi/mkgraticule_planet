# 3D PLY fitted to an OBJ shape model

PLY output ray-casts latitude/longitude samples onto the input mesh. It assumes the mesh is centered on `--ray-orig` / `-rorig` and uses `+X = lon 0`, `+Y = lon 90E`, and `+Z = north`.

Both Python and R support fitted edge and tube PLY output, with the same CLI
options and defaults. R uses the native Rvcg/VCGLIB ray intersector; it does not
call Python. Rvcg is only required when generating PLY, not for 2D output or a
PLY dry run. Input mesh formats are those supported by `Rvcg::vcgImport()`.

The [fresh R environment command](installation.md#option-2-use-standalone-scripts-directly)
includes Rvcg. To add it to an existing environment:

```sh
conda install -c conda-forge r-rvcg
Rscript standalone/mkgraticule_planet.R -mesh shape.obj -g 10 10 -r 1 1 output.ply
```

Alternatively install Rvcg from R with `install.packages("Rvcg")`. Use this on
Apple Silicon, where conda-forge has no `r-rvcg` package.

The existing grid options are reused:

- `-g xstep ystep`: meridian and parallel spacing in degrees
- `-r xres yres`: longitude sampling for parallels and latitude sampling for meridians
- `-e xmin ymax xmax ymin`: longitude/latitude range to fit

Examples below use the short PLY aliases. Use `--offset-distance` / `-odist` for an absolute outward offset, or `--offset-fraction` / `-ofrac` for an offset relative to the mesh radius; these two offset options are mutually exclusive.

For mesh PLY, Python defaults to `--ray-engine auto`, which tries Embree, then the Rust engine bundled with the Conda package, then `trimesh`/`rtree`. An independently installed Rust executable can be selected with `--ray-engine rust`. Large `trimesh` jobs stop before ray casting because the engine can allocate very large candidate arrays on irregular shape models. Pass `--ray-slow` / `-rslow` to allow that engine on large jobs.

!!! note
    `-u meters` is not available for PLY output. Use [`-q/--qview`](quick-view.md) to preview the centerlines in 3D after saving.

=== "Python / GDAL (conda)"

    ```sh
    mkgraticule -f ply \
                -mesh phobos_shape.obj \
                -g 10 10 \
                -r 1 1 \
                -e 0 90 360 -90 \
                -odist 0.005 \
                phobos_graticule_3d.ply
    ```

=== "Python / GDAL (standalone)"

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

=== "R / Rvcg (standalone)"

    ```sh
    Rscript standalone/mkgraticule_planet.R -f ply \
                -mesh phobos_shape.obj \
                -g 10 10 -r 1 1 -e 0 90 360 -90 \
                -odist 0.005 -trad 0.001 \
                phobos_graticule_3d.ply
    ```

R always uses the Rvcg accelerator; `--ray-slow` is accepted for command-line
compatibility but has no effect in R. Geometry and ray-hit decisions can differ
slightly between backends, particularly at mesh edges and tangencies.

`--tube-rad` / `-trad` writes a colored tube mesh instead of PLY edge primitives. PLY-specific command-line options are grouped separately in `--help`.

## Phobos MeshLab render example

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

![Phobos fitted 3D PLY graticule rendered in MeshLab](phobos_ply_example.png)
