# SPICE text kernels

~~~sh
mkgraticule phobos.ply -kgen --body PHOBOS -g 10 10 -r 0.1 0.1
mkgraticule phobos.ply --kernel mission_constants.tpc --body 401
mkgraticule phobos.ply -k mission_constants.tpc -k mission_frames.tf --body 401
mkgraticule phobos.ply -kgen -k mission_constants.tpc -k mission_frames.tf --body 401
mkgraticule -kgen --list-bodies
mkgraticule --kernel-generic --body PHOBOS --kernel-info
~~~

`--kernel` and `-k` are repeatable. `--kernel-generic` and `-kgen` are
boolean flags. An explicitly selected generic kernel loads first.
Subsequent `=` assignments replace values and `+=` assignments append.
Body name lookups ignore case and compress whitespace. Kernel variable names
are case-sensitive. Custom kernel mappings can override the published names.
Use a numeric NAIF ID when a name is unavailable.

The local reader supports text PCK, FK, LSK, IK and SCLK data blocks, including
headerless files. It reads scalar and multiline vector assignments, E/e/D/d
exponents, quoted strings with doubled quotes, and typed date tokens.
Date tokens retain their spelling and continued strings remain individual pool
elements. Grid generation uses shape constants and name/ID mappings.
Frame transformations, time conversions, instrument geometry and binary
kernels are outside the supported scope. For meta-kernels, supply the
individual text files instead. Malformed input stops generation.

The package ships the unmodified NAIF generic PCK, its inventory, a versioned
body table and a manifest. Generation works offline with no SpiceyPy/CSPICE
runtime dependency. CLI output, including dry runs, names the kernels used.
Metadata records their hashes, load order and the effective shape constants.
Standalone Python reads local kernels from a single script. For its `-kgen`
option, copy the shipped `mkgraticule_planet/data` directory beside the script.

## 2D grids

Spheres and biaxial bodies with a polar radius no greater than the equatorial
radius can use their radii directly. A triaxial body needs an explicit
approximation. If the polar radius exceeds the effective equatorial radius,
use `--ellipsoid mean-radius` or `--ellipsoid volume-equivalent` for a
spherical 2D CRS. Analytic PLY also supports the original prolate shape.

Latitude is geodetic and longitude increases eastward for every body. Check
the longitude axis direction when combining these grids with other planetary
CRSs. For example, the Mars ographic CRS `IAU_2015:49901` uses west-positive
longitude. The extent selects the longitude range. A projected CRS uses
metres and degree sampling is relative to the geographic base CRS. The WKT
names the zero-longitude origin `Reference meridian`.
[NAIF planetographic longitude conventions](https://naif.jpl.nasa.gov/pub/naif/toolkit_docs/C/cspice/pgrrec_c.html).

~~~sh
mkgraticule phobos.gpkg -kgen --body PHOBOS --ellipsoid volume-equivalent \
    --projection "+proj=eqc +lon_0=180" -g 10 10
mkgraticule phobos.sqlite -kgen --body PHOBOS --ellipsoid biaxial
~~~

`biaxial` averages the equatorial axes and keeps the polar axis.
`volume-equivalent` uses the cube root of the product of all three axes.
`mean-radius` uses their arithmetic mean. Without `--projection`, the
kernel defines a geographic CRS. For a projection, supply a single PROJ
conversion with metre units and parameters for origin, parallels, offsets
or scale. The application supplies the axes and local datum. `--srs` and
separate datum or ellipsoid tokens conflict with this mode.
On a non-spherical ellipsoid, degree grids using `+proj=eqc` require
[PROJ 9.8.0 or newer](installation.md#proj-version-for-equidistant-cylindrical-grids).

## 3D reference surfaces

Kernel PLY defaults to the original ellipsoid, planetocentric latitude,
east-positive longitude and kilometres. A planetocentric sample follows a
radial direction to the surface. With `--latitude-type planetographic`,
the two angles describe the outward surface normal. Longitude in this
mode is also east-positive. `--coordinate-unit m` selects metres.
Origin, absolute offset and tube radius use the selected unit. The
origin translates the surface. Offsets act radially from this centre.
Fractional offsets use the longest effective semiaxis.

~~~sh
mkgraticule phobos.ply -kgen --body PHOBOS --coordinate-unit m --tube-rad 10
~~~

Analytic PLY takes its shape from the kernel. Mesh-fitted PLY takes its
shape, axes and units from the supplied mesh. This release accepts each
as a separate generation mode.

See [validation](v2-validation.md) for CSPICE comparisons and supported
geometry tests. See the [third-party notices](https://github.com/ryodohemmi/mkgraticule_planet/blob/main/THIRD_PARTY_NOTICES.md)
for data attribution.
