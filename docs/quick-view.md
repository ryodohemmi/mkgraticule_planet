# Quick View (`-q`)

Add `-q/--qview` to open a window showing the whole grid right after the output file is written. Close the window to finish the command.

## 2D GeoPackage, SpatiaLite and GeoParquet

```sh
mkgraticule -q -g 10 10 -srs IAU_2015:30100 moon_graticule.gpkg
```

For GeoParquet, Quick View uses the temporary layers that feed the combined file. For GeoPackage and SpatiaLite, the window shows the lines written to the output file (and the companion point layer, if any) in the output CRS with equal axis scaling. When `-m/--major` is used, major lines are drawn darker and thicker than minor lines. It works with both the degree mode and [`-u meters`](metre-grids.md).

![2D Quick View of the Moon graticule in longitude and latitude](quick-view-2d.png)

## 3D PLY

```sh
mkgraticule -q shape-grid.ply -mesh phobos.obj --ray-engine rust
Rscript standalone/mkgraticule_planet.R -q -mesh shape.obj -g 10 10 -r 1 1 grid-r.ply
```

Rotate and zoom the graticule in the saved XYZ coordinate system, with equal axis scaling. Edge and tube PLY previews show only the graticule centerlines. Python also supports Quick View for [kernel-derived ellipsoid PLY](kernels.md) output.

![3D Quick View of the graticule centerlines fitted to the Phobos shape model](quick-view-3d.png)

If the plotting dependency or an interactive display is unavailable, the command prints a warning and keeps the saved PLY file. `--dry-run` skips Quick View.

## Python

- The Conda package includes [Matplotlib](https://matplotlib.org/) starting with v2.1.1. Quick View requires an interactive display.
- For older Conda builds or the standalone Python script in a Conda environment, add Matplotlib to the same environment:

    ```sh
    conda install -c conda-forge matplotlib-base
    ```

- For a source checkout installed with pip, use `pip install -e ".[quickview]"`.

- The output file is written before the window opens. If matplotlib is missing, or only a non-interactive backend (for example `Agg`) is available, a warning is printed and the command still finishes successfully with the file written.
- The command exits when the window is closed.
- Rotating or zooming a very dense PLY grid can be slow because Matplotlib redraws all centerlines.

## R

- For 2D output, uses base graphics and opens a window on Windows (`windows()`), macOS (`quartz()`) and X11 (`x11()`).
- For PLY, uses the [`rgl`](https://dmurdoch.github.io/rgl/) package, which the [fresh R environment command](installation.md#option-2-use-standalone-scripts-directly) includes. In an existing environment, run `conda install -c conda-forge r-rgl` or `install.packages("rgl")`. The 3D window requires an [interactive OpenGL device](https://dmurdoch.github.io/rgl/reference/rgl.init.html).
- If the window cannot be opened, a warning is printed and the output file is kept.
