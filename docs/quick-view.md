# Quick View (`-q`)

Add `-q/--qview` to open a window showing the whole grid right after the output file is written. Close the window to finish the command.

```sh
mkgraticule -q -g 10 10 -srs IAU_2015:30100 moon_graticule.gpkg
```

For GeoPackage and SpatiaLite, the window shows the lines written to the output file (and the companion point layer, if any) in the output CRS with equal axis scaling. When `-m/--major` is used, major lines are drawn darker and thicker than minor lines. It works with both the degree mode and [`-u meters`](metre-grids.md).

## 3D PLY

```sh
mkgraticule -q -mesh shape.obj -g 10 10 -r 1 1 grid.ply
Rscript standalone/mkgraticule_planet.R -q -mesh shape.obj -g 10 10 -r 1 1 grid-r.ply
```

Rotate and zoom the graticule in the saved XYZ coordinate system, with equal axis scaling. Edge and tube PLY previews show only the graticule centerlines. Python also supports Quick View for [kernel-derived ellipsoid PLY](kernels.md) output.

If the plotting dependency or an interactive display is unavailable, the command prints a warning and keeps the saved PLY file. `--dry-run` skips Quick View.

## Python

- Requires [matplotlib](https://matplotlib.org/), which is an optional dependency and is not installed with the conda package:

    ```sh
    conda install -c conda-forge matplotlib
    ```

    or, for a source checkout, `pip install -e .[quickview]`.

- The output file is written before the window opens. If matplotlib is missing, or only a non-interactive backend (for example `Agg`) is available, a warning is printed and the command still finishes successfully with the file written.
- The command exits when the window is closed.
- Rotating or zooming a very dense PLY grid can be slow because Matplotlib redraws all centerlines.

## R

- For 2D output, uses base graphics and opens a window on Windows (`windows()`), macOS (`quartz()`) and X11 (`x11()`).
- For PLY, install the optional [`rgl`](https://dmurdoch.github.io/rgl/) package with `install.packages("rgl")`. The 3D window requires an [interactive OpenGL device](https://dmurdoch.github.io/rgl/reference/rgl.init.html).
- If the window cannot be opened, a warning is printed and the output file is kept.
