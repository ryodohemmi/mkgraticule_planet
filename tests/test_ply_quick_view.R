options(rgl.useNULL = TRUE)
if (!requireNamespace("rgl", quietly = TRUE)) {
  if (Sys.getenv("MKGRATICULE_REQUIRE_PLY") == "1") stop("CI requires rgl for PLY Quick View tests.")
  quit(status = 77L)
}

script <- new.env()
code <- parse("standalone/mkgraticule_planet.R")
eval(head(code, -1L), envir = script) # Load the functions without the final main() call.

device <- rgl::open3d(useNULL = TRUE)
points <- rbind(c(0, 0, 0), c(1, 0, 0), c(1, 1, 0), NA_real_, c(2, 2, 1), c(3, 2, 2))
script$plot_ply_centerlines("grid.ply", list(points = points, polylines = list(1:3, 5:6)))

shapes <- rgl::ids3d(type = "shapes")
line <- shapes$id[shapes$type == "linestrip"]
stopifnot(length(line) == 1L)
vertices <- rgl::rgl.attrib(line, "vertices")
stopifnot(identical(which(!is.finite(vertices[, 1])), c(4L, 7L)),
          isTRUE(all.equal(unname(vertices[c(1:3, 5:6), ]), points[c(1:3, 5:6), ])),
          identical(unname(rgl::par3d("scale")), rep(1, 3)))
rgl::close3d(device)
