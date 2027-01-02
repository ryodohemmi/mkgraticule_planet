#!/usr/bin/env Rscript

suppressPackageStartupMessages({
  library(sf)
  library(DBI)
  library(RSQLite)
})

VERSION <- "2.6.0"
args <- commandArgs(trailingOnly = TRUE)

usage <- function(status = 0) {
  cat(paste0(
    "mkgraticule_planet.R\n",
    "Create planetary-scale graticules with multi-format labels for any GDAL/PROJ-supported CRS\n",
    "— exported as GeoPackage, SpatiaLite, GeoParquet, or fitted 3D PLY.\n\n",
    "Repository: https://github.com/ryodohemmi/mkgraticule_planet\n",
    "Citation:   Hemmi, R. (2026). mkgraticule_planet. Zenodo.\n",
    "            https://doi.org/10.5281/zenodo.18864189\n\n",
    "Usage:\n",
    "  Rscript mkgraticule_planet.R \\\n",
    "    -srs IAU_2015:30135 \\\n",
    "    -e -180 -80 180 -88 \\\n",
    "    -g 30 2 \\\n",
    "    -r 0.5 0.1 \\\n",
    "    moon_south_graticule.gpkg\n\n",
    "Arguments:\n",
    "  outfile\n",
    "      Set the output filename\n",
    "      Without an extension, the selected format supplies one (default .gpkg).\n",
    "  -f, --format FORMAT\n",
    "      Output format: 'gpkg', 'spatialite', 'geoparquet' (arrow >= 21 and jsonlite), or 'ply' (Rvcg).\n",
    "      Auto-detected from outfile extension if omitted:\n",
    "        .gpkg -> gpkg, .sqlite -> spatialite, .parquet -> geoparquet, .ply -> ply.\n",
    "      Defaults to gpkg if extension is ambiguous.\n",
    "Options:\n",
    "  -h, --help\n",
    "      Show this help message and exit.\n",
    "  -v, --version\n",
    "      Show version and exit.\n",
    "  -dry, --dry-run\n",
    "      Validate and show the generation plan without writing files or asking for confirmation.\n",
    "  -meta, --metadata\n",
    "      Record generation settings in a SQLite table, Parquet metadata or PLY comments.\n",
    "  -s, -srs, --srs SRS\n",
    "      Set target spatial reference (IAU/EPSG code, PROJ/WKT string, or .wkt/.prj file).\n",
    "      Required for 2D output unless using --raster or --vector.\n",
    "      A warning appears if QGIS can ignore a part of the CRS, such as +R_A, +over or +pm in a PROJ string.\n",
    "      See https://spatialreference.org/\n",
    "  -raster, --raster PATH\n",
    "      Use a raster's CRS and round its bounds outward to the grid. Exclusive with -srs and -e.\n",
    "  -vector, --vector PATH\n",
    "      Use a vector layer's CRS and round its bounding box outward to the grid.\n",
    "  -layer, --vector-layer NAME\n",
    "      Input layer for --vector (required for multiple layers). Use --layer for output.\n",
    "  -fid, --fid ID\n",
    "      Use only the feature with this OGR FID in the selected --vector layer.\n",
    "  -rtol, --raster-tolerance FRACTION\n",
    "      With --raster, keep a bound on a grid line it passes by at most this fraction of\n",
    "      the grid spacing and half a pixel (0 to 1, default: 0.001).\n",
    "      Use 0 to allow only for numerical rounding and projection errors.\n",
    "  -e, --extent ulx uly lrx lry\n",
    "      Set a spatial extent of the output file\n",
    "      Maps to: lon-min lat-max lon-max lat-min\n",
    "      Use planetocentric latitudes for a planetocentric grid and geodetic latitudes for a planetographic grid.\n",
    "      Requires ulx < lrx and uly > lry.\n",
    "      Default: -180 90 180 -90 (global)\n",
    "      With -u meters, specify projected metres or use --raster or --vector.\n",
    "      Legacy aliases: --lon-min --lat-max --lon-max --lat-min\n",
    "  -g, --grid xstep ystep\n",
    "      Set grid size [xstep ystep] in degrees (default: 5 5)\n",
    "      With -u meters, the value is in meters and the default is 5000 5000.\n",
    "      xstep = meridian interval, ystep = parallel interval\n",
    "      Legacy aliases: --meridian-step --parallel-step\n",
    "  -r, --res xres yres\n",
    "      Set resolution to polygonize grids [xres yres] in degrees (default: 0.1 0.1)\n",
    "      xres = longitude sampling for parallels\n",
    "      yres = latitude sampling for meridians\n",
    "      With -u meters, the value is in meters and the default is 100 100.\n",
    "      Recommended range: 0.1 (10 with -u meters) <= res <= step/2.\n",
    "      Below the lower bound, or if the estimated output exceeds 100 MB,\n",
    "      the estimated size is shown and a yes/no confirmation is asked.\n",
    "      Legacy aliases: --vertex-step-lon --vertex-step-lat\n",
    "  -m, --major xmajor ymajor\n",
    "      Major graticule interval [xmajor ymajor] in degrees (in meters with -u meters).\n",
    "      If set, grid_type will be 'major' or 'minor'.\n",
    "      If omitted, grid_type is NULL.\n",
    "  -u, --units UNITS\n",
    "      Unit of -g/-r/-m/-e: 'degrees' (default) or 'meters'.\n",
    "      'meters' generates an easting/northing grid directly in the projected CRS\n",
    "      (no reprojection) and requires a projected CRS in meters and -e.\n",
    "  -y, --yes\n",
    "      Answer yes to the output-size confirmation (needed when stdin is not a terminal).\n",
    "  -q, --qview\n",
    "      Quick View: after writing the output, open a window showing the whole grid\n",
    "      (3D centerlines for PLY require rgl; close the window to finish).\n",
    "  -skipf, --skipfailures\n",
    "      Skip features that fail reprojection.\n",
    "  -p, --partial-reprojection\n",
    "      Allow partial reprojection near projection-domain limits.\n",
    "  -nde, --no-duplicate-endpoint\n",
    "      Drop the duplicate endpoint meridian when the longitude span is ~360 degrees\n",
    "      (e.g., keep -180 and drop 180, or keep 0 and drop 360).\n",
    "  -l, --layer NAME\n",
    "      Set output layer name explicitly.\n",
    "      If not set, defaults to 'grid' (points layer: 'point').\n",
    "  -lo, --lat-orig VALUE\n",
    "      Overwrite latitude of origin / false origin / natural origin in the target projected CRS (degrees).\n",
    "      On ellipsoids, PROJ uses geodetic (planetographic) latitude here, even for planetocentric grids.\n",
    "      Use with a CRS code or WKT. Not allowed with a PROJ string or a file that contains one: set +lat_0 there instead.\n",
    "      The output CRS becomes a custom CRS without the original code.\n",
    "      If the CRS cannot use the value, the error shows the allowed values.\n",
    "  -ls, --lat-sp VALUE\n",
    "      Overwrite standard parallel in the target projected CRS.\n",
    "      For 2SP projections, this overwrites the 1st standard parallel (degrees).\n",
    "      On ellipsoids, PROJ uses geodetic (planetographic) latitude here, even for planetocentric grids.\n",
    "      Not allowed with a PROJ string: set +lat_ts or +lat_1 in the string instead.\n",
    "  -ls2, --lat-sp2 VALUE\n",
    "      Overwrite the 2nd standard parallel in the target projected CRS (degrees).\n",
    "      On ellipsoids, PROJ uses geodetic (planetographic) latitude here, even for planetocentric grids.\n",
    "      Not allowed with a PROJ string: set +lat_2 in the string instead.\n",
    "PLY options (requires Rvcg only when generating PLY):\n",
    "  -mesh, --input-mesh FILE       Input OBJ/mesh shape model (required for PLY).\n",
    "  -rorig, --ray-orig X Y Z       Ray origin (default: 0 0 0).\n",
    "  -rscale, --ray-scale VALUE     Ray start distance / mesh radius (default: 3).\n",
    "  -odist, --offset-distance VAL  Outward offset (default: 0).\n",
    "  -ofrac, --offset-fraction VAL  Offset / mesh radius (default: 0; exclusive with -odist).\n",
    "  -rbatch, --ray-batch N         Ray batch size (default: 200000).\n",
    "  -rslow, --ray-slow             Compatibility flag; Rvcg always uses its native accelerator.\n",
    "  -prgb, --ply-rgb R,G,B         Colour (default: 255,255,255).\n",
    "  -trad, --tube-rad VALUE        Tube radius; 0 writes edges (default: 0).\n",
    "  -tseg, --tube-seg N            Tube radial segments (default: 8).\n"
  ))
  quit(status = status)
}

show_version <- function() {
  cat(sprintf("%s\n", VERSION))
  quit(status = 0)
}

expect_n_values <- function(args, i, n, key) {
  if (i + n > length(args)) {
    stop(sprintf("Missing value(s) for %s", key))
  }
  args[(i + 1):(i + n)]
}

parse_args <- function(args) {
  if (length(args) == 0) usage(1)

  res <- list()
  i <- 1

  while (i <= length(args)) {
    key <- args[i]

    if (key %in% c("-h", "--help")) {
      usage(0)
    }

    if (key %in% c("-v", "--version")) {
      show_version()
    }

    flags <- c("-dry" = "dry-run", "--dry-run" = "dry-run",
               "-meta" = "metadata", "--metadata" = "metadata",
               "-skipf" = "skipfailures", "--skipfailures" = "skipfailures",
               "-p" = "partial-reprojection", "--partial-reprojection" = "partial-reprojection",
               "-rslow" = "ray-slow", "--ray-slow" = "ray-slow", "--allow-slow-raycast" = "ray-slow")
    if (key %in% names(flags)) {
      res[[flags[[key]]]] <- TRUE
      i <- i + 1
      next
    }
    ply_options <- c("-mesh" = "input-mesh", "--input-mesh" = "input-mesh", "--mesh" = "input-mesh",
                     "-rorig" = "origin", "--ray-orig" = "origin", "--origin" = "origin",
                     "-rscale" = "far-scale", "--ray-scale" = "far-scale", "--far-scale" = "far-scale",
                     "-odist" = "offset-distance", "--offset-distance" = "offset-distance",
                     "-ofrac" = "offset-fraction", "-ofract" = "offset-fraction", "--offset-fraction" = "offset-fraction",
                     "-rbatch" = "batch-size", "--ray-batch" = "batch-size", "--batch-size" = "batch-size",
                     "-prgb" = "color", "--ply-rgb" = "color", "--color" = "color",
                     "-trad" = "tube-radius", "--tube-rad" = "tube-radius", "--tube-radius" = "tube-radius",
                     "-tseg" = "tube-segments", "--tube-seg" = "tube-segments", "--tube-segments" = "tube-segments")
    if (key %in% names(ply_options)) {
      name <- ply_options[[key]]
      n <- if (name == "origin") 3L else 1L
      res[[name]] <- expect_n_values(args, i, n, key)
      i <- i + n + 1L
      next
    }

    if (key %in% c("-e", "--extent")) {
      vals <- expect_n_values(args, i, 4, key)
      ulx <- suppressWarnings(as.numeric(vals[1]))
      uly <- suppressWarnings(as.numeric(vals[2]))
      lrx <- suppressWarnings(as.numeric(vals[3]))
      lry <- suppressWarnings(as.numeric(vals[4]))
      if (is.na(ulx) || is.na(uly) || is.na(lrx) || is.na(lry)) {
        stop("Extent values must be numeric: ulx uly lrx lry")
      }
      if (ulx >= lrx) {
        stop(sprintf("extent requires ulx < lrx (got ulx=%s, lrx=%s).", ulx, lrx))
      }
      if (uly <= lry) {
        stop(sprintf("extent requires uly > lry (got uly=%s, lry=%s).", uly, lry))
      }
      res[["lon-min"]] <- vals[1]
      res[["lat-max"]] <- vals[2]
      res[["lon-max"]] <- vals[3]
      res[["lat-min"]] <- vals[4]
      i <- i + 5
      next
    }

    if (key %in% c("-g", "--grid")) {
      vals <- expect_n_values(args, i, 2, key)
      res[["meridian-step"]] <- vals[1]
      res[["parallel-step"]] <- vals[2]
      i <- i + 3
      next
    }

    if (key %in% c("-r", "--res")) {
      vals <- expect_n_values(args, i, 2, key)
      res[["vertex-step-lon"]] <- vals[1]
      res[["vertex-step-lat"]] <- vals[2]
      i <- i + 3
      next
    }

    if (key %in% c("-m", "--major")) {
      vals <- expect_n_values(args, i, 2, key)
      res[["major-meridian-step"]] <- vals[1]
      res[["major-parallel-step"]] <- vals[2]
      i <- i + 3
      next
    }

    if (key %in% c("-nde", "--no-duplicate-endpoint")) {
      res[["no-duplicate-endpoint"]] <- TRUE
      i <- i + 1
      next
    }

    if (key %in% c("-u", "--units")) {
      vals <- expect_n_values(args, i, 1, key)
      units <- tolower(vals[1])
      if (!units %in% c("degrees", "meters")) {
        stop(sprintf("--units must be 'degrees' or 'meters', got '%s'", vals[1]))
      }
      res[["units"]] <- units
      i <- i + 2
      next
    }

    if (key %in% c("-y", "--yes")) {
      res[["yes"]] <- TRUE
      i <- i + 1
      next
    }

    if (key %in% c("-q", "--qview")) {
      res[["qview"]] <- TRUE
      i <- i + 1
      next
    }

    if (key %in% c("-rtol", "--raster-tolerance")) {
      res[["raster-tolerance"]] <- expect_n_values(args, i, 1, key)[1]
      i <- i + 2
      next
    }

    if (key %in% c("-raster", "--raster", "-vector", "--vector", "-fid", "--fid", "-layer", "--vector-layer")) {
      field <- if (key == "-layer") "vector-layer" else sub("^-+", "", key)
      res[[field]] <- expect_n_values(args, i, 1, key)[1]
      i <- i + 2
      next
    }
    if (key %in% c("-s", "-srs", "--srs")) {
      if (i == length(args) || startsWith(args[i + 1L], "-")) {
        stop(sprintf("Missing CRS value for %s; specify a CRS code, PROJ/WKT string, or .wkt/.prj file.", key), call. = FALSE)
      }
      vals <- expect_n_values(args, i, 1, key)
      res[["proj-crs"]] <- vals[1]
      i <- i + 2
      next
    }

    if (key %in% c("-f", "--format")) {
      vals <- expect_n_values(args, i, 1, key)
      fmt <- tolower(vals[1])
      if (!fmt %in% c("gpkg", "spatialite", "geoparquet", "ply")) {
        stop(sprintf("--format must be 'gpkg', 'spatialite', 'geoparquet', or 'ply', got '%s'", vals[1]))
      }
      res[["format"]] <- fmt
      i <- i + 2
      next
    }

    if (key %in% c("-l", "--layer")) {
      vals <- expect_n_values(args, i, 1, key)
      res[["layer"]] <- vals[1]
      i <- i + 2
      next
    }

    if (key %in% c("-lo", "--lat-orig")) {
      vals <- expect_n_values(args, i, 1, key)
      res[["lat-orig"]] <- vals[1]
      i <- i + 2
      next
    }

    if (key %in% c("-ls", "--lat-sp")) {
      vals <- expect_n_values(args, i, 1, key)
      res[["lat-sp"]] <- vals[1]
      i <- i + 2
      next
    }

    if (key %in% c("-ls2", "--lat-sp2")) {
      vals <- expect_n_values(args, i, 1, key)
      res[["lat-sp2"]] <- vals[1]
      i <- i + 2
      next
    }

    if (startsWith(key, "--")) {
      name <- sub("^--", "", key)
      if (!name %in% c(
        "lon-min", "lat-max", "lon-max", "lat-min",
        "meridian-step", "parallel-step", "vertex-step-lat", "vertex-step-lon"
      )) {
        stop(sprintf("Unknown option: %s", key))
      }

      vals <- expect_n_values(args, i, 1, key)
      res[[name]] <- vals[1]
      i <- i + 2
      next
    }

    if (startsWith(key, "-")) {
      stop(sprintf("Unknown option: %s", key))
    }

    if (!is.null(res[["outfile"]])) {
      stop(sprintf("Unexpected positional argument: %s", key))
    }
    res[["outfile"]] <- key
    i <- i + 1
  }

  if (is.null(res[["outfile"]])) {
    stop("Missing required argument: outfile", call. = FALSE)
  }

  res
}

get_required <- function(opts, name) {
  if (is.null(opts[[name]])) stop(sprintf("Missing required argument: %s", name))
  opts[[name]]
}

get_optional <- function(opts, name, default) {
  if (is.null(opts[[name]])) default else opts[[name]]
}

to_num <- function(x, name) {
  y <- suppressWarnings(as.numeric(x))
  if (is.na(y)) stop(sprintf("Argument %s must be numeric: %s", name, x))
  y
}

assert_positive <- function(x, name) {
  if (x <= 0) stop(sprintf("Argument %s must be > 0: %s", name, x))
}

normalize_outfile <- function(path) {
  ext <- tools::file_ext(path)
  if (identical(ext, "")) {
    paste0(path, ".gpkg")
  } else {
    path
  }
}

resolve_output_format <- function(outfile, fmt_flag = NULL) {
  ext_map <- c(".gpkg" = "gpkg", ".sqlite" = "spatialite", ".sqlite3" = "spatialite", ".spatialite" = "spatialite",
               ".parquet" = "geoparquet", ".ply" = "ply")
  ext <- tolower(tools::file_ext(outfile))
  ext_dot <- if (nzchar(ext)) paste0(".", ext) else ""

  if (!is.null(fmt_flag)) {
    fmt <- fmt_flag
  } else if (ext_dot %in% names(ext_map)) {
    fmt <- ext_map[[ext_dot]]
  } else {
    fmt <- "gpkg"
  }

  if (!ext_dot %in% names(ext_map)) {
    default_ext <- switch(fmt, spatialite = ".spatialite", geoparquet = ".parquet", ply = ".ply", ".gpkg")
    outfile <- paste0(outfile, default_ext)
  }

  list(outfile = outfile, format = fmt, is_gpkg = (fmt == "gpkg"))
}

layer_from_outfile <- function(path) {
  tools::file_path_sans_ext(basename(path))
}

seq_inclusive <- function(from, to, by) {
  seq(from, to + 1e-12, by = by)
}

norm_zero <- function(x, eps = 1e-12) {
  ifelse(abs(x) < eps, 0, x)
}

deg_text <- function(x) {
  x <- norm_zero(as.numeric(x))
  if (abs(x - round(x)) < 1e-9) {
    return(as.character(as.integer(round(x))))
  }
  s <- sprintf("%.10f", x)
  s <- sub("\\.?0+$", "", s)
  if (identical(s, "-0")) s <- "0"
  s
}

lat_90_label <- function(lat) {
  paste0(deg_text(lat), "°")
}

lat_ns_label <- function(lat) {
  lat <- norm_zero(lat)
  if (lat > 0) return(paste0(deg_text(abs(lat)), "°N"))
  if (lat < 0) return(paste0(deg_text(abs(lat)), "°S"))
  "0°"
}

lon_180_label <- function(lon) {
  paste0(deg_text(lon), "°")
}

lon_ew_label <- function(lon) {
  v <- ((as.numeric(lon) + 180) %% 360) - 180
  v <- norm_zero(v)
  if (abs(v + 180) < 1e-12) v <- 180
  if (v > 0) return(paste0(deg_text(abs(v)), "°E"))
  if (v < 0) return(paste0(deg_text(abs(v)), "°W"))
  "0°"
}

lon_360_label <- function(lon) {
  v <- ((as.numeric(lon) %% 360) + 360) %% 360
  v <- norm_zero(v)
  paste0(deg_text(v), "°")
}

lon_360e_label <- function(lon) {
  v <- ((as.numeric(lon) %% 360) + 360) %% 360
  v <- norm_zero(v)
  if (v == 0) return("0°")
  paste0(deg_text(v), "°E")
}

lon_360w_label <- function(lon) {
  v <- ((-as.numeric(lon)) %% 360 + 360) %% 360
  v <- norm_zero(v)
  if (v == 0) return("0°")
  paste0(deg_text(v), "°W")
}

is_multiple <- function(val, base, eps = 1e-9) {
  if (is.null(base) || is.na(base)) return(FALSE)
  base <- as.numeric(base)
  if (!is.finite(base) || abs(base) < eps) return(FALSE)
  k <- as.numeric(val) / base
  abs(k - round(k)) < eps
}

normalize_authority_name <- function(auth, version = NULL) {
  if (!is.null(version) && !is.na(version) && nzchar(version) && auth == "IAU") {
    return(sprintf("IAU_%s", version))
  }
  auth
}

extract_wkt_node <- function(wkt, node_name) {
  if (is.null(wkt) || is.na(wkt) || !nzchar(wkt)) return(NULL)

  m <- regexpr(sprintf("%s\\[", node_name), wkt, perl = TRUE)
  if (m[1] < 1) return(NULL)

  start <- m[1]
  chars <- strsplit(wkt, "", fixed = TRUE)[[1]]
  i <- start + attr(m, "match.length") - 1L
  depth <- 1L
  in_quote <- FALSE

  while (i < length(chars) && depth > 0L) {
    i <- i + 1L
    ch <- chars[i]

    if (ch == '"') {
      in_quote <- !in_quote
    } else if (!in_quote) {
      if (ch == '[') depth <- depth + 1L
      if (ch == ']') depth <- depth - 1L
    }
  }

  if (depth != 0L) return(NULL)
  paste(chars[start:i], collapse = "")
}

extract_last_authority_from_text <- function(txt) {
  if (is.null(txt) || is.na(txt) || !nzchar(txt)) return(NULL)

  # Only the root node's identifier names this CRS, not nested unit/datum IDs.
  chars <- strsplit(txt, "", fixed = TRUE)[[1]]
  direct <- logical(length(chars))
  depth <- 0L
  in_quote <- FALSE
  for (i in seq_along(chars)) {
    ch <- chars[i]
    direct[i] <- depth == 1L && !in_quote
    if (ch == '"') in_quote <- !in_quote
    if (!in_quote) {
      if (ch == "[") depth <- depth + 1L
      if (ch == "]") depth <- depth - 1L
    }
  }

  id_pat <- 'ID\\["([^"]+)",\\s*([0-9]+)(?:\\s*,\\s*([0-9]+))?\\]'
  id_hits <- gregexpr(id_pat, txt, perl = TRUE)
  id_vals <- regmatches(txt, id_hits)[[1]]
  if (length(id_vals)) id_vals <- id_vals[direct[id_hits[[1]]]]
  if (length(id_vals) > 0) {
    last_hit <- id_vals[[length(id_vals)]]
    mm <- regexec(id_pat, last_hit, perl = TRUE)
    parts <- regmatches(last_hit, mm)[[1]]
    auth <- normalize_authority_name(parts[2], if (length(parts) >= 4) parts[4] else NULL)
    return(list(auth = auth, code = parts[3]))
  }

  auth_pat <- 'AUTHORITY\\["([^"]+)",\\s*"?([0-9]+)"?\\]'
  auth_hits <- gregexpr(auth_pat, txt, perl = TRUE)
  auth_vals <- regmatches(txt, auth_hits)[[1]]
  if (length(auth_vals)) auth_vals <- auth_vals[direct[auth_hits[[1]]]]
  if (length(auth_vals) > 0) {
    last_hit <- auth_vals[[length(auth_vals)]]
    mm <- regexec(auth_pat, last_hit, perl = TRUE)
    parts <- regmatches(last_hit, mm)[[1]]
    return(list(auth = parts[2], code = parts[3]))
  }

  NULL
}

extract_outer_authority <- function(srs_code) {
  if (grepl("^[A-Za-z0-9_]+:[0-9]+$", srs_code)) {
    parts <- strsplit(srs_code, ":", fixed = TRUE)[[1]]
    return(list(auth = parts[1], code = parts[2]))
  }

  crs_obj <- st_crs(srs_code)
  wkt <- crs_obj$wkt
  if (is.null(wkt) || is.na(wkt) || !nzchar(wkt)) {
    return(NULL)
  }

  key <- wkt_top_keyword(wkt)
  node_txt <- if (!is.na(key)) extract_wkt_node(wkt, key) else NULL
  if (!is.null(node_txt)) {
    auth <- extract_last_authority_from_text(node_txt)
    if (!is.null(auth)) return(auth)
  }

  extract_last_authority_from_text(wkt)
}

write_geoparquet <- function(path, lines, points, layer, point_layer, crs, metadata) {
  attributes_for <- function(x, name) {
    data.frame(source_layer = name, source_fid = seq_len(nrow(x)), st_drop_geometry(x))
  }
  fields <- attributes_for(lines, layer)
  geometry <- st_geometry(lines)
  types <- "LineString"
  if (nrow(points) > 0L) {
    fields$point_role <- NA_character_
    labels <- attributes_for(points, point_layer)
    labels$grid_type <- NA_character_
    fields <- rbind(fields, labels)
    geometry <- c(geometry, st_geometry(points))
    types <- c(types, "Point")
  }

  # The GeoArrow extension type makes Arrow write Parquet's GEOMETRY logical type.
  projjson <- crs$ProjJson
  wkb <- arrow::Array$create(unclass(st_as_binary(geometry)), type = arrow::binary())
  type <- arrow::new_extension_type(arrow::binary(), "geoarrow.wkb", paste0('{"crs":', projjson, '}'))
  tab <- arrow::Table$create(source_layer = fields$source_layer,
                             source_fid = arrow::Array$create(fields$source_fid, type = arrow::int64()),
                             fields[, -(1:2)], geometry = arrow::new_extension_array(wkb, type))
  column <- list(encoding = "WKB", geometry_types = I(types), bbox = as.numeric(st_bbox(geometry)),
                 crs = structure(projjson, class = "json"))
  geo <- list(version = "2.0.0", primary_column = "geometry", columns = list(geometry = column))
  md <- list(geo = as.character(jsonlite::toJSON(geo, auto_unbox = TRUE, json_verbatim = TRUE, digits = 17)))
  if (!is.null(metadata)) {
    md$mkgraticule_metadata <- as.character(jsonlite::toJSON(as.list(metadata), auto_unbox = TRUE))
  }
  arrow::write_parquet(tab$ReplaceSchemaMetadata(md), path, compression = "zstd")
  # Release the verification handle before Windows renames the staged file.
  input <- arrow::ReadableFile$create(path)
  on.exit(input$close(), add = TRUE)
  if (arrow::ParquetFileReader$create(input)$num_rows != nrow(fields)) {
    stop("Unexpected GeoParquet feature count.")
  }
}

fix_spatialite_crs_wkt <- function(output, wkt) {
  # QGIS reads WKT via OGR and the authority via its SpatiaLite provider.
  auth <- extract_last_authority_from_text(wkt)
  iau <- identical(auth$auth, "IAU_2015")
  con <- dbConnect(SQLite(), output)
  on.exit(dbDisconnect(con), add = TRUE)
  counts <- dbGetQuery(con, "
    SELECT COUNT(*) AS total, COUNT(s.srid) AS valid FROM geometry_columns g
    LEFT JOIN spatial_ref_sys s ON g.srid = s.srid AND s.srid > 0")
  if (counts$total == 0 || counts$valid != counts$total) {
    stop("Every SpatiaLite layer must have a valid SRID.")
  }
  # Preserve SpatiaLite's SRID inspection results before replacing WKT1.
  missing_aux <- "FROM spatial_ref_sys
      WHERE srid > 0 AND srid IN (SELECT srid FROM geometry_columns)
        AND srid NOT IN (SELECT srid FROM spatial_ref_sys_aux)"
  # sf cannot open an empty non-spatial query result.
  if (dbExistsTable(con, "spatial_ref_sys_aux") &&
      nrow(dbGetQuery(con, paste("SELECT srid", missing_aux))) > 0L) {
    aux <- st_read(output, quiet = TRUE, query = paste("
      SELECT srid, SridIsGeographic(srid) AS is_geographic, SridHasFlippedAxes(srid) AS has_flipped_axes,
             SridGetSpheroid(srid) AS spheroid, SridGetPrimeMeridian(srid) AS prime_meridian,
             SridGetDatum(srid) AS datum, SridGetProjection(srid) AS projection, SridGetUnit(srid) AS unit,
             SridGetAxis_1_Name(srid) AS axis_1_name, SridGetAxis_1_Orientation(srid) AS axis_1_orientation,
             SridGetAxis_2_Name(srid) AS axis_2_name, SridGetAxis_2_Orientation(srid) AS axis_2_orientation",
      missing_aux))
    dbAppendTable(con, "spatial_ref_sys_aux", aux)
  }
  dbExecute(
    con,
    "UPDATE spatial_ref_sys SET srtext = ?, auth_name = COALESCE(?, auth_name)
     WHERE srid > 0 AND srid IN (SELECT srid FROM geometry_columns)
       AND (? OR upper(auth_name) <> 'EPSG')",
    params = list(wkt, if (iau) "IAU_2015" else NA_character_, !is.null(auth))
  )
}

needs_wkt2 <- function(crs) {
  # WKT1 loses planetocentric latitudes.
  if (grepl("^GEODCRS\\[(?s:.*)\\bCS\\[spherical,", crs$wkt, perl = TRUE)) return(TRUE)
  # GDAL drops the PROJ string in the remark of the projection, such as +R_A or +over, from WKT1.
  if (!is.null(own_proj_string(crs))) return(TRUE)
  # WKT1 can also lose the distinction between spherical and ellipsoidal methods.
  params <- projection_parameters(crs)
  proj <- if (is.null(params[["proj"]])) "" else params[["proj"]]
  proj == "mill" || proj == "ortho" && identical(params[["f"]], "0") || proj == "laea" && !is.null(params[["R_A"]])
}

fix_gpkg_crs_wkt <- function(gpkg, srs_code, local_id = FALSE) {
  crs_obj <- st_crs(srs_code)
  auth <- extract_outer_authority(srs_code)
  con <- dbConnect(SQLite(), gpkg)
  on.exit(dbDisconnect(con), add = TRUE)

  if (local_id) {
    # Custom projections and codes such as IGNF:MILLER need the local GeoPackage ID.
    auth <- dbGetQuery(con, "SELECT srs_id AS code FROM gpkg_geometry_columns LIMIT 1")
  }
  if (is.null(auth)) {
    warning("target SRS has no authority code; skip gpkg_spatial_ref_sys.definition_12_063 update.")
    return(invisible(NULL))
  }

  srs_id <- suppressWarnings(as.integer(auth$code))
  if (is.na(srs_id)) {
    warning(sprintf("authority code is not an integer (%s); skip gpkg_spatial_ref_sys.definition_12_063 update.", auth$code))
    return(invisible(NULL))
  }

  cols <- dbGetQuery(con, "PRAGMA table_info(gpkg_spatial_ref_sys);")$name

  if (!"definition_12_063" %in% cols) {
    dbExecute(con, "ALTER TABLE gpkg_spatial_ref_sys ADD COLUMN definition_12_063 TEXT;")
  }
  if (!"epoch" %in% cols) {
    dbExecute(con, "ALTER TABLE gpkg_spatial_ref_sys ADD COLUMN epoch DOUBLE;")
  }
  if (dbGetQuery(con, "SELECT COUNT(*) AS n FROM gpkg_extensions WHERE extension_name = 'gpkg_crs_wkt';")$n[1] == 0) {
    dbExecute(
      con,
      "INSERT INTO gpkg_extensions
       (table_name, column_name, extension_name, definition, scope)
       VALUES
       (NULL, NULL, 'gpkg_crs_wkt',
        'http://www.geopackage.org/spec/#extension_crs_wkt',
        'read-write');"
    )
  }

  exists <- dbGetQuery(con, "SELECT COUNT(*) AS n FROM gpkg_spatial_ref_sys WHERE srs_id = ?;", params = list(srs_id))$n[1]
  if (!isTRUE(exists > 0)) {
    warning(sprintf("gpkg_spatial_ref_sys has no row with srs_id=%s; skip definition_12_063 update.", srs_id))
    return(invisible(NULL))
  }

  dbExecute(
    con,
    "UPDATE gpkg_spatial_ref_sys
     SET definition_12_063 = ?
     WHERE srs_id = ?;",
    params = list(crs_obj$wkt, srs_id)
  )

  invisible(NULL)
}

wkt_top_keyword <- function(wkt) {
  if (is.null(wkt) || is.na(wkt) || !nzchar(wkt)) return(NA_character_)
  m <- regexec('^\\s*([A-Z_]+)\\[', wkt, perl = TRUE)
  parts <- regmatches(wkt, m)[[1]]
  if (length(parts) >= 2) parts[2] else NA_character_
}

is_geographic_input <- function(srs_code) {
  wkt <- st_crs(srs_code)$wkt
  key <- wkt_top_keyword(wkt)
  identical(key, "GEOGCRS") || identical(key, "GEODCRS") || identical(key, "GEOGCS") || identical(key, "GEODETICCRS")
}

infer_geo_crs_from_srs <- function(srs_code) {
  crs_obj <- st_crs(srs_code)
  if (is.na(crs_obj)) {
    stop(sprintf("Invalid CRS: %s", srs_code))
  }

  if (is_geographic_input(srs_code)) {
    return(srs_code)
  }

  # A PROJ string can hold a datum shift. The base CRS needs the same one, or PROJ would apply it to the grid.
  embedded <- own_proj_string(crs_obj)
  if (!is.null(embedded) && grepl("towgs84|nadgrids|datum", embedded)) {
    tokens <- strsplit(trimws(gsub("\\s*=\\s*", "=", embedded)), "\\s+")[[1]]
    datum <- grep("^\\+?(?:datum|ellps|[abfR]|rf|es|towgs84|nadgrids|pm)=", tokens, perl = TRUE, value = TRUE)
    return(paste(c("+proj=longlat", sub("^\\+*", "+", datum), "+no_defs +type=crs"), collapse = " "))
  }

  # Read the base CRS of the projection, not another CRS of a bound or compound CRS.
  node <- projected_crs_node(crs_obj$wkt)
  base <- if (!is.null(node)) extract_wkt_node(node$text, "(?:BASEGEOGCRS|BASEGEODCRS)")
  if (is.null(base)) stop("Could not infer geographic base CRS from -srs.")
  found <- extract_last_authority_from_text(base)
  if (!is.null(found)) {
    auth <- sprintf("%s:%s", found$auth, found$code)
    # Legacy IAU identifiers may be absent from the local PROJ database.
    if (!startsWith(auth, "IAU") ||
        tryCatch(!is.na(st_crs(auth)), error = function(e) FALSE)) return(auth)
  }

  # The same datum and prime meridian, so that the projection is the only operation.
  base <- sub(",\\s*ID\\[[^]]+\\]\\s*\\]\\s*$", "]", base, perl = TRUE)
  contents <- sub("\\]$", "", sub("^BASEGEO(?:G|D)CRS\\[", "", base, perl = TRUE))
  if (startsWith(base, "BASEGEODCRS")) {
    # PROJ writes this keyword for planetocentric latitudes, as with +geoc.
    return(paste0("GEODCRS[", contents, ',CS[spherical,2],AXIS["planetocentric latitude (U)",north],',
                  'AXIS["planetocentric longitude (V)",east],ANGLEUNIT["degree",0.0174532925199433]]'))
  }
  paste0("GEOGCRS[", contents,
         ',CS[ellipsoidal,2],AXIS["longitude",east],AXIS["latitude",north],ANGLEUNIT["degree",0.0174532925199433]]')
}

terminal_width <- function(default = 80L) {
  cols <- suppressWarnings(as.integer(Sys.getenv("COLUMNS", unset = "")))
  if (is.na(cols) || cols <= 0) {
    # Try tput cols (works on most Unix terminals)
    cols <- tryCatch({
      suppressWarnings(as.integer(system("tput cols 2>/dev/null", intern = TRUE)))
    }, error = function(e) NA_integer_)
  }
  if (length(cols) != 1L || is.na(cols) || cols <= 0) {
    cols <- suppressWarnings(as.integer(getOption("width", default)))
  }
  if (is.na(cols) || cols <= 0) cols <- default
  cols
}

print_separator <- function(width) {
  cat(strrep("=", width), "\n", sep = "")
}

show_wkt <- function(crs_obj) {
  wkt <- crs_obj$wkt
  if (is.null(wkt) || is.na(wkt) || !nzchar(wkt)) {
    cat("<WKT unavailable>\n")
  } else {
    cat(wkt)
    if (!grepl("\\n$", wkt)) cat("\n")
  }
}

authority_label <- function(srs_code) {
  auth <- extract_outer_authority(srs_code)
  if (!is.null(auth)) {
    return(sprintf("%s:%s", auth$auth, auth$code))
  }
  crs_obj <- st_crs(srs_code)
  if (!is.na(wkt_top_keyword(srs_code))) return(crs_obj$Name)
  if (!is.null(crs_obj$input) && !is.na(crs_obj$input) && nzchar(crs_obj$input)) {
    return(crs_obj$input)
  }
  "unknown"
}

progress_bar <- function(i, total, label, progress_bar_width = 20L) {
  if (total <= 0) return(invisible(NULL))
  progress <- floor(i / total * progress_bar_width)
  percent <- i / total * 100
  bar <- paste0(
    "[",
    strrep("#", progress),
    strrep(" ", progress_bar_width - progress),
    "]"
  )
  cat(sprintf("\r%s%s %6.2f%%", label, bar, percent))
  flush.console()
  invisible(NULL)
}

normalize_param_name <- function(x) {
  gsub("[^a-z0-9]", "", tolower(x))
}

extract_wkt_parameters <- function(wkt) {
  if (is.null(wkt) || is.na(wkt) || !nzchar(wkt)) return(list())
  pat <- 'PARAMETER\\["([^"]+)",\\s*([-+0-9.eE]+)'
  hits <- gregexpr(pat, wkt, perl = TRUE)
  vals <- regmatches(wkt, hits)[[1]]
  out <- list()
  if (length(vals) == 0) return(out)
  for (hit in vals) {
    mm <- regexec(pat, hit, perl = TRUE)
    parts <- regmatches(hit, mm)[[1]]
    if (length(parts) >= 3) {
      out[[normalize_param_name(parts[2])]] <- suppressWarnings(as.numeric(parts[3]))
    }
  }
  out
}

get_projection_center_lat_lon <- function(crs_obj) {
  angles <- wkt_angle_parameters(crs_obj$wkt)
  params <- setNames(as.list(angles$value * angles$degrees_per_unit), normalize_param_name(angles$name))

  lat_keys <- c(
    "latitudeofnaturalorigin",
    "latitudeoforigin",
    "latitudeofprojectioncenter",
    "latitudeoffalseorigin",
    "latitudeofcenter"
  )
  lon_keys <- c(
    "longitudeofnaturalorigin",
    "longitudeoforigin",
    "longitudeofprojectioncenter",
    "longitudeoffalseorigin",
    "longitudeofcenter",
    "centralmeridian",
    "straightverticallongitudefrompole"
  )

  center_lat <- NULL
  center_lon <- NULL

  for (key in lat_keys) {
    if (!is.null(params[[key]]) && is.finite(params[[key]])) {
      center_lat <- as.numeric(params[[key]])
      break
    }
  }
  for (key in lon_keys) {
    if (!is.null(params[[key]]) && is.finite(params[[key]])) {
      center_lon <- as.numeric(params[[key]])
      break
    }
  }

  list(lat = center_lat, lon = center_lon)
}

# sf_project's visual order varies for west-positive and spherical IAU axes.
# Request authority order explicitly and keep grid coordinates in x/y order.
latitude_first <- function(crs) {
  axes <- regmatches(crs$wkt, gregexpr('AXIS[[]"[^"]+",[[:space:]]*[a-z]+', crs$wkt))[[1]]
  # At a pole both axes can point north or both can point south.
  length(axes) >= 2 && ((grepl("north$", axes[1]) && grepl("(east|west)$", axes[2])) ||
                        (grepl('"northing', axes[1]) && grepl('"easting', axes[2])))
}

grid_project <- function(src, dst, coords) {
  if (latitude_first(src)) coords <- coords[, 2:1, drop = FALSE]
  out <- sf_project(src, dst, coords, keep = TRUE, warn = FALSE, authority_compliant = TRUE)
  if (latitude_first(dst)) out <- out[, 2:1, drop = FALSE]
  out
}

transform_points_safe <- function(coords, crs_src, crs_dst) {
  coords <- as.matrix(coords)
  if (length(coords) == 0L) {
    return(matrix(numeric(0), ncol = 2))
  }
  storage.mode(coords) <- "double"

  fallback_transform <- function(coords_in) {
    pts <- lapply(seq_len(nrow(coords_in)), function(i) {
      pt <- tryCatch(
        st_sfc(st_point(coords_in[i, 1:2]), crs = crs_src),
        error = function(e) NULL
      )
      if (is.null(pt)) return(NULL)

      out <- tryCatch(
        suppressWarnings(st_transform(pt, crs_dst)),
        error = function(e) NULL
      )
      if (is.null(out) || length(out) < 1 || isTRUE(st_is_empty(out)[1])) return(NULL)

      xy <- tryCatch(st_coordinates(out)[1, c("X", "Y")], error = function(e) NULL)
      if (is.null(xy) || any(!is.finite(xy))) return(NULL)
      as.numeric(xy)
    })
    pts <- pts[!vapply(pts, is.null, logical(1))]
    if (length(pts) == 0L) return(matrix(numeric(0), ncol = 2))
    do.call(rbind, pts)
  }

  sf_project_available <- "sf_project" %in% getNamespaceExports("sf")
  if (sf_project_available) {
    out <- tryCatch(
      grid_project(crs_src, crs_dst, coords),
      error = function(e) NULL
    )
    if (!is.null(out)) {
      out <- as.matrix(out)
      if (nrow(out) > 0L) {
        ok <- is.finite(out[, 1]) & is.finite(out[, 2])
        out_ok <- out[ok, , drop = FALSE]
        if (nrow(out_ok) > 0L) {
          return(out_ok)
        }
      }
    }
  }

  fallback_transform(coords)
}

transform_point_safe <- function(x, y, crs_src, crs_dst) {
  out <- transform_points_safe(matrix(c(as.numeric(x), as.numeric(y)), ncol = 2), crs_src, crs_dst)
  if (is.null(out) || nrow(out) < 1) return(NULL)
  c(out[1, 1], out[1, 2])
}

collapsed_target_point <- function(sample_coords, crs_src, crs_dst, tol = 1e-8, min_ok_points = 1L) {
  pts <- transform_points_safe(sample_coords, crs_src, crs_dst)
  if (is.null(pts)) {
    return(list(is_collapsed = FALSE, xy = NULL))
  }
  if (nrow(pts) < min_ok_points) {
    return(list(is_collapsed = FALSE, xy = NULL))
  }
  if (nrow(pts) == 1L) {
    return(list(is_collapsed = TRUE, xy = c(pts[1, 1], pts[1, 2])))
  }

  refx <- pts[1, 1]
  refy <- pts[1, 2]
  d2 <- (pts[, 1] - refx)^2 + (pts[, 2] - refy)^2
  max_dist <- sqrt(max(d2))

  if (max_dist <= tol) {
    xy <- c(mean(pts[, 1]), mean(pts[, 2]))
    if (all(is.finite(xy))) {
      return(list(is_collapsed = TRUE, xy = xy))
    }
  }

  list(is_collapsed = FALSE, xy = NULL)
}

new_parallel_line_row <- function(row, lat, grid_type = NA_character_) {
  data.frame(
    row_no = as.integer(row),
    lat = as.numeric(lat),
    lon = NA_real_,
    lat_90 = lat_90_label(lat),
    lat_ns = lat_ns_label(lat),
    lon_180 = NA_character_,
    lon_ew = NA_character_,
    lon_360 = NA_character_,
    lon_360e = NA_character_,
    lon_360w = NA_character_,
    grid_type = if (is.null(grid_type)) NA_character_ else as.character(grid_type),
    stringsAsFactors = FALSE
  )
}

new_meridian_line_row <- function(row, lon, grid_type = NA_character_, east_lon = lon) {
  data.frame(
    row_no = as.integer(row),
    lat = NA_real_,
    lon = as.numeric(lon),
    lat_90 = NA_character_,
    lat_ns = NA_character_,
    lon_180 = lon_180_label(lon),
    lon_ew = lon_ew_label(east_lon),
    lon_360 = lon_360_label(lon),
    lon_360e = lon_360e_label(east_lon),
    lon_360w = lon_360w_label(east_lon),
    grid_type = if (is.null(grid_type)) NA_character_ else as.character(grid_type),
    stringsAsFactors = FALSE
  )
}

new_parallel_point_row <- function(row, lat, point_role = "collapsed") {
  data.frame(
    row_no = as.integer(row),
    lat = as.numeric(lat),
    lon = NA_real_,
    lat_90 = lat_90_label(lat),
    lat_ns = lat_ns_label(lat),
    lon_180 = NA_character_,
    lon_ew = NA_character_,
    lon_360 = NA_character_,
    lon_360e = NA_character_,
    lon_360w = NA_character_,
    point_role = point_role,
    stringsAsFactors = FALSE
  )
}

new_meridian_point_row <- function(row, lon, point_role = "collapsed", east_lon = lon) {
  data.frame(
    row_no = as.integer(row),
    lat = NA_real_,
    lon = as.numeric(lon),
    lat_90 = NA_character_,
    lat_ns = NA_character_,
    lon_180 = lon_180_label(lon),
    lon_ew = lon_ew_label(east_lon),
    lon_360 = lon_360_label(lon),
    lon_360e = lon_360e_label(east_lon),
    lon_360w = lon_360w_label(east_lon),
    point_role = point_role,
    stringsAsFactors = FALSE
  )
}

new_center_point_row <- function(center_lat, center_lon, east_lon = center_lon) {
  data.frame(
    row_no = 1L,
    lat = if (is.null(center_lat)) NA_real_ else as.numeric(center_lat),
    lon = if (is.null(center_lon)) NA_real_ else as.numeric(center_lon),
    lat_90 = if (is.null(center_lat)) NA_character_ else lat_90_label(center_lat),
    lat_ns = if (is.null(center_lat)) NA_character_ else lat_ns_label(center_lat),
    lon_180 = if (is.null(center_lon)) NA_character_ else lon_180_label(center_lon),
    lon_ew = if (is.null(center_lon)) NA_character_ else lon_ew_label(east_lon),
    lon_360 = if (is.null(center_lon)) NA_character_ else lon_360_label(center_lon),
    lon_360e = if (is.null(center_lon)) NA_character_ else lon_360e_label(east_lon),
    lon_360w = if (is.null(center_lon)) NA_character_ else lon_360w_label(east_lon),
    point_role = "center",
    stringsAsFactors = FALSE
  )
}

wkt_angle_parameters <- function(wkt) {
  pat <- 'PARAMETER\\["([^"]+)",\\s*([-+0-9.eE]+),\\s*ANGLEUNIT\\["[^"]+",\\s*([-+0-9.eE]+)'
  hits <- regmatches(wkt, gregexec(pat, wkt, perl = TRUE))[[1]]
  if (!length(hits)) return(data.frame())
  scale <- as.numeric(hits[4, ]) * 180 / pi
  if (any(!is.finite(scale) | scale <= 0)) stop("Invalid WKT ANGLEUNIT conversion factor.")
  # WKT rounds the radians-per-unit factors for degrees and grads.
  for (exact in c(1, 0.9)) scale[abs(scale - exact) <= exact * 1e-14] <- exact
  data.frame(name = hits[2, ], value = as.numeric(hits[3, ]), degrees_per_unit = scale)
}

replace_wkt_parameter_value <- function(wkt, param_names, new_value) {
  params <- wkt_angle_parameters(wkt)
  i <- which(params$name %in% param_names)
  if (!length(i)) return(list(wkt = wkt, matched = NULL))

  name <- params$name[i[1]]
  value <- new_value / params$degrees_per_unit[i[1]]
  value_txt <- format(value, scientific = FALSE, trim = TRUE, digits = 15)
  pat <- sprintf('(PARAMETER\\["\\Q%s\\E",\\s*)[-+0-9.eE]+', name)
  list(wkt = sub(pat, paste0('\\1', value_txt), wkt, perl = TRUE), matched = name)
}

# Quoted text in WKT. A doubled quote stands for one.
WKT_TEXT <- '"(?:[^"]|"")*"'

LATITUDE_PARAMETERS <- list(
  lat_orig = c("Latitude of false origin", "Latitude of natural origin", "Latitude of origin",
               "Latitude of true origin", "Latitude of center", "Latitude of projection centre",
               "Latitude of projection center"),
  lat_sp = c("Latitude of 1st standard parallel", "Latitude of standard parallel", "Standard parallel 1"),
  lat_sp2 = c("Latitude of 2nd standard parallel", "Standard parallel 2")
)

# Replace quoted text by as many letters, so that brackets in names do not count.
mask_wkt_text <- function(wkt) {
  quoted <- gregexpr('(?:"[^"]*")+', wkt, perl = TRUE)
  regmatches(wkt, quoted) <- lapply(regmatches(wkt, quoted), function(s) strrep("x", nchar(s)))
  wkt
}

# Find the projected CRS, its conversion and what follows the conversion in a WKT2 string.
projected_crs_node <- function(wkt) {
  unquoted <- mask_wkt_text(wkt)
  start <- regexpr('(?s)\\bCONVERSION\\[.*?\\](?=,\\s*CS\\[|\\],\\s*DERIVINGCONVERSION\\[)', unquoted, perl = TRUE)
  if (start < 0) return(NULL)
  after <- start + attr(start, "match.length")
  # Read up to its closing bracket, because other CRSs can have a remark too.
  brackets <- strsplit(substring(unquoted, after), "")[[1]]
  end <- after - 1 + match(-1, cumsum((brackets == "[") - (brackets == "]")))
  first <- max(gregexpr("PROJCRS[", substr(unquoted, 1, start), fixed = TRUE)[[1]])
  list(start = first, end = end, text = substr(wkt, first, end),
       conversion = substr(wkt, start, after - 1), rest = substr(wkt, after, end))
}

# The PROJ string in the remark of the projected CRS itself. PROJ uses it instead of the method.
own_proj_string <- function(crs) {
  node <- projected_crs_node(crs$wkt)
  if (is.null(node)) return(NULL)
  found <- regmatches(node$rest, regexpr('\\bREMARK\\["PROJ CRS string:\\s*\\K[^"]*', node$rest, perl = TRUE))
  if (length(found)) found else NULL
}

PROJ_ANGLES <- c("lat_0", "lat_1", "lat_2", "lat_ts", "lon_0", "lonc", "alpha", "gamma")

# An angle of a PROJ string in degrees. PROJ also accepts forms such as 30N, 30d30 and 0.5r.
proj_angle <- function(key, text) {
  if (grepl("^[-+]?(?:\\d+\\.?\\d*|\\.\\d+)(?:[eE][-+]?\\d+)?$", text, perl = TRUE)) return(as.numeric(text))
  read <- tryCatch(suppressWarnings(st_crs(paste0("+proj=tmerc +lon_0=", text, " +ellps=WGS84 +type=crs"))$proj4string),
                   error = function(e) "")
  found <- regmatches(read, regexpr("\\+lon_0=\\K\\S+", read, perl = TRUE))
  if (!isTRUE(nzchar(found))) stop(sprintf("PROJ cannot read the angle +%s=%s in this CRS.", key, text))
  as.numeric(found)
}

# Reject a PROJ string that PROJ silently reads as another projection. text is the value of -srs.
check_proj_string <- function(crs, text = "") {
  node <- projected_crs_node(crs$wkt)
  if (is.null(node)) return(invisible(NULL))
  own <- own_proj_string(crs)
  given_string <- read_proj_string(text)
  # PROJ drops +geoc from some of these strings and cannot convert the others.
  planetocentric <- grepl("BASEGEODCRS[", node$text, fixed = TRUE) ||
    any(grepl("(?:^|\\s)\\+?geoc(?:\\s|$)", c(own, given_string), perl = TRUE))
  if (planetocentric && (!is.null(own) || grepl("BOUNDCRS[", substr(crs$wkt, 1, node$start - 1), fixed = TRUE))) {
    stop("PROJ cannot combine planetocentric latitudes (+geoc) with a datum shift or with options that ",
         "WKT cannot express, such as +R_A, +over or +lon_wrap. Remove +geoc or the other options.")
  }
  string <- if (is.null(given_string)) own else given_string
  if (is.null(string)) return(invisible(NULL))
  tokens <- sub("^\\++", "", strsplit(trimws(gsub("\\s*=\\s*", "=", string)), "\\s+")[[1]])
  keys <- sub("=.*", "", tokens)
  tokens <- tokens[keys %in% PROJ_ANGLES & !duplicated(keys)]
  values <- sub("^[^=]*=?", "", tokens)
  names(values) <- sub("=.*", "", tokens)
  given <- mapply(proj_angle, names(values), values)
  params <- projection_parameters(crs)
  used <- vapply(params[intersect(PROJ_ANGLES, names(params))], as.numeric, numeric(1))
  proj <- if (is.null(params[["proj"]])) "" else params[["proj"]]
  has <- function(key, where) key %in% names(where)
  problem <- NULL
  for (key in names(values)) {
    if (startsWith(key, "lat_") && has(key, used) && abs(used[[key]] - given[[key]]) > 1e-9) {
      problem <- sprintf("+%s=%s becomes +%s=%.12g", key, values[[key]], key, used[[key]])
      break
    }
  }
  for (added in list(c("lcc", "lat_1", "lat_2"), c("omerc", "gamma", "alpha"))) {
    if (proj == added[1] && has(added[2], given) && !has(added[3], given) && has(added[3], used)) {
      problem <- sprintf("PROJ adds +%s=%.12g", added[3], used[[added[3]]])
    }
  }
  origin <- if (has("lat_0", used)) used[["lat_0"]] else 0
  if (proj == "stere" && has("lat_ts", given) && abs(origin) != 90 && given[["lat_ts"]] != origin) {
    problem <- sprintf("PROJ ignores +lat_ts=%s, because +lat_0 is not a pole", values[["lat_ts"]])
  }
  if (!is.null(problem)) {
    stop(sprintf(paste0("PROJ would use another projection than this PROJ string (+proj=%s): %s. ",
                        "Correct the string, for example with consistent signs or the missing parameter."), proj, problem))
  }
}

# The projection that PROJ really uses, as the parameters of a PROJ string. PROJ accepts many method
# names and identifiers and rounds angles, so its own result is the reference. Angles are in decimal degrees.
projection_parameters <- function(crs) {
  node <- projected_crs_node(crs$wkt)
  if (is.null(node)) return(list())
  # The datum does not matter here. An unknown one keeps GDAL from looking for grid files online.
  embedded <- own_proj_string(crs)
  if (is.null(embedded)) {
    definition <- paste0('PROJCRS["x",BASEGEOGCRS["x",DATUM["x",ELLIPSOID["x",6378137,298.257223563]]],',
                         node$conversion, ',CS[Cartesian,2],AXIS["x",east],AXIS["y",north],LENGTHUNIT["metre",1]]')
  } else {
    other <- paste0("^\\+?(?:datum|ellps|[abfR]|rf|es|towgs84|nadgrids|geoidgrids|geoid_crs|pm|over|lon_wrap|title|",
                    "R_\\w+|units|vunits|to_meter|vto_meter|type|no_defs|wktext)(?:=.*)?$")
    tokens <- strsplit(trimws(gsub("\\s*=\\s*", "=", embedded)), "\\s+")[[1]]
    tokens <- sub("^\\+*", "+", tokens[!grepl(other, tokens, perl = TRUE)])
    definition <- paste(c(tokens, "+ellps=WGS84 +type=crs"), collapse = " ")
  }
  text <- tryCatch(suppressWarnings(st_crs(definition)$proj4string), error = function(e) NA_character_)
  if (is.null(text) || is.na(text) || !nzchar(text)) return(list())
  tokens <- sub("^\\+", "", strsplit(trimws(text), "\\s+")[[1]])
  tokens <- tokens[!duplicated(sub("=.*", "", tokens))]
  params <- setNames(as.list(ifelse(grepl("=", tokens, fixed = TRUE), sub("^[^=]*=", "", tokens), "")), sub("=.*", "", tokens))
  for (key in intersect(PROJ_ANGLES, names(params))) {
    params[[key]] <- format(proj_angle(key, params[[key]]), digits = 15, scientific = FALSE, trim = TRUE)
  }
  params
}

# The latitudes in degrees that --lat-orig, --lat-sp and --lat-sp2 change, or NA.
projection_latitudes <- function(wkt) {
  angles <- wkt_angle_parameters(wkt)
  vapply(LATITUDE_PARAMETERS, function(names) {
    i <- which(angles$name %in% names)
    if (length(i)) angles$value[i[1]] * angles$degrees_per_unit[i[1]] else NA_real_
  }, numeric(1))
}

# Reject a projection that PROJ silently collapses, misplaces or reads differently.
# original is the CRS before the latitude overrides, if any.
check_projection <- function(crs, original = NULL) {
  node <- projected_crs_node(crs$wkt)
  if (is.null(node)) return(invisible(NULL))
  method <- regmatches(node$conversion, regexec('METHOD\\["((?:[^"]|"")*)"((?:,\\s*ID\\[[^]]*\\])*)',
                                                node$conversion, perl = TRUE))[[1]]
  check_method_identifier(crs$wkt, method)
  params <- projection_parameters(crs)
  overridden <- !is.null(original)
  origin <- projection_latitudes(crs$wkt)[[1]]
  proj <- params[["proj"]]
  if (is.null(proj)) {
    # PROJ has no Mercator (variant A) with another origin than the equator.
    if (overridden && identical(projection_parameters(original)[["proj"]], "merc")) {
      stop(sprintf("PROJ cannot use the latitude of origin %.12g in this Mercator CRS. Allowed: --lat-orig = 0.", origin))
    }
    return(invisible(NULL))
  }
  latitude <- function(key, default = 0) {
    if (is.null(params[[key]])) default else as.numeric(params[[key]])
  }
  conic <- proj %in% c("lcc", "aea", "eqdc")
  origin_key <- if (proj %in% c("bonne", "loxim")) "lat_1" else "lat_0"
  lo <- latitude(origin_key)
  sp <- latitude(if (conic) "lat_1" else "lat_ts")
  sp2 <- latitude("lat_2", sp)
  label <- if (overridden) c("--lat-orig", "--lat-sp", "--lat-sp2")
           else c(paste0("+", origin_key), if (conic) "+lat_1" else "+lat_ts", "+lat_2")
  # PROJ treats latitudes closer than 1e-10 radians as equal.
  tolerance <- 1e-10 * 180 / pi
  pole <- 90 - tolerance
  correct <- if (overridden) "" else " Correct the CRS definition."
  require_latitude <- function(valid, allowed, ...) {
    if (isTRUE(valid)) return(invisible(NULL))
    shown <- c(TRUE, conic || proj %in% c("eqc", "cea", "merc", "wag3", "stere"), conic && !is.null(params[["lat_2"]]))
    stop(sprintf("This CRS (+proj=%s in PROJ) cannot use these latitudes: %s. Allowed: %s.%s", proj,
                 paste(sprintf("%s=%.12g", label, c(lo, sp, sp2))[shown], collapse = ", "),
                 sprintf(allowed, ...), correct))
  }
  if (overridden && (gsub("[^a-z]", "", tolower(method[2])) == "polarstereographicvarianta" ||
                     grepl('"EPSG",\\s*0*9810\\b', method[3], perl = TRUE))) {
    # Not a limit that PROJ rounds to, but the only two values. 1e-12 covers other angle units.
    require_latitude(abs(abs(origin) - 90) < 1e-12, "%s = -90 or 90", label[1])
  }
  if (proj %in% c("eqc", "cea", "merc", "wag3")) {
    require_latitude(abs(sp) < pole, "-90 < %s < 90", label[2])
  } else if (proj == "stere" && overridden && !is.null(params[["lat_ts"]])) {
    # The sign of the standard parallel selects the pole.
    if (projection_latitudes(original$wkt)[[2]] < 0) require_latitude(sp < 0, "-90 <= %s < 0", label[2])
    else require_latitude(sp > 0, "0 < %s <= 90", label[2])
  } else if (proj %in% c("omerc", "somerc", "col_urban")) {
    require_latitude(abs(lo) < pole, "-90 < %s < 90", label[1])
  } else if (proj %in% c("murd2", "pconic")) {
    limits <- conic_latitude_limits(params)
    if (limits$low > -90) require_latitude(lo > limits$low + tolerance, "%.12g < %s", limits$low, label[1])
    else require_latitude(lo < limits$high - tolerance, "%s < %.12g", label[1], limits$high)
  } else if (proj %in% c("krovak", "mod_krovak")) {
    require_latitude(lo > -pole, "-90 < %s <= 90", label[1])
  } else if (proj == "labrd" || proj == "lcc" && is.null(params[["lat_2"]]) && sp == lo) {
    require_latitude(abs(lo) > tolerance && abs(lo) < pole, "-90 < %s < 90, except 0", label[1])
  } else if (proj == "bonne") {
    require_latitude(abs(lo) > tolerance, "-90 <= %s <= 90, except 0", label[1])
  } else if (conic) {
    if (proj == "lcc") require_latitude(max(abs(sp), abs(sp2)) < pole, "-90 < %s, %s < 90", label[2], label[3])
    require_latitude(abs(sp + sp2) >= tolerance, "%s and %s that are not opposite (such as -30 and 30)", label[2], label[3])
    # The pole opposite the cone is infinitely far away.
    if (proj == "lcc" && sp + sp2 > 0) require_latitude(lo > -pole, "-90 < %s <= 90", label[1])
    if (proj == "lcc" && sp + sp2 < 0) require_latitude(lo < pole, "-90 <= %s < 90", label[1])
  }
  # Some projections have a fixed origin. PROJ does not report another value.
  if (is.na(origin) || !is.null(own_proj_string(crs))) origin <- lo
  fixed <- if (overridden) projection_latitudes(original$wkt)[[1]] else if (proj == "nzmg") -41 else 0
  if (!is.na(fixed) && !isTRUE(abs(origin - fixed) <= tolerance) && ignores_origin(params, origin_key)) {
    stop(sprintf("PROJ ignores the latitude of origin %.12g in this CRS (+proj=%s in PROJ). Allowed: %s = %.12g.%s",
                 origin, proj, label[1], fixed, correct))
  }
}

# Reject a METHOD whose name and EPSG identifier mean different projections. PROJ would pick one silently.
check_method_identifier <- function(wkt, method) {
  if (!length(method) || !grepl('ID["EPSG"', method[3], fixed = TRUE)) return(invisible(NULL))
  found <- lapply(c(sprintf('METHOD["%s"', method[2]), paste0('METHOD["x"', method[3])), function(text) {
    other <- tryCatch(suppressWarnings(st_crs(sub(method[1], text, wkt, fixed = TRUE))), error = function(e) NA)
    if (is.na(other)) NULL else projection_parameters(other)[["proj"]]
  })
  if (!is.null(found[[1]]) && !is.null(found[[2]]) && found[[1]] != found[[2]]) {
    stop(sprintf(paste0('The METHOD of this CRS is contradictory: the name "%s" and its EPSG identifier mean different ',
                        "projections (+proj=%s and +proj=%s in PROJ). Correct the definition."),
                 method[2], found[[1]], found[[2]]))
  }
}

# Tell whether PROJ gives the same coordinates for another latitude of origin.
ignores_origin <- function(params, key) {
  if (is.null(params[[key]])) return(TRUE)
  lon <- as.numeric(if (!is.null(params[["lonc"]])) params[["lonc"]] else if (is.null(params[["lon_0"]])) 0 else params[["lon_0"]])
  points <- cbind(lon + 5, seq(-80, 80, 20))
  origin <- as.numeric(params[[key]])
  results <- lapply(c(origin, origin - if (origin > 0) 1 else -1), function(value) {
    params[[key]] <- format(value, digits = 15, scientific = FALSE, trim = TRUE)
    text <- paste0("+", names(params), ifelse(nzchar(params), paste0("=", params), ""), collapse = " ")
    tryCatch(suppressWarnings(sf_project("+proj=longlat +ellps=WGS84", text, points, keep = TRUE, warn = FALSE)),
             error = function(e) NULL)
  })
  if (any(vapply(results, is.null, logical(1)))) return(FALSE)
  valid <- rowSums(!is.finite(cbind(results[[1]], results[[2]]))) == 0
  any(valid) && all(abs(results[[1]] - results[[2]])[valid, ] < 1e-3)
}

# The lowest and highest latitude of these conics and the latitude of the cone apex. Their radius
# contains tan(latitude - central parallel), so it is infinite 90 degrees away and continues on
# the opposite side of the map. PROJ does not report this.
conic_latitude_limits <- function(params) {
  first <- as.numeric(params[["lat_1"]])
  second <- if (params[["proj"]] == "ccon") first else as.numeric(params[["lat_2"]])
  center <- (first + second) / 2
  apex <- sign(center) * 90
  if (params[["proj"]] == "murd2") {
    # The radius is zero before the pole.
    apex <- center + atan(sqrt(cos((second - first) / 2 * pi / 180)) / tan(center * pi / 180)) * 180 / pi
  }
  list(low = max(-90, center - 90), high = min(90, center + 90), apex = apex)
}

# Reject grid lines that PROJ would silently place far away or on the opposite side.
check_grid_latitudes <- function(crs, south, north) {
  params <- projection_parameters(crs)
  if (!isTRUE(params[["proj"]] %in% c("murd2", "pconic", "ccon"))) return(invisible(NULL))
  limits <- conic_latitude_limits(params)
  tolerance <- 1e-10 * 180 / pi  # PROJ treats closer latitudes as equal.
  if (limits$apex > 0) {
    valid <- south > limits$low + tolerance && north <= limits$apex + tolerance
    usable <- sprintf("%.12g < latitude <= %.12g", limits$low, floor(limits$apex * 1e4) / 1e4)
  } else {
    valid <- south >= limits$apex - tolerance && north < limits$high - tolerance
    usable <- sprintf("%.12g <= latitude < %.12g", ceiling(limits$apex * 1e4) / 1e4, limits$high)
  }
  if (!valid) {
    stop(sprintf(paste0(
      "The grid from latitude %.12g to %.12g is outside the usable latitudes of +proj=%s: %s. ",
      "PROJ would place lines far away or on the opposite side of the map without an error, ",
      "so -skipf and -p cannot skip them. Restrict the latitudes with -e. ",
      "With --raster or --vector, a smaller -g can also help."), south, north, params[["proj"]], usable))
  }
}

# What QGIS can ignore because it takes the CRS for a registered one. QGIS compares the WKT parameters
# only. It does not see options that WKT keeps as a PROJ string, and it also accepts another prime meridian.
ignored_by_qgis <- function(crs) {
  node <- projected_crs_node(crs$wkt)
  if (is.null(node)) return(character(0))
  embedded <- own_proj_string(crs)
  tokens <- if (is.null(embedded)) character(0) else strsplit(trimws(gsub("\\s*=\\s*", "=", embedded)), "\\s+")[[1]]
  found <- sub("^\\+*", "+", grep("^\\+*(?:R_\\w+(?:=.*)?|over)$", tokens, perl = TRUE, value = TRUE))
  base <- extract_wkt_node(node$text, "(?:BASEGEOGCRS|BASEGEODCRS)")
  if (!is.null(base) && is.null(extract_last_authority_from_text(node$text)) && is.null(extract_last_authority_from_text(base))) {
    meridian <- regmatches(base, regexec('PRIMEM\\["(?:[^"]|"")*",\\s*([-+0-9.eE]+)', base, perl = TRUE))[[1]][2]
    if (isTRUE(as.numeric(meridian) != 0)) found <- c(found, "+pm")
  }
  found
}

warn_about_qgis <- function(crs) {
  ignored <- ignored_by_qgis(crs)
  if (!length(ignored)) return(invisible(NULL))
  advice <- c(
    if (any(startsWith(ignored, "+R_"))) "If a fixed radius suits your data, use +R=<metres> instead of the sphere option.",
    if ("+over" %in% ignored) "Without longitudes beyond 180 degrees from the central meridian, +over is not needed.",
    if ("+pm" %in% ignored) "If one exists, use a CRS code with this prime meridian.")
  message("WARNING: QGIS can mistake this CRS for a registered one, such as EPSG:4087, and ignore ",
          paste(ignored, collapse = " "), ". It then shows the grid in the wrong place, kilometres or even a whole map ",
          "width away. The saved CRS is correct. Check that QGIS does not show a registered code as the layer CRS. ",
          paste(advice, collapse = " "))
}

# PROJ rejects some definitions only when it converts, so a dry run must try it too.
# Some projections show only a small area, so the centre and the requested extent are tried too.
check_transformation <- function(crs_geo, crs, extent = NULL) {
  params <- projection_parameters(crs)
  lon <- as.numeric(c(params[["lon_0"]], params[["lonc"]], get_projection_center_lat_lon(crs)$lon, 0)[1])
  lat <- if (is.null(params[["lat_0"]])) 0 else as.numeric(params[["lat_0"]])
  points <- rbind(cbind(lon + 5, seq(-80, 80, 20)), c(lon, lat))
  if (!is.null(extent)) {
    points <- rbind(points, as.matrix(expand.grid(seq(extent[1], extent[3], length.out = 5),
                                                  seq(extent[2], extent[4], length.out = 5))))
  }
  xy <- tryCatch(suppressWarnings(grid_project(crs_geo, crs, points)), error = conditionMessage)
  if (is.character(xy) || !any(rowSums(!is.finite(xy)) == 0)) {
    stop("PROJ cannot convert to this CRS. Check its projection and parameters, including ",
         "--lat-orig/--lat-sp/--lat-sp2. PROJ reported: ",
         if (is.character(xy)) xy else "no usable operation")
  }
}

# Remove the identifiers of the outermost CRS, not those of its parts.
remove_own_ids <- function(wkt) {
  unquoted <- mask_wkt_text(wkt)
  ids <- gregexpr(",\\s*ID\\[(?:[^\\[\\]]|\\[[^\\[\\]]*\\])*\\]", unquoted, perl = TRUE)[[1]]
  for (i in rev(which(ids > 0))) {
    before <- strsplit(substr(unquoted, 1, ids[i] - 1), "")[[1]]
    if (sum(before == "[") - sum(before == "]") == 1) {
      wkt <- paste0(substr(wkt, 1, ids[i] - 1), substring(wkt, ids[i] + attr(ids, "match.length")[i]))
    }
  }
  wkt
}

# Point the axes of a polar projection away from the other pole. The axis along the central meridian
# moves to the opposite meridian, and the other one stays.
flip_pole_axes <- function(wkt) {
  angles <- wkt_angle_parameters(wkt)
  i <- which(startsWith(angles$name, "Longitude of "))
  center <- if (length(i)) angles$value[i[1]] * angles$degrees_per_unit[i[1]] else 0
  pat <- '\\b(north|south),\\s*MERIDIAN\\[([-+0-9.eE]+),\\s*(ANGLEUNIT\\["[^"]+",\\s*([-+0-9.eE]+))'
  hits <- gregexpr(pat, wkt, perl = TRUE)
  regmatches(wkt, hits) <- lapply(regmatches(wkt, hits), function(axes) vapply(axes, function(axis) {
    part <- regmatches(axis, regexec(pat, axis, perl = TRUE))[[1]]
    scale <- as.numeric(part[5]) * 180 / pi
    meridian <- as.numeric(part[3]) * scale
    if (abs((meridian - center + 90) %% 180 - 90) < 45) meridian <- meridian + 180
    meridian <- 180 - (180 - meridian) %% 360
    sprintf("%s,MERIDIAN[%.12g,%s", if (part[2] == "north") "south" else "north", meridian / scale, part[4])
  }, character(1)))
  wkt
}

# Remove what identifies or describes the registered CRS before a latitude changed. Other software
# can prefer the identifier or the name to the parameters. The base CRS keeps its own.
customize_wkt <- function(wkt, flipped) {
  node <- projected_crs_node(wkt)
  method <- regmatches(node$conversion, regexec('METHOD\\["((?:[^"]|"")*)"', node$conversion, perl = TRUE))[[1]][2]
  text <- sub(paste0("^PROJCRS\\[", WKT_TEXT), "", node$text, perl = TRUE)
  text <- paste0('PROJCRS["Custom ', method, '"', text)
  text <- sub(paste0("\\bCONVERSION\\[", WKT_TEXT), 'CONVERSION["Custom"', text, perl = TRUE)
  nested <- paste0('(?:[^\\]\\["]|', WKT_TEXT, ')')
  text <- gsub(sprintf(",\\s*USAGE\\[(?:%s|\\[%s*\\])*\\]", nested, nested), "", text, perl = TRUE)
  if (flipped) text <- flip_pole_axes(text)
  wkt <- paste0(substr(wkt, 1, node$start - 1), remove_own_ids(text), substring(wkt, node$end + 1))
  wkt <- sub(paste0("^COMPOUNDCRS\\[", WKT_TEXT), 'COMPOUNDCRS["Custom"', wkt, perl = TRUE)
  remove_own_ids(wkt)
}

override_projection_latitude_parameters <- function(crs_obj, lat_orig = NULL, lat_sp = NULL, lat_sp2 = NULL) {
  requested <- Filter(Negate(is.null), list(lat_orig = lat_orig, lat_sp = lat_sp, lat_sp2 = lat_sp2))
  if (!length(requested)) return(list(crs = crs_obj, applied = list()))

  wkt <- crs_obj$wkt
  if (is.null(wkt) || is.na(wkt) || !nzchar(wkt)) {
    stop('Target CRS has no WKT; cannot apply projection parameter overrides.')
  }
  # PROJ reads this remark instead of the WKT parameters, so changing them has no effect.
  embedded <- own_proj_string(crs_obj)
  if (!is.null(embedded)) {
    stop("--lat-orig/--lat-sp/--lat-sp2 have no effect on this CRS, because PROJ uses the PROJ string stored in it: ",
         embedded, "\nPass that string to -srs with the latitude you need, and remove these options.")
  }

  original <- projection_latitudes(wkt)
  applied <- list()
  for (key in names(requested)) {
    hit <- replace_wkt_parameter_value(wkt, LATITUDE_PARAMETERS[[key]], requested[[key]])
    if (is.null(hit$matched)) {
      available <- names(extract_wkt_parameters(wkt))
      stop(sprintf(
        'Requested --%s override, but the target CRS does not expose a compatible parameter. Available WKT parameter names: %s',
        gsub('_', '-', key),
        if (length(available)) paste(available, collapse = ', ') else 'none'
      ))
    }
    wkt <- hit$wkt
    applied[[key]] <- hit$matched
  }
  # PROJ would use 0 degrees for a latitude that the definition lacks.
  missing <- is.na(original)
  if (isTRUE(projection_parameters(crs_obj)[["proj"]] %in% c("lcc", "aea", "eqdc")) && any(missing) && !all(missing[-1])) {
    names <- c("Latitude of false origin", "Latitude of 1st standard parallel", "Latitude of 2nd standard parallel")
    stop(sprintf("The CRS definition lacks %s. Add it before using --lat-orig/--lat-sp/--lat-sp2.",
                 paste(names[missing], collapse = " and ")))
  }

  # GDAL replaces a definition that keeps the name or identifier of a registered CRS.
  flipped <- !is.null(lat_orig) && abs(original[[1]]) == 90 && lat_orig == -original[[1]]
  crs <- st_crs(customize_wkt(wkt, flipped))
  saved <- wkt_angle_parameters(crs$wkt)
  for (key in names(requested)) {
    value <- requested[[key]]
    i <- which(saved$name %in% LATITUDE_PARAMETERS[[key]])
    if (length(i) != 1L ||
        abs(saved$value[i] * saved$degrees_per_unit[i] - value) > abs(value) * 1e-14) {
      stop(sprintf("Could not verify a unique --%s value of %s in the CRS.", gsub("_", "-", key), value))
    }
  }
  check_projection(crs, crs_obj)
  list(crs = crs, applied = applied)
}

check_meters_units <- function(crs_obj, projected) {
  if (!projected) {
    stop(paste0(
      "-u meters requires a projected target CRS, but the given CRS is not projected.\n",
      "Use a projected CRS (e.g. polar stereographic) or omit -u to use degrees."
    ))
  }
  unit <- st_crs(crs_obj)$units_gdal
  if (is.null(unit) || is.na(unit) || !tolower(unit) %in% c("metre", "meter")) {
    stop(sprintf(
      "-u meters requires a projected CRS whose linear unit is the metre (got '%s').",
      if (is.null(unit) || is.na(unit)) "unknown" else unit
    ))
  }
  invisible(NULL)
}

# Tell whether PROJ uses this projection, except for the regular spherical method.
is_equidistant_cylindrical <- function(crs) {
  node <- projected_crs_node(crs$wkt)
  if (is.null(node)) return(FALSE)
  conversion <- node$conversion
  embedded <- own_proj_string(crs)
  projection <- if (!is.null(embedded)) {
    regmatches(embedded, regexpr("(?:^|\\s)\\+?proj\\s*=\\s*\\K\\S+", embedded, perl = TRUE))
  }
  if (length(projection)) return(projection == "eqc")
  # The regular forms of the method and of its spherical variant (1029, formerly 9823)
  regular <- function(name, codes) {
    grepl(sprintf('METHOD\\["Equidistant[ _]Cylindrical%s"(?:,\\s*ID\\["EPSG",\\s*(?:%s)\\])?\\]', name, codes),
          conversion, perl = TRUE)
  }
  if (regular("", "1028")) return(TRUE)
  if (regular(" \\(Spherical\\)", "1029|9823")) return(FALSE)
  # PROJ accepts many other names and identifiers, so compare coordinates.
  # An unknown datum keeps GDAL from looking for grid files online.
  datum <- 'DATUM["x",ELLIPSOID["x",6378137,298.257223563]]'
  geographic <- paste0('GEOGCRS["x",', datum, ',CS[ellipsoidal,2],AXIS["longitude",east],AXIS["latitude",north],',
                       'ANGLEUNIT["degree",0.0174532925199433]]')
  projected <- paste0('PROJCRS["x",BASEGEOGCRS["x",', datum, '],', conversion,
                      ',CS[Cartesian,2],AXIS["x",east],AXIS["y",north],LENGTHUNIT["metre",1]]')
  if (is.na(st_crs(projected))) stop("Cannot read the projection of the output CRS.")
  # Without keep, a point outside the projection can end the R process on Windows.
  xy <- tryCatch(sf_project(geographic, projected, cbind(c(10, 10, 10, 20, 20), c(0, 30, 60, 0, 60)),
                            keep = TRUE, warn = FALSE), error = function(e) NULL)
  if (!identical(dim(xy), c(5L, 2L)) || !all(is.finite(xy))) {
    # Many projections cannot convert all these points. Only EPSG 1028 is certain without them.
    return(grepl('(?s)METHOD\\[.*?\\bID\\["EPSG",\\s*0*1028\\b', conversion, perl = TRUE))
  }
  x <- xy[, 1]
  y <- xy[, 2]
  # Meridians 10 and 20 degrees east are equally far apart at any latitude. Parallels are evenly
  # spaced with the spherical formulas and follow the meridian arc with the ellipsoidal ones.
  abs((x[5] - x[3]) - (x[4] - x[1])) < 1e-3 &&
    (abs(y[3] - 2 * y[2] + y[1]) < 1e-3 ||
       abs(y[2] - y[1] - 3320113.3979) < 1e-3 && abs(y[3] - y[1] - 6654072.8195) < 1e-3)
}

# Reject degree grids that PROJ < 9.8.0 would silently place with spherical formulas.
check_equidistant_cylindrical <- function(crs) {
  if (crs$InvFlattening == 0) return(invisible(NULL))
  # sf_extSoftVersion() reports the PROJ version sf was built with, which can
  # differ from the loaded library. Test the formula that is really in use.
  y <- tryCatch(sf_project("+proj=longlat +ellps=WGS84", "+proj=eqc +ellps=WGS84", cbind(0, 60))[2],
                error = conditionMessage)
  matches <- function(expected) is.numeric(y) && isTRUE(abs(y - expected) < 1)
  if (matches(6654072.8195)) return(invisible(NULL))  # Meridian arc from the equator to 60 degrees
  if (!is_equidistant_cylindrical(crs)) return(invisible(NULL))
  if (matches(6378137 * pi / 3)) {
    stop(sprintf(paste0(
      "Degree grids in an ellipsoidal Equidistant Cylindrical CRS require PROJ >= 9.8.0 ",
      "(found an earlier version; sf reports %s). Earlier versions use spherical formulas. ",
      'For Conda, run: conda install -c conda-forge r-sf "proj>=9.8.0"'
    ), sf_extSoftVersion()[["PROJ"]]))
  }
  stop(sprintf(paste0(
    "Cannot verify the PROJ formulas for Equidistant Cylindrical. The test conversion returned: %s ",
    "(sf reports PROJ %s). Check the sf and PROJ installation."
  ), if (is.null(y)) "no result" else toString(y), sf_extSoftVersion()[["PROJ"]]))
}

# Integer multiples of step inside [vmin, vmax] (grid anchored at 0).
meter_ticks <- function(vmin, vmax, step, eps = 1e-9) {
  k0 <- ceiling(vmin / step - eps)
  k1 <- floor(vmax / step + eps)
  if (k1 < k0) return(numeric(0))
  (k0:k1) * step
}

# Sample positions from vmin to vmax (both included) spaced by res.
meter_samples <- function(vmin, vmax, res) {
  s <- seq(vmin, vmax, by = res)
  if (length(s) > 1L && vmax - s[length(s)] < 1e-9 * max(1, abs(vmax))) {
    s <- s[-length(s)]
  }
  c(s, vmax)
}

RES_FLOOR_DEGREES <- 0.1
RES_FLOOR_METERS <- 10
SIZE_CONFIRM_BYTES <- 100e6
BYTES_PER_VERTEX <- 16  # 2D double coordinates in WKB

# Number of values seq(vmin, vmax + 1e-12, by = step) would yield (without allocating them).
count_samples <- function(vmin, vmax, step) {
  floor((vmax + 1e-12 - vmin) / step) + 1
}

# Lines and vertices the grid would contain. An upper bound; needs no CRS.
estimate_grid <- function(is_meters, xmin, xmax, ymin, ymax, xstep, ystep, xres, yres, nde, raster = FALSE) {
  if (is_meters || raster) {
    n_x <- max(0, floor(xmax / xstep + 1e-9) - ceiling(xmin / xstep - 1e-9) + 1)
    n_y <- max(0, floor(ymax / ystep + 1e-9) - ceiling(ymin / ystep - 1e-9) + 1)
    per_h <- ceiling((xmax - xmin) / xres) + 1
    per_v <- ceiling((ymax - ymin) / yres) + 1
    if (!is_meters && nde && abs(xmax - xmin - 360) < 1e-9 && n_x > 1 &&
        abs(xmin + (n_x - 1) * xstep - xmax) < 1e-9) n_x <- n_x - 1
  } else {
    n_x <- count_samples(xmin, xmax, xstep)
    n_y <- count_samples(ymin, ymax, ystep)
    if (nde && abs((xmax - xmin) - 360) < 1e-9 && n_x > 1 &&
        abs(xmin + (n_x - 1) * xstep - xmax) < 1e-9) n_x <- n_x - 1
    per_h <- count_samples(xmin, xmax, xres)
    per_v <- count_samples(ymin, ymax, yres)
  }
  # n_y horizontal lines run along x (per_h vertices each); n_x vertical lines run along y (per_v each).
  list(lines = n_x + n_y, vertices = n_y * per_h + n_x * per_v)
}

format_size <- function(n) {
  for (u in c("B", "KB", "MB", "GB")) {
    if (n < 1000) return(if (u == "B") sprintf("%.0f B", n) else sprintf("%.1f %s", n, u))
    n <- n / 1000
  }
  sprintf("%.1f TB", n)
}

# Ask until the answer is y/yes or n/no (case-insensitive). End of input counts as no.
ask_yes_no <- function(question) {
  con <- file("stdin")
  open(con)
  on.exit(close(con), add = TRUE)
  repeat {
    cat(question)
    flush.console()
    answer <- readLines(con, n = 1L, warn = FALSE)
    if (length(answer) == 0L) return(FALSE)
    answer <- tolower(trimws(answer))
    if (answer %in% c("y", "yes")) return(TRUE)
    if (answer %in% c("n", "no")) return(FALSE)
    cat("Please answer 'y' (yes) or 'n' (no).\n")
  }
}

# Warn and ask for confirmation when -r is below its recommended lower bound or the output is large.
# Recommended range per axis: floor <= res <= step/2, with floor = 0.1 degrees or 10 m;
# when step/2 is smaller than the floor, the floor is relaxed to step/2.
# Quits with status 1 (before anything is written) unless the user answers yes or -y is given.
confirm_output_size <- function(is_meters, xmin, xmax, ymin, ymax, xstep, ystep, xres, yres, nde, yes, raster = FALSE) {
  unit <- if (is_meters) "m" else "degrees"
  floor_res <- if (is_meters) RES_FLOOR_METERS else RES_FLOOR_DEGREES
  low <- character(0)
  high <- character(0)
  for (a in list(list("xres", xres, xstep), list("yres", yres, ystep))) {
    lower <- min(floor_res, a[[3]] / 2)
    if (a[[2]] < lower * (1 - 1e-9)) {
      low <- c(low, sprintf("%s=%g is below the recommended lower bound %g %s", a[[1]], a[[2]], lower, unit))
    } else if (a[[2]] > a[[3]] / 2 * (1 + 1e-9)) {
      high <- c(high, sprintf("%s=%g exceeds step/2 (%g %s); lines may look coarse", a[[1]], a[[2]], a[[3]] / 2, unit))
    }
  }

  est <- estimate_grid(is_meters, xmin, xmax, ymin, ymax, xstep, ystep, xres, yres, nde, raster)
  size <- est$vertices * BYTES_PER_VERTEX

  for (msg in high) message(sprintf("NOTE: %s.", msg))

  reasons <- low
  if (size > SIZE_CONFIRM_BYTES) {
    reasons <- c(reasons, sprintf("estimated output size exceeds %s", format_size(SIZE_CONFIRM_BYTES)))
  }
  if (length(reasons) == 0L) return(invisible(NULL))

  message("WARNING: ", paste(reasons, collapse = "; "), ".")
  message(sprintf(
    "  Estimated output: ~%s (%s vertices in %s lines; approximate, geometry only).",
    format_size(size),
    format(est$vertices, big.mark = ",", scientific = FALSE),
    format(est$lines, big.mark = ",", scientific = FALSE)
  ))

  if (yes) {
    message("  Continuing because -y/--yes was given.")
    return(invisible(NULL))
  }
  if (!isatty(stdin())) {
    message(paste0(
      "  Aborted: standard input is not a terminal, so the confirmation cannot be asked.\n",
      "  Re-run interactively, or pass -y/--yes to continue without asking."
    ))
    quit(status = 1)
  }
  if (!ask_yes_no("Continue? [y/N]: ")) {
    message("Aborted: no output was written.")
    quit(status = 1)
  }
  invisible(NULL)
}

open_quick_view_window <- function() {
  sysname <- Sys.info()[["sysname"]]
  if (identical(sysname, "Windows")) {
    grDevices::windows(width = 9, height = 7)
  } else if (identical(sysname, "Darwin")) {
    grDevices::quartz(width = 9, height = 7)
  } else {
    grDevices::x11(width = 9, height = 7)
  }
}

# Quick View (-q/--qview): the output file is already written when this runs,
# so any problem is reported as a warning and does not change the exit status.
quick_view <- function(path, line_layer, point_layer = NULL) {
  tryCatch({
    lines <- st_read(path, layer = line_layer, quiet = TRUE)
    if (nrow(lines) == 0L) {
      message("WARNING: nothing to show in Quick View (no features written).")
      return(invisible(NULL))
    }
    open_quick_view_window()
    gt <- if ("grid_type" %in% names(lines)) lines$grid_type else rep(NA_character_, nrow(lines))
    col <- ifelse(gt %in% "major", "black", ifelse(gt %in% "minor", "grey60", "grey30"))
    lwd <- ifelse(gt %in% "major", 2, 1)
    plot(st_geometry(lines), col = col, lwd = lwd, axes = TRUE, main = basename(path), reset = FALSE)
    if (!is.null(point_layer)) {
      pts <- st_read(path, layer = point_layer, quiet = TRUE)
      if (nrow(pts) > 0L) plot(st_geometry(pts), add = TRUE, pch = 16, col = "red")
    }
    cat("Quick View window opened (close the window to finish).\n")
    while (grDevices::dev.cur() > 1L) Sys.sleep(0.2)
  }, error = function(e) {
    message(sprintf("WARNING: Quick View failed: %s", conditionMessage(e)))
  })
  invisible(NULL)
}

plot_ply_centerlines <- function(path, preview) {
  coords <- do.call(rbind, lapply(preview$polylines, function(line) {
    rbind(preview$points[line, , drop = FALSE], NA_real_)
  }))
  rgl::plot3d(coords, type = "l", col = "grey30", aspect = "iso",
              xlab = "X", ylab = "Y", zlab = "Z", main = basename(path))
}

quick_view_ply <- function(path, preview) {
  tryCatch({
    if (!requireNamespace("rgl", quietly = TRUE)) {
      stop("PLY Quick View requires rgl (install.packages('rgl')).")
    }
    device <- rgl::open3d(mouseMode = c("none", "trackball", "zoom", "fov", "pull"))
    on.exit(if (device %in% rgl::rgl.dev.list()) rgl::close3d(device), add = TRUE)
    devices <- rgl::rgl.dev.list()
    if (!device %in% devices[names(devices) != "null"]) {
      stop("PLY Quick View needs an interactive rgl device.")
    }
    plot_ply_centerlines(path, preview)
    cat("Quick View window opened (close the window to finish).\n")
    while (device %in% rgl::rgl.dev.list()) Sys.sleep(0.2)
  }, error = function(e) {
    message(sprintf("WARNING: Quick View failed: %s", conditionMessage(e)))
  })
  invisible(NULL)
}

ply_settings <- function(opts) {
  defaults <- list(origin = c(0, 0, 0), "far-scale" = 3, "offset-distance" = 0,
                   "offset-fraction" = 0, "batch-size" = 200000, "tube-radius" = 0, "tube-segments" = 8)
  settings <- lapply(names(defaults), function(k) {
    x <- suppressWarnings(as.numeric(get_optional(opts, k, defaults[[k]])))
    if (any(!is.finite(x))) stop(sprintf("--%s requires finite numeric values.", k))
    x
  })
  names(settings) <- names(defaults)
  if (!is.null(opts[["offset-distance"]]) && !is.null(opts[["offset-fraction"]])) {
    stop("--offset-distance and --offset-fraction are mutually exclusive.")
  }
  if (settings[["far-scale"]] <= 0) stop("--ray-scale must be > 0.")
  if (settings[["batch-size"]] <= 0 || settings[["batch-size"]] != floor(settings[["batch-size"]])) stop("--ray-batch must be a positive integer.")
  if (settings[["tube-radius"]] < 0) stop("--tube-rad must be >= 0.")
  if (settings[["tube-segments"]] < 3 || settings[["tube-segments"]] != floor(settings[["tube-segments"]])) stop("--tube-seg must be an integer >= 3.")
  rgb <- suppressWarnings(as.numeric(strsplit(get_optional(opts, "color", "255,255,255"), ",", fixed = TRUE)[[1]]))
  if (length(rgb) != 3L || any(!is.finite(rgb)) || any(rgb != floor(rgb) | rgb < 0 | rgb > 255)) stop("--ply-rgb requires three integers in 0..255: R,G,B.")
  settings$color <- rgb
  settings$input_mesh <- get_optional(opts, "input-mesh", NULL)
  if (is.null(settings$input_mesh) || !file.exists(settings$input_mesh) || dir.exists(settings$input_mesh)) {
    stop("PLY output requires an existing --input-mesh/-mesh file.")
  }
  settings
}

metadata_values <- function(record) {
  vapply(record, function(x) {
    if (is.logical(x)) return(paste(tolower(as.character(x)), collapse = " "))
    if (is.numeric(x)) return(paste(sprintf("%.15g", x), collapse = " "))
    paste(x, collapse = " ")
  }, character(1))
}

ply_quote <- function(value) {
  escaped <- vapply(utf8ToInt(enc2utf8(value)), function(x) {
    if (x == 34L) return('\\"')
    if (x == 92L) return('\\\\')
    if (x < 32L) return(sprintf("\\u%04x", x))
    intToUtf8(x)
  }, character(1))
  paste0('"', paste(escaped, collapse = ""), '"')
}

cross3 <- function(a, b) c(a[2] * b[3] - a[3] * b[2], a[3] * b[1] - a[1] * b[3], a[1] * b[2] - a[2] * b[1])
normalize3 <- function(x) {
  n <- sqrt(sum(x * x))
  if (n == 0) x else x / n
}

ply_tubes <- function(points, polylines, radius, segments) {
  vertices <- faces <- vector("list", length(polylines))
  offset <- 0L
  for (part in seq_along(polylines)) {
    pts <- points[polylines[[part]], , drop = FALSE]
    keep <- c(TRUE, sqrt(rowSums((pts[-1, , drop = FALSE] - pts[-nrow(pts), , drop = FALSE])^2)) > radius * 1e-9)
    pts <- pts[keep, , drop = FALSE]
    if (nrow(pts) < 2L) next
    closed <- sqrt(sum((pts[1, ] - pts[nrow(pts), ])^2)) < radius * 1e-3
    if (closed) pts <- pts[-nrow(pts), , drop = FALSE]
    n <- nrow(pts)
    if (n < 2L) next
    tangents <- matrix(0, n, 3)
    tangents[1, ] <- normalize3(pts[2, ] - pts[1, ])
    tangents[n, ] <- normalize3(pts[n, ] - pts[n - 1L, ])
    if (n > 2L) for (i in 2:(n - 1L)) tangents[i, ] <- normalize3(pts[i + 1L, ] - pts[i - 1L, ])
    normals <- binormals <- matrix(0, n, 3)
    ref <- if (abs(tangents[1, 3]) > 0.9) c(0, 1, 0) else c(0, 0, 1)
    normals[1, ] <- normalize3(cross3(tangents[1, ], ref))
    binormals[1, ] <- normalize3(cross3(tangents[1, ], normals[1, ]))
    for (i in 2:n) {
      normal <- normals[i - 1L, ] - sum(normals[i - 1L, ] * tangents[i, ]) * tangents[i, ]
      if (sqrt(sum(normal^2)) < 1e-12) {
        ref <- if (abs(tangents[i, 3]) > 0.9) c(0, 1, 0) else c(0, 0, 1)
        normal <- cross3(tangents[i, ], ref)
      }
      normals[i, ] <- normalize3(normal)
      binormals[i, ] <- normalize3(cross3(tangents[i, ], normals[i, ]))
    }
    angles <- 2 * pi * (0:(segments - 1L)) / segments
    v <- matrix(0, n * segments + if (closed) 0L else 2L, 3)
    for (i in seq_len(n)) {
      ring <- outer(cos(angles), normals[i, ]) + outer(sin(angles), binormals[i, ])
      v[(i - 1L) * segments + seq_len(segments), ] <- sweep(radius * ring, 2, pts[i, ], "+")
    }
    pairs <- if (closed) n else n - 1L
    f <- matrix(0L, pairs * segments * 2L + if (closed) 0L else 2L * segments, 3)
    cursor <- 0L
    k <- 0:(segments - 1L)
    k2 <- (k + 1L) %% segments
    for (i in seq_len(pairs)) {
      j <- if (i == n) 1L else i + 1L
      a <- offset + (i - 1L) * segments + k
      b <- offset + (i - 1L) * segments + k2
      c <- offset + (j - 1L) * segments + k2
      d <- offset + (j - 1L) * segments + k
      f[cursor + seq_len(2L * segments), ] <- rbind(cbind(a, b, c), cbind(a, c, d))
      cursor <- cursor + 2L * segments
    }
    if (!closed) {
      v[n * segments + 1:2, ] <- pts[c(1, n), , drop = FALSE]
      f[cursor + seq_len(2L * segments), ] <- rbind(
        cbind(offset + n * segments, offset + k2, offset + k),
        cbind(offset + n * segments + 1L, offset + (n - 1L) * segments + k, offset + (n - 1L) * segments + k2))
    }
    vertices[[part]] <- v
    faces[[part]] <- f
    offset <- offset + nrow(v)
  }
  list(vertices = do.call(rbind, vertices), elements = do.call(rbind, faces))
}

write_fitted_ply <- function(output, settings, grid, res, extent, nde, metadata = NULL, preview = FALSE) {
  if (!requireNamespace("Rvcg", quietly = TRUE)) stop("PLY output requires Rvcg: install.packages('Rvcg') or conda install -c conda-forge r-rvcg.")
  mesh <- Rvcg::vcgImport(settings$input_mesh, updateNormals = FALSE, clean = TRUE, silent = TRUE)
  if (is.null(mesh$it) || ncol(mesh$it) == 0L || any(!is.finite(mesh$vb))) stop("Input mesh has no finite triangular surface.")
  origin <- settings$origin
  radius <- max(sqrt(colSums(sweep(mesh$vb[1:3, , drop = FALSE], 1, origin, "-")^2)))
  if (!is.finite(radius) || radius <= 0) stop("Input mesh radius must be positive.")
  far <- radius * settings[["far-scale"]]
  offset <- settings[["offset-distance"]] + radius * settings[["offset-fraction"]]
  full <- abs(extent[3] - extent[1] - 360) < 1e-9
  lats <- seq_inclusive(extent[4], extent[2], grid[2])
  lons <- seq_inclusive(extent[1], extent[3], grid[1])
  if (nde && full && length(lons) > 1L && abs(tail(lons, 1) - extent[3]) < 1e-9) lons <- head(lons, -1)
  lon_samples <- seq_inclusive(extent[1], extent[3], res[1])
  if (full && abs(tail(lon_samples, 1) - extent[3]) < 1e-9) lon_samples <- head(lon_samples, -1)
  lat_samples <- seq_inclusive(extent[4], extent[2], res[2])
  samples <- c(lapply(lats, function(lat) cbind(lat, lon_samples)),
               lapply(lons, function(lon) cbind(lat_samples, lon)))
  sizes <- vapply(samples, nrow, integer(1))
  end <- cumsum(sizes)
  start <- c(1L, head(end, -1L) + 1L)
  angles <- do.call(rbind, samples) * pi / 180
  directions <- cbind(cos(angles[, 1]) * cos(angles[, 2]), cos(angles[, 1]) * sin(angles[, 2]), sin(angles[, 1]))
  points <- matrix(NA_real_, nrow(directions), 3)
  hit <- rep(FALSE, nrow(directions))
  batch <- settings[["batch-size"]]
  cat(sprintf("[INFO] Rvcg ray intersector; %d faces, %d ray samples\n", ncol(mesh$it), nrow(directions)))
  for (first in seq(1, nrow(directions), by = batch)) {
    ids <- first:min(first + batch - 1L, nrow(directions))
    d <- directions[ids, , drop = FALSE]
    rays <- Rvcg::setRays(sweep(d * far, 2, origin, "+"), -d)
    found <- Rvcg::vcgRaySearch(rays, mesh, maxtol = far + radius, mindist = FALSE)
    valid <- found$quality == 1 & colSums(!is.finite(found$vb[1:3, , drop = FALSE])) == 0
    selected <- ids[valid]
    points[selected, ] <- t(found$vb[1:3, valid, drop = FALSE]) + directions[selected, , drop = FALSE] * offset
    hit[selected] <- TRUE
  }
  polylines <- list()
  for (i in seq_along(samples)) {
    ids <- start[i]:end[i]
    groups <- rle(hit[ids])
    ends <- cumsum(groups$lengths)
    begins <- c(1L, head(ends, -1L) + 1L)
    for (j in which(groups$values & groups$lengths >= 2L)) {
      line <- ids[begins[j]:ends[j]]
      if (i <= length(lats) && full && all(hit[ids])) line <- c(line, line[1])
      polylines[[length(polylines) + 1L]] <- line
    }
  }
  if (length(polylines) == 0L) stop("No fitted edges were generated; the existing output is unchanged.")
  tube <- settings[["tube-radius"]] > 0
  if (tube) {
    geometry <- ply_tubes(points, polylines, settings[["tube-radius"]], settings[["tube-segments"]])
    vertices <- geometry$vertices
    elements <- geometry$elements
    if (is.null(elements) || nrow(elements) == 0L) stop("No tube faces were generated.")
  } else {
    vertices <- points[hit, , drop = FALSE]
    vertex_ids <- rep(NA_integer_, length(hit))
    vertex_ids[hit] <- seq_len(sum(hit)) - 1L
    elements <- do.call(rbind, lapply(polylines, function(line) cbind(vertex_ids[head(line, -1)], vertex_ids[tail(line, -1)])))
  }
  con <- file(output, "wt", encoding = "UTF-8")
  on.exit(close(con), add = TRUE)
  writeLines(c("ply", "format ascii 1.0"), con)
  if (!is.null(metadata)) {
    metadata$mesh_radius <- radius
    metadata$ray_engine <- "Rvcg"
    values <- metadata_values(metadata)
    writeLines(paste0("comment mkgraticule ", names(values), "=", vapply(values, ply_quote, character(1))), con)
  }
  writeLines(c(sprintf("element vertex %d", nrow(vertices)), "property float x", "property float y", "property float z"), con)
  if (tube) {
    writeLines(c("property uchar red", "property uchar green", "property uchar blue", sprintf("element face %d", nrow(elements)), "property list uchar int vertex_indices"), con)
  } else {
    writeLines(c(sprintf("element edge %d", nrow(elements)), "property int vertex1", "property int vertex2", "property uchar red", "property uchar green", "property uchar blue"), con)
  }
  writeLines("end_header", con)
  rgb <- settings$color
  for (i in seq_len(nrow(vertices))) {
    text <- sprintf("%.9f %.9f %.9f", vertices[i, 1], vertices[i, 2], vertices[i, 3])
    writeLines(if (tube) paste(text, paste(rgb, collapse = " ")) else text, con)
  }
  for (i in seq_len(nrow(elements))) {
    text <- paste(elements[i, ], collapse = " ")
    writeLines(if (tube) paste("3", text) else paste(text, paste(rgb, collapse = " ")), con)
  }
  cat(sprintf("Saved PLY vertices: %d; %s: %d; ray hits: %d; ray misses: %d\n", nrow(vertices), if (tube) "faces" else "edges", nrow(elements), sum(hit), sum(!hit)))
  if (preview) return(list(points = points, polylines = polylines))
  invisible(NULL)
}

reproject_grid <- function(grid, crs, skip, partial) {
  previous <- Sys.getenv("OGR_ENABLE_PARTIAL_REPROJECTION", unset = NA_character_)
  on.exit(if (is.na(previous)) Sys.unsetenv("OGR_ENABLE_PARTIAL_REPROJECTION") else Sys.setenv(OGR_ENABLE_PARTIAL_REPROJECTION = previous), add = TRUE)
  Sys.setenv(OGR_ENABLE_PARTIAL_REPROJECTION = if (partial) "TRUE" else "FALSE")
  transformed <- tryCatch(suppressWarnings(st_transform(grid, crs, partial = partial)), error = function(e) {
    if (!skip) stop(e)
    geoms <- lapply(st_geometry(grid), function(geom) {
      tryCatch(suppressWarnings(st_transform(st_sfc(geom, crs = st_crs(grid)), crs, partial = partial))[[1]],
               error = function(e) st_linestring())
    })
    st_set_geometry(grid, st_sfc(geoms, crs = crs))
  })
  failed <- st_is_empty(transformed)
  if (any(failed) && !skip) stop("Some grid lines failed reprojection. Restrict -e or use -skipf/--skipfailures, optionally with -p/--partial-reprojection.")
  if (any(failed)) message(sprintf("WARNING: skipped %d grid lines that failed reprojection.", sum(failed)))
  transformed[!failed, , drop = FALSE]
}

# Closed ring along the outer pixel edges, or through the outer pixel centers for inset 0.5.
raster_ring <- function(gt, width, height, inset = 0) {
  x <- c(inset, width-inset, width-inset, inset, inset)
  y <- c(inset, inset, height-inset, height-inset, inset)
  cbind(gt[1] + gt[2]*x + gt[3]*y, gt[4] + gt[5]*x + gt[6]*y)
}

horizontal_wkt <- function(crs, kind) {
  wkt <- crs$wkt
  if (!is.na(crs) && wkt_top_keyword(wkt) %in% c("COMPOUNDCRS", "BOUNDCRS")) {
    # A 2D grid uses the horizontal component of the source.
    source <- extract_wkt_node(wkt, "SOURCECRS")
    if (!is.null(source)) wkt <- source
    horizontal <- extract_wkt_node(wkt, "PROJCRS")
    if (is.null(horizontal)) horizontal <- extract_wkt_node(wkt, "GEOGCRS")
    wkt <- horizontal
  }
  if (is.na(crs) || !wkt_top_keyword(wkt) %in% c("GEOGCRS", "GEOGCS", "GEODCRS", "PROJCRS", "PROJCS")) {
    stop(kind, " requires a geographic or projected CRS. Assign a CRS or use -srs and -e.")
  }
  wkt
}

read_vector_frame <- function(path, layer, fid) {
  layers <- st_layers(path)$name
  if (is.null(layer)) {
    if (length(layers) != 1) stop("Select an input layer with --vector-layer.")
    layer <- layers[1]
  }
  if (!layer %in% layers) stop("Unknown vector layer: ", layer)
  data <- st_read(path, layer = layer, quiet = TRUE,
                  fid_column_name = if (is.null(fid)) character(0) else ".ogr_fid")
  if (!inherits(data, "sf")) stop("Vector layer requires geometry.")
  wkt <- horizontal_wkt(st_crs(data), "Vector")
  if (identical(st_crs(data)$Name, "Undefined geographic SRS")) stop("Vector layer requires a CRS.")
  if (!is.null(fid)) {
    # sf appends the OGR FID after the attributes and may rename it on collision.
    fields <- st_drop_geometry(data)
    matches <- which(fields[[length(fields)]] == fid)
    if (length(matches) != 1) stop("Unknown vector FID: ", fid)
    data <- data[matches, ]
    cat(sprintf("Reference FID: %s\n", fid))
  }
  b <- as.numeric(st_bbox(data))
  if (any(!is.finite(b)) || b[1] >= b[3] || b[2] >= b[4]) {
    stop("Vector layer requires a finite bounding box with positive width and height.")
  }
  # Map the unit square to the envelope for the shared footprint calculations.
  gt <- c(b[1], b[3] - b[1], 0, b[4], 0, b[2] - b[4])
  list(wkt = wkt, polygon = st_sfc(st_polygon(list(raster_ring(gt, 1, 1)))),
       gt = gt, size = c(1, 1),
       metadata = list(mode = "vector", vector = basename(path), vector_layer = layer))
}

read_raster_frame <- function(path) {
  info <- sf::gdal_read(path, read_data = FALSE)
  if (!length(info$bands)) stop("Select a raster dataset with at least one band.")
  wkt <- horizontal_wkt(info$crs, "Raster")
  gt <- info$geotransform
  if (info$default_geotransform != 0 || length(gt) != 6 || any(!is.finite(gt)) ||
      gt[2] * gt[6] == gt[3] * gt[5]) stop("Raster requires an invertible affine geotransform.")
  width <- info$cols[2]
  height <- info$rows[2]
  list(wkt = wkt, polygon = st_sfc(st_polygon(list(raster_ring(gt, width, height)))),
       gt = gt, size = c(width, height),
       metadata = list(mode = "raster", raster = basename(path), raster_size = c(width, height),
                       raster_geotransform = gt))
}

raster_lonlat <- function(projected, geographic, coords) {
  # Some projections return wrapped longitudes for positions off the map.
  # Only positions that project back onto themselves are usable. PROJ loses
  # about half its digits next to a pole, up to 1e-8 of the body radius.
  ll <- grid_project(projected, geographic, coords)
  back <- grid_project(geographic, projected, ll)
  error <- pmax(abs(back[, 1] - coords[, 1]), abs(back[, 2] - coords[, 2]))
  tolerance <- max(1e-6 * max(abs(coords)), 1e-7 * projected$SemiMajor)
  ll[!(is.finite(error) & error <= tolerance), ] <- NaN
  ll
}

# Central meridian of a projection that is cut open 180 degrees away from it.
seam_longitude <- function(projected, geographic) {
  center <- get_projection_center_lat_lon(projected)$lon
  if (is.null(center)) center <- 0
  lat <- seq(-80, 80, 10)
  size <- function(xy) sqrt(rowSums(xy^2))
  # A west-positive CRS can state the parameter with the opposite sign.
  for (lon in c(center, -center)) {
    lon <- 180 - (180 - lon) %% 360
    west <- grid_project(geographic, projected, cbind(lon - 180 + 1e-6, lat))
    near <- grid_project(geographic, projected, cbind(lon - 180 + 2e-6, lat))
    east <- grid_project(geographic, projected, cbind(lon + 180 - 1e-6, lat))
    if (any(size(east - west) > 1000 * size(near - west), na.rm = TRUE)) return(lon)
  }
  NULL
}

# Geographic bounds of the ring, or NULL if no part of it can be inverse-projected.
raster_degree_bounds <- function(ring, projected, geographic, gt, width, height, inset, seam) {
  finite <- function(xy) is.finite(xy[, 1]) & is.finite(xy[, 2])
  distance <- function(xy, point) sqrt((xy[, 1] - point[1])^2 + (xy[, 2] - point[2])^2)
  to_pixel <- function(xy) solve(matrix(gt[c(2, 5, 3, 6)], 2), xy - gt[c(1, 4)])
  # Latitude and longitude have no extremum inside the usable part of the
  # raster except at a pole, so follow the outline of that part.
  ring_points <- function(t) {
    i <- floor(t) %% 4 + 1
    ring[i, , drop = FALSE] + (t %% 1) * (ring[i+1, , drop = FALSE] - ring[i, , drop = FALSE])
  }
  t <- (0:1023) / 256
  # Find a usable position to search from if parts of the ring are off the map.
  # Also sample the point on each edge nearest the projection center. A narrow
  # limb can fall entirely between regular samples, even on a sheared raster
  # where clamping pixel coordinates misses the disk.
  uv <- as.matrix(expand.grid(inset + (width - 2*inset) * (0:32) / 32,
                              inset + (height - 2*inset) * (0:32) / 32))
  center <- get_projection_center_lat_lon(projected)
  xy <- grid_project(geographic, projected, cbind(if (is.null(center$lon)) 0 else center$lon,
                                                  if (is.null(center$lat)) 0 else center$lat))
  if (all(is.finite(xy))) {
    edges <- diff(ring)
    length2 <- rowSums(edges^2)
    along <- -rowSums(sweep(ring[1:4, ], 2, xy[1, ]) * edges)
    fraction <- ifelse(length2 > 0, along / length2, 0)
    t <- sort(unique(c(t, ((0:3) + pmin(1, pmax(0, fraction))) %% 4)))
    uv <- rbind(uv, pmin(pmax(to_pixel(xy[1, ]), inset), c(width, height) - inset))
  }
  mesh <- cbind(gt[1] + uv[, 1]*gt[2] + uv[, 2]*gt[3], gt[4] + uv[, 1]*gt[5] + uv[, 2]*gt[6])
  mesh <- rbind(mesh, ring_points(t))
  mesh <- mesh[finite(raster_lonlat(projected, geographic, mesh)), , drop = FALSE]
  if (!nrow(mesh)) return(NULL)
  anchor <- mesh[which.min(distance(mesh, colMeans(mesh))), ]

  pixel <- min(sqrt(sum(gt[c(2, 5)]^2)), sqrt(sum(gt[c(3, 6)]^2)))
  # Exclude only coordinate noise at the pole, never whole pixels of a long strip.
  pole_radius <- min(0.001 * pixel, max(1e-7, 64 * .Machine$double.eps * max(abs(ring))))
  tolerance <- 2e-9 * (width + height) + 1e-15 * max(abs(ring)) / pixel
  edge_poles <- list()
  poles <- numeric(0)
  all_longitudes <- FALSE
  for (pole in c(-90, 90)) {
    xy <- grid_project(geographic, projected, cbind(c(0, 90), pole))
    if (!all(is.finite(xy)) || sqrt(sum((xy[1, ] - xy[2, ])^2)) > 1e-7) next
    uv <- to_pixel(xy[1, ])
    depth <- min(uv - inset, c(width, height) - inset - uv)
    if (depth < -tolerance) next
    poles <- c(poles, pole)
    if (depth <= tolerance) edge_poles <- c(edge_poles, list(xy[1, ])) else all_longitudes <- TRUE
  }

  # Positions along the ring, moved toward the anchor onto the edge of the map.
  outline <- function(t) {
    xy <- ring_points(t)
    ll <- raster_lonlat(projected, geographic, xy)
    bad <- which(!finite(ll))
    if (length(bad)) {
      ray <- sweep(xy[bad, , drop = FALSE], 2, anchor)
      low <- numeric(length(bad))
      size <- 1
      for (k in seq_len(13)) {
        size <- size / 16
        s <- as.vector(outer(low, size * (1:15), "+"))
        ok <- finite(raster_lonlat(projected, geographic, cbind(anchor[1] + s*ray[, 1], anchor[2] + s*ray[, 2])))
        ok <- matrix(ok, ncol = 15)
        alive <- rep(TRUE, length(bad))
        for (j in 1:15) {
          alive <- alive & ok[, j]
          low <- low + size * alive
        }
      }
      xy[bad, ] <- cbind(anchor[1] + low*ray[, 1], anchor[2] + low*ray[, 2])
      ll[bad, ] <- raster_lonlat(projected, geographic, xy[bad, , drop = FALSE])
    }
    if (!is.null(seam)) {
      # Both edges of the map share a longitude. Use the nearer one.
      offset <- (ll[, 1] - seam + 180) %% 360 - 180
      edge <- which(abs(offset) > 180 - 1e-6)
      if (length(edge)) {
        gap <- lapply(c(1, -1), function(side) {
          at <- grid_project(geographic, projected, cbind(seam + side*(180 - 1e-9), ll[edge, 2])) -
            xy[edge, , drop = FALSE]
          sqrt(rowSums(at^2))
        })
        offset[edge] <- ifelse(gap[[1]] <= gap[[2]], 1, -1) * abs(offset[edge])
      }
      ll[, 1] <- seam + offset
    }
    # A pole on the outline has no longitude of its own.
    for (point in edge_poles) ll[distance(xy, point) <= pole_radius, 1] <- NaN
    ll
  }

  ll <- outline(t)
  known <- is.finite(ll[, 1])
  t <- t[known]
  ll <- ll[known, , drop = FALSE]
  n <- length(t)
  if (!n) return(NULL)
  if (is.null(seam)) {
    # Start after the largest jump, which can cross a pole on the outline.
    jump <- which.max(abs((diff(c(ll[, 1], ll[1, 1])) + 180) %% 360 - 180))
    first <- (seq_len(n) - 1 + jump) %% n + 1
    t <- t[first]
    ll <- ll[first, , drop = FALSE]
    ll[, 1] <- ll[, 1] - 360 * cumsum(c(0, round(diff(ll[, 1]) / 360)))
  }
  # Collect the highest samples toward the west, north, east and south.
  axes <- c(1, 2, 1, 2)
  signs <- c(-1, 1, 1, -1)
  peaks <- lapply(1:4, function(k) {
    value <- signs[k] * ll[, axes[k]]
    peak <- which(value >= value[c(n, seq_len(n-1))] & value >= value[c(seq_len(n)[-1], 1)])
    head(peak[order(-value[peak])], 4)
  })
  side <- rep(1:4, lengths(peaks))
  peak <- unlist(peaks)
  axis <- axes[side]
  sign <- signs[side]
  best <- sign * ll[cbind(peak, axis)]
  at <- t[peak]
  # Longitudes across a pole are half a turn apart. Align new positions with
  # the middle of the interval, where rounding cannot pick the wrong turn.
  middle <- mean(range(ll[, 1]))
  # Narrow the search around all of them at once.
  size <- 1 / 256
  for (k in seq_len(6)) {
    near <- outer(at, size * (-8:8) / 8, "+")
    found <- outline(as.vector(near))
    if (is.null(seam)) found[, 1] <- found[, 1] + 360 * round((middle - found[, 1]) / 360)
    score <- sign * found[cbind(seq_len(nrow(found)), axis)]
    score[!is.finite(found[, 1])] <- -Inf
    score <- matrix(score, ncol = 17)
    i <- cbind(seq_along(at), max.col(score, ties.method = "first"))
    at <- ifelse(score[i] > best, near[i], at)
    best <- pmax(best, score[i])
    size <- size / 8
  }
  bounds <- signs * vapply(1:4, function(k) max(best[side == k]), numeric(1))
  west <- bounds[1]
  north <- max(bounds[2], poles)
  east <- bounds[3]
  south <- min(bounds[4], poles)
  if (!is.null(seam)) {
    if (all_longitudes) {
      west <- seam - 180
      east <- seam + 180
    }
  } else {
    turn <- west - ((west + 180) %% 360 - 180)
    west <- west - turn
    east <- east - turn
    if (all_longitudes || east - west >= 360 - 1e-9) {
      west <- -180
      east <- 180
    } else if (east > 360) {
      west <- west - 360
      east <- east - 360
    }
  }
  c(west, min(90, north), east, max(-90, south))
}

# Grid lines enclosing low..high. Lines up to the inner bounds are close enough.
# slack covers floating-point error only.
round_out <- function(low, high, inner_low, inner_high, step, slack) {
  line_below <- function(bound, inner) {
    line <- ceiling((bound - slack) / step) * step
    if (line <= inner + slack) line else line - step
  }
  low <- line_below(low, inner_low)
  high <- -line_below(-high, -inner_high)
  # Both edges can reach the same line, such as one through the middle of a
  # single pixel. Enclose the raster rather than favor one side.
  if (low < high) c(low, high) else c(low - step, high + step)
}

raster_bounds <- function(frame, target, geographic, is_meters, projected, dx, dy, tolerance) {
  method <- regmatches(target$wkt, regexpr('METHOD[[]"[^"]+', target$wkt))
  cylindrical <- !is_meters && projected && length(method) &&
    grepl("Equidistant Cylindrical|Equirectangular|^METHOD[[]\"Mercator |Pseudo[ -]Mercator", method)
  mercator <- cylindrical && grepl("Mercator", method)
  gt <- frame$gt
  width <- frame$size[1]
  height <- frame$size[2]
  if (!is_meters && projected && !cylindrical) frame$seam <- seam_longitude(target, geographic)
  bounds_of <- function(inset) {
    ring <- raster_ring(gt, width, height, inset)
    if (cylindrical) {
      center <- get_projection_center_lat_lon(target)$lon
      if (is.null(center)) center <- 0
      ref <- grid_project(geographic, target, cbind(c(center, center+1), 0))
      step <- ref[2, 1] - ref[1, 1]
      if (!is.finite(step) || step == 0) stop("Cannot determine the reference longitude scale.")
      x0 <- ref[1, 1]
      frame$cylinder <<- list(center = center, x0 = x0, step = step)
      lon <- center + (ring[, 1] - x0) / step
      y <- ring[, 2]
      if (!mercator) {
        poles <- grid_project(geographic, target, cbind(center, c(-90, 90)))
        y <- pmax(min(poles[, 2]), pmin(max(poles[, 2]), y))
      }
      lat <- grid_project(target, geographic, cbind(x0, y))[, 2]
      if (!all(is.finite(lat))) stop("Cannot determine the reference latitude range.")
      return(c(min(lon), max(lat), max(lon), min(lat)))
    }
    if (!is_meters && projected) {
      return(raster_degree_bounds(ring, target, geographic, gt, width, height, inset, frame$seam))
    }
    c(min(ring[, 1]), max(ring[, 2]), max(ring[, 1]), min(ring[, 2]))
  }
  extent <- bounds_of(0)
  if (is.null(extent)) stop("Reference has no usable coordinate extent.")
  # Numerical error only: a few units in the last place of the bounds, or
  # projection noise far below both the grid spacing and the pixel size.
  slack <- function(low, high, step) {
    max(16 * .Machine$double.eps * max(abs(low), abs(high), step),
        min(1e-9 * step, 1e-6 * (high - low) / (2 * max(width, height))))
  }
  slack_x <- slack(extent[1], extent[3], dx)
  slack_y <- slack(extent[4], extent[2], dy)
  # Grid lines between these bounds and the outer edges are within the
  # tolerance, which never exceeds half a pixel so all pixel centers stay inside.
  inner <- if (tolerance > 0) bounds_of(0.5)
  if (is.null(inner)) {
    # No pixel center may be usable even if part of the outer pixels is.
    inner <- extent
  } else {
    if (!is_meters) {
      # Compare longitudes on the same turn.
      inner[c(1, 3)] <- inner[c(1, 3)] + 360 * round((sum(extent[c(1, 3)]) - sum(inner[c(1, 3)])) / 720)
    }
    inner <- c(min(inner[1], extent[1] + tolerance*dx), max(inner[2], extent[2] - tolerance*dy),
               max(inner[3], extent[3] - tolerance*dx), min(inner[4], extent[4] + tolerance*dy))
  }
  if (!is_meters && (!projected || !is.null(frame$cylinder))) {
    # Limit the grid before estimating its size or sampling parallels.
    if (extent[1] >= 360 - 1e-9) stop("No usable ", frame$metadata$mode, " longitude range at or below 360 degrees.")
    half <- abs(extent[3:4] - extent[1:2]) / (2*frame$size)
    # Check all four original edges before rounding, including on coarse grids.
    rounded_globe <- frame$metadata$mode == "raster" && gt[3] == 0 && gt[5] == 0 &&
      (all(abs(extent - c(0, 90, 360, -90)) <= rep(half, 2)) ||
       all(abs(extent - c(-180, 90, 180, -90)) <= rep(half, 2)))
    if (inner[3] > 360 + 1e-9 && !rounded_globe) {
      message("WARNING: ", if (frame$metadata$mode == "raster") "Raster" else "Vector", " extends beyond 360 degrees longitude. ",
              "No grid will be generated beyond 360 degrees.")
    }
    if (extent[3] - extent[1] > 360 + 1e-9 && !rounded_globe && inner[3] <= 360 + 1e-9) {
      message("WARNING: Reference spans more than 360 degrees longitude. The grid covers only one longitude cycle.")
    }
    extent[3] <- min(extent[3], 360)
    if (extent[3]-extent[1] > 360) {
      left <- if (extent[1]+extent[3] >= 180) 0 else -180
      extent[c(1, 3)] <- c(left, left+360)
    }
  }
  if (!is_meters) {
    extent[2] <- min(90, extent[2])
    extent[4] <- max(-90, extent[4])
  }
  if (extent[1] >= extent[3] || extent[4] >= extent[2]) stop("Reference has no usable coordinate extent.")
  # Use the same bounds for previews, metadata and output.
  x <- round_out(extent[1], extent[3], inner[1], inner[3], dx, slack_x)
  y <- round_out(extent[4], extent[2], inner[4], inner[2], dy, slack_y)
  if (!is_meters) {
    left <- if (is.null(frame$seam)) -Inf else frame$seam - 180
    right <- if (is.null(frame$seam)) 360 else min(frame$seam + 180, 360)
    # A map limit can collapse a snapped interval. Retry just that axis
    # without snapping, also preserving full turns.
    if (max(left, x[1]) >= min(right, x[2]) ||
        (diff(x) < 360 - 1e-9 && extent[3]-extent[1] >= 360 - 1e-9)) {
      x <- round_out(extent[1], extent[3], extent[1], extent[3], dx, slack_x)
    }
    x <- c(max(left, x[1]), min(right, x[2]))
    if (diff(x) > 360 + 1e-9) x <- extent[c(1, 3)]

    limit_latitude <- function(bounds) {
      if (mercator) {
        # At or within 1e-6 degrees of a pole, stop at the raster edge.
        if (bounds[1] <= -90 + 1e-6) bounds[1] <- extent[4]
        if (bounds[2] >= 90 - 1e-6) bounds[2] <- extent[2]
        return(bounds)
      }
      c(max(-90, bounds[1]), min(90, bounds[2]))
    }
    y <- limit_latitude(y)
    if (y[1] >= y[2]) {
      y <- limit_latitude(round_out(extent[4], extent[2], extent[4], extent[2], dy, slack_y))
    }
  }
  if (x[1] >= x[2] || y[1] >= y[2]) stop("Reference has no usable coordinate extent.")
  # Adding zero turns -0 into 0.
  frame$extent <- c(x[1], y[2], x[2], y[1]) + 0
  if (frame$metadata$mode == "raster") frame$metadata$raster_tolerance <- tolerance
  frame
}

normalize_raster_longitudes <- function(grid) {
  # Only change attributes. The geometry stays on the original raster sheet.
  lon <- grid$lon
  changed <- which(abs(lon) > 180)
  if (!length(changed)) return(grid)
  high <- which(lon >= 360)
  low <- which(lon < -180)
  lon[high] <- lon[high] %% 360
  lon[low] <- (lon[low] + 180) %% 360 - 180
  grid$lon <- lon
  signed <- ifelse(lon > 180, lon - 360, lon)
  grid$lon_180[changed] <- vapply(signed[changed], lon_180_label, character(1))
  grid
}

project_raster_line <- function(line, src, dst, cylinder, seam = NULL) {
  coords <- unclass(line)
  if (!is.null(cylinder)) {
    xy <- grid_project(src, dst, cbind(cylinder$center, coords[, 2]))
    xy[, 1] <- cylinder$x0 + (coords[, 1]-cylinder$center) * cylinder$step
    if (!all(is.finite(xy))) stop("Cannot project the grid in this latitude range.")
    return(list(st_linestring(xy)))
  }
  if (!is.null(seam)) {
    # PROJ can place both edges of the map on the same side. Stay just inside.
    coords[, 1] <- pmin(pmax(coords[, 1], seam - 180 + 1e-9), seam + 180 - 1e-9)
  }
  xy <- grid_project(src, dst, coords)
  i <- seq_len(nrow(coords) - 1L)
  mid <- (coords[i, , drop = FALSE] + coords[i+1, , drop = FALSE]) / 2
  mid <- grid_project(src, dst, mid)
  # Split at invalid vertices and projection seams.
  left <- sqrt(rowSums((mid - xy[i, , drop = FALSE])^2))
  right <- sqrt(rowSums((mid - xy[i+1, , drop = FALSE])^2))
  ok <- is.finite(left) & is.finite(right) & pmax(left, right) <= 10 * pmin(left, right) + 1e-8
  starts <- which(ok & !c(FALSE, head(ok, -1)))
  ends <- which(ok & !c(tail(ok, -1), FALSE)) + 1L
  lapply(seq_along(starts), function(k) st_linestring(xy[starts[k]:ends[k], , drop = FALSE]))
}

project_grid_lines <- function(grid, target, cylinder = NULL, seam = NULL) {
  runs <- lapply(st_geometry(grid), project_raster_line, src = st_crs(grid), dst = target, cylinder = cylinder,
                 seam = seam)
  grid <- grid[rep(seq_along(runs), lengths(runs)), , drop = FALSE]
  if (!nrow(grid)) stop("No grid line could be projected. Try a smaller -g interval.")
  st_geometry(grid) <- st_sfc(do.call(c, runs), crs = target)
  grid
}

# The PROJ string that -srs gives, directly or in a file, or NULL.
read_proj_string <- function(text) {
  if (isTRUE(suppressWarnings(file.exists(text))) && !dir.exists(text)) {
    text <- paste(readLines(text, warn = FALSE, encoding = "UTF-8"), collapse = "\n")
  }
  text <- sub("^\ufeff", "", text)
  # Not WKT or PROJJSON
  if (!grepl("^\\s*(?:\\w+\\s*[\\[(]|\\{)", text, perl = TRUE) &&
      grepl("(?:^|\\s)\\+?(?:proj|init)\\s*=", text, perl = TRUE)) text
}

main <- function() {
opts <- parse_args(args)

proj_crs  <- get_optional(opts, "proj-crs", NULL)
out_info  <- resolve_output_format(
  get_required(opts, "outfile"),
  get_optional(opts, "format", NULL)
)
output    <- out_info$outfile
frame <- NULL
is_vector <- !is.null(opts[["vector"]])
fid <- opts[["fid"]]
if (!is.null(fid)) {
  if (!is_vector) stop("--fid requires --vector.")
  if (!grepl("^[0-9]+$", fid)) stop("--fid requires a non-negative integer.")
  fid <- sub("^0+(?=[0-9])", "", fid, perl = TRUE)
  if (nchar(fid) > 19 || (nchar(fid) == 19 && fid > "9223372036854775807")) stop("--fid exceeds signed 64-bit range.")
}
if (!is_vector && !is.null(opts[["vector-layer"]])) stop("--vector-layer requires --vector.")
if (is_vector && !is.null(opts[["raster"]])) stop("Choose either --raster or --vector.")
if (is_vector && !is.null(opts[["raster-tolerance"]])) stop("--raster-tolerance cannot be used with --vector.")
kind <- if (is_vector) "vector" else "raster"
reference <- opts[[kind]]
if (!is.null(reference)) {
  option <- paste0("--", kind)
  if (!is.null(proj_crs) || any(c("lon-min", "lon-max", "lat-min", "lat-max") %in% names(opts))) {
    stop(option, " supplies both CRS and extent. Use either ", option, " or -srs with optional -e.")
  }
  if (!is.null(opts[["input-mesh"]]) || identical(out_info$format, "ply")) {
    stop(option, " requires GeoPackage, SpatiaLite or GeoParquet output and conflicts with --input-mesh.")
  }
  if (any(c("lat-orig", "lat-sp", "lat-sp2") %in% names(opts))) {
    stop("Choose either ", option, " or -srs with projection overrides.")
  }
  # Compare plain paths and GDAL names such as GPKG:"path":table and vrt://path?options.
  path <- sub("^(vrt://|GPKG:|SQLITE:|GTI:)+", "", reference, ignore.case = TRUE)
  candidates <- reference
  if (path != reference) {
    path <- gsub('"', "", path, fixed = TRUE)
    candidates <- c(candidates, path)
    separators <- gregexpr("[:?]", path)[[1]]
    for (pos in separators[separators > 1]) candidates <- c(candidates, substr(path, 1, pos - 1))
  }
  if (normalizePath(output, mustWork = FALSE) %in% normalizePath(candidates, mustWork = FALSE)) {
    stop("Choose an output path different from the input ", kind, ".")
  }
  if (is_vector) {
    raster_tolerance <- 0
    frame <- read_vector_frame(reference, opts[["vector-layer"]], fid)
    frame$metadata$fid <- fid
  } else {
    raster_tolerance <- to_num(get_optional(opts, "raster-tolerance", "0.001"), "--raster-tolerance / -rtol")
    if (!is.finite(raster_tolerance) || raster_tolerance < 0 || raster_tolerance > 1) {
      stop(sprintf("raster-tolerance must be a fraction from 0 to 1 (got %s).", raster_tolerance))
    }
    frame <- read_raster_frame(reference)
  }
  proj_crs <- frame$wkt
  cat(sprintf("Reference %s: %s\n", kind, reference))
}
if (!identical(out_info$format, "ply") && (is.null(proj_crs) || !nzchar(trimws(proj_crs)))) {
  stop("-s/-srs/--srs is required for 2D output unless using --raster or --vector. Specify a CRS code, PROJ/WKT string, or .wkt/.prj file (e.g. -srs IAU_2015:30100 for Moon).")
}
if (!identical(out_info$format, "ply") && any(c("lat-orig", "lat-sp", "lat-sp2") %in% names(opts)) &&
    !is.null(read_proj_string(proj_crs))) {
  stop(paste("--lat-orig/--lat-sp/--lat-sp2 cannot be combined with a PROJ string in -srs.",
             "Set the latitude in the string instead (e.g. +lat_0, +lat_ts, +lat_1 or +lat_2),",
             "or use the code itself instead of +init (e.g. -srs EPSG:4087)."))
}
is_parquet <- out_info$format == "geoparquet"
if (is_parquet && (!requireNamespace("arrow", quietly = TRUE) || packageVersion("arrow") < "21.0.0" ||
                   !requireNamespace("jsonlite", quietly = TRUE))) {
  stop("GeoParquet 2.0 output requires arrow >= 21 and jsonlite.")
}
is_gpkg   <- out_info$is_gpkg || is_parquet  # Stage both layers before the Arrow export.
layer     <- get_optional(opts, "layer", NULL)
if (is.null(layer)) {
  layer <- "grid"
  point_layer <- "point"
} else {
  point_layer <- paste0(layer, "_point")
}
if (isTRUE(opts[["metadata"]]) && identical(layer, "mkgraticule_metadata")) {
  stop("Layer name 'mkgraticule_metadata' is reserved when --metadata is enabled.")
}

lat_min   <- to_num(get_optional(opts, "lat-min", "-90"),  "--lat-min / -e[4]")
lat_max   <- to_num(get_optional(opts, "lat-max",  "90"),  "--lat-max / -e[2]")
lon_min   <- to_num(get_optional(opts, "lon-min", "-180"), "--lon-min / -e[1]")
lon_max   <- to_num(get_optional(opts, "lon-max",  "180"), "--lon-max / -e[3]")
units     <- get_optional(opts, "units", "degrees")
is_meters <- identical(units, "meters")
# Shared defaults match Python: 5 degrees / 0.1 degrees, or 5000 m / 100 m.
mer_step  <- to_num(get_optional(opts, "meridian-step", if (is_meters) "5000" else "5"), "--meridian-step / -g[1]")
par_step  <- to_num(get_optional(opts, "parallel-step", if (is_meters) "5000" else "5"), "--parallel-step / -g[2]")
vstep_lat <- to_num(get_optional(opts, "vertex-step-lat", if (is_meters) "100" else "0.1"), "--vertex-step-lat / -r[2]")
vstep_lon <- to_num(get_optional(opts, "vertex-step-lon", if (is_meters) "100" else "0.1"), "--vertex-step-lon / -r[1]")

assert_positive(mer_step, "--meridian-step / -g[1]")
assert_positive(par_step, "--parallel-step / -g[2]")
assert_positive(vstep_lat, "--vertex-step-lat / -r[2]")
assert_positive(vstep_lon, "--vertex-step-lon / -r[1]")

major_mer_step <- if (!is.null(opts[["major-meridian-step"]])) to_num(opts[["major-meridian-step"]], "--major / -m[1]") else NULL
major_par_step <- if (!is.null(opts[["major-parallel-step"]])) to_num(opts[["major-parallel-step"]], "--major / -m[2]") else NULL
if (!is.null(major_mer_step)) {
  assert_positive(major_mer_step, "--major / -m[1]")
  xr <- major_mer_step / mer_step
  if (abs(xr - round(xr)) > 1e-9 || round(xr) < 1) {
    stop(sprintf("xmajor must be a natural-number multiple of xstep (got xmajor=%s, xstep=%s).", major_mer_step, mer_step))
  }
}
if (!is.null(major_par_step)) {
  assert_positive(major_par_step, "--major / -m[2]")
  yr <- major_par_step / par_step
  if (abs(yr - round(yr)) > 1e-9 || round(yr) < 1) {
    stop(sprintf("ymajor must be a natural-number multiple of ystep (got ymajor=%s, ystep=%s).", major_par_step, par_step))
  }
}

lat_orig <- if (!is.null(opts[["lat-orig"]])) to_num(opts[["lat-orig"]], "--lat-orig / -lo") else NULL
lat_sp   <- if (!is.null(opts[["lat-sp"]])) to_num(opts[["lat-sp"]], "--lat-sp / -ls") else NULL
lat_sp2  <- if (!is.null(opts[["lat-sp2"]])) to_num(opts[["lat-sp2"]], "--lat-sp2 / -ls2") else NULL
for (nm in c("lat_orig", "lat_sp", "lat_sp2")) {
  val <- get(nm)
  if (!is.null(val) && (val < -90 || val > 90)) {
    stop(sprintf("%s must be within [-90, 90] degrees (got %s).", gsub("_", "-", nm), val))
  }
}

skip <- isTRUE(opts[["skipfailures"]])
partial <- isTRUE(opts[["partial-reprojection"]])
if (identical(out_info$format, "ply")) {
  if (is_meters) stop("-u meters is not supported with PLY output.")
  settings <- ply_settings(opts)
  extent <- c(lon_min, lat_max, lon_max, lat_min)
  grid <- c(mer_step, par_step)
  res <- c(vstep_lon, vstep_lat)
  nde <- isTRUE(opts[["no-duplicate-endpoint"]])
  if (isTRUE(opts[["dry-run"]])) {
    cat(sprintf("Dry run: %s\nFormat: ply; units: degrees\nCoordinates: input mesh coordinates (PLY)\n", output))
    cat(sprintf("Input mesh: %s\nGrid: %s; resolution: %s\n", settings$input_mesh, paste(grid, collapse = " "), paste(res, collapse = " ")))
    cat(sprintf("Extent (xmin ymax xmax ymin): %s\n", paste(extent, collapse = " ")))
    cat("PLY size and fitted geometry are not estimated; mesh loading and ray casting are not performed.\n")
    cat(sprintf("Metadata: %s\n", if (isTRUE(opts[["metadata"]])) "enabled" else "disabled"))
    cat(if (file.exists(output)) "Existing output would be replaced.\n" else "A new output would be created.\n")
    cat("No files were written.\n")
    return(invisible(NULL))
  }
  record <- NULL
  if (isTRUE(opts[["metadata"]])) {
    record <- list(version = VERSION, implementation = "R", created_utc = format(Sys.time(), "%Y-%m-%dT%H:%M:%SZ", tz = "UTC"),
                   command = paste(shQuote(args), collapse = " "), outfile = output, format = "ply", units = "degrees",
                   extent = extent, grid = grid, res = res, no_duplicate_endpoint = nde,
                   input_mesh = settings$input_mesh, origin = settings$origin, far_scale = settings[["far-scale"]],
                   offset_distance = settings[["offset-distance"]], offset_fraction = settings[["offset-fraction"]],
                   batch_size = settings[["batch-size"]], color = settings$color,
                   tube_radius = settings[["tube-radius"]], tube_segments = settings[["tube-segments"]])
  }
  qview <- isTRUE(opts[["qview"]])
  if (isTRUE(opts[["ray-slow"]])) message("NOTE: --ray-slow is not needed by the Rvcg accelerator; ignored.")
  outdir <- dirname(output)
  dir.create(outdir, recursive = TRUE, showWarnings = FALSE)
  staging <- tempfile(pattern = ".mkgraticule-", tmpdir = outdir)
  if (!dir.create(staging)) stop("Cannot create staging directory.")
  on.exit(unlink(staging, recursive = TRUE), add = TRUE)
  staged <- file.path(staging, basename(output))
  preview <- write_fitted_ply(staged, settings, grid, res, extent, nde, record, preview = qview)
  if (!file.rename(staged, output)) stop(sprintf("Cannot replace '%s'; the existing output is unchanged. Close applications using it and retry.", output))
  cat(sprintf("Output: %s\n", output))
  if (qview) quick_view_ply(output, preview)
  return(invisible(NULL))
}

geo_crs <- infer_geo_crs_from_srs(proj_crs)
crs_geo  <- st_crs(geo_crs)
west_positive <- grepl('AXIS[[]"[^"]+",[[:space:]]*west', crs_geo$wkt)
crs_proj <- st_crs(proj_crs)
projected <- !is_geographic_input(proj_crs)
if (isTRUE(crs_proj$IsGeographic)) {
  # Read the horizontal axes, since the prime meridian can use a different unit.
  pat <- 'ORDER\\[[12]\\],\\s*ANGLEUNIT\\["[^"]+",\\s*([-+0-9.eE]+)'
  axes <- regmatches(crs_proj$wkt, gregexec(pat, crs_proj$wkt, perl = TRUE))[[1]]
  if (!length(axes) || any(abs(as.numeric(axes[2, ]) * 180 / pi - 1) > 1e-14)) {
    stop(sprintf("Geographic output CRS must use degrees (got '%s'). Use a degree-based geographic CRS or a projected CRS.",
                 crs_proj$units_gdal))
  }
}
if (projected) {
  check_proj_string(crs_proj, proj_crs)
  check_projection(crs_proj)
}
if (projected && !is_meters) check_equidistant_cylindrical(crs_proj)
if (projected && !is_meters && !identical(crs_geo$units_gdal, "degree")) {
  # Grid samples use degrees. Change only the geographic axes, not the prime meridian.
  axes <- gsub('(ORDER\\[[12]\\],\\s*)ANGLEUNIT\\["[^"]+",\\s*[-+0-9.eE]+(?:,\\s*ID\\[[^]]+\\])?\\]',
               '\\1ANGLEUNIT["degree",0.0174532925199433]', crs_geo$wkt, perl = TRUE)
  crs_geo <- st_crs(sub(',\\s*ID\\[[^]]+\\](?=\\s*\\]\\s*$)', '', axes, perl = TRUE))
}
if (!is.null(frame)) {
  frame <- raster_bounds(frame, crs_proj, crs_geo, is_meters, projected, mer_step, par_step, raster_tolerance)
  lon_min <- frame$extent[1]
  lat_max <- frame$extent[2]
  lon_max <- frame$extent[3]
  lat_min <- frame$extent[4]
  if (lon_min >= lon_max || lat_min >= lat_max) stop("Reference has no usable coordinate extent.")
}
if ((!is.null(lat_orig) || !is.null(lat_sp) || !is.null(lat_sp2)) && !projected) {
  stop("--lat-orig/--lat-sp/--lat-sp2 require a projected target CRS.")
}
applied_overrides <- list()
if (projected && (!is.null(lat_orig) || !is.null(lat_sp) || !is.null(lat_sp2))) {
  ov <- override_projection_latitude_parameters(crs_proj, lat_orig = lat_orig, lat_sp = lat_sp, lat_sp2 = lat_sp2)
  crs_proj <- ov$crs
  applied_overrides <- ov$applied
}
if (projected && crs_proj$InvFlattening != 0) {
  grid_type <- if (startsWith(crs_geo$wkt, "GEODCRS[")) "planetocentric" else "geodetic (planetographic)"
  grid_note <- if (is_meters) "Grid and -e use metres." else sprintf("Grid and -e use %s latitudes.", grid_type)
  cat(sprintf("[INFO] Ellipsoidal base CRS. %s PROJ uses geodetic latitudes for the origin and standard parallels.\n", grid_note))
}
warn_about_qgis(crs_proj)
if (projected && !is_meters) {
  check_transformation(crs_geo, crs_proj, c(lon_min, lat_min, lon_max, lat_max))
  check_grid_latitudes(crs_proj, lat_min, lat_max)
}
qview <- isTRUE(get_optional(opts, "qview", FALSE))
if (is_meters) {
  check_meters_units(crs_proj, projected)
  extent_keys <- c("lon-min", "lat-max", "lon-max", "lat-min")
  if (is.null(frame) && any(vapply(extent_keys, function(k) is.null(opts[[k]]), logical(1)))) {
    stop("-u meters requires -e/--extent in projected CRS meters (ulx uly lrx lry).")
  }
  if (lon_min >= lon_max) stop(sprintf("extent requires ulx < lrx (got ulx=%s, lrx=%s).", lon_min, lon_max))
  if (lat_max <= lat_min) stop(sprintf("extent requires uly > lry (got uly=%s, lry=%s).", lat_max, lat_min))
}
method <- regmatches(crs_proj$wkt, regexpr('METHOD\\["[^"]+', crs_proj$wkt))
limited <- length(method) > 0L && grepl("stereographic|orthographic|gnomonic|vertical perspective|azimuthal equidistant", method, ignore.case = TRUE)
global_like <- lon_min <= -170 && lon_max >= 170 && lat_min <= -80 && lat_max >= 80
if (is.null(frame) && !is_meters && projected && limited && global_like) {
  if (!skip) stop("Projected CRS with near-global extent detected. Restrict -e or use -skipf/--skipfailures, optionally with -p/--partial-reprojection.")
  message("WARNING: near-global extent in a limited-domain projection; some features may be missing.")
}
if (!isTRUE(opts[["dry-run"]])) confirm_output_size(
  is_meters, lon_min, lon_max, lat_min, lat_max, mer_step, par_step, vstep_lon, vstep_lat,
  isTRUE(get_optional(opts, "no-duplicate-endpoint", FALSE)),
  isTRUE(get_optional(opts, "yes", FALSE)), raster = !is.null(frame)
)
term_width <- terminal_width()
center <- if (projected) get_projection_center_lat_lon(crs_proj) else list(lat = NULL, lon = NULL)
# PROJ's origin is geodetic. The point and its label use the grid's latitude type.
if (!is.null(center$lat) && abs(center$lat) > 0 && abs(center$lat) < 90 &&
    startsWith(crs_geo$wkt, "GEODCRS[") && crs_geo$InvFlattening != 0) {
  ratio <- 1 - 1 / crs_geo$InvFlattening
  center$lat <- atan(ratio^2 * tan(center$lat * pi / 180)) * 180 / pi
}
if (projected && is.null(center$lon)) center$lon <- 0
if (projected && is.null(center$lat) && length(method) && grepl("Pseudo[ -]Mercator|Mercator [(]variant A", method)) center$lat <- 0
if (is.null(center$lat) && length(method) && grepl("Polar Stereographic", method, fixed = TRUE)) {
  # The hemisphere of the standard parallel determines the projection pole.
  parallel <- extract_wkt_parameters(crs_proj$wkt)$latitudeofstandardparallel
  if (!is.null(parallel) && parallel != 0) center$lat <- sign(parallel) * 90
}

outdir <- dirname(output)
if (isTRUE(opts[["dry-run"]])) {
  est <- estimate_grid(is_meters, lon_min, lon_max, lat_min, lat_max,
                       mer_step, par_step, vstep_lon, vstep_lat,
                       isTRUE(opts[["no-duplicate-endpoint"]]), raster = !is.null(frame))
  if (est$lines == 0) stop("No grid line falls inside the extent.")
  cat(sprintf("Dry run: %s\n", output))
  cat(sprintf("Format: %s; units: %s\n", out_info$format, units))
  show_wkt(crs_proj)
  extent <- c(lon_min, lat_max, lon_max, lat_min)
  if (!is.null(frame)) extent <- sprintf("%.15g", extent)
  cat(sprintf("Extent (xmin ymax xmax ymin): %s\n", paste(extent, collapse = " ")))
  cat(sprintf("Grid: %s; resolution: %s; major: %s\n",
              paste(c(mer_step, par_step), collapse = " "),
              paste(c(vstep_lon, vstep_lat), collapse = " "),
              paste(c(major_mer_step, major_par_step), collapse = " ")))
  cat(sprintf("Estimated lines: %s; vertices: %s\n", est$lines, est$vertices))
  cat(sprintf("Estimated geometry size: %s (approximate, before reprojection)\n", format_size(est$vertices * BYTES_PER_VERTEX)))
  cat(sprintf("Metadata: %s\n", if (isTRUE(opts[["metadata"]])) "enabled" else "disabled"))
  cat(if (file.exists(output)) "Existing output would be replaced.\n" else "A new output would be created.\n")
  cat("No files were written.\n")
  return(invisible(NULL))
}
if (!identical(outdir, ".") && nzchar(outdir)) {
  dir.create(outdir, recursive = TRUE, showWarnings = FALSE)
}
final_output <- output
staging <- tempfile(pattern = ".mkgraticule-", tmpdir = outdir)
if (!dir.create(staging)) stop("Cannot create staging directory.")
on.exit(unlink(staging, recursive = TRUE), add = TRUE)
staged <- file.path(staging, basename(final_output))
output <- if (is_parquet) paste0(staged, ".gpkg") else staged

finish_output <- function() {
  if (!is_gpkg) {
    fix_spatialite_crs_wkt(output, crs_proj$wkt)
  } else if (out_info$is_gpkg && (length(applied_overrides) > 0L || needs_wkt2(crs_proj))) {
    fix_gpkg_crs_wkt(output, crs_proj$wkt, local_id = TRUE)
  } else if (out_info$is_gpkg) {
    fix_gpkg_crs_wkt(output, proj_crs)
  }
  saved <- st_read(output, layer = layer, quiet = TRUE)
  empty <- sum(st_is_empty(saved))
  if (nrow(saved) == empty) stop("No non-empty grid lines were saved; the existing output is unchanged.")
  points <- if (point_layer %in% st_layers(output)$name) {
    st_read(output, layer = point_layer, quiet = TRUE)
  } else data.frame()
  point_count <- nrow(points)
  values <- NULL
  if (isTRUE(opts[["metadata"]])) {
    record <- list(
      version = VERSION, implementation = "R",
      created_utc = format(Sys.time(), "%Y-%m-%dT%H:%M:%SZ", tz = "UTC"),
      command = paste(shQuote(args), collapse = " "),
      outfile = final_output, format = out_info$format,
      srs = proj_crs, crs_wkt = crs_proj$wkt, units = units,
      extent = c(lon_min, lat_max, lon_max, lat_min), grid = c(mer_step, par_step),
      res = c(vstep_lon, vstep_lat), major = c(major_mer_step, major_par_step),
      override_lat_orig = lat_orig, override_lat_sp = lat_sp, override_lat_sp2 = lat_sp2, layer = layer,
      no_duplicate_endpoint = !is_meters && isTRUE(opts[["no-duplicate-endpoint"]])
    )
    if (!is.null(frame)) record <- c(record, frame$metadata)
    params <- extract_wkt_parameters(crs_proj$wkt)
    if (length(params) > 0L) {
      record <- c(record, setNames(params, paste0("crs_parameter_", names(params))))
    }
    if (!is_meters) record <- c(record, list(skipfailures = skip, partial_reprojection = partial))
    values <- metadata_values(record)
  }
  if (is_parquet) {
    write_geoparquet(staged, saved, points, layer, point_layer, crs_proj, values)
  } else if (!is.null(values)) {
    con <- dbConnect(SQLite(), output)
    tryCatch({
      dbExecute(con, "CREATE TABLE mkgraticule_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
      dbAppendTable(con, "mkgraticule_metadata", data.frame(key = names(values), value = unname(values)))
    }, finally = dbDisconnect(con))
  }
  if (any(file.exists(paste0(final_output, c("-wal", "-shm", "-journal"))))) {
    stop("Output has SQLite journal files; close applications using it before retrying.")
  }
  if (!file.rename(staged, final_output)) {
    stop(sprintf("Cannot replace '%s'; the existing output is unchanged. Close applications using it and retry.", final_output))
  }
  cat(sprintf("Output: %s\n", final_output))
  if (is_meters) {
    cat(sprintf("Saved Northing (y) lines: %d\n", sum(!is.na(saved$y))))
    cat(sprintf("Saved Easting (x) lines: %d\n", sum(!is.na(saved$x))))
  } else {
    cat(sprintf("Saved latitude lines: %d\n", sum(!is.na(saved$lat))))
    cat(sprintf("Saved longitude lines: %d\n", sum(!is.na(saved$lon))))
  }
  cat(sprintf("Saved line features: %d (empty: %d)\n", nrow(saved), empty))
  cat(sprintf("Saved point features: %d\n", point_count))
  if (qview) quick_view(if (is_parquet) output else final_output, layer, if (point_count > 0L) point_layer else NULL)
}

if (identical(units, "meters")) {
  if (isTRUE(get_optional(opts, "no-duplicate-endpoint", FALSE))) {
    message("NOTE: -nde ignored with -u meters (no reprojection is performed).")
  }
  if (skip || partial) message("NOTE: -skipf/-p ignored with -u meters (no reprojection is performed).")

  xs <- meter_ticks(lon_min, lon_max, mer_step)
  ys <- meter_ticks(lat_min, lat_max, par_step)
  if (length(xs) == 0L && length(ys) == 0L) {
    stop(sprintf(
      "No grid line falls inside the extent (x: %s..%s, y: %s..%s) for the grid size (%s, %s) m.",
      lon_min, lon_max, lat_min, lat_max, mer_step, par_step
    ))
  }

  x_samples <- meter_samples(lon_min, lon_max, vstep_lon)
  y_samples <- meter_samples(lat_min, lat_max, vstep_lat)

  print_separator(term_width)
  show_wkt(crs_proj)
  print_separator(term_width)

  line_rows <- vector("list", length(ys) + length(xs))
  line_geoms <- vector("list", length(ys) + length(xs))
  row <- 1L

  for (i in seq_along(ys)) {
    progress_bar(i, length(ys), "Processing Northings: ")
    y <- ys[i]
    line_rows[[row]] <- data.frame(
      row_no = row,
      x = NA_real_,
      y = y,
      grid_type = if (is.null(major_par_step)) NA_character_ else if (is_multiple(y, major_par_step)) "major" else "minor",
      stringsAsFactors = FALSE
    )
    line_geoms[[row]] <- st_linestring(cbind(x_samples, rep(y, length(x_samples))))
    row <- row + 1L
  }
  cat("\n")

  for (i in seq_along(xs)) {
    progress_bar(i, length(xs), "Processing Eastings: ")
    x <- xs[i]
    line_rows[[row]] <- data.frame(
      row_no = row,
      x = x,
      y = NA_real_,
      grid_type = if (is.null(major_mer_step)) NA_character_ else if (is_multiple(x, major_mer_step)) "major" else "minor",
      stringsAsFactors = FALSE
    )
    line_geoms[[row]] <- st_linestring(cbind(rep(x, length(y_samples)), y_samples))
    row <- row + 1L
  }
  cat("\n")

  grid_m <- st_sf(
    do.call(rbind, line_rows),
    geometry = st_sfc(line_geoms, crs = crs_proj)
  )

  print_separator(term_width)
  cat(sprintf("Meter grid (no reprojection): %s\n\n", authority_label(proj_crs)))

  if (is_gpkg) {
    suppressWarnings(st_write(grid_m, output, layer = layer, delete_layer = TRUE, quiet = TRUE))
  } else {
    suppressWarnings(st_write(grid_m, output, layer = layer,
                              driver = "SQLite", dataset_options = "SPATIALITE=YES",
                              layer_options = "SPATIAL_INDEX=YES",
                              delete_layer = TRUE, quiet = TRUE))
  }

  print_separator(term_width)
  finish_output()
  return(invisible(NULL))
}

ticks <- if (is.null(frame)) seq_inclusive else meter_ticks
samples <- if (is.null(frame)) seq_inclusive else meter_samples
meridians <- ticks(lon_min, lon_max, mer_step)
parallels <- ticks(lat_min, lat_max, par_step)

if (isTRUE(get_optional(opts, "no-duplicate-endpoint", FALSE))) {
  span <- lon_max - lon_min
  spans_full_360 <- abs(span - 360.0) < 1e-9
  if (spans_full_360 && length(meridians) > 1L) {
    if (abs(meridians[1] - lon_min) < 1e-9 && abs(meridians[length(meridians)] - lon_max) < 1e-9) {
      meridians <- meridians[-length(meridians)]
    }
  }
}

print_separator(term_width)
show_wkt(crs_geo)
print_separator(term_width)

line_rows <- list()
line_geoms <- list()
point_rows <- list()
point_geoms <- list()
row <- 1L

for (i in seq_along(parallels)) {
  progress_bar(i, length(parallels), "Processing Latitudes: ")
  lat <- parallels[i]

  lon_samples <- samples(lon_min, lon_max, vstep_lon)
  sample_coords <- cbind(lon_samples, rep(lat, length(lon_samples)))

  is_collapsed <- FALSE
  collapsed_xy <- NULL
  if (projected) {
    collapse <- collapsed_target_point(sample_coords, crs_geo, crs_proj)
    is_collapsed <- isTRUE(collapse$is_collapsed)
    collapsed_xy <- collapse$xy
  }

  if (
    projected && !is_collapsed &&
    !is.null(center$lat) && !is.null(center$lon) &&
    abs(abs(center$lat) - 90) <= 1e-9 &&
    abs(lat - center$lat) <= 1e-9
  ) {
    pole_xy <- transform_point_safe(center$lon, center$lat, crs_geo, crs_proj)
    if (!is.null(pole_xy)) {
      is_collapsed <- TRUE
      collapsed_xy <- pole_xy
    }
  }

  if (projected && is_collapsed && !is.null(collapsed_xy)) {
    point_rows[[length(point_rows) + 1L]] <- new_parallel_point_row(row, lat, "collapsed")
    point_geoms[[length(point_geoms) + 1L]] <- st_point(collapsed_xy)
    row <- row + 1L
    next
  }

  line_rows[[length(line_rows) + 1L]] <- new_parallel_line_row(
    row, lat,
    if (is.null(major_par_step)) NA_character_ else if (is_multiple(lat, major_par_step)) "major" else "minor"
  )
  line_geoms[[length(line_geoms) + 1L]] <- st_linestring(sample_coords)
  row <- row + 1L
}
cat("\n")

for (i in seq_along(meridians)) {
  progress_bar(i, length(meridians), "Processing Longitudes: ")
  lon <- meridians[i]
  east_lon <- if (west_positive) -lon else lon

  lat_samples <- samples(lat_min, lat_max, vstep_lat)
  sample_coords <- cbind(rep(lon, length(lat_samples)), lat_samples)

  is_collapsed <- FALSE
  collapsed_xy <- NULL
  if (projected) {
    collapse <- collapsed_target_point(sample_coords, crs_geo, crs_proj)
    is_collapsed <- isTRUE(collapse$is_collapsed)
    collapsed_xy <- collapse$xy
  }

  if (projected && is_collapsed && !is.null(collapsed_xy)) {
    point_rows[[length(point_rows) + 1L]] <- new_meridian_point_row(row, lon, "collapsed", east_lon)
    point_geoms[[length(point_geoms) + 1L]] <- st_point(collapsed_xy)
    row <- row + 1L
    next
  }

  major_lon <- if (abs(lon - 360) < 1e-9) 0 else lon
  line_rows[[length(line_rows) + 1L]] <- new_meridian_line_row(
    row, lon, east_lon = east_lon,
    if (is.null(major_mer_step)) NA_character_ else if (is_multiple(major_lon, major_mer_step)) "major" else "minor"
  )
  line_geoms[[length(line_geoms) + 1L]] <- st_linestring(sample_coords)
  row <- row + 1L
}
cat("\n")

if (projected && !is.null(center$lat) && !is.null(center$lon)) {
  center_xy <- transform_point_safe(center$lon, center$lat, crs_geo, crs_proj)

  if (is.null(center_xy) && length(point_rows) > 0L && length(point_geoms) > 0L) {
    for (j in seq_along(point_rows)) {
      prow <- point_rows[[j]]
      if (!is.null(prow$point_role) && identical(as.character(prow$point_role[[1]]), "collapsed")) {
        plat <- suppressWarnings(as.numeric(prow$lat[[1]]))
        plon <- suppressWarnings(as.numeric(prow$lon[[1]]))
        same_pole_lat <- !is.na(plat) && abs(plat - center$lat) <= 1e-9 && abs(abs(center$lat) - 90) <= 1e-9
        same_center_lon <- !is.na(plon) && abs(plon - center$lon) <= 1e-9
        if (same_pole_lat || same_center_lon) {
          center_xy <- st_coordinates(st_sfc(point_geoms[[j]], crs = crs_proj))[1, c("X", "Y")]
          break
        }
      }
    }
  }

  if (!is.null(center_xy) && all(is.finite(center_xy)) &&
      (is.null(frame) || st_intersects(frame$polygon, st_point(as.numeric(center_xy)), sparse = FALSE)[1])) {
    is_pole <- !is.null(center$lat) && abs(abs(center$lat) - 90) <= 1e-9
    center_lon_val <- if (is_pole) NULL else center$lon
    point_rows[[length(point_rows) + 1L]] <- new_center_point_row(
      center$lat, center_lon_val, if (west_positive && !is.null(center_lon_val)) -center_lon_val else center_lon_val
    )
    point_geoms[[length(point_geoms) + 1L]] <- st_point(as.numeric(center_xy))
  }
}

if (length(line_rows) == 0L) {
  stop("No line features were generated.")
}

grat_ll <- st_sf(
  do.call(rbind, line_rows),
  geometry = st_sfc(line_geoms, crs = crs_geo)
)

print_separator(term_width)
if (projected) {
  target_label <- if (length(applied_overrides) > 0L) "custom CRS" else authority_label(proj_crs)
  cat(sprintf(
    "Reprojection (on export): %s => %s\n\n",
    authority_label(geo_crs),
    target_label
  ))
  if (length(applied_overrides) > 0L) {
    override_parts <- character(0)
    if (!is.null(lat_orig)) override_parts <- c(override_parts, sprintf("lat_orig=%s", lat_orig))
    if (!is.null(lat_sp)) override_parts <- c(override_parts, sprintf("lat_sp=%s", lat_sp))
    if (!is.null(lat_sp2)) override_parts <- c(override_parts, sprintf("lat_sp2=%s", lat_sp2))
    cat(sprintf("Projection parameter overrides: %s\n\n", paste(override_parts, collapse = ", ")))
  }
  show_wkt(crs_proj)
  grat_out <- if (!is.null(frame)) {
    project_grid_lines(grat_ll, crs_proj, frame$cylinder, frame$seam)
  } else if (west_positive) {
    project_grid_lines(grat_ll, crs_proj)
  } else {
    reproject_grid(grat_ll, crs_proj, skip, partial)
  }
} else {
  cat(sprintf("Export (no reprojection): %s\n\n", authority_label(proj_crs)))
  grat_out <- grat_ll
}

if (!is.null(frame)) {
  grat_out <- normalize_raster_longitudes(grat_out)
}
if (is_gpkg) {
  suppressWarnings(st_write(grat_out, output, layer = layer, delete_layer = TRUE, quiet = TRUE))
} else {
  suppressWarnings(st_write(grat_out, output, layer = layer,
                            driver = "SQLite", dataset_options = "SPATIALITE=YES",
                            layer_options = "SPATIAL_INDEX=YES",
                            delete_layer = TRUE, quiet = TRUE))
}

point_count <- 0L
if (length(point_rows) > 0L) {
  point_sf <- st_sf(
    do.call(rbind, point_rows),
    geometry = st_sfc(point_geoms, crs = crs_proj)
  )
  if (!is.null(frame)) point_sf <- normalize_raster_longitudes(point_sf)
  point_count <- nrow(point_sf)
  if (is_gpkg) {
    suppressWarnings(st_write(point_sf, output, layer = point_layer, delete_layer = TRUE, quiet = TRUE))
  } else {
    suppressWarnings(st_write(point_sf, output, layer = point_layer,
                              driver = "SQLite",
                              layer_options = "SPATIAL_INDEX=YES",
                              delete_layer = TRUE, quiet = TRUE))
  }
}

finish_output()
}

main()
