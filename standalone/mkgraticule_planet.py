#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
mkgraticule_planet

Create planetary-scale graticules with multi-format labels for any
GDAL/PROJ-supported CRS — exported as GeoPackage, SpatiaLite, GeoParquet, or fitted 3D PLY.

Repository: https://github.com/ryodohemmi/mkgraticule_planet
Citation:   Hemmi, R. (2026). mkgraticule_planet. Zenodo.
            https://doi.org/10.5281/zenodo.18864189

Requirements
------------
GDAL Python bindings (conda install gdal)

Example
-------
python mkgraticule_planet.py -g 10 10 -r 0.2 0.2 -srs IAU_2015:30100 -e -180 90 180 -90 out.gpkg
python mkgraticule_planet.py -g 10 10 -r 0.2 0.2 -srs IAU_2015:30100 -e -180 90 180 -90 out.sqlite
python mkgraticule_planet.py -g 10 10 -r 0.2 0.2 -srs IAU_2015:30100 -f spatialite out.db
python mkgraticule_planet.py -f ply -mesh shape.obj -g 10 10 -r 1 1 out.ply
python mkgraticule_planet.py -q -g 10 10 -srs IAU_2015:30100 out.gpkg
python mkgraticule_planet.py -u meters -g 100000 100000 -e -500000 500000 500000 -500000 -srs <projected CRS in m> out.gpkg
"""

# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ryodo Hemmi
#
# This software is provided "as is", without warranty of any kind.

__version__ = "2.6.0"

"""Public, non-interactive planetary graticule generation."""
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence
import argparse


@dataclass
class GraticuleResult:
    output_path: Path
    output_format: str
    feature_counts: dict[str, int] | None = None
    vertex_count: int | None = None
    edge_count: int | None = None
    face_count: int | None = None
    ray_engine: str | None = None
    elapsed_seconds: float = 0.0
    timings: dict[str, float] = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def mkgraticule(
    outfile: str | Path, *, srs: str | Path | None = None, raster: str | Path | None = None,
    vector: str | Path | None = None, vector_layer: str | None = None, fid: int | None = None,
    raster_tolerance: float | None = None, format: str | None = None,
    grid: Sequence[float] | None = None, res: Sequence[float] | None = None,
    extent: Sequence[float] | None = None, major: Sequence[float] | None = None,
    units: str = "degrees", layer: str | None = None, no_duplicate_endpoint: bool = False,
    skipfailures: bool = False, partial_reprojection: bool = False,
    lat_orig: float | None = None, lat_sp: float | None = None, lat_sp2: float | None = None,
    input_mesh: str | Path | None = None, origin: Sequence[float] = (0, 0, 0),
    far_scale: float = 3, batch_size: int = 200000, allow_slow_raycast: bool = False,
    ray_engine: str | None = None, offset_distance: float | None = None,
    offset_fraction: float | None = None, tube_radius: float = 0, tube_segments: int = 8,
    color: Sequence[int] = (255, 255, 255), kernel: str | Path | Sequence[str | Path] | None = None,
    kernel_generic: bool = False, body: str | int | None = None, ellipsoid: str | None = None,
    projection: str | None = None, coordinate_unit: str | None = None,
    latitude_type: str | None = None, metadata: bool = False, dry_run: bool = False,
    yes: bool = False, qview: bool = False, verbose: bool = False,
) -> GraticuleResult:
    """Generate one graticule. A dry run returns the plan without writing a file.

    vector uses the bounding box of vector_layer (required for multiple layers).
    fid selects one OGR feature, including all parts of a multipart geometry.
    For 2D output, raster supplies the CRS and bounds to round out to the grid.
    A bound stays on a grid line it passes by at most raster_tolerance times the
    grid spacing and half a pixel.
    Distances for mesh PLY use mesh units. Kernel PLY defaults to kilometres
    and planetocentric latitude. Use yes=True to approve large outputs.
    """
    args = argparse.Namespace(**locals())
    args.outfile = str(outfile)
    args.srs = None if srs is None else str(srs)
    args.vector = None if vector is None else str(vector)
    args.raster = None if raster is None else str(raster)
    args.input_mesh = None if input_mesh is None else str(input_mesh)
    args.grid_given, args.res_given, args.extent_given = (v is not None for v in (grid, res, extent))
    args.grid = (5, 5) if grid is None else grid
    args.res = (.1, .1) if res is None else res
    args.extent = (-180, 90, 180, -90) if extent is None else extent
    if offset_distance is not None and offset_fraction is not None:
        raise ValueError("Choose either offset_distance or offset_fraction")
    args.offset_distance = offset_distance or 0
    args.offset_fraction = offset_fraction or 0
    args.invocation = "API"
    args.command = ""
    _validate(args)
    return _execute(args)


"""Local SPICE text-kernel assignments and shape constants (no Toolkit state)."""
from dataclasses import dataclass
from hashlib import sha256
from importlib import resources
import json
import math
from pathlib import Path
import re


@dataclass(frozen=True)
class DateToken:
    spelling: str


_ASSIGN = re.compile(r"([^\s,()=]{1,32}?)\s*(\+=|=)\s*(.*)")
_VALUE = re.compile(r"'(?:[^']|'')*'|[^\s(),'=]+")
_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[dDeE][+-]?\d+)?")
_RADII = re.compile(r"BODY(-?\d+)_RADII")


def _value(token):
    if token.startswith("'"):
        string = token[1:-1].replace("''", "'")
        if len(string) > 80:
            raise ValueError("String element exceeds 80 characters")
        return string
    if token.startswith("@") and len(token) > 1:
        return DateToken(token)
    if not _NUMBER.fullmatch(token):
        raise ValueError(f"Invalid numeric value {token!r}")
    number = float(token.lower().replace("d", "e"))
    if not math.isfinite(number):
        raise ValueError(f"Numeric value out of range {token!r}")
    return number


def _assignments(lines):
    active = False
    name = None
    for lineno, line in enumerate(lines, 1):
        line = line.strip()
        if line in (r"\begindata", r"\begintext"):
            if name is not None:
                raise ValueError(f"Unfinished assignment to {name} at line {lineno}")
            active = line == r"\begindata"
            continue
        if not active or not line:
            continue
        if name is None:
            assignment = _ASSIGN.fullmatch(line)
            if not assignment:
                raise ValueError(f"Invalid assignment at line {lineno}")
            name, operator, line = assignment.groups()
            vector = line.startswith("(")
            if vector:
                line = line[1:]
            values = []
            start = lineno
        done = not vector
        pos = 0
        while pos < len(line):
            if line[pos] in " \t,":
                pos += 1
                continue
            if vector and line[pos:] == ")":
                done = True
                break
            match = _VALUE.match(line, pos)
            if not match:
                raise ValueError(f"Invalid value for {name} at line {lineno}")
            values.append(_value(match.group()))
            pos = match.end()
            if pos < len(line) and line[pos] not in " \t,)":
                raise ValueError(f"Missing separator at line {lineno}")
        if done:
            if not values:
                raise ValueError(f"Invalid number of values for {name} at line {start}")
            yield name, operator, tuple(values), start
            name = None
    if name is not None:
        raise ValueError(f"Unclosed vector for {name} at line {start}")


class TextKernelStore:
    def __init__(self):
        self.values = {}
        self.sources = []
        self.definitions = {}

    def load(self, path, *, bundled=None):
        raw = path.read_bytes()
        digest = sha256(raw).hexdigest()
        if bundled and digest != bundled["sha256"]:
            raise ValueError(f"{path.name}: bundled kernel checksum mismatch")
        if raw.startswith((b"DAF/", b"DAS/", b"NAIF/DAF")) or b"\0" in raw:
            raise ValueError(f"{path.name}: binary kernels are unsupported")
        # Some real kernels have non-ASCII characters in their descriptive text.
        lines = raw.decode("latin-1").splitlines()
        header = lines[0].strip() if lines else ""
        kind = header.removeprefix("KPL/") if header.startswith("KPL/") else "TEXT"
        meta_error = "Meta-kernels are unsupported. Supply individual files with --kernel."
        if kind == "MK":
            raise ValueError(meta_error)
        if kind not in {"TEXT", "PCK", "FK", "LSK", "IK", "SCLK"}:
            raise ValueError(f"{path.name}: unsupported kernel type {kind}")
        if kind == "TEXT" and not any(line.strip() == r"\begindata" for line in lines):
            raise ValueError(f"{path.name}: missing text kernel data block")
        values = self.values.copy()
        definitions = self.definitions.copy()
        index = len(self.sources) + 1
        try:
            for name, operator, items, line in _assignments(lines):
                if name == "KERNELS_TO_LOAD":
                    raise ValueError(meta_error)
                old = values.get(name, ()) if operator == "+=" else ()
                combined = old + items
                if any(isinstance(x, str) != isinstance(combined[0], str) for x in combined):
                    raise ValueError(f"Mixed types for {name} at line {line}")
                values[name] = combined
                definitions[name] = definitions.get(name, ()) + ((index, line, operator, items),)
        except ValueError as exc:
            raise ValueError(f"{path.name}: {exc}") from exc
        self.values = values
        self.definitions = definitions
        self.sources.append(dict(file=path.name, type=kind, order=index, sha256=digest,
                                 source="bundled" if bundled else "user-specified",
                                 url=bundled["url"] if bundled else None))

    def radii(self, code):
        key = f"BODY{code}_RADII"
        radii = self.values.get(key, ())
        if len(radii) != 3 or not all(isinstance(x, float) and math.isfinite(x) and x > 0 for x in radii):
            raise ValueError(f"{key} requires three finite positive radii in km")
        return radii


def _data_root():
    return Path(__file__).resolve().parent / "data"


def _body_table():
    return {
  "toolkit": "CSPICE_N0067",
  "names": {
    "SOLAR_SYSTEM_BARYCENTER": 0,
    "SSB": 0,
    "MERCURY_BARYCENTER": 1,
    "VENUS_BARYCENTER": 2,
    "EARTH_BARYCENTER": 3,
    "EMB": 3,
    "EARTH MOON BARYCENTER": 3,
    "EARTH-MOON BARYCENTER": 3,
    "MARS_BARYCENTER": 4,
    "JUPITER_BARYCENTER": 5,
    "SATURN_BARYCENTER": 6,
    "URANUS_BARYCENTER": 7,
    "NEPTUNE_BARYCENTER": 8,
    "PLUTO_BARYCENTER": 9,
    "MOM": -3,
    "AKATSUKI": -5,
    "VCO": -5,
    "PLC": -5,
    "P6": -6,
    "P7": -7,
    "VENUS ORBITER": -12,
    "P12": -12,
    "PIONEER 12": -12,
    "MGN": -18,
    "MAGELLAN": -18,
    "P8": -20,
    "P10": -23,
    "P11": -24,
    "LP": -25,
    "VK1": -27,
    "JUPITER ICY MOONS EXPLORER": -28,
    "STARDUST": -29,
    "SDU": -29,
    "VK2": -30,
    "VIKING 2 ORBITER": -30,
    "VG1": -31,
    "VG2": -32,
    "NEOS": -33,
    "HYB2": -37,
    "HAYABUSA 2": -37,
    "LUNAR POLAR HYDROGEN MAPPER": -39,
    "MEX": -41,
    "BEAGLE2": -44,
    "JNSA": -45,
    "MS-T5": -46,
    "PLANET-A": -47,
    "SUISEI": -47,
    "GNS": -47,
    "HUBBLE SPACE TELESCOPE": -48,
    "MARS PATHFINDER": -53,
    "MPF": -53,
    "MARS ODYSSEY": -53,
    "VSOP": -58,
    "EMM": -62,
    "ORX": -64,
    "MCOA": -65,
    "VEGA 1": -66,
    "MCOB": -66,
    "MERCURY MAGNETOSPHERIC ORBITER": -68,
    "MMO": -68,
    "JNSB": -72,
    "MRO": -74,
    "CURIOSITY": -76,
    "MSL": -76,
    "GLL": -77,
    "SPITZER": -79,
    "SPACE INFRARED TELESCOPE FACILITY": -79,
    "CAS": -82,
    "LRO": -85,
    "LUNAR RECON ORBITER": -85,
    "CH1": -86,
    "NEAR EARTH ASTEROID RENDEZVOUS": -93,
    "MO": -94,
    "MARS OBSERVER": -94,
    "MGS": -94,
    "PARKER SOLAR PROBE": -96,
    "SPP": -96,
    "TROPICAL RAINFALL MEASURING MISSION": -107,
    "MARS POLAR LANDER": -116,
    "EDL DEMONSTRATOR MODULE": -117,
    "EDM": -117,
    "MARS_ORBITER_MISSION_2": -119,
    "MERCURY PLANETARY ORBITER": -121,
    "MPO": -121,
    "MARS CLIMATE ORBITER": -127,
    "MUSES-C": -130,
    "SELENE": -131,
    "DART": -135,
    "EPOCH": -140,
    "DIXI": -140,
    "EPOXI": -140,
    "TERRA": -142,
    "TRACE GAS ORBITER": -143,
    "TGO": -143,
    "SOLO": -144,
    "DFLY": -148,
    "CASSINI PROBE": -150,
    "HUYGENS PROBE": -150,
    "AXAF": -151,
    "CH2O": -152,
    "CH2L": -153,
    "KPLO": -155,
    "ADITYA": -156,
    "EURC": -159,
    "PERSEVERANCE": -168,
    "MARS 2020": -168,
    "MARS2020": -168,
    "JWST": -170,
    "EXM RSP SCC": -172,
    "EXM SPACECRAFT COMPOSITE": -172,
    "EXM RSP SP": -173,
    "EXM SURFACE PLATFORM": -173,
    "EXM RSP RM": -174,
    "EXM ROVER": -174,
    "PLANET-B": -178,
    "NSYT": -189,
    "EXOMARS_LARA": -197,
    "INTEGRAL": -198,
    "NASA-ISRO SAR MISSION": -198,
    "SOIL MOISTURE ACTIVE AND PASSIVE": -205,
    "LICIA": -210,
    "GLL PROBE": -228,
    "SMART1": -238,
    "SM1": -238,
    "S1": -238,
    "MARTIAN MOONS EXPLORATION": -239,
    "SMART LANDER FOR INVESTIGATING MOON": -240,
    "VEX": -248,
    "OPPORTUNITY": -253,
    "SPIRIT": -254,
    "RADIATION BELT STORM PROBE A": -362,
    "RADIATION BELT STORM PROBE B": -363,
    "RSAT": -500,
    "SELENE Relay Satellite": -500,
    "SELENE Rstar": -500,
    "VSAT": -502,
    "SELENE VLBI Radio Satellite": -502,
    "SELENE VRAD Satellite": -502,
    "SELENE Vstar": -502,
    "MARS-96": -550,
    "M96": -550,
    "MARS 96": -550,
    "MERCURY TRANSFER MODULE": -652,
    "MTM": -652,
    "67P/CHURYUMOV-GERASIMENKO (1969 R1)": 1000012,
    "TEMPEL_1": 1000093,
    "C/2013 A1": 1003228,
    "52_EUROPA": 2000052,
    "1992KD": 2009969,
    "PATROCLUS_BARYCENTER": 20000617,
    "EURYBATES_BARYCENTER": 20003548,
    "DIDYMOS_BARYCENTER": 20065803,
    "DSS-05": 399005,
    "SPRINT-A": -750,
    "BEPICOLOMBO MTM": -652,
    "MARS96": -550,
    "Vstar": -502,
    "Rstar": -500,
    "RBSP_B": -363,
    "RBSP_A": -362,
    "HELIOS 2": -302,
    "HELIOS 1": -301,
    "PSYC": -255,
    "MER-2": -254,
    "MER-1": -253,
    "VENUS EXPRESS": -248,
    "VIPER": -243,
    "LUNAR TRAILBLAZER": -242,
    "SLIM": -240,
    "MMX": -239,
    "SMART-1": -238,
    "MESSENGER": -236,
    "STEREO BEHIND": -235,
    "STEREO AHEAD": -234,
    "GALILEO PROBE": -228,
    "KEPLER": -227,
    "ROSETTA": -226,
    "STV53": -214,
    "STV52": -213,
    "STV51": -212,
    "LICIACUBE": -210,
    "SMAP": -205,
    "DAWN": -203,
    "MAVEN": -202,
    "CONTOUR": -200,
    "NISAR": -198,
    "LARA": -197,
    "CLUSTER 4": -196,
    "CLUSTER 3": -194,
    "SIM": -190,
    "INSIGHT": -189,
    "MUSES-B": -188,
    "CLUSTER 2": -185,
    "CLUSTER 1": -183,
    "GRAIL-B": -181,
    "NOZOMI": -178,
    "GRAIL-A": -177,
    "EXOMARS ROVER": -174,
    "EXOMARS SP": -173,
    "EXOMARS SCC": -172,
    "JAMES WEBB SPACE TELESCOPE": -170,
    "M2020": -168,
    "IMAGE": -166,
    "MAP": -165,
    "LUNAR FLASHLIGHT": -164,
    "EUROPA CLIPPER": -159,
    "ADIT": -156,
    "KOREAN PATHFINDER LUNAR ORBITER": -155,
    "AQUA": -154,
    "CHANDRAYAAN-2 LANDER": -153,
    "CHANDRAYAAN-2 ORBITER": -152,
    "CHANDRA": -151,
    "CASP": -150,
    "DRAGONFLY": -148,
    "LUNAR-A": -146,
    "SOLAR ORBITER": -144,
    "EXOMARS 2016 TGO": -143,
    "EOS-AM1": -142,
    "DEEP IMPACT FLYBY SPACECRAFT": -140,
    "DOUBLE ASTEROID REDIRECTION TEST": -135,
    "KAGUYA": -131,
    "HAYABUSA": -130,
    "MCO": -127,
    "BEPICOLOMBO MPO": -121,
    "MOM2": -119,
    "EXOMARS 2016 EDM": -117,
    "MPL": -116,
    "ICE": -112,
    "TRMM": -107,
    "NEW HORIZONS": -98,
    "TOPEX/POSEIDON": -97,
    "SOLAR PROBE PLUS": -96,
    "MGS SIMULATION": -95,
    "MARS GLOBAL SURVEYOR": -94,
    "NEAR": -93,
    "CASSINI SIMULATION": -90,
    "CHANDRAYAAN-1": -86,
    "LUNAR RECONNAISSANCE ORBITER": -85,
    "PHOENIX": -84,
    "CASSINI": -82,
    "CASSINI ITL": -81,
    "SIRTF": -79,
    "GIOTTO": -78,
    "GALILEO ORBITER": -77,
    "MARS SCIENCE LABORATORY": -76,
    "MARS RECON ORBITER": -74,
    "JANUS_B": -72,
    "DEEP IMPACT IMPACTOR SPACECRAFT": -70,
    "BEPICOLOMBO MMO": -68,
    "VEGA 2": -67,
    "MARCO-B": -66,
    "MARCO-A": -65,
    "OSIRIS-REX": -64,
    "EMIRATES MARS MISSION": -62,
    "JUNO": -61,
    "RADIOASTRON": -59,
    "HALCA": -58,
    "LUNAR ICECUBE": -57,
    "ULYSSES": -55,
    "MARS SURVEYOR 01 ORBITER": -53,
    "LUCY": -49,
    "HST": -48,
    "GENESIS": -47,
    "SAKIGAKE": -46,
    "JANUS_A": -45,
    "BEAGLE 2": -44,
    "IMAP": -43,
    "MARS EXPRESS": -41,
    "CLEMENTINE": -40,
    "LUNAH-MAP": -39,
    "HAYABUSA2": -37,
    "NEO SURVEYOR": -33,
    "VOYAGER 2": -32,
    "VOYAGER 1": -31,
    "DS-1": -30,
    "NEXT": -29,
    "JUICE": -28,
    "VIKING 1 ORBITER": -27,
    "LUNAR PROSPECTOR": -25,
    "PIONEER-11": -24,
    "PIONEER-10": -23,
    "SOHO": -21,
    "PIONEER-8": -20,
    "LCROSS": -18,
    "POLAR": -13,
    "LADEE": -12,
    "WIND": -8,
    "PIONEER-7": -7,
    "PIONEER-6": -6,
    "PLANET-C": -5,
    "MARS ORBITER MISSION": -3,
    "GEOTAIL": -1,
    "SOLAR SYSTEM BARYCENTER": 0,
    "MERCURY BARYCENTER": 1,
    "VENUS BARYCENTER": 2,
    "EARTH BARYCENTER": 3,
    "MARS BARYCENTER": 4,
    "JUPITER BARYCENTER": 5,
    "SATURN BARYCENTER": 6,
    "URANUS BARYCENTER": 7,
    "NEPTUNE BARYCENTER": 8,
    "PLUTO BARYCENTER": 9,
    "SUN": 10,
    "MERCURY": 199,
    "VENUS": 299,
    "MOON": 301,
    "EARTH": 399,
    "PHOBOS": 401,
    "DEIMOS": 402,
    "MARS": 499,
    "IO": 501,
    "EUROPA": 502,
    "GANYMEDE": 503,
    "CALLISTO": 504,
    "AMALTHEA": 505,
    "HIMALIA": 506,
    "ELARA": 507,
    "PASIPHAE": 508,
    "SINOPE": 509,
    "LYSITHEA": 510,
    "CARME": 511,
    "ANANKE": 512,
    "LEDA": 513,
    "THEBE": 514,
    "ADRASTEA": 515,
    "METIS": 516,
    "CALLIRRHOE": 517,
    "THEMISTO": 518,
    "MEGACLITE": 519,
    "TAYGETE": 520,
    "CHALDENE": 521,
    "HARPALYKE": 522,
    "KALYKE": 523,
    "IOCASTE": 524,
    "ERINOME": 525,
    "ISONOE": 526,
    "PRAXIDIKE": 527,
    "AUTONOE": 528,
    "THYONE": 529,
    "HERMIPPE": 530,
    "AITNE": 531,
    "EURYDOME": 532,
    "EUANTHE": 533,
    "EUPORIE": 534,
    "ORTHOSIE": 535,
    "SPONDE": 536,
    "KALE": 537,
    "PASITHEE": 538,
    "HEGEMONE": 539,
    "MNEME": 540,
    "AOEDE": 541,
    "THELXINOE": 542,
    "ARCHE": 543,
    "KALLICHORE": 544,
    "HELIKE": 545,
    "CARPO": 546,
    "EUKELADE": 547,
    "CYLLENE": 548,
    "KORE": 549,
    "HERSE": 550,
    "DIA": 553,
    "JUPITER": 599,
    "MIMAS": 601,
    "ENCELADUS": 602,
    "TETHYS": 603,
    "DIONE": 604,
    "RHEA": 605,
    "TITAN": 606,
    "HYPERION": 607,
    "IAPETUS": 608,
    "PHOEBE": 609,
    "JANUS": 610,
    "EPIMETHEUS": 611,
    "HELENE": 612,
    "TELESTO": 613,
    "CALYPSO": 614,
    "ATLAS": 615,
    "PROMETHEUS": 616,
    "PANDORA": 617,
    "PAN": 618,
    "YMIR": 619,
    "PAALIAQ": 620,
    "TARVOS": 621,
    "IJIRAQ": 622,
    "SUTTUNGR": 623,
    "KIVIUQ": 624,
    "MUNDILFARI": 625,
    "ALBIORIX": 626,
    "SKATHI": 627,
    "ERRIAPUS": 628,
    "SIARNAQ": 629,
    "THRYMR": 630,
    "NARVI": 631,
    "METHONE": 632,
    "PALLENE": 633,
    "POLYDEUCES": 634,
    "DAPHNIS": 635,
    "AEGIR": 636,
    "BEBHIONN": 637,
    "BERGELMIR": 638,
    "BESTLA": 639,
    "FARBAUTI": 640,
    "FENRIR": 641,
    "FORNJOT": 642,
    "HATI": 643,
    "HYRROKKIN": 644,
    "KARI": 645,
    "LOGE": 646,
    "SKOLL": 647,
    "SURTUR": 648,
    "ANTHE": 649,
    "JARNSAXA": 650,
    "GREIP": 651,
    "TARQEQ": 652,
    "AEGAEON": 653,
    "SATURN": 699,
    "ARIEL": 701,
    "UMBRIEL": 702,
    "TITANIA": 703,
    "OBERON": 704,
    "MIRANDA": 705,
    "CORDELIA": 706,
    "OPHELIA": 707,
    "BIANCA": 708,
    "CRESSIDA": 709,
    "DESDEMONA": 710,
    "JULIET": 711,
    "PORTIA": 712,
    "ROSALIND": 713,
    "BELINDA": 714,
    "PUCK": 715,
    "CALIBAN": 716,
    "SYCORAX": 717,
    "PROSPERO": 718,
    "SETEBOS": 719,
    "STEPHANO": 720,
    "TRINCULO": 721,
    "FRANCISCO": 722,
    "MARGARET": 723,
    "FERDINAND": 724,
    "PERDITA": 725,
    "MAB": 726,
    "CUPID": 727,
    "URANUS": 799,
    "TRITON": 801,
    "NEREID": 802,
    "NAIAD": 803,
    "THALASSA": 804,
    "DESPINA": 805,
    "GALATEA": 806,
    "LARISSA": 807,
    "PROTEUS": 808,
    "HALIMEDE": 809,
    "PSAMATHE": 810,
    "SAO": 811,
    "LAOMEDEIA": 812,
    "NESO": 813,
    "NEPTUNE": 899,
    "CHARON": 901,
    "NIX": 902,
    "HYDRA": 903,
    "KERBEROS": 904,
    "STYX": 905,
    "PLUTO": 999,
    "NOTO": 398989,
    "NEW NORCIA": 398990,
    "GOLDSTONE": 399001,
    "CANBERRA": 399002,
    "MADRID": 399003,
    "USUDA": 399004,
    "PARKES": 399005,
    "DSS-12": 399012,
    "DSS-13": 399013,
    "DSS-14": 399014,
    "DSS-15": 399015,
    "DSS-16": 399016,
    "DSS-17": 399017,
    "DSS-23": 399023,
    "DSS-24": 399024,
    "DSS-25": 399025,
    "DSS-26": 399026,
    "DSS-27": 399027,
    "DSS-28": 399028,
    "DSS-33": 399033,
    "DSS-34": 399034,
    "DSS-35": 399035,
    "DSS-36": 399036,
    "DSS-42": 399042,
    "DSS-43": 399043,
    "DSS-45": 399045,
    "DSS-46": 399046,
    "DSS-49": 399049,
    "DSS-53": 399053,
    "DSS-54": 399054,
    "DSS-55": 399055,
    "DSS-56": 399056,
    "DSS-61": 399061,
    "DSS-63": 399063,
    "DSS-64": 399064,
    "DSS-65": 399065,
    "DSS-66": 399066,
    "DSS-69": 399069,
    "AREND": 1000001,
    "AREND-RIGAUX": 1000002,
    "ASHBROOK-JACKSON": 1000003,
    "BOETHIN": 1000004,
    "BORRELLY": 1000005,
    "BOWELL-SKIFF": 1000006,
    "BRADFIELD": 1000007,
    "BROOKS 2": 1000008,
    "BRORSEN-METCALF": 1000009,
    "BUS": 1000010,
    "CHERNYKH": 1000011,
    "CHURYUMOV-GERASIMENKO": 1000012,
    "CIFFREO": 1000013,
    "CLARK": 1000014,
    "COMAS SOLA": 1000015,
    "CROMMELIN": 1000016,
    "D'ARREST": 1000017,
    "DANIEL": 1000018,
    "DE VICO-SWIFT": 1000019,
    "DENNING-FUJIKAWA": 1000020,
    "DU TOIT 1": 1000021,
    "DU TOIT-HARTLEY": 1000022,
    "DUTOIT-NEUJMIN-DELPORTE": 1000023,
    "DUBIAGO": 1000024,
    "ENCKE": 1000025,
    "FAYE": 1000026,
    "FINLAY": 1000027,
    "FORBES": 1000028,
    "GEHRELS 1": 1000029,
    "GEHRELS 2": 1000030,
    "GEHRELS 3": 1000031,
    "GIACOBINI-ZINNER": 1000032,
    "GICLAS": 1000033,
    "GRIGG-SKJELLERUP": 1000034,
    "GUNN": 1000035,
    "HALLEY": 1000036,
    "HANEDA-CAMPOS": 1000037,
    "HARRINGTON": 1000038,
    "HARRINGTON-ABELL": 1000039,
    "HARTLEY 1": 1000040,
    "HARTLEY 2": 1000041,
    "HARTLEY-IRAS": 1000042,
    "HERSCHEL-RIGOLLET": 1000043,
    "HOLMES": 1000044,
    "HONDA-MRKOS-PAJDUSAKOVA": 1000045,
    "HOWELL": 1000046,
    "IRAS": 1000047,
    "JACKSON-NEUJMIN": 1000048,
    "JOHNSON": 1000049,
    "KEARNS-KWEE": 1000050,
    "KLEMOLA": 1000051,
    "KOHOUTEK": 1000052,
    "KOJIMA": 1000053,
    "KOPFF": 1000054,
    "KOWAL 1": 1000055,
    "KOWAL 2": 1000056,
    "KOWAL-MRKOS": 1000057,
    "KOWAL-VAVROVA": 1000058,
    "LONGMORE": 1000059,
    "LOVAS 1": 1000060,
    "MACHHOLZ": 1000061,
    "MAURY": 1000062,
    "NEUJMIN 1": 1000063,
    "NEUJMIN 2": 1000064,
    "NEUJMIN 3": 1000065,
    "OLBERS": 1000066,
    "PETERS-HARTLEY": 1000067,
    "PONS-BROOKS": 1000068,
    "PONS-WINNECKE": 1000069,
    "REINMUTH 1": 1000070,
    "REINMUTH 2": 1000071,
    "RUSSELL 1": 1000072,
    "RUSSELL 2": 1000073,
    "RUSSELL 3": 1000074,
    "RUSSELL 4": 1000075,
    "SANGUIN": 1000076,
    "SCHAUMASSE": 1000077,
    "SCHUSTER": 1000078,
    "SCHWASSMANN-WACHMANN 1": 1000079,
    "SCHWASSMANN-WACHMANN 2": 1000080,
    "SCHWASSMANN-WACHMANN 3": 1000081,
    "SHAJN-SCHALDACH": 1000082,
    "SHOEMAKER 1": 1000083,
    "SHOEMAKER 2": 1000084,
    "SHOEMAKER 3": 1000085,
    "SINGER-BREWSTER": 1000086,
    "SLAUGHTER-BURNHAM": 1000087,
    "SMIRNOVA-CHERNYKH": 1000088,
    "STEPHAN-OTERMA": 1000089,
    "SWIFT-GEHRELS": 1000090,
    "TAKAMIZAWA": 1000091,
    "TAYLOR": 1000092,
    "TEMPEL 1": 1000093,
    "TEMPEL 2": 1000094,
    "TEMPEL-TUTTLE": 1000095,
    "TRITTON": 1000096,
    "TSUCHINSHAN 1": 1000097,
    "TSUCHINSHAN 2": 1000098,
    "TUTTLE": 1000099,
    "TUTTLE-GIACOBINI-KRESAK": 1000100,
    "VAISALA 1": 1000101,
    "VAN BIESBROECK": 1000102,
    "VAN HOUTEN": 1000103,
    "WEST-KOHOUTEK-IKEMURA": 1000104,
    "WHIPPLE": 1000105,
    "WILD 1": 1000106,
    "WILD 2": 1000107,
    "WILD 3": 1000108,
    "WIRTANEN": 1000109,
    "WOLF": 1000110,
    "WOLF-HARRINGTON": 1000111,
    "LOVAS 2": 1000112,
    "URATA-NIIJIMA": 1000113,
    "WISEMAN-SKIFF": 1000114,
    "HELIN": 1000115,
    "MUELLER": 1000116,
    "SHOEMAKER-HOLT 1": 1000117,
    "HELIN-ROMAN-CROCKETT": 1000118,
    "HARTLEY 3": 1000119,
    "PARKER-HARTLEY": 1000120,
    "HELIN-ROMAN-ALU 1": 1000121,
    "WILD 4": 1000122,
    "MUELLER 2": 1000123,
    "MUELLER 3": 1000124,
    "SHOEMAKER-LEVY 1": 1000125,
    "SHOEMAKER-LEVY 2": 1000126,
    "HOLT-OLMSTEAD": 1000127,
    "METCALF-BREWINGTON": 1000128,
    "LEVY": 1000129,
    "SHOEMAKER-LEVY 9": 1000130,
    "HYAKUTAKE": 1000131,
    "HALE-BOPP": 1000132,
    "SIDING SPRING": 1003228,
    "CERES": 2000001,
    "PALLAS": 2000002,
    "VESTA": 2000004,
    "PSYCHE": 2000016,
    "LUTETIA": 2000021,
    "52 EUROPA": 2000052,
    "KLEOPATRA": 2000216,
    "MATHILDE": 2000253,
    "EROS": 2000433,
    "DAVIDA": 2000511,
    "STEINS": 2002867,
    "WILSON-HARRINGTON": 2004015,
    "TOUTATIS": 2004179,
    "BRAILLE": 2009969,
    "ITOKAWA": 2025143,
    "BENNU": 2101955,
    "RYUGU": 2162173,
    "IDA": 2431010,
    "DACTYL": 2431011,
    "ARROKOTH": 2486958,
    "GASPRA": 9511010,
    "PATROCLUS BARYCENTER": 20000617,
    "EURYBATES BARYCENTER": 20003548,
    "LEUCUS": 20011351,
    "POLYMELE": 20015094,
    "ORUS": 20021900,
    "DONALDJOHANSON": 20052246,
    "DIDYMOS BARYCENTER": 20065803,
    "SHOEMAKER-LEVY 9-W": 50000001,
    "SHOEMAKER-LEVY 9-V": 50000002,
    "SHOEMAKER-LEVY 9-U": 50000003,
    "SHOEMAKER-LEVY 9-T": 50000004,
    "SHOEMAKER-LEVY 9-S": 50000005,
    "SHOEMAKER-LEVY 9-R": 50000006,
    "SHOEMAKER-LEVY 9-Q": 50000007,
    "SHOEMAKER-LEVY 9-P": 50000008,
    "SHOEMAKER-LEVY 9-N": 50000009,
    "SHOEMAKER-LEVY 9-M": 50000010,
    "SHOEMAKER-LEVY 9-L": 50000011,
    "SHOEMAKER-LEVY 9-K": 50000012,
    "SHOEMAKER-LEVY 9-J": 50000013,
    "SHOEMAKER-LEVY 9-H": 50000014,
    "SHOEMAKER-LEVY 9-G": 50000015,
    "SHOEMAKER-LEVY 9-F": 50000016,
    "SHOEMAKER-LEVY 9-E": 50000017,
    "SHOEMAKER-LEVY 9-D": 50000018,
    "SHOEMAKER-LEVY 9-C": 50000019,
    "SHOEMAKER-LEVY 9-B": 50000020,
    "SHOEMAKER-LEVY 9-A": 50000021,
    "SHOEMAKER-LEVY 9-Q1": 50000022,
    "SHOEMAKER-LEVY 9-P2": 50000023,
    "MENOETIUS": 120000617,
    "QUETA": 120003548,
    "DIMORPHOS": 120065803,
    "PATROCLUS": 920000617,
    "EURYBATES": 920003548,
    "DIDYMOS": 920065803
  }
}


def _load_kernels(generic, paths):
    store = TextKernelStore()
    if generic:
        root = _data_root()
        if not root.joinpath("manifest.json").is_file():
            raise FileNotFoundError("Bundled kernel data missing. Place the shipped data directory beside "
                                    "the standalone script or supply a local file with --kernel.")
        manifest = json.loads(root.joinpath("manifest.json").read_text(encoding="utf-8"))
        entries = {row["path"]: row for row in manifest["files"]}
        for path in manifest["generic"]:
            store.load(root.joinpath(*path.split("/")), bundled=entries[path])
    if isinstance(paths, (str, Path)):
        paths = [paths]
    for path in paths or ():
        store.load(Path(path))
    return store


def _normalize(name):
    return " ".join(name.upper().split())


def _body_names(store):
    table = _body_table()
    names = table["names"].copy()
    spelling = {name: name for name in names}
    custom = store.values.get("NAIF_BODY_NAME", ())
    codes = store.values.get("NAIF_BODY_CODE", ())
    if len(custom) != len(codes):
        raise ValueError("NAIF_BODY_NAME and NAIF_BODY_CODE have different lengths")
    for name, code in zip(custom, codes):
        if not isinstance(name, str) or not isinstance(code, float) or not code.is_integer():
            raise ValueError("Invalid custom NAIF body name or integer code")
        key = _normalize(name)
        names.pop(key, None)
        names[key] = int(code)
        spelling[key] = name.rstrip()
    return names, {code: spelling[name] for name, code in names.items()}, table["toolkit"]


def _resolve_body(store, body):
    names, preferred, version = _body_names(store)
    key = _normalize(str(body))
    code = int(key) if re.fullmatch(r"[+-]?\d+", key) else names.get(key)
    if code is None:
        raise ValueError(f"Unknown NAIF body {body!r}")
    return code, preferred.get(code), version


def get_body_radii(body: str | int, *, kernel=None, kernel_generic: bool = False) -> tuple[float, ...]:
    """Return the effective (a, b, c) radii in kilometres."""
    store = _load_kernels(kernel_generic, kernel)
    return store.radii(_resolve_body(store, body)[0])


def list_bodies(*, kernel=None, kernel_generic: bool = False) -> dict[int, str | None]:
    """Map IDs with valid radii to their preferred names, if known."""
    return _available_bodies(_load_kernels(kernel_generic, kernel))


def _available_bodies(store):
    _, preferred, _ = _body_names(store)
    result = {}
    for key in store.values:
        match = _RADII.fullmatch(key)
        if match:
            code = int(match[1])
            try:
                store.radii(code)
            except ValueError:
                continue
            result[code] = preferred.get(code)
    return dict(sorted(result.items()))


"""Geometry of a body-fixed reference ellipsoid. Kernel lengths are kilometres."""
import math

import numpy as np
from osgeo import osr


def effective_axes(radii, method, spatial):
    a, b, c = radii
    if method in (None, "triaxial"):
        if not spatial and a != b:
            raise ValueError("A triaxial body requires an explicit 2D --ellipsoid approximation")
        return radii
    if method == "biaxial":
        return ((a + b) / 2, (a + b) / 2, c)
    if method == "mean-radius":
        radius = sum(radii) / 3
    elif method == "volume-equivalent":
        radius = math.prod(radii) ** (1 / 3)
    else:
        raise ValueError(f"Unknown ellipsoid method {method!r}")
    return (radius,) * 3


def kernel_crs(name, axes, projection):
    a, _, c = (v * 1000 for v in axes)
    if c > a:
        raise ValueError(
            "The polar radius exceeds the effective equatorial radius and cannot define a 2D kernel CRS. "
            "Use --ellipsoid mean-radius or --ellipsoid volume-equivalent."
        )
    geog = osr.SpatialReference()
    geog.SetGeogCS(name, name, name, a, 0 if a == c else a / (a - c), "Reference meridian")
    if not projection:
        return geog.ExportToWkt(["FORMAT=WKT2_2019"])
    tokens = projection.split()
    # Accept a single conversion on the kernel ellipsoid. Pipelines, grids,
    # datum overrides and PROJ database references can replace that ellipsoid.
    keys = [token.partition("=")[0] for token in tokens]
    allowed = {"+proj", "+lat_0", "+lat_1", "+lat_2", "+lat_ts", "+lon_0",
               "+k", "+k_0", "+x_0", "+y_0", "+zone", "+south", "+units"}
    if (keys.count("+proj") != 1 or set(keys) - allowed or len(set(keys)) != len(keys)
            or any(t.startswith("+units=") and t != "+units=m" for t in tokens)):
        raise ValueError("Use a single metre projection with kernel-defined ellipsoid and datum")
    result = osr.SpatialReference()
    result.ImportFromProj4(f"{projection} +a={a:.17g} +b={c:.17g} +type=crs")
    if not result.IsProjected():
        raise ValueError("--projection requires a projected CRS conversion")
    result.CopyGeogCSFrom(geog)
    result.SetProjCS(f"{name} / {result.GetAttrValue('PROJECTION')}")
    return result.ExportToWkt(["FORMAT=WKT2_2019"])


def ellipsoid_points(directions, axes, latitude_type):
    axes = np.asarray(axes)
    if latitude_type == "planetographic":
        return directions * axes**2 / np.linalg.norm(directions * axes, axis=1)[:, None]
    return directions / np.linalg.norm(directions / axes, axis=1)[:, None]


"""Binary protocol for the optional standalone Rust ray intersector."""
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

import numpy as np


_RUST_PROBE_TIMEOUT = 30


def bundled_rust_binary():
    name = "mkgraticule-ray.exe" if sys.platform == "win32" else "mkgraticule-ray"
    return Path(sys.prefix) / "libexec" / "mkgraticule-planet" / "bin" / name


def probe_rust_backend(binary):
    try:
        version = subprocess.check_output(
            [binary, "--version"], text=True, errors="replace", stderr=subprocess.PIPE, timeout=_RUST_PROBE_TIMEOUT
        ).split()
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Rust backend at {binary} did not respond to --version within {exc.timeout:g} seconds") from exc
    except OSError as exc:
        raise RuntimeError(f"Unable to run Rust backend at {binary}: {exc}") from exc
    except subprocess.CalledProcessError as exc:
        reason = exc.stderr.strip() or f"exit status {exc.returncode}"
        raise RuntimeError(f"Unable to query Rust backend at {binary}: {reason}") from exc
    if len(version) != 3 or version[0] != "mkgraticule-ray" or version[2] != "MKGRAY01":
        raise RuntimeError(f"Incompatible mkgraticule-ray protocol at {binary} (expected MKGRAY01)")
    return binary, version[1]


def _find_rust_backend():
    bundled = bundled_rust_binary()
    binary = bundled if bundled.is_file() else shutil.which("mkgraticule-ray")
    if not binary:
        raise RuntimeError(
            "--ray-engine rust requires the optional Rust backend. "
            "Its executable (mkgraticule-ray) was not found on PATH.\n"
            "For a Conda build with the Rust backend included, see the installation guide at "
            "https://mkgraticule-planet.readthedocs.io/en/latest/installation/#experimental-rust-engine-v20\n"
            "For a source build, run 'cargo install --locked --offline --path rust' "
            "from the source checkout and add Cargo's binary directory to PATH.\n"
            "You can also retry with --ray-engine auto."
        )
    return probe_rust_backend(binary)


def rust_points(mesh, directions, origin, far, offset, batch, *, backend=None):
    binary, version = _find_rust_backend() if backend is None else backend
    with tempfile.TemporaryDirectory(prefix="mkgraticule-rays-") as temp:
        request, response = (Path(temp) / name for name in ("input", "hits"))
        with request.open("wb") as stream:
            stream.write(struct.pack("<8sQQQ", b"MKGRAY01", len(mesh.faces), len(directions), batch))
            for first in range(0, len(mesh.faces), 65536):
                np.asarray(mesh.vertices[mesh.faces[first:first + 65536]], dtype="<f8").tofile(stream)
            for first in range(0, len(directions), batch):
                d = directions[first:first + batch]
                np.column_stack((origin + far * d, -d)).astype("<f8", copy=False).tofile(stream)
        try:
            subprocess.run(
                [binary, request, response], check=True, capture_output=True, encoding="utf-8", errors="replace"
            )
        except OSError as exc:
            raise RuntimeError(f"Unable to run Rust backend at {binary}: {exc}") from exc
        except subprocess.CalledProcessError as exc:
            reason = exc.stderr.strip() or f"exit status {exc.returncode}"
            raise RuntimeError(f"Rust backend at {binary} failed: {reason}") from exc
        with response.open("rb") as stream:
            header = stream.read(16)
            if len(header) != 16:
                raise RuntimeError("Incomplete mkgraticule-ray response")
            magic, threads = struct.unpack("<8sQ", header)
            faces = np.fromfile(stream, dtype="<i8")
        if magic != b"MKGRAY01" or len(faces) != len(directions) or np.any((faces < -1) | (faces >= len(mesh.faces))):
            raise RuntimeError("Invalid response from mkgraticule-ray")
    # Reconstruct locations with the same plane convention as the mesh
    # intersectors. Tiny differences at coincident polar samples otherwise
    # rotate the tube frames even when serialized edge coordinates agree.
    from trimesh.intersections import planes_lines
    from trimesh.util import unitize

    points = np.full(directions.shape, np.nan)
    hit = faces >= 0
    for first in range(0, len(faces), batch):
        indices = np.flatnonzero(hit[first:first + batch]) + first
        if len(indices) == 0:
            continue
        triangles = faces[indices]
        d = directions[indices]
        locations, valid = planes_lines(mesh.vertices[mesh.faces[triangles, 0]], mesh.face_normals[triangles],
                                        origin + far * d, unitize(-d))
        points[indices[valid]] = locations + offset * d[valid]
        hit[indices[~valid]] = False
    return points, hit, {"backend_version": version, "rust_threads": threads}


try:
    from osgeo import osr, ogr, gdal
except ImportError:
    import osr
    import ogr
    import gdal


import os
import sys
import argparse
import difflib
import sqlite3
import re
import time
import json
import shlex
import tempfile
from datetime import datetime, timezone
from contextlib import closing, ExitStack
from contextvars import ContextVar
from pathlib import Path
import math
import hashlib
from numbers import Integral
import numpy as np

class CustomFormatter(argparse.ArgumentDefaultsHelpFormatter, argparse.RawTextHelpFormatter, argparse.MetavarTypeHelpFormatter):
    pass

def _parse_color(s):
    parts = s.split(",")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError("Color must be R,G,B, for example 255,255,255")

    try:
        values = tuple(int(p) for p in parts)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Color values must be integers") from exc

    if any(v < 0 or v > 255 for v in values):
        raise argparse.ArgumentTypeError("Color values must be in 0..255")

    return values

def _is_negative_number_token(s):
    if not s.startswith("-") or s in ("-", "--"):
        return False
    try:
        float(s)
    except ValueError:
        return False
    return True

def _reject_unknown_option_tokens(parser, argv):
    option_strings = set(parser._option_string_actions)
    visible_options = [
        option
        for option, action in parser._option_string_actions.items()
        if action.help is not argparse.SUPPRESS
    ]

    i = 0
    while i < len(argv):
        token = argv[i]
        if token == "--":
            break
        if not token.startswith("-") or token == "-" or _is_negative_number_token(token):
            i += 1
            continue

        option = token.split("=", 1)[0] if token.startswith("--") else token
        if option in option_strings:
            action = parser._option_string_actions[option]
            if action.nargs == 0 or token.startswith("--") and "=" in token:
                i += 1
                continue

            nargs = action.nargs if action.nargs is not None else 1
            if isinstance(nargs, int):
                i += 1 + nargs
            else:
                i += 1
            continue

        message = f"unrecognized option: {option}"
        suggestion = difflib.get_close_matches(option, visible_options, n=1, cutoff=0.72)
        if suggestion:
            message += f" (did you mean {suggestion[0]}?)"
        parser.error(message)

_METER_DEFAULT_GRID = (5000.0, 5000.0)
_METER_DEFAULT_RES = (100.0, 100.0)


class _StoreGiven(argparse.Action):
    """Store the value and set ``<dest>_given`` so an explicit option can be told from its default."""

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, values)
        setattr(namespace, f"{self.dest}_given", True)


def get_args(argv=None):
    parser = argparse.ArgumentParser(
        formatter_class=CustomFormatter,
        description="Create planetary-scale graticules with multi-format labels for any GDAL/PROJ-supported CRS.",
        epilog="Repository: https://github.com/ryodohemmi/mkgraticule_planet\n"
               "Citation:   Hemmi, R. (2026). mkgraticule_planet. Zenodo.\n"
               "            https://doi.org/10.5281/zenodo.18864189",
    )

    parser.add_argument("-v", "--version", action="version", version=__version__)
    parser.add_argument("outfile", nargs="?", type=str, help="Set the output filename")
    parser.add_argument("-dry", "--dry-run", action="store_true", help="Validate and show the generation plan without writing files or asking for confirmation.")
    parser.add_argument("-meta", "--metadata", action="store_true", help="Record generation settings in the output (SQLite table, Parquet metadata or PLY comments).")
    parser.add_argument(
        "-f",
        "--format",
        type=str,
        choices=["gpkg", "spatialite", "geoparquet", "ply"],
        default=None,
        help="Output format: 'gpkg' (GeoPackage), 'spatialite' (SpatiaLite SQLite),\n"
             "'geoparquet' (GeoParquet 2.0, requires PyArrow >= 21), or 'ply' (3D mesh).\n"
             "Auto-detected from outfile extension if omitted:\n"
             "  .gpkg -> gpkg, .sqlite -> spatialite, .parquet -> geoparquet, .ply -> ply.\n"
             "Defaults to gpkg if extension is ambiguous.",
    )
    kernel_group = parser.add_argument_group("SPICE text kernel options")
    kernel_group.add_argument("-k", "--kernel", type=str, action="append", help="Local text kernel (repeatable).")
    kernel_group.add_argument("-kgen", "--kernel-generic", action="store_true", help="Load the bundled generic PCK first.")
    kernel_group.add_argument("-b", "--body", type=str, help="NAIF body name or integer ID.")
    inspect = kernel_group.add_mutually_exclusive_group()
    inspect.add_argument("--list-bodies", action="store_true", help="List bodies with valid radii and exit.")
    inspect.add_argument("--kernel-info", action="store_true", help="Show sources and radii and exit.")
    kernel_group.add_argument(
        "--ellipsoid", type=str, choices=["triaxial", "biaxial", "mean-radius", "volume-equivalent"],
        help="Shape derived from kernel radii. Unequal equatorial radii require an approximation for 2D.",
    )
    kernel_group.add_argument("--projection", type=str, help="PROJ conversion on the kernel ellipsoid.")
    kernel_group.add_argument("--coordinate-unit", type=str, choices=["km", "m"], help="Kernel PLY length unit (default km).")
    kernel_group.add_argument(
        "--latitude-type", type=str, choices=["planetocentric", "planetographic"],
        help="Latitude measured from the body centre (planetocentric) or the surface normal (planetographic).",
    )

    ply_group = parser.add_argument_group("PLY fitted 3D graticule options")
    ply_group.add_argument(
        "--ray-engine", type=str, choices=["auto", "embree", "trimesh", "rust"],
        help="[Mesh PLY only] Auto (default) tries Embree, bundled Rust, then trimesh/rtree.",
    )
    ply_group.add_argument(
        "--input-mesh",
        "-mesh",
        dest="input_mesh",
        type=str,
        default=None,
        help="[PLY only] Input OBJ/mesh shape model for mesh-fitted PLY.",
    )
    ply_group.add_argument(
        "--mesh",
        dest="input_mesh",
        type=str,
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )
    ply_group.add_argument(
        "--ray-orig",
        "-rorig",
        dest="origin",
        type=float,
        nargs=3,
        default=(0.0, 0.0, 0.0),
        metavar=("X", "Y", "Z"),
        help="[PLY only] Lat/lon origin in mesh coordinates for ray casting.",
    )
    ply_group.add_argument(
        "--origin",
        dest="origin",
        type=float,
        nargs=3,
        default=argparse.SUPPRESS,
        metavar=("X", "Y", "Z"),
        help=argparse.SUPPRESS,
    )
    ply_group.add_argument(
        "--ray-scale",
        "-rscale",
        dest="far_scale",
        type=float,
        default=3.0,
        help="[PLY only] Ray start distance as a multiple of the mesh radius.",
    )
    ply_group.add_argument(
        "--far-scale",
        dest="far_scale",
        type=float,
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )
    offset_group = ply_group.add_mutually_exclusive_group()
    offset_group.add_argument(
        "--offset-distance",
        "-odist",
        type=float,
        default=argparse.SUPPRESS,
        help="[PLY only] Absolute outward offset applied to fitted vertices.",
    )
    offset_group.add_argument(
        "--offset-fraction",
        "-ofrac",
        type=float,
        default=argparse.SUPPRESS,
        help="[PLY only] Outward offset as a fraction of the mesh radius.",
    )
    offset_group.add_argument(
        "-ofract",
        dest="offset_fraction",
        type=float,
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )
    ply_group.add_argument(
        "--ray-batch",
        "-rbatch",
        dest="batch_size",
        type=int,
        default=200000,
        help="[PLY only] Ray-casting batch size.",
    )
    ply_group.add_argument(
        "--batch-size",
        dest="batch_size",
        type=int,
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )
    ply_group.add_argument(
        "--ray-slow",
        "-rslow",
        dest="allow_slow_raycast",
        action="store_true",
        default=False,
        help="[PLY only] Allow large jobs to use the trimesh/rtree ray intersector.",
    )
    ply_group.add_argument(
        "--allow-slow-raycast",
        dest="allow_slow_raycast",
        action="store_true",
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )
    ply_group.add_argument(
        "--ply-rgb",
        "-prgb",
        dest="color",
        type=_parse_color,
        metavar="R,G,B",
        default=(255, 255, 255),
        help="[PLY only] Color as R,G,B.",
    )
    ply_group.add_argument(
        "--color",
        dest="color",
        type=_parse_color,
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )
    ply_group.add_argument(
        "--tube-rad",
        "-trad",
        dest="tube_radius",
        type=float,
        default=0.0,
        help="[PLY only] If > 0, write tube mesh instead of edge primitives.",
    )
    ply_group.add_argument(
        "--tube-radius",
        dest="tube_radius",
        type=float,
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )
    ply_group.add_argument(
        "--tube-seg",
        "-tseg",
        dest="tube_segments",
        type=int,
        default=8,
        help="[PLY only] Number of radial segments for tube cross-sections.",
    )
    ply_group.add_argument(
        "--tube-segments",
        dest="tube_segments",
        type=int,
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "-g",
        "--grid",
        type=float,
        nargs=2,
        metavar=("xstep", "ystep"),
        default=[5, 5],
        action=_StoreGiven,
        help="Set grid size [xstep ystep] in degrees.\
            \nWith -u meters, the value is in meters and the default is 5000 5000.",
    )
    parser.add_argument(
        "-r",
        "--res",
        type=float,
        nargs=2,
        metavar=("xres", "yres"),
        default=[0.1, 0.1],
        action=_StoreGiven,
        help="Set resolution to polygonize grids [xres yres] in degrees.\
            \nWith -u meters, the value is in meters and the default is 100 100.\
            \nRecommended range: 0.1 (10 with -u meters) <= res <= step/2.\
            \nBelow the lower bound, or if the estimated output exceeds 100 MB,\
            \nthe estimated size is shown and a yes/no confirmation is asked.",
    )
    parser.add_argument(
        "-m",
        "--major",
        type=float,
        nargs=2,
        metavar=("xmajor", "ymajor"),
        default=None,
        help="Major graticule interval [xmajor ymajor] in degrees (in meters with -u meters).\
            \nIf set, grid_type will be 'major' or 'minor'.\
            \nIf omitted, grid_type is NULL.",
    )
    parser.add_argument(
        "-s",
        "-srs",
        "--srs",
        type=str,
        default=None,
        help="Set target spatial reference (IAU/EPSG code, PROJ/WKT string, or .wkt/.prj file).\
            \nRequired for 2D output unless using --raster, --vector or kernel radii.\
            \nA warning appears if QGIS can ignore a part of the CRS, such as +R_A, +over or +pm in a PROJ string.\
            \nSee https://spatialreference.org/",
    )
    parser.add_argument(
        "-raster", "--raster", type=str, metavar="PATH",
        help="Use a raster's CRS and round its bounds outward to the grid. Exclusive with -srs and -e.",
    )
    parser.add_argument(
        "-vector", "--vector", type=str, metavar="PATH",
        help="Use a vector layer's CRS and round its bounding box outward to the grid.",
    )
    parser.add_argument(
        "-layer", "--vector-layer", type=str, metavar="NAME",
        help="Input layer for --vector (required for multiple layers). Use --layer for output.",
    )
    parser.add_argument(
        "-fid", "--fid", type=int, metavar="ID",
        help="Use only the feature with this OGR FID in the selected --vector layer.",
    )
    parser.add_argument(
        "-rtol", "--raster-tolerance", type=float, metavar="FRACTION",
        help="With --raster, keep a bound on a grid line it passes by at most this fraction of\
            \nthe grid spacing and half a pixel (0 to 1, default: 0.001).\
            \nUse 0 to allow only for numerical rounding and projection errors.",
    )
    parser.add_argument(
        "-e",
        "--extent",
        type=float,
        nargs=4,
        metavar=("ulx", "uly", "lrx", "lry"),
        default=[-180, 90, 180, -90],
        action=_StoreGiven,
        help="Set a spatial extent of the output file in degrees.\
            \nUse planetocentric latitudes for a planetocentric grid and geodetic latitudes for a planetographic grid.\
            \nWith -u meters, specify projected metres or use --raster or --vector.",
    )
    parser.add_argument(
        "-u",
        "--units",
        type=str,
        choices=["degrees", "meters"],
        default="degrees",
        help="Unit of -g/-r/-m/-e. 'meters' generates an easting/northing grid directly in the\
            \nprojected CRS (no reprojection) and requires a projected CRS in meters and -e.",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Answer yes to the output-size confirmation (needed when stdin is not a terminal).",
    )
    parser.add_argument(
        "-q",
        "--qview",
        action="store_true",
        help="Quick View: after writing the output, open a window showing the whole grid\
            \n(3D centerlines for PLY; requires matplotlib; close the window to finish).",
    )
    parser.add_argument(
        "-skipf",
        "--skipfailures",
        action="store_true",
        help="Skip features that fail reprojection (equivalent to GDAL -skipfailures).",
    )

    parser.add_argument(
        "-p",
        "--partial-reprojection",
        action="store_true",
        help="Enable partial reprojection (OGR_ENABLE_PARTIAL_REPROJECTION=TRUE).\
            \nMay output truncated/split geometries near projection domain limits.",
    )

    parser.add_argument(
        "-nde",
        "--no-duplicate-endpoint",
        action="store_true",
        help="Drop the duplicate endpoint meridian when the longitude span is ~360 degrees\
            \n(e.g., keep -180 and drop 180, or keep 0 and drop 360).",
    )

    parser.add_argument(
        "-l",
        "--layer",
        type=str,
        default=None,
        help="Set output layer name explicitly.\
            \nIf not set, defaults to 'grid' (points layer: 'point').",
    )
    parser.add_argument(
        "-lo",
        "--lat-orig",
        type=float,
        default=None,
        help="Overwrite latitude of origin / false origin / natural origin in the target projected CRS (degrees).\
            \nOn ellipsoids, PROJ uses geodetic (planetographic) latitude here, even for planetocentric grids.\
            \nUse with a CRS code or WKT. Not allowed with a PROJ string or a file that contains one: set +lat_0 there instead.\
            \nThe output CRS becomes a custom CRS without the original code.\
            \nIf the CRS cannot use the value, the error shows the allowed values.",
    )
    parser.add_argument(
        "-ls",
        "--lat-sp",
        type=float,
        default=None,
        help="Overwrite standard parallel in the target projected CRS.\
            \nFor 2SP projections, this overwrites the 1st standard parallel (degrees).\
            \nOn ellipsoids, PROJ uses geodetic (planetographic) latitude here, even for planetocentric grids.\
            \nNot allowed with a PROJ string: set +lat_ts or +lat_1 in the string instead.",
    )
    parser.add_argument(
        "-ls2",
        "--lat-sp2",
        type=float,
        default=None,
        help="Overwrite the 2nd standard parallel in the target projected CRS (degrees).\
            \nOn ellipsoids, PROJ uses geodetic (planetographic) latitude here, even for planetocentric grids.\
            \nNot allowed with a PROJ string: set +lat_2 in the string instead.",
    )

    parser.set_defaults(
        offset_distance=0.0, offset_fraction=0.0, extent_given=False, res_given=False, grid_given=False
    )

    argv = sys.argv[1:] if argv is None else argv
    _reject_unknown_option_tokens(parser, argv)
    args = parser.parse_args(argv)
    if args.list_bodies or args.kernel_info:
        if args.raster is not None or args.vector is not None or args.vector_layer is not None or args.fid is not None:
            parser.error("Choose either --raster/--vector or kernel inspection.")
        if args.outfile or not (args.kernel or args.kernel_generic):
            parser.error("Kernel inspection requires --kernel or --kernel-generic and no output file")
        if args.kernel_info and args.body is None:
            parser.error("--kernel-info requires --body")
        return args
    if not args.outfile:
        parser.error("the following arguments are required: outfile")
    args.invocation = "CLI"
    args.verbose = True
    command = []
    for token in argv:
        option, separator, value = token.partition("=")
        if separator and option.startswith("--") and os.path.isabs(value):
            token = option + separator + os.path.basename(value)
        elif os.path.isabs(token):
            token = os.path.basename(token)
        command.append(token)
    args.command = shlex.join(command)
    try:
        _validate(args)
    except ValueError as exc:
        parser.error(str(exc))
    return args


def _read_proj_string(text):
    """Return the PROJ string that -srs gives, directly or in a file, or None."""
    if os.path.isfile(text):
        with open(text, encoding="utf-8-sig", errors="replace") as file:
            text = file.read()
    if re.match(r"\s*(?:\w+\s*[\[(]|\{)", text):  # WKT or PROJJSON
        return None
    return text if re.search(r"(?:^|\s)\+?(?:proj|init)\s*=", text) else None


def _validate(args):
    for key, options in (("units", ("degrees", "meters")), ("format", (None, "ply", "gpkg", "spatialite", "geoparquet")),
                         ("ray_engine", (None, "auto", "embree", "trimesh", "rust")),
                         ("latitude_type", (None, "planetocentric", "planetographic")),
                         ("coordinate_unit", (None, "m", "km"))):
        if getattr(args, key) not in options:
            raise ValueError(f"{key} must be one of {options}")
    for key, length in (("grid", 2), ("res", 2), ("extent", 4), ("major", 2), ("origin", 3)):
        values = getattr(args, key)
        if values is not None and (len(values) != length or not all(math.isfinite(x) for x in values)):
            raise ValueError(f"{key} requires {length} finite numbers")
    for key in ("far_scale", "offset_distance", "offset_fraction", "tube_radius"):
        if not math.isfinite(getattr(args, key)):
            raise ValueError(f"{key} must be finite")
    if not all(isinstance(getattr(args, key), Integral) for key in ("batch_size", "tube_segments")):
        raise ValueError("batch_size and tube_segments must be integers")
    if len(args.color) != 3 or not all(isinstance(c, Integral) and 0 <= c <= 255 for c in args.color):
        raise ValueError("color requires three integer channels in 0..255")
    has_kernel = bool(args.kernel or args.kernel_generic)
    if args.fid is not None:
        if args.vector is None:
            raise ValueError("--fid requires --vector.")
        if isinstance(args.fid, bool) or not isinstance(args.fid, Integral) or not 0 <= int(args.fid) < 2**63:
            raise ValueError("--fid requires a non-negative signed 64-bit integer.")
        args.fid = int(args.fid)
    if args.vector_layer is not None and args.vector is None:
        raise ValueError("--vector-layer requires --vector.")
    if args.vector is not None and args.raster is not None:
        raise ValueError("Choose either --raster or --vector.")
    if args.vector is not None and args.raster_tolerance is not None:
        raise ValueError("--raster-tolerance cannot be used with --vector.")
    if args.raster_tolerance is None:
        args.raster_tolerance = 0.001 if args.vector is None else 0.
    args.reference = args.vector if args.vector is not None else args.raster
    option = "--vector" if args.vector is not None else "--raster"
    if args.reference is not None:
        if args.srs is not None or args.extent_given:
            raise ValueError(f"{option} supplies both CRS and extent. Use either {option} or -srs with optional -e.")
        if has_kernel or args.input_mesh is not None:
            raise ValueError(f"Choose either {option} or a mesh/kernel input.")
        if any(v is not None for v in (args.lat_orig, args.lat_sp, args.lat_sp2)):
            raise ValueError(f"Choose either {option} or -srs with projection overrides.")
        if not 0 <= args.raster_tolerance <= 1:
            raise ValueError(f"raster-tolerance must be a fraction from 0 to 1 (got {args.raster_tolerance}).")
    if has_kernel and (args.body is None or args.srs is not None or args.input_mesh is not None):
        raise ValueError("Kernel generation requires --body and conflicts with --srs and --input-mesh")
    if not has_kernel and any(v is not None for v in (args.body, args.ellipsoid, args.projection,
                                                      args.coordinate_unit, args.latitude_type)):
        raise ValueError("Kernel options require --kernel or --kernel-generic")
    if args.ray_engine is not None and not args.input_mesh:
        raise ValueError("--ray-engine requires an input mesh")
    fmt_key, _, _, _, _ = _resolve_output_format(args.outfile, args.format)
    if args.reference is not None and fmt_key == "ply":
        raise ValueError(f"{option} requires GeoPackage, SpatiaLite or GeoParquet output.")
    if not has_kernel and args.reference is None and fmt_key != "ply" and (args.srs is None or not args.srs.strip()):
        raise ValueError("-s/-srs/--srs is required for 2D output unless using --raster, --vector or kernel radii. "
                     "specify a CRS code, PROJ/WKT string, or .wkt/.prj file "
                     "(e.g. -srs IAU_2015:30100 for Moon).")
    if (fmt_key != "ply" and any(v is not None for v in (args.lat_orig, args.lat_sp, args.lat_sp2))
            and _read_proj_string(args.srs or "") is not None):
        raise ValueError("--lat-orig/--lat-sp/--lat-sp2 cannot be combined with a PROJ string in -srs. "
                         "Set the latitude in the string instead (e.g. +lat_0, +lat_ts, +lat_1 or +lat_2), "
                         "or use the code itself instead of +init (e.g. -srs EPSG:4087).")

    if args.ray_engine and fmt_key != "ply":
        raise ValueError("--ray-engine applies only to mesh PLY output")
    if has_kernel:
        if fmt_key == "ply" and args.projection is not None:
            raise ValueError("--projection requires 2D output")
        if fmt_key != "ply" and (args.coordinate_unit or args.latitude_type == "planetocentric"):
            raise ValueError("Kernel 2D grids use east longitude and geodetic latitude")
        if args.units == "degrees" and not (-90 <= args.extent[3] < args.extent[1] <= 90):
            raise ValueError("Latitude extent must be within [-90, 90]")
    if args.units == "meters":
        if not args.grid_given:
            args.grid = list(_METER_DEFAULT_GRID)
        if not args.res_given:
            args.res = list(_METER_DEFAULT_RES)

    xstep, ystep = args.grid
    xres, yres = args.res
    for name, value in (("xstep", xstep), ("ystep", ystep), ("xres", xres), ("yres", yres)):
        if value <= 0:
            raise ValueError(f"{name} must be > 0 (got {value}).")

    if args.units == "degrees":
        if xstep > 360:
            raise ValueError(f"xstep must be <= 360 (got {xstep}).")
        if ystep > 180:
            raise ValueError(f"ystep must be <= 180 (got {ystep}).")
    elif not args.extent_given and args.reference is None:
        raise ValueError("-u meters requires -e/--extent in projected CRS meters (ulx uly lrx lry).")
    if args.far_scale <= 0:
        raise ValueError(f"ray-scale must be > 0 (got {args.far_scale}).")
    if args.batch_size <= 0:
        raise ValueError(f"ray-batch must be > 0 (got {args.batch_size}).")
    if args.tube_radius < 0:
        raise ValueError(f"tube-rad must be >= 0 (got {args.tube_radius}).")
    if args.tube_segments < 3:
        raise ValueError(f"tube-seg must be >= 3 (got {args.tube_segments}).")

    ulx, uly, lrx, lry = args.extent
    if ulx >= lrx:
        raise ValueError(f"extent requires ulx < lrx (got ulx={ulx}, lrx={lrx}).")
    if uly <= lry:
        raise ValueError(f"extent requires uly > lry (got uly={uly}, lry={lry}).")

    for name, value in (("lat-orig", args.lat_orig), ("lat-sp", args.lat_sp), ("lat-sp2", args.lat_sp2)):
        if value is not None and not (-90.0 <= value <= 90.0):
            raise ValueError(f"{name} must be within [-90, 90] degrees (got {value}).")

    if args.major is not None:
        xmajor, ymajor = args.major
        for name, value in (("xmajor", xmajor), ("ymajor", ymajor)):
            if value <= 0:
                raise ValueError(f"{name} must be > 0 (got {value}).")

        xr = xmajor / xstep
        yr = ymajor / ystep
        if abs(xr - round(xr)) > 1e-9 or round(xr) < 1:
            raise ValueError(
                f"xmajor must be a natural-number multiple of xstep (got xmajor={xmajor}, xstep={xstep})."
            )
        if abs(yr - round(yr)) > 1e-9 or round(yr) < 1:
            raise ValueError(
                f"ymajor must be a natural-number multiple of ystep (got ymajor={ymajor}, ystep={ystep})."
            )

    return args


_output_state = ContextVar("graticule_output", default=None)


def _emit(*values, **kwargs):
    state = _output_state.get()
    if state is not None:
        verbose, warnings = state
        message = " ".join(str(value) for value in values).strip()
        if message.startswith(("WARNING:", "[WARN]", "WARN:")):
            warnings.append(message)
        if not verbose:
            return
    print(*values, **kwargs)


def progress_bar(i, range_values, strings, progress_bar_width=20):
    if _output_state.get() is not None and not _output_state.get()[0]:
        return
    total_lines = len(range_values)
    progress = int((i + 1) / total_lines * progress_bar_width)
    percent = (i + 1) / total_lines * 100
    bar = "[" + "#" * progress + " " * (progress_bar_width - progress) + "]"
    sys.stdout.write(f"\r{strings}{bar} {percent:6.2f}%")
    sys.stdout.flush()


def export_wkt2_2019(srs: osr.SpatialReference) -> str:
    """
    Equivalent to: gdalsrsinfo -o wkt2_2019 <CRS>
    (The input CRS here must match the CRS provided via -srs)
    """
    try:
        return srs.ExportToWkt(["format=wkt2_2019"])
    except Exception:
        try:
            return srs.ExportToWkt(["format=wkt2"])
        except Exception:
            return srs.ExportToWkt()

def _indent_wkt(wkt: str) -> str:
    """Add indentation to a single-line WKT2 string.

    Mimics the style produced by PROJ/sf: break after commas that
    precede a keyword (uppercase letter), keep scalar values on the
    same line.
    """
    import re
    out = []
    depth = 0
    i = 0
    n = len(wkt)
    while i < n:
        ch = wkt[i]
        if ch == '[':
            out.append('[')
            depth += 1
            i += 1
        elif ch == ']':
            depth -= 1
            out.append(']')
            i += 1
        elif ch == ',':
            out.append(',')
            i += 1
            # skip spaces
            while i < n and wkt[i] == ' ':
                i += 1
            # break line only if next token is a WKT keyword (uppercase letter)
            if i < n and wkt[i].isupper():
                out.append('\n')
                out.append('    ' * depth)
            else:
                # scalar value follows — keep on same line
                out.append('')
        else:
            out.append(ch)
            i += 1
    return ''.join(out)


def export_pretty_wkt(srs: osr.SpatialReference) -> str:
    """
    Return a human-readable WKT2:2019 string for console output.
    """
    wkt = export_wkt2_2019(srs)

    try:
        import pyproj
        return pyproj.CRS.from_wkt(wkt).to_wkt(pretty=True)
    except Exception:
        pass

    # Indent WKT2 without pyproj
    if wkt and ("GEOGCRS[" in wkt or "PROJCRS[" in wkt or "GEODCRS[" in wkt):
        return _indent_wkt(wkt)

    return wkt


_EXT_FORMAT_MAP = {
    ".gpkg": "gpkg",
    ".sqlite": "spatialite",
    ".sqlite3": "spatialite",
    ".spatialite": "spatialite",
    ".parquet": "geoparquet",
    ".ply": "ply",
}

def _resolve_output_format(outfile, fmt_flag):
    """Return (fmt_key, ogr_driver, default_ext, ds_create_opts, is_gpkg)."""
    ext = os.path.splitext(outfile)[-1].lower()

    if fmt_flag is not None:
        fmt = fmt_flag.lower()
    elif ext in _EXT_FORMAT_MAP:
        fmt = _EXT_FORMAT_MAP[ext]
    else:
        fmt = "gpkg"

    if fmt == "spatialite":
        return ("spatialite", "SQLite", ".spatialite", ["SPATIALITE=YES"], False)
    if fmt == "ply":
        return ("ply", None, ".ply", [], False)
    if fmt == "geoparquet":
        # Stage both layers with the existing GPKG writer, then merge them with Arrow.
        return ("geoparquet", "GPKG", ".parquet", ["ADD_GPKG_OGR_CONTENTS=NO"], True)
    return ("gpkg", "GPKG", ".gpkg", ["ADD_GPKG_OGR_CONTENTS=NO"], True)


def _is_geographic(srs):
    # GDAL does not count a CRS with planetocentric latitudes as geographic.
    return bool(srs.IsGeographic()) or _has_planetocentric_latitudes(srs)


def _has_planetocentric_latitudes(srs):
    return re.match(r'GEODCRS\[.*\bCS\[spherical,', export_wkt2_2019(srs), re.DOTALL) is not None


def _needs_wkt2(srs):
    # WKT1 loses planetocentric latitudes and can lose the distinction between spherical and ellipsoidal methods.
    if _has_planetocentric_latitudes(srs):
        return True
    if _own_proj_string(srs) is not None:
        return False  # GDAL keeps this string in an extension of WKT1.
    params = _projection_parameters(srs)
    return (params.get("proj") == "mill" or params.get("proj") == "ortho" and params.get("f") == "0"
            or params.get("proj") == "laea" and "R_A" in params)


def _update_output_crs(outfile, srs, is_gpkg, applied_overrides):
    if is_gpkg:
        update_gpkg_spatial_ref_sys_with_wkt2_2019(outfile, srs, bool(applied_overrides) or _needs_wkt2(srs))
        return

    # QGIS reads WKT via OGR and the authority via its SpatiaLite provider.
    # Only update the CRS used by the new layers; a local SRID can differ from auth_srid.
    authority = srs.GetAuthorityName(None)
    with closing(sqlite3.connect(outfile)) as con, con:
        total, valid = con.execute("""
            SELECT COUNT(*), COUNT(s.srid) FROM geometry_columns g
            LEFT JOIN spatial_ref_sys s ON g.srid = s.srid AND s.srid > 0
        """).fetchone()
        if not total or valid != total:
            raise RuntimeError("Every SpatiaLite layer must have a valid SRID.")
        # Preserve SpatiaLite's SRID inspection results before replacing WKT1.
        missing_aux = """
            FROM spatial_ref_sys
            WHERE srid > 0 AND srid IN (SELECT srid FROM geometry_columns)
              AND srid NOT IN (SELECT srid FROM spatial_ref_sys_aux)
        """
        if (con.execute("SELECT 1 FROM sqlite_master WHERE name='spatial_ref_sys_aux'").fetchone()
                and con.execute("SELECT srid " + missing_aux).fetchone()):
            # Opening in update mode can clear the saved layer extents.
            ds = gdal.OpenEx(outfile, gdal.OF_VECTOR)
            rows = ds.ExecuteSQL("""
                SELECT srid, SridIsGeographic(srid), SridHasFlippedAxes(srid),
                       SridGetSpheroid(srid), SridGetPrimeMeridian(srid), SridGetDatum(srid),
                       SridGetProjection(srid), SridGetUnit(srid),
                       SridGetAxis_1_Name(srid), SridGetAxis_1_Orientation(srid),
                       SridGetAxis_2_Name(srid), SridGetAxis_2_Orientation(srid)
            """ + missing_aux)
            try:
                aux = [tuple(row.GetField(i) for i in range(row.GetFieldCount())) for row in rows]
            finally:
                ds.ReleaseResultSet(rows)
                ds = None
            con.executemany("""
                INSERT INTO spatial_ref_sys_aux
                    (srid, is_geographic, has_flipped_axes, spheroid, prime_meridian, datum,
                     projection, unit, axis_1_name, axis_1_orientation, axis_2_name, axis_2_orientation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, aux)
        con.execute(
            "UPDATE spatial_ref_sys SET srtext = ?, auth_name = COALESCE(?, auth_name) "
            "WHERE srid > 0 AND srid IN (SELECT srid FROM geometry_columns) "
            "AND (? OR upper(auth_name) <> 'EPSG')",
            (export_wkt2_2019(srs), "IAU_2015" if authority == "IAU_2015" else None, bool(authority)),
        )


def update_gpkg_spatial_ref_sys_with_wkt2_2019(gpkg_path: str, srs: osr.SpatialReference, local_id=False) -> None:
    """
    Implements the equivalent of:
      gdalsrsinfo -o wkt2_2019 <CRS> > tmp.prj
      sqlite3 <gpkg>:
        ALTER TABLE gpkg_spatial_ref_sys ADD COLUMN definition_12_063 TEXT;
        UPDATE gpkg_spatial_ref_sys
          SET definition_12_063 = readfile(tmp.prj)
          WHERE srs_id = <authority code>;
      rm tmp.prj

    But uses Python sqlite3 with no temp file and no sqlite3 CLI.
    """
    code = srs.GetAuthorityCode(None)
    if local_id:
        # Custom projections and codes such as IGNF:MILLER need the local GeoPackage ID.
        with closing(sqlite3.connect(gpkg_path)) as con:
            code = con.execute("SELECT srs_id FROM gpkg_geometry_columns LIMIT 1").fetchone()[0]
    if code is None:
        _emit("WARN: target SRS has no authority code; skip gpkg_spatial_ref_sys.definition_12_063 update.")
        return

    try:
        srs_id = int(code)
    except ValueError:
        _emit(f"WARN: authority code is not an integer ({code}); skip gpkg_spatial_ref_sys.definition_12_063 update.")
        return

    wkt2_2019 = export_wkt2_2019(srs)

    con = sqlite3.connect(gpkg_path)
    try:
        cur = con.cursor()

        cur.execute("PRAGMA table_info(gpkg_spatial_ref_sys);")
        cols = {row[1] for row in cur.fetchall()}
        if "definition_12_063" not in cols:
            cur.execute("ALTER TABLE gpkg_spatial_ref_sys ADD COLUMN definition_12_063 TEXT;")

        cur.execute("SELECT COUNT(1) FROM gpkg_spatial_ref_sys WHERE srs_id = ?;", (srs_id,))
        if cur.fetchone()[0] == 0:
            _emit(f"WARN: gpkg_spatial_ref_sys has no row with srs_id={srs_id}; skip definition_12_063 update.")
            con.commit()
            return

        cur.execute(
            "UPDATE gpkg_spatial_ref_sys SET definition_12_063 = ? WHERE srs_id = ?;",
            (wkt2_2019, srs_id),
        )
        con.commit()
    finally:
        con.close()


# ----------------------------
# Label helpers
# ----------------------------
_EPS = 1e-12


def _norm_zero(x: float) -> float:
    return 0.0 if abs(x) < _EPS else x


def _deg_text(x: float) -> str:
    """
    Convert a degree value to a compact string (no trailing zeros).
    Examples: 30 -> "30", 7.5 -> "7.5", -0 -> "0"
    """
    x = _norm_zero(float(x))
    if abs(x - round(x)) < 1e-9:
        return str(int(round(x)))
    s = f"{x:.10f}".rstrip("0").rstrip(".")
    if s == "-0":
        s = "0"
    return s


def lat_90_label(lat: float) -> str:
    return f"{_deg_text(lat)}°"


def lat_ns_label(lat: float) -> str:
    lat = _norm_zero(lat)
    if lat > 0:
        return f"{_deg_text(abs(lat))}°N"
    if lat < 0:
        return f"{_deg_text(abs(lat))}°S"
    return "0°"


def lon_180_label(lon: float) -> str:
    return f"{_deg_text(lon)}°"


def lon_ew_label(lon: float) -> str:
    """
    Return longitude labels in the range 180°W .. 180°E,
    regardless of whether input longitudes are given as
    -180..180 or 0..360.
    """
    # Normalize to (-180, 180]
    v = ((float(lon) + 180.0) % 360.0) - 180.0
    v = _norm_zero(v)

    # Prefer +180 over -180 for labeling
    if abs(v + 180.0) < _EPS:
        v = 180.0

    if v > 0:
        return f"{_deg_text(abs(v))}°E"
    if v < 0:
        return f"{_deg_text(abs(v))}°W"
    return "0°"

def lon_360_label(lon: float) -> str:
    v = (float(lon) % 360.0 + 360.0) % 360.0
    v = _norm_zero(v)
    return f"{_deg_text(v)}°"


def lon_360e_label(lon: float) -> str:
    v = (float(lon) % 360.0 + 360.0) % 360.0
    v = _norm_zero(v)
    if v == 0:
        return "0°"
    return f"{_deg_text(v)}°E"


def lon_360w_label(lon: float) -> str:
    v = ((-float(lon)) % 360.0 + 360.0) % 360.0
    v = _norm_zero(v)
    if v == 0:
        return "0°"
    return f"{_deg_text(v)}°W"


def _is_multiple(val: float, base: float, eps: float = 1e-9) -> bool:
    """
    True if val is (approximately) an integer multiple of base.
    Handles float steps robustly.
    """
    if base is None:
        return False
    base = float(base)
    if abs(base) < eps:
        return False
    k = float(val) / base
    return abs(k - round(k)) < eps


def _quiet_gdal_reprojection_domain_errors():
    def handler(err_class, err_num, msg):
        if "Point outside of projection domain" in msg:
            return
        if "Failed to reproject feature" in msg:
            return
        if "Reprojection failed" in msg:
            return
        if "Full reprojection failed" in msg:
            return

        _emit(f"GDAL[{err_class}:{err_num}] {msg}", file=sys.stderr)

    return handler

def _list_wkt_parameter_names(wkt: str):
    return re.findall(r'PARAMETER\["([^"]+)"', wkt)


_WKT_ANGLE = re.compile(
    r'PARAMETER\["([^"]+)",\s*([-+0-9.eE]+),\s*ANGLEUNIT\["[^"]+",\s*([-+0-9.eE]+)'
)


# Quoted text in WKT. A doubled quote stands for one.
_WKT_TEXT = r'"(?:[^"]|"")*"'

_LATITUDE_PARAMETERS = {
    "lat_orig": ("Latitude of false origin", "Latitude of natural origin", "Latitude of origin",
                 "Latitude of true origin", "Latitude of center", "Latitude of projection centre",
                 "Latitude of projection center"),
    "lat_sp": ("Latitude of 1st standard parallel", "Latitude of standard parallel", "Standard parallel 1"),
    "lat_sp2": ("Latitude of 2nd standard parallel", "Standard parallel 2"),
}


def _mask_wkt_text(wkt):
    """Replace quoted text by as many letters, so that brackets in names do not count."""
    return re.sub(r'(?:"[^"]*")+', lambda m: "x" * len(m[0]), wkt)


def _projected_crs_node(wkt):
    """Return where the projected CRS and its conversion are in a WKT2 string, or None."""
    unquoted = _mask_wkt_text(wkt)
    match = re.search(r'\bCONVERSION\[.*?\](?=,\s*CS\[|\],\s*DERIVINGCONVERSION\[)', unquoted, re.DOTALL)
    if not match:
        return None
    # Read up to its closing bracket, because other CRSs can have a remark too.
    end, depth = match.end(), 0
    while depth >= 0:
        depth += {"[": 1, "]": -1}.get(unquoted[end], 0)
        end += 1
    return slice(unquoted.rindex("PROJCRS[", 0, match.start()), end), slice(*match.span())


def _own_proj_string(srs):
    """Return the PROJ string in the remark of the projected CRS itself. PROJ uses it instead of the method."""
    wkt = export_wkt2_2019(srs)
    nodes = _projected_crs_node(wkt)
    remark = nodes and re.search(r'\bREMARK\["PROJ CRS string:\s*([^"]*)', wkt[nodes[1].stop:nodes[0].stop])
    return remark[1] if remark else None


_PROJ_ANGLES = ("lat_0", "lat_1", "lat_2", "lat_ts", "lon_0", "lonc", "alpha", "gamma")


def _proj_angle(key, text):
    """Return an angle of a PROJ string in degrees. PROJ also accepts forms such as 30N, 30d30 and 0.5r."""
    if re.fullmatch(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", text):
        return float(text)
    srs = osr.SpatialReference()
    try:
        with gdal.quiet_errors():
            srs.SetFromUserInput(f"+proj=tmerc +lon_0={text} +ellps=WGS84 +type=crs")
            return float(re.search(r"\+lon_0=(\S+)", srs.ExportToProj4())[1])
    except RuntimeError:
        raise RuntimeError(f"PROJ cannot read the angle +{key}={text} in this CRS.") from None


def _check_proj_string(srs, text=""):
    """Reject a PROJ string that PROJ silently reads as another projection. text is the value of -srs."""
    wkt = export_wkt2_2019(srs)
    nodes = _projected_crs_node(wkt)
    if nodes is None:
        return
    own, given_string = _own_proj_string(srs), _read_proj_string(text)
    # PROJ drops +geoc from some of these strings and cannot convert the others.
    planetocentric = ("BASEGEODCRS[" in wkt[nodes[0]]
                      or re.search(r"(?:^|\s)\+?geoc(?:\s|$)", f"{own} {given_string}") is not None)
    if planetocentric and (own is not None or "BOUNDCRS[" in wkt[:nodes[0].start]):
        raise RuntimeError("PROJ cannot combine planetocentric latitudes (+geoc) with a datum shift or with options that "
                           "WKT cannot express, such as +R_A, +over or +lon_wrap. Remove +geoc or the other options.")
    string = given_string or own
    if string is None:
        return
    given = {}
    for token in re.sub(r"\s*=\s*", "=", string).split():
        key, _, value = token.lstrip("+").partition("=")
        if key in _PROJ_ANGLES:
            given.setdefault(key, (value, _proj_angle(key, value)))
    params = _projection_parameters(srs)
    used = {key: float(params[key]) for key in _PROJ_ANGLES if key in params}
    proj = params.get("proj")
    problem = None
    for key, (value, angle) in given.items():
        if key.startswith("lat_") and key in used and abs(used[key] - angle) > 1e-9:
            problem = f"+{key}={value} becomes +{key}={used[key]:.12g}"
            break
    for method, key, added in (("lcc", "lat_1", "lat_2"), ("omerc", "gamma", "alpha")):
        if proj == method and key in given and added not in given and added in used:
            problem = f"PROJ adds +{added}={used[added]:.12g}"
    if proj == "stere" and "lat_ts" in given and abs(used.get("lat_0", 0)) != 90 and given["lat_ts"][1] != used.get("lat_0", 0):
        problem = f"PROJ ignores +lat_ts={given['lat_ts'][0]}, because +lat_0 is not a pole"
    if problem:
        raise RuntimeError(f"PROJ would use another projection than this PROJ string (+proj={proj}): {problem}. "
                           "Correct the string, for example with consistent signs or the missing parameter.")


def _projection_parameters(srs):
    """Return the projection that PROJ really uses, as the parameters of a PROJ string.

    PROJ accepts many method names and identifiers and rounds angles, so its own result is the reference.
    Angles are in decimal degrees.
    """
    wkt = export_wkt2_2019(srs)
    nodes = _projected_crs_node(wkt)
    if nodes is None:
        return {}
    # The datum does not matter here. An unknown one keeps GDAL from looking for grid files online.
    embedded = _own_proj_string(srs)
    if embedded is None:
        definition = ('PROJCRS["x",BASEGEOGCRS["x",DATUM["x",ELLIPSOID["x",6378137,298.257223563]]],'
                      f'{wkt[nodes[1]]},CS[Cartesian,2],AXIS["x",east],AXIS["y",north],LENGTHUNIT["metre",1]]')
    else:
        other = (r"datum|ellps|[abfR]|rf|es|towgs84|nadgrids|geoidgrids|geoid_crs|pm|over|lon_wrap|title|R_\w+|"
                 r"units|vunits|to_meter|vto_meter|type|no_defs|wktext")
        tokens = [token.lstrip("+") for token in re.sub(r"\s*=\s*", "=", embedded).split()]
        definition = " ".join("+" + token for token in tokens if not re.fullmatch(rf"(?:{other})(?:=.*)?", token))
        definition += " +ellps=WGS84 +type=crs"
    crs = osr.SpatialReference()
    try:
        with gdal.quiet_errors():
            crs.SetFromUserInput(definition)
            text = crs.ExportToProj4()
    except RuntimeError:
        return {}
    params = {}
    for token in text.split():
        key, _, value = token.lstrip("+").partition("=")
        if key not in params:
            params[key] = f"{_proj_angle(key, value):.15g}" if key in _PROJ_ANGLES else value
    return params


def _degrees_per_unit(radians: float) -> float:
    scale = math.degrees(radians)
    if not math.isfinite(scale) or scale <= 0:
        raise RuntimeError("Invalid WKT ANGLEUNIT conversion factor.")
    # WKT rounds the radians-per-unit factors for degrees and grads.
    for exact in (1.0, 0.9):
        if math.isclose(scale, exact, rel_tol=1e-14):
            return exact
    return scale


def _replace_wkt_parameter_value(wkt: str, param_names, new_value: float):
    for match in _WKT_ANGLE.finditer(wkt):
        name, _, radians = match.groups()
        if name in param_names:
            value = new_value / _degrees_per_unit(float(radians))
            start, end = match.span(2)
            return wkt[:start] + f"{value:.15g}" + wkt[end:], name
    return wkt, None


def _remove_own_ids(wkt: str) -> str:
    """Remove the identifiers of the outermost CRS, not those of its parts."""
    unquoted = _mask_wkt_text(wkt)
    for match in reversed(list(re.finditer(r",\s*ID\[(?:[^\[\]]|\[[^\[\]]*\])*\]", unquoted))):
        before = unquoted[:match.start()]
        if before.count("[") - before.count("]") == 1:
            wkt = wkt[:match.start()] + wkt[match.end():]
    return wkt


def _flip_pole_axes(wkt: str) -> str:
    """Point the axes of a polar projection away from the other pole.

    The axis along the central meridian moves to the opposite meridian, and the other one stays.
    """
    center = next((float(value) * _degrees_per_unit(float(radians)) for name, value, radians in _WKT_ANGLE.findall(wkt)
                   if name.startswith("Longitude of ")), 0.)

    def flip(match):
        direction, value, unit, radians = match.groups()
        scale = _degrees_per_unit(float(radians))
        meridian = float(value) * scale
        if abs((meridian - center + 90) % 180 - 90) < 45:
            meridian += 180
        meridian = 180 - (180 - meridian) % 360
        return f'{"south" if direction == "north" else "north"},MERIDIAN[{meridian / scale:.15g},{unit}{radians}'

    return re.sub(r'\b(north|south),\s*MERIDIAN\[([-+0-9.eE]+),\s*(ANGLEUNIT\["[^"]+",)\s*([-+0-9.eE]+)', flip, wkt)


def _customize_wkt(wkt: str, flipped: bool) -> str:
    """Remove what identifies or describes the registered CRS before a latitude changed.

    Other software can prefer the identifier or the name to the parameters. The base CRS keeps its own.
    """
    node, conversion = _projected_crs_node(wkt)
    text = wkt[node]
    method = re.search(r'METHOD\["((?:[^"]|"")*)"', wkt[conversion])[1]
    text = re.sub(rf'^PROJCRS\[{_WKT_TEXT}', lambda m: f'PROJCRS["Custom {method}"', text)
    text = re.sub(rf'\bCONVERSION\[{_WKT_TEXT}', 'CONVERSION["Custom"', text, count=1)
    nested = rf'(?:[^\]\["]|{_WKT_TEXT})'
    text = re.sub(rf',\s*USAGE\[(?:{nested}|\[{nested}*\])*\]', "", text)
    if flipped:
        text = _flip_pole_axes(text)
    wkt = wkt[:node.start] + _remove_own_ids(text) + wkt[node.stop:]
    wkt = re.sub(rf'^COMPOUNDCRS\[{_WKT_TEXT}', 'COMPOUNDCRS["Custom"', wkt)
    return _remove_own_ids(wkt)


def _check_projection(srs, original=None):
    """Reject a projection that PROJ silently collapses, misplaces or reads differently.

    original is the CRS before the latitude overrides, if any.
    """
    wkt = export_wkt2_2019(srs)
    nodes = _projected_crs_node(wkt)
    if nodes is None:
        return
    method = re.search(r'METHOD\["((?:[^"]|"")*)"((?:,\s*ID\[[^]]*\])*)', wkt[nodes[1]])
    _check_method_identifier(wkt, method)
    params = _projection_parameters(srs)
    origin = _projection_latitudes(wkt)[0]
    if "proj" not in params:
        # PROJ has no Mercator (variant A) with another origin than the equator.
        if original and _projection_parameters(original).get("proj") == "merc":
            raise RuntimeError(f"PROJ cannot use the latitude of origin {origin:.12g} in this Mercator CRS. "
                               "Allowed: --lat-orig = 0.")
        return
    proj = params["proj"]

    def latitude(key, default=0.):
        return float(params.get(key, default))

    origin_key = "lat_1" if proj in ("bonne", "loxim") else "lat_0"
    lo = latitude(origin_key)
    sp = latitude("lat_1" if proj in ("lcc", "aea", "eqdc") else "lat_ts")
    sp2 = latitude("lat_2", sp)
    lat_orig, lat_sp, lat_sp2 = (("--lat-orig", "--lat-sp", "--lat-sp2") if original else
                                 ("+" + origin_key,
                                  "+lat_1" if proj in ("lcc", "aea", "eqdc") else "+lat_ts", "+lat_2"))
    # PROJ treats latitudes closer than 1e-10 radians as equal.
    tolerance = math.degrees(1e-10)
    pole = 90 - tolerance
    rules = []
    if original and (re.sub("[^a-z]", "", method[1].lower()) == "polarstereographicvarianta"
                     or re.search(r'"EPSG",\s*0*9810\b', method[2])):
        # Not a limit that PROJ rounds to, but the only two values. 1e-12 covers other angle units.
        rules.append((abs(abs(origin) - 90) < 1e-12, f"{lat_orig} = -90 or 90"))
    if proj in ("eqc", "cea", "merc", "wag3"):
        rules.append((abs(sp) < pole, f"-90 < {lat_sp} < 90"))
    elif proj == "stere" and original and "lat_ts" in params:
        # The sign of the standard parallel selects the pole.
        rules.append((sp < 0, f"-90 <= {lat_sp} < 0") if _projection_latitudes(export_wkt2_2019(original))[1] < 0
                     else (sp > 0, f"0 < {lat_sp} <= 90"))
    elif proj in ("omerc", "somerc", "col_urban"):
        rules.append((abs(lo) < pole, f"-90 < {lat_orig} < 90"))
    elif proj in ("murd2", "pconic"):
        low, high = _conic_latitude_limits(params)[:2]
        rules.append((lo > low + tolerance, f"{low:.12g} < {lat_orig}") if low > -90 else
                     (lo < high - tolerance, f"{lat_orig} < {high:.12g}"))
    elif proj in ("krovak", "mod_krovak"):
        rules.append((lo > -pole, f"-90 < {lat_orig} <= 90"))
    elif proj == "labrd":
        rules.append((tolerance < abs(lo) < pole, f"-90 < {lat_orig} < 90, except 0"))
    elif proj == "bonne":
        rules.append((abs(lo) > tolerance, f"-90 <= {lat_orig} <= 90, except 0"))
    elif proj == "lcc" and "lat_2" not in params and sp == lo:
        rules.append((tolerance < abs(lo) < pole, f"-90 < {lat_orig} < 90, except 0"))
    elif proj in ("lcc", "aea", "eqdc"):
        if proj == "lcc":
            rules.append((max(abs(sp), abs(sp2)) < pole, f"-90 < {lat_sp}, {lat_sp2} < 90"))
        rules.append((abs(sp + sp2) >= tolerance, f"{lat_sp} and {lat_sp2} that are not opposite (such as -30 and 30)"))
        if proj == "lcc":
            # The pole opposite the cone is infinitely far away.
            rules.append((lo > -pole, f"-90 < {lat_orig} <= 90") if sp + sp2 > 0
                         else (lo < pole, f"-90 <= {lat_orig} < 90"))
    for valid, allowed in rules:
        if not valid:
            used = [f"{name}={value:.12g}" for name, value, known in (
                (lat_orig, lo, True), (lat_sp, sp, proj in ("eqc", "cea", "merc", "wag3", "stere", "lcc", "aea", "eqdc")),
                (lat_sp2, sp2, proj in ("lcc", "aea", "eqdc") and "lat_2" in params))
                    if known]
            raise RuntimeError(f"This CRS (+proj={proj} in PROJ) cannot use these latitudes: {', '.join(used)}. "
                               f"Allowed: {allowed}." + ("" if original else " Correct the CRS definition."))
    # Some projections have a fixed origin. PROJ does not report another value.
    if origin is None or _own_proj_string(srs) is not None:
        origin = lo
    fixed = _projection_latitudes(export_wkt2_2019(original))[0] if original else -41 if proj == "nzmg" else 0
    if fixed is not None and abs(origin - fixed) > tolerance and _ignores_origin(params, origin_key):
        raise RuntimeError(f"PROJ ignores the latitude of origin {origin:.12g} in this CRS (+proj={proj} in PROJ). "
                           f"Allowed: {lat_orig} = {fixed:.12g}." + ("" if original else " Correct the CRS definition."))


def _conic_latitude_limits(params):
    """Return the lowest and highest latitude of these conics and the latitude of the cone apex.

    Their radius contains tan(latitude - central parallel), so it is infinite 90 degrees away
    and continues on the opposite side of the map. PROJ does not report this.
    """
    first = float(params["lat_1"])
    second = float(params["lat_2"]) if params["proj"] != "ccon" else first
    center = (first + second) / 2
    apex = math.copysign(90, center)
    if params["proj"] == "murd2":
        # The radius is zero before the pole.
        ratio = math.sqrt(math.cos(math.radians((second - first) / 2)))
        apex = center + math.degrees(math.atan(ratio / math.tan(math.radians(center))))
    return max(-90, center - 90), min(90, center + 90), apex


def _check_grid_latitudes(srs, south, north):
    """Reject grid lines that PROJ would silently place far away or on the opposite side."""
    params = _projection_parameters(srs)
    if params.get("proj") not in ("murd2", "pconic", "ccon"):
        return
    low, high, apex = _conic_latitude_limits(params)
    tolerance = math.degrees(1e-10)  # PROJ treats closer latitudes as equal.
    if apex > 0:
        valid = south > low + tolerance and north <= apex + tolerance
        usable = f"{low:.12g} < latitude <= {math.floor(apex * 1e4) / 1e4:.12g}"
    else:
        valid = south >= apex - tolerance and north < high - tolerance
        usable = f"{math.ceil(apex * 1e4) / 1e4:.12g} <= latitude < {high:.12g}"
    if not valid:
        raise RuntimeError(
            f"The grid from latitude {south:.12g} to {north:.12g} is outside the usable latitudes of "
            f"+proj={params['proj']}: {usable}. PROJ would place lines far away or on the opposite side of the map "
            "without an error, so -skipf and -p cannot skip them. Restrict the latitudes with -e. "
            "With --raster or --vector, a smaller -g can also help.")


def _ignored_by_qgis(srs):
    """List what QGIS can ignore because it takes the CRS for a registered one.

    QGIS compares the WKT parameters only. It does not see options that WKT keeps as a PROJ
    string, and it also accepts another prime meridian.
    """
    if _projected_crs_node(export_wkt2_2019(srs)) is None:
        return []
    tokens = re.sub(r"\s*=\s*", "=", _own_proj_string(srs) or "").split()
    found = ["+" + token.lstrip("+") for token in tokens if re.fullmatch(r"\+*(?:R_\w+(?:=.*)?|over)", token)]
    if (srs.GetAuthorityCode("PROJCS") is None and srs.GetAuthorityCode("GEOGCS") is None
            and float(srs.GetAttrValue("PRIMEM", 1) or 0) != 0):
        found.append("+pm")
    return found


def _warn_about_qgis(srs):
    ignored = _ignored_by_qgis(srs)
    if not ignored:
        return
    advice = []
    if any(option.startswith("+R_") for option in ignored):
        advice.append("If a fixed radius suits your data, use +R=<metres> instead of the sphere option.")
    if "+over" in ignored:
        advice.append("Without longitudes beyond 180 degrees from the central meridian, +over is not needed.")
    if "+pm" in ignored:
        advice.append("If one exists, use a CRS code with this prime meridian.")
    _emit(f"WARNING: QGIS can mistake this CRS for a registered one, such as EPSG:4087, and ignore {' '.join(ignored)}. "
          "It then shows the grid in the wrong place, kilometres or even a whole map width away. The saved CRS is "
          f"correct. Check that QGIS does not show a registered code as the layer CRS. {' '.join(advice)}",
          file=sys.stderr, flush=True)


def _check_transformation(geographic, srs, extent=None):
    """Try the projection, because PROJ rejects some definitions only when it converts.

    Some projections show only a small area, so the centre and the requested extent are tried too.
    """
    params = _projection_parameters(srs)
    lon = float(params.get("lon_0", params.get("lonc", _get_projection_center_lat_lon(srs)[1] or 0)))
    points = [(lon + 5, lat) for lat in range(-80, 81, 20)] + [(lon, float(params.get("lat_0", 0)))]
    if extent is not None:
        west, south, east, north = extent
        points += [(x, y) for x in np.linspace(west, east, 5) for y in np.linspace(south, north, 5)]
    points = np.array(points, dtype=float)
    try:
        xy = _raster_xy(osr.CoordinateTransformation(geographic, srs), points)
        problem = None if np.isfinite(xy).all(axis=1).any() else "no usable operation"
    except RuntimeError as error:
        problem = error
    if problem:
        raise RuntimeError("PROJ cannot convert to this CRS. Check its projection and parameters, including "
                           f"--lat-orig/--lat-sp/--lat-sp2. PROJ reported: {problem}")


def _check_method_identifier(wkt, method):
    """Reject a METHOD whose name and EPSG identifier mean different projections. PROJ would pick one silently."""
    if not re.search(r'ID\["EPSG"', method[2]):
        return
    found = []
    for text in (f'METHOD["{method[1]}"', f'METHOD["x"{method[2]}'):
        other = osr.SpatialReference()
        try:
            other.ImportFromWkt(wkt.replace(method[0], text, 1))
        except RuntimeError:
            return
        found.append(_projection_parameters(other).get("proj"))
    if None not in found and found[0] != found[1]:
        raise RuntimeError(f'The METHOD of this CRS is contradictory: the name "{method[1]}" and its EPSG identifier mean '
                           f"different projections (+proj={found[0]} and +proj={found[1]} in PROJ). Correct the definition.")


def _ignores_origin(params, key):
    """Tell whether PROJ gives the same coordinates for another latitude of origin."""
    if key not in params:
        return True
    lon = float(params.get("lonc", params.get("lon_0", 0))) + 5
    points = [(lon, lat) for lat in range(-80, 81, 20)]
    geographic = osr.SpatialReference()
    geographic.SetFromUserInput("+proj=longlat +ellps=WGS84 +type=crs")
    geographic.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    origin = float(params[key])
    results = []
    for value in (origin, origin - 1 if origin > 0 else origin + 1):
        srs = osr.SpatialReference()
        try:
            srs.SetFromUserInput(" ".join(f"+{k}={v}" if v else f"+{k}" for k, v in {**params, key: value}.items()))
            srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            results.append(_raster_xy(osr.CoordinateTransformation(geographic, srs), np.array(points, dtype=float)))
        except RuntimeError:
            return False
    valid = np.isfinite(results).all(axis=(0, 2))
    return bool(valid.any() and (np.abs(results[0][valid] - results[1][valid]) < 1e-3).all())


def _projection_latitudes(wkt):
    """The latitudes in degrees that --lat-orig, --lat-sp and --lat-sp2 change, or None."""
    angles = [(name, float(v) * _degrees_per_unit(float(radians))) for name, v, radians in _WKT_ANGLE.findall(wkt)]
    return [next((angle for name, angle in angles if name in names), None) for names in _LATITUDE_PARAMETERS.values()]


def _override_projection_latitude_parameters(srs, lat_orig=None, lat_sp=None, lat_sp2=None):
    if lat_orig is None and lat_sp is None and lat_sp2 is None:
        return srs, {}

    wkt = export_wkt2_2019(srs)
    # PROJ reads this remark instead of the WKT parameters, so changing them has no effect.
    embedded = _own_proj_string(srs)
    if embedded is not None:
        raise RuntimeError("--lat-orig/--lat-sp/--lat-sp2 have no effect on this CRS, because PROJ uses the "
                           f"PROJ string stored in it: {embedded}\n"
                           "Pass that string to -srs with the latitude you need, and remove these options.")

    requested = dict(zip(_LATITUDE_PARAMETERS, (lat_orig, lat_sp, lat_sp2)))
    original = _projection_latitudes(wkt)
    applied = {}
    for key, value in requested.items():
        if value is None:
            continue
        wkt, name = _replace_wkt_parameter_value(wkt, _LATITUDE_PARAMETERS[key], value)
        if name is None:
            available = _list_wkt_parameter_names(wkt)
            raise RuntimeError(
                f"Requested --{key.replace('_', '-')} override, but the target CRS does not expose a compatible parameter. "
                f"Available WKT parameter names: {', '.join(available) if available else 'none'}"
            )
        applied[key] = name
    # PROJ would use 0 degrees for a latitude that the definition lacks.
    if _projection_parameters(srs).get("proj") in ("lcc", "aea", "eqdc") and original[1:] != [None, None]:
        names = ("Latitude of false origin", "Latitude of 1st standard parallel", "Latitude of 2nd standard parallel")
        missing = [name for name, value in zip(names, original) if value is None]
        if missing:
            raise RuntimeError(f"The CRS definition lacks {' and '.join(missing)}. Add it before using "
                               "--lat-orig/--lat-sp/--lat-sp2.")

    # GDAL replaces a definition that keeps the name or identifier of a registered CRS.
    flipped = lat_orig is not None and abs(original[0]) == 90 and lat_orig == -original[0]
    srs_new = osr.SpatialReference()
    srs_new.ImportFromWkt(_customize_wkt(wkt, flipped))
    srs_new.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    saved = export_wkt2_2019(srs_new)
    for key, value in requested.items():
        if value is None:
            continue
        values = [float(v) * _degrees_per_unit(float(radians))
                  for name, v, radians in _WKT_ANGLE.findall(saved) if name in _LATITUDE_PARAMETERS[key]]
        if len(values) != 1 or not math.isclose(values[0], value, rel_tol=1e-14):
            raise RuntimeError(f"Could not verify a unique --{key.replace('_', '-')} value of {value} in the CRS.")
    _check_projection(srs_new, srs)
    return srs_new, applied


def _srs_id_label(srs: osr.SpatialReference) -> str:
    auth_name = srs.GetAuthorityName(None)
    auth_code = srs.GetAuthorityCode(None)
    if auth_name and auth_code:
        return f"{auth_name}:{auth_code}"

    try:
        name = srs.GetName()
    except Exception:
        name = None

    return name or "custom CRS"

def _get_projection_center_lat_lon(srs: osr.SpatialReference):
    """
    Return (center_lat, center_lon) from common projection parameters, if available.
    """
    lat_keys = [
        "latitude_of_false_origin",
        "latitude_of_origin",
        "latitude_of_center",
        "latitude_of_natural_origin",
    ]
    lon_keys = [
        "longitude_of_false_origin",
        "central_meridian",
        "longitude_of_center",
        "longitude_of_origin",
        "longitude_of_natural_origin",
    ]

    # GDAL's WKT1 parameter accessors use the base CRS angular unit.
    scale = _degrees_per_unit(srs.GetAngularUnits())
    _SENTINEL = float('inf')
    center_lat = None
    center_lon = None

    for key in lat_keys:
        val = srs.GetProjParm(key, _SENTINEL)
        if val != _SENTINEL:
            center_lat = float(val) * scale
            break

    for key in lon_keys:
        val = srs.GetProjParm(key, _SENTINEL)
        if val != _SENTINEL:
            center_lon = float(val) * scale
            break

    # GDAL exposes the polar standard parallel as latitude_of_origin.
    if srs.GetAttrValue("PROJECTION") == "Polar_Stereographic" and center_lat:
        center_lat = math.copysign(90., center_lat)
    return center_lat, center_lon

def _transform_point_safe(ct, x, y):
    """
    Safely transform a single point. Returns (X, Y) in target CRS or None.
    Rejects NaN/Inf coordinates.
    """
    try:
        out = ct.TransformPoint(float(x), float(y))
        X = float(out[0])
        Y = float(out[1])
        if not (np.isfinite(X) and np.isfinite(Y)):
            return None
        return X, Y
    except Exception:
        return None


def _collapsed_target_point(sample_coords, ct, tol=1e-8, min_ok_points=1):
    """
    Check whether a sampled source line collapses to a single point in the target CRS.

    Returns
    -------
    (is_collapsed, target_point)
        is_collapsed : bool
        target_point : (X, Y) in target CRS, or None
    """
    pts = []
    for x, y in sample_coords:
        xy = _transform_point_safe(ct, x, y)
        if xy is not None:
            pts.append(xy)

    if len(pts) < min_ok_points:
        return False, None

    if len(pts) == 1:
        return True, pts[0]

    x0, y0 = pts[0]
    max_dist = 0.0
    for x, y in pts[1:]:
        d = ((x - x0) ** 2 + (y - y0) ** 2) ** 0.5
        if d > max_dist:
            max_dist = d

    if max_dist <= tol:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        X = sum(xs) / len(xs)
        Y = sum(ys) / len(ys)
        if np.isfinite(X) and np.isfinite(Y):
            return True, (X, Y)

    return False, None

def _sph_to_cart_batch(lat_deg, lon_deg):
    lat = np.deg2rad(lat_deg)
    lon = np.deg2rad(lon_deg)

    x = np.cos(lat) * np.cos(lon)
    y = np.cos(lat) * np.sin(lon)
    z = np.sin(lat)

    v = np.column_stack([x, y, z]).astype(np.float64)
    n = np.linalg.norm(v, axis=1)
    return v / n[:, None]


def _load_mesh(path):
    try:
        import trimesh
    except ImportError as exc:
        raise RuntimeError("PLY output requires the 'trimesh' Python package.") from exc

    mesh = trimesh.load(path, force="mesh", process=False)
    if not isinstance(mesh, trimesh.Trimesh):
        raise TypeError("Input mesh could not be loaded as a single Trimesh.")
    mesh.remove_unreferenced_vertices()
    mesh.process(validate=False)
    return mesh


def _get_mesh_intersector(mesh, requested):
    if requested == "rust":
        return None, "rust"
    if requested != "trimesh":
        try:
            from trimesh.ray.ray_pyembree import RayMeshIntersector
            _emit("[INFO] Using Embree ray intersector: trimesh.ray.ray_pyembree")
            return RayMeshIntersector(mesh), "embree"
        except Exception as exc:
            if requested == "embree":
                raise RuntimeError("Requested Embree intersector is unavailable") from exc
            rust_error = None
            bundled = bundled_rust_binary()
            if bundled.is_file():
                try:
                    backend = probe_rust_backend(bundled)
                except RuntimeError as rust_exc:
                    rust_error = f"Bundled Rust intersector is unavailable: {rust_exc}"
                else:
                    _emit("[INFO] Embree is unavailable. Using the bundled Rust ray intersector.")
                    return backend, "rust"
            _emit("[WARN] Embree intersector is not available.")
            _emit(f"[WARN] Embree initialization failed: {exc}")
            if rust_error is not None:
                _emit(f"[WARN] {rust_error}")
            try:
                import rtree  # noqa: F401
            except ImportError as rtree_exc:
                rust_message = rust_error or "If the Rust backend is installed, select it with '--ray-engine rust'."
                raise RuntimeError(
                    "Embree is unavailable and the default trimesh ray intersector requires 'rtree'. "
                    "For PLY shape-model jobs, install the Embree fast path with 'pip install embreex' "
                    "or, on Linux/WSL/macOS conda environments, 'conda install -c conda-forge pyembree'. "
                    f"{rust_message.rstrip('.')}. "
                    "Use 'conda install -c conda-forge rtree' only for small fallback jobs."
                ) from rtree_exc
            _emit("[WARN] Falling back to the trimesh/rtree ray intersector. This can be slow and memory-heavy.")

    from trimesh.ray.ray_triangle import RayMeshIntersector
    return RayMeshIntersector(mesh), "trimesh"


def _estimate_radius_from_origin(mesh, origin):
    vertices = np.asarray(mesh.vertices, dtype=np.float64)
    r = np.linalg.norm(vertices - origin[None, :], axis=1)
    return float(np.max(r))


def _raycast_surface_points(
    intersector,
    directions,
    origin_xyz,
    far_distance,
    offset_distance=0.0,
    batch_size=200000,
):
    n = len(directions)
    points = np.full((n, 3), np.nan, dtype=np.float64)
    hit_mask = np.zeros(n, dtype=bool)

    for start in range(0, n, batch_size):
        end = min(start + batch_size, n)

        d = directions[start:end]
        ray_origins = origin_xyz[None, :] + d * far_distance
        ray_dirs = -d

        locations, index_ray, index_tri = intersector.intersects_location(
            ray_origins=ray_origins,
            ray_directions=ray_dirs,
            multiple_hits=False,
        )

        if len(locations) == 0:
            continue

        global_indices = start + index_ray

        if offset_distance != 0.0:
            locations = locations + directions[global_indices] * offset_distance

        points[global_indices] = locations
        hit_mask[global_indices] = True

    return points, hit_mask


def _make_ply_latitude_specs(grid_step, sample_step, lat_min, lat_max, lon_min, lon_max):
    lat_values = np.arange(lat_min, lat_max + 1e-12, grid_step, dtype=float)
    full_lon_span = abs((lon_max - lon_min) - 360.0) < 1e-9
    if full_lon_span:
        lon_values = np.arange(lon_min, lon_max, sample_step, dtype=float)
    else:
        lon_values = np.arange(lon_min, lon_max + 1e-12, sample_step, dtype=float)

    specs = []
    for lat in lat_values:
        specs.append({
            "kind": "lat",
            "value": float(lat),
            "lat": np.full_like(lon_values, lat, dtype=np.float64),
            "lon": lon_values.copy(),
            "wrap": full_lon_span,
        })

    return specs


def _make_ply_longitude_specs(grid_step, sample_step, lon_min, lon_max, lat_min, lat_max, drop_duplicate_endpoint):
    lon_values = np.arange(lon_min, lon_max + 1e-12, grid_step, dtype=float)
    if drop_duplicate_endpoint and abs((lon_max - lon_min) - 360.0) < 1e-9 and lon_values.size > 1:
        if abs(lon_values[0] - lon_min) < 1e-9 and abs(lon_values[-1] - lon_max) < 1e-9:
            lon_values = lon_values[:-1]

    lat_values = np.arange(lat_min, lat_max + 1e-12, sample_step, dtype=float)

    specs = []
    for lon in lon_values:
        specs.append({
            "kind": "lon",
            "value": float(lon),
            "lat": lat_values.copy(),
            "lon": np.full_like(lat_values, lon, dtype=np.float64),
            "wrap": False,
        })

    return specs


def _build_all_ply_rays(line_specs):
    all_lat = []
    all_lon = []
    ranges = []

    cursor = 0
    for spec in line_specs:
        lat = spec["lat"]
        lon = spec["lon"]
        n = len(lat)

        if n == 0:
            continue

        all_lat.append(lat)
        all_lon.append(lon)
        ranges.append((cursor, cursor + n))
        cursor += n

    if not all_lat:
        return np.empty((0, 3), dtype=np.float64), ranges

    all_lat = np.concatenate(all_lat)
    all_lon = np.concatenate(all_lon)
    directions = _sph_to_cart_batch(all_lat, all_lon)

    return directions, ranges


def _build_ply_polyline_indices(hit_mask, ranges, line_specs):
    polylines = []

    for (start, end), spec in zip(ranges, line_specs):
        valid = hit_mask[start:end]
        boundaries = np.flatnonzero(np.diff(valid, prepend=False, append=False))
        for first, last in boundaries.reshape(-1, 2):
            if last - first >= 2:
                line = np.arange(start + first, start + last)
                if spec["wrap"] and first == 0 and last == len(valid):
                    line = np.append(line, start)
                polylines.append(line)

    return polylines


def _build_ply_vertices_and_edges(points, hit_mask, ranges, line_specs):
    valid_global = np.where(hit_mask)[0]
    vertices = points[valid_global]

    vertex_index = np.full(len(points), -1, dtype=np.int64)
    vertex_index[valid_global] = np.arange(len(valid_global), dtype=np.int64)

    polylines_global = _build_ply_polyline_indices(hit_mask, ranges, line_specs)
    edge_parts = []
    for line in polylines_global:
        indices = vertex_index[line]
        edge_parts.append(np.column_stack((indices[:-1], indices[1:])))
    edges = np.concatenate(edge_parts) if edge_parts else np.empty((0, 2), dtype=np.int64)
    return vertices, edges, polylines_global


def _make_tube_mesh_from_polylines(points, polylines_global, radius, segments=8):
    tube_vertices = []
    tube_faces = []

    start_index = 0
    angles = np.linspace(0.0, 2.0 * np.pi, segments, endpoint=False)
    cosines = np.cos(angles)[None, :, None]
    sines = np.sin(angles)[None, :, None]
    ring_indices = np.arange(segments, dtype=np.int64)
    next_indices = np.roll(ring_indices, -1)

    def normalize(v):
        n = np.linalg.norm(v)
        if n == 0:
            return v
        return v / n

    for line in polylines_global:
        pts = points[np.asarray(line, dtype=np.int64)]

        valid = np.all(np.isfinite(pts), axis=1)
        pts = pts[valid]
        if len(pts) < 2:
            continue

        closed = np.linalg.norm(pts[0] - pts[-1]) < radius * 1e-3
        if closed:
            pts_work = pts[:-1]
        else:
            pts_work = pts

        if len(pts_work) < 2:
            continue

        n_pts = len(pts_work)

        tangents = np.zeros_like(pts_work)
        for i in range(n_pts):
            if i == 0:
                tangents[i] = normalize(pts_work[1] - pts_work[0])
            elif i == n_pts - 1:
                tangents[i] = normalize(pts_work[-1] - pts_work[-2])
            else:
                tangents[i] = normalize(pts_work[i + 1] - pts_work[i - 1])

        t0 = tangents[0]
        ref = np.array([0.0, 0.0, 1.0])
        if abs(np.dot(t0, ref)) > 0.9:
            ref = np.array([0.0, 1.0, 0.0])

        n0 = normalize(np.cross(t0, ref))
        normals = np.zeros_like(pts_work)
        normals[0] = n0
        # Each transported normal depends on the preceding one.

        for i in range(1, n_pts):
            t = tangents[i]

            nvec = normals[i - 1] - np.dot(normals[i - 1], t) * t
            if np.linalg.norm(nvec) < 1e-12:
                ref = np.array([0.0, 0.0, 1.0])
                if abs(np.dot(t, ref)) > 0.9:
                    ref = np.array([0.0, 1.0, 0.0])
                nvec = np.cross(t, ref)

            normals[i] = normalize(nvec)

        binormals = np.cross(tangents, normals)
        lengths = np.linalg.norm(binormals, axis=1, keepdims=True)
        np.divide(binormals, lengths, out=binormals, where=lengths != 0)
        rings = pts_work[:, None] + radius * (
            cosines * normals[:, None] + sines * binormals[:, None]
        )
        tube_vertices.append(rings.reshape(-1, 3))

        pair_count = n_pts if closed else n_pts - 1
        pairs = np.arange(pair_count, dtype=np.int64)
        current = start_index + segments * pairs[:, None]
        following = start_index + segments * ((pairs + 1) % n_pts)[:, None]
        a, b = current + ring_indices, current + next_indices
        c, d = following + next_indices, following + ring_indices
        tube_faces.append(np.stack((a, b, c, a, c, d), axis=-1).reshape(-1, 3))

        end_index = start_index + n_pts * segments
        if not closed:
            last_ring = end_index - segments
            tube_vertices.append(pts_work[[0, -1]])
            tube_faces.append(np.column_stack((
                np.full(segments, end_index), start_index + next_indices, start_index + ring_indices,
                np.full(segments, end_index + 1), last_ring + ring_indices, last_ring + next_indices,
            )).reshape(-1, 3))
            end_index += 2
        start_index = end_index

    if not tube_vertices:
        return np.empty((0, 3), dtype=np.float64), np.empty((0, 3), dtype=np.int64)
    return np.concatenate(tube_vertices), np.concatenate(tube_faces)


def _write_ply_rows(stream, rows, row_format):
    # Convert bounded batches to Python numbers before formatting ASCII.
    for start in range(0, len(rows), 65536):
        batch = rows[start:start + 65536].tolist()
        stream.write("".join(row_format % tuple(row) for row in batch))


def _write_ply_edges(path, vertices, edges, color, metadata=None, *, analytic=False):
    r, g, b = color

    with open(path, "w", encoding="utf-8") as f:
        f.write("ply\n")
        f.write("format ascii 1.0\n")
        for key, value in (metadata or {}).items():
            f.write(f"comment mkgraticule {key}={json.dumps(value, ensure_ascii=True)}\n")
        f.write("comment analytic ellipsoid graticule\n" if analytic else "comment fitted latitude-longitude grid generated by ray intersection\n")
        f.write(f"element vertex {len(vertices)}\n")
        f.write("property float x\n")
        f.write("property float y\n")
        f.write("property float z\n")
        f.write(f"element edge {len(edges)}\n")
        f.write("property int vertex1\n")
        f.write("property int vertex2\n")
        f.write("property uchar red\n")
        f.write("property uchar green\n")
        f.write("property uchar blue\n")
        f.write("end_header\n")

        _write_ply_rows(f, vertices, "%.9f %.9f %.9f\n")
        _write_ply_rows(f, edges, f"%d %d {r} {g} {b}\n")


def _write_ply_mesh(path, vertices, faces, color, metadata=None, *, analytic=False):
    r, g, b = color

    with open(path, "w", encoding="utf-8") as f:
        f.write("ply\n")
        f.write("format ascii 1.0\n")
        for key, value in (metadata or {}).items():
            f.write(f"comment mkgraticule {key}={json.dumps(value, ensure_ascii=True)}\n")
        f.write("comment analytic ellipsoid graticule\n" if analytic else "comment fitted latitude-longitude tube mesh generated by ray intersection\n")
        f.write(f"element vertex {len(vertices)}\n")
        f.write("property float x\n")
        f.write("property float y\n")
        f.write("property float z\n")
        f.write("property uchar red\n")
        f.write("property uchar green\n")
        f.write("property uchar blue\n")
        f.write(f"element face {len(faces)}\n")
        f.write("property list uchar int vertex_indices\n")
        f.write("end_header\n")

        _write_ply_rows(f, vertices, f"%.9f %.9f %.9f {r} {g} {b}\n")
        _write_ply_rows(f, faces, "3 %d %d %d\n")


def _guard_slow_ply_raycast(engine_name, args, mesh, sample_count):
    if engine_name != "trimesh" or args.allow_slow_raycast:
        return

    ray_face_product = int(sample_count) * int(len(mesh.faces))
    max_default_ray_face_product = 50_000_000
    if ray_face_product <= max_default_ray_face_product:
        return

    raise RuntimeError(
        "This PLY job is too large for the trimesh/rtree ray intersector.\n"
        f"Samples: {sample_count}, mesh faces: {len(mesh.faces)}, samples*faces: {ray_face_product:,}.\n"
        "The fallback can allocate very large candidate arrays on irregular shape models.\n"
        "Install Embree acceleration with 'pip install embreex' or, on Linux/WSL/macOS conda environments, "
        "'conda install -c conda-forge pyembree'.\n"
        "If the Rust backend is installed, retry with --ray-engine rust.\n"
        "Alternatively reduce sampling density with -r, or pass --ray-slow to allow trimesh."
    )


def _write_fitted_latlon_ply(args, outfile):

    t0 = time.perf_counter()

    xstep, ystep = args.grid
    xres, yres = args.res
    ulx, uly, lrx, lry = args.extent

    lon_min = min(ulx, lrx)
    lon_max = max(ulx, lrx)
    lat_min = min(lry, uly)
    lat_max = max(lry, uly)

    origin = np.asarray(args.origin, dtype=np.float64)
    mesh = None
    if args.axes is None:
        _emit(f"[INFO] Loading mesh: {args.input_mesh}")
        mesh = _load_mesh(args.input_mesh)
        _emit(f"[INFO] Mesh vertices: {len(mesh.vertices)}")
        _emit(f"[INFO] Mesh faces:    {len(mesh.faces)}")
        max_radius = _estimate_radius_from_origin(mesh, origin)
        t1 = time.perf_counter()
        intersector, engine_name = _get_mesh_intersector(mesh, args.ray_engine or "auto")
        import trimesh
        if args.metadata or args.invocation == "API":
            with open(args.input_mesh, "rb") as stream:
                args.details["mesh_sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
        args.details.update(mode="mesh", mesh_vertices=len(mesh.vertices), mesh_faces=len(mesh.faces),
                            coordinate_unit="input mesh units", requested_ray_engine=args.ray_engine or "auto",
                            trimesh_version=trimesh.__version__, latitude_type="planetocentric",
                            longitude="positive-east")
    else:
        max_radius = max(args.axes)
        t1 = time.perf_counter()
        engine_name = intersector = None
    far_distance = max_radius * args.far_scale
    offset_distance = args.offset_distance + max_radius * args.offset_fraction
    args.result.ray_engine = engine_name
    t2 = time.perf_counter()

    lat_specs = _make_ply_latitude_specs(
        grid_step=ystep,
        sample_step=xres,
        lat_min=lat_min,
        lat_max=lat_max,
        lon_min=lon_min,
        lon_max=lon_max,
    )
    lon_specs = _make_ply_longitude_specs(
        grid_step=xstep,
        sample_step=yres,
        lon_min=lon_min,
        lon_max=lon_max,
        lat_min=lat_min,
        lat_max=lat_max,
        drop_duplicate_endpoint=args.no_duplicate_endpoint,
    )

    line_specs = lat_specs + lon_specs
    directions, ranges = _build_all_ply_rays(line_specs)
    if len(directions) == 0:
        raise RuntimeError("No PLY ray samples were generated.")

    _emit(f"[INFO] Latitude lines:  {len(lat_specs)}")
    _emit(f"[INFO] Longitude lines: {len(lon_specs)}")
    _emit(f"[INFO] Total samples:   {len(directions)}")
    t3 = time.perf_counter()
    if mesh is None:
        points = ellipsoid_points(directions, args.axes, args.latitude_type)
        if offset_distance:
            points += points / np.linalg.norm(points, axis=1)[:, None] * offset_distance
        points += origin
        hit_mask = np.ones(len(points), dtype=bool)
    else:
        _guard_slow_ply_raycast(engine_name, args, mesh, len(directions))
        if engine_name == "rust":
            points, hit_mask, info = rust_points(
                mesh, directions, origin, far_distance, offset_distance, args.batch_size, backend=intersector
            )
            args.details.update(info)
        else:
            points, hit_mask = _raycast_surface_points(intersector, directions, origin, far_distance,
                                                      offset_distance, args.batch_size)
        n_hit = int(np.count_nonzero(hit_mask))
        n_miss = len(hit_mask) - n_hit
        args.details.update(ray_engine=engine_name, ray_count=len(directions), ray_hits=n_hit, ray_misses=n_miss)
        _emit(f"[INFO] Ray hits:   {n_hit}")
        _emit(f"[INFO] Ray misses: {n_miss}")
    t4 = time.perf_counter()
    vertices, edges, polylines_global = _build_ply_vertices_and_edges(
        points=points,
        hit_mask=hit_mask,
        ranges=ranges,
        line_specs=line_specs,
    )

    _emit(f"[INFO] Polyline vertices: {len(vertices)}")
    _emit(f"[INFO] Polyline edges:    {len(edges)}")
    _emit(f"[INFO] Polyline parts:    {len(polylines_global)}")

    if args.tube_radius > 0.0:
        _emit(f"[INFO] Building tube mesh: radius={args.tube_radius}, segments={args.tube_segments}")
        tube_vertices, tube_faces = _make_tube_mesh_from_polylines(
            points=points,
            polylines_global=polylines_global,
            radius=args.tube_radius,
            segments=args.tube_segments,
        )

        _emit(f"[INFO] Tube vertices: {len(tube_vertices)}")
        _emit(f"[INFO] Tube faces:    {len(tube_faces)}")
        if len(tube_faces) == 0:
            raise RuntimeError("No tube faces were generated; the existing output is unchanged.")
        args.result.vertex_count = len(tube_vertices)
        args.result.face_count = len(tube_faces)
        args.details.update(vertex_count=len(tube_vertices), face_count=len(tube_faces))
        _write_ply_mesh(outfile, tube_vertices, tube_faces, args.color, _generation_metadata(args) if args.metadata else None, analytic=mesh is None)
    else:
        if len(edges) == 0:
            raise RuntimeError("No fitted edges were generated; the existing output is unchanged.")
        args.result.vertex_count = len(vertices)
        args.result.edge_count = len(edges)
        args.details.update(vertex_count=len(vertices), edge_count=len(edges))
        _write_ply_edges(outfile, vertices, edges, args.color, _generation_metadata(args) if args.metadata else None, analytic=mesh is None)

    args.result.metadata = _generation_metadata(args)
    t5 = time.perf_counter()
    args.result.timings.update(mesh_load=t1-t0, intersector=t2-t1, directions=t3-t2, surface=t4-t3, geometry_and_write=t5-t4)

    _emit("[TIME] load mesh:        %.3f s" % (t1 - t0))
    _emit("[TIME] build intersector %.3f s  (%s)" % (t2 - t1, engine_name))
    _emit("[TIME] build rays:       %.3f s" % (t3 - t2))
    _emit("[TIME] surface points:   %.3f s" % (t4 - t3))
    _emit("[TIME] build/write out:  %.3f s" % (t5 - t4))
    _emit("[TIME] total:            %.3f s" % (t5 - t0))
    if args.qview:
        return points, polylines_global

def _ensure_point_layer(ds_mem, point_layer, point_layer_name, srs_target):
    """
    Lazily create a companion point layer in the TARGET CRS.
    """
    if point_layer is not None:
        return point_layer

    point_layer = ds_mem.CreateLayer(point_layer_name, geom_type=ogr.wkbPoint, srs=srs_target)
    if point_layer is None:
        raise RuntimeError("Failed to create in-memory point layer.")

    field_defn = ogr.FieldDefn("row_no", ogr.OFTInteger)
    point_layer.CreateField(field_defn)

    field_lat = ogr.FieldDefn("lat", ogr.OFTReal)
    field_lat.SetWidth(10)
    field_lat.SetPrecision(3)
    point_layer.CreateField(field_lat)

    field_lon = ogr.FieldDefn("lon", ogr.OFTReal)
    field_lon.SetWidth(10)
    field_lon.SetPrecision(3)
    point_layer.CreateField(field_lon)
    
    point_layer.CreateField(ogr.FieldDefn("lat_90", ogr.OFTString))
    point_layer.CreateField(ogr.FieldDefn("lat_ns", ogr.OFTString))
    point_layer.CreateField(ogr.FieldDefn("lon_180", ogr.OFTString))
    point_layer.CreateField(ogr.FieldDefn("lon_ew", ogr.OFTString))
    point_layer.CreateField(ogr.FieldDefn("lon_360", ogr.OFTString))
    point_layer.CreateField(ogr.FieldDefn("lon_360e", ogr.OFTString))
    point_layer.CreateField(ogr.FieldDefn("lon_360w", ogr.OFTString))
    point_layer.CreateField(ogr.FieldDefn("point_role", ogr.OFTString))
    
    return point_layer

def _set_longitude_fields(feat, lon, west_positive, raster):
    # Keep grid generation in the raster's continuous coordinates.
    lon = float(lon)
    if raster and lon >= 360:
        lon %= 360
    elif raster and lon < -180:
        lon = (lon + 180) % 360 - 180
    east = -lon if west_positive else lon
    feat.SetField("lon", lon)
    feat.SetField("lon_180", lon_180_label(lon - 360 if raster and lon > 180 else lon))
    feat.SetField("lon_ew", lon_ew_label(east))
    feat.SetField("lon_360", lon_360_label(lon))
    feat.SetField("lon_360e", lon_360e_label(east))
    feat.SetField("lon_360w", lon_360w_label(east))


def _add_projection_center_point(
    point_layer,
    row,
    center_lat,
    center_lon,
    center_target_xy,
    west_positive=False,
    raster=False,
):
    """
    Add a projection-center label point to the companion point layer.
    The point geometry is already in target CRS.
    """
    feat = ogr.Feature(point_layer.GetLayerDefn())

    feat.SetField("row_no", int(row))

    if center_lat is None:
        feat.SetFieldNull("lat")
        feat.SetFieldNull("lat_90")
        feat.SetFieldNull("lat_ns")
    else:
        feat.SetField("lat", float(center_lat))
        feat.SetField("lat_90", lat_90_label(center_lat))
        feat.SetField("lat_ns", lat_ns_label(center_lat))

    if center_lon is None:
        feat.SetFieldNull("lon")
        feat.SetFieldNull("lon_180")
        feat.SetFieldNull("lon_ew")
        feat.SetFieldNull("lon_360")
        feat.SetFieldNull("lon_360e")
        feat.SetFieldNull("lon_360w")
    else:
        _set_longitude_fields(feat, center_lon, west_positive, raster)

    feat.SetField("point_role", "center")

    pt = ogr.Geometry(ogr.wkbPoint)
    pt.AddPoint(float(center_target_xy[0]), float(center_target_xy[1]))
    pt.FlattenTo2D()
    feat.SetGeometry(pt)

    point_layer.CreateFeature(feat)
    feat = None

_RES_FLOOR = {"degrees": 0.1, "meters": 10.0}
_SIZE_CONFIRM_BYTES = 100e6
_BYTES_PER_VERTEX = 16  # 2D double coordinates in WKB


def _count_samples(vmin, vmax, step):
    """Number of values np.arange(vmin, vmax + 1e-12, step) would yield (without allocating them)."""
    return int(np.floor((vmax + 1e-12 - vmin) / step)) + 1


def _estimate_grid(args):
    """Return (lines, vertices) the grid would contain. An upper bound; needs no CRS."""
    xstep, ystep = args.grid
    xres, yres = args.res
    ulx, uly, lrx, lry = args.extent
    xmin, xmax = min(ulx, lrx), max(ulx, lrx)
    ymin, ymax = min(lry, uly), max(lry, uly)

    if args.units == "meters" or args.reference is not None:
        n_x = max(0, int(np.floor(xmax / xstep + 1e-9)) - int(np.ceil(xmin / xstep - 1e-9)) + 1)
        n_y = max(0, int(np.floor(ymax / ystep + 1e-9)) - int(np.ceil(ymin / ystep - 1e-9)) + 1)
        per_h = int(np.ceil((xmax - xmin) / xres)) + 1
        per_v = int(np.ceil((ymax - ymin) / yres)) + 1
        if (args.units == "degrees" and args.no_duplicate_endpoint and n_x > 1
                and abs(xmax - xmin - 360) < 1e-9 and abs(xmin + (n_x - 1) * xstep - xmax) < 1e-9):
            n_x -= 1
    else:
        n_x = _count_samples(xmin, xmax, xstep)
        n_y = _count_samples(ymin, ymax, ystep)
        if (args.no_duplicate_endpoint and abs((xmax - xmin) - 360.0) < 1e-9 and n_x > 1
                and abs(xmin + (n_x - 1) * xstep - xmax) < 1e-9):
            n_x -= 1
        per_h = _count_samples(xmin, xmax, xres)
        per_v = _count_samples(ymin, ymax, yres)

    # n_y horizontal lines run along x (per_h vertices each); n_x vertical lines run along y (per_v each).
    return n_x + n_y, n_y * per_h + n_x * per_v


def _format_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000.0
    return f"{n:.1f} TB"


def _ask_yes_no(question):
    """Ask until the answer is y/yes or n/no (case-insensitive). EOF counts as no."""
    while True:
        try:
            answer = input(question).strip().lower()
        except EOFError:
            return False
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False
        _emit("Please answer 'y' (yes) or 'n' (no).")


def _confirm_output_size(args):
    """Warn and ask for confirmation when -r is below its recommended lower bound or the output is large.

    Recommended range per axis: floor <= res <= step/2, with floor = 0.1 degrees or 10 m.
    When step/2 is smaller than the floor, the floor is relaxed to step/2.
    Exits with status 1 (before anything is written) unless the user answers yes or -y is given.
    """
    unit = "m" if args.units == "meters" else "degrees"
    floor = _RES_FLOOR[args.units]
    low, high = [], []
    for name, res, step in (("xres", args.res[0], args.grid[0]), ("yres", args.res[1], args.grid[1])):
        lower = min(floor, step / 2.0)
        if res < lower * (1 - 1e-9):
            low.append(f"{name}={res:g} is below the recommended lower bound {lower:g} {unit}")
        elif res > step / 2.0 * (1 + 1e-9):
            high.append(f"{name}={res:g} exceeds step/2 ({step / 2.0:g} {unit}); lines may look coarse")

    lines, vertices = _estimate_grid(args)
    size = vertices * _BYTES_PER_VERTEX

    for msg in high:
        _emit(f"NOTE: {msg}.", file=sys.stderr, flush=True)

    reasons = list(low)
    if size > _SIZE_CONFIRM_BYTES:
        reasons.append(f"estimated output size exceeds {_format_size(_SIZE_CONFIRM_BYTES)}")
    if not reasons:
        return

    _emit("WARNING: " + "; ".join(reasons) + ".", file=sys.stderr)
    _emit(
        f"  Estimated output: ~{_format_size(size)} ({vertices:,} vertices in {lines:,} lines; "
        "approximate, geometry only).",
        file=sys.stderr,
        flush=True,
    )

    if args.yes:
        _emit("  Continuing because -y/--yes was given.", file=sys.stderr, flush=True)
        return
    if args.invocation == "API":
        raise ValueError("Output size requires explicit approval with yes=True")
    if not sys.stdin.isatty():
        _emit(
            "  Aborted: standard input is not a terminal, so the confirmation cannot be asked.\n"
            "  Re-run interactively, or pass -y/--yes to continue without asking.",
            file=sys.stderr,
            flush=True,
        )
        sys.exit(1)
    if not _ask_yes_no("Continue? [y/N]: "):
        _emit("Aborted: no output was written.", file=sys.stderr, flush=True)
        sys.exit(1)


def _raster_xy(transform, coords):
    # Keep invalid positions in the sequence so a projection gap breaks a line.
    with gdal.quiet_errors():
        if hasattr(osr, "ExceptionMgr"):
            with osr.ExceptionMgr(useExceptions=False):
                return np.asarray(transform.TransformPoints(coords.tolist()))[:, :2]
        try:
            return np.asarray(transform.TransformPoints(coords.tolist()))[:, :2]
        except RuntimeError:
            return np.array([_transform_point_safe(transform, x, y) or (np.nan, np.nan)
                             for x, y in coords])


def _grid_geographic_crs(srs):
    geo = srs.CloneGeogCS()
    # WKT1 raster headers can lose IAU west-positive or planetocentric axes.
    authority = geo.GetAuthorityName(None)
    if authority and authority.startswith("IAU"):
        # A legacy WKT can be valid even if PROJ lacks its authority code.
        candidate = osr.SpatialReference()
        try:
            if candidate.SetFromUserInput(f"{authority}:{geo.GetAuthorityCode(None)}") == 0:
                geo = candidate
        except RuntimeError:
            pass
    # Grid samples are in degrees even when the projected CRS is based on grads.
    if srs.IsProjected() and _degrees_per_unit(geo.GetAngularUnits()) != 1:
        geo.SetAngularUnits("degree", math.pi / 180)
    geo.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    if (geo.GetAxisOrientation(None, 0) == osr.OAO_North and
            geo.GetAxisOrientation(None, 1) in (osr.OAO_East, osr.OAO_West)):
        geo.SetDataAxisToSRSAxisMapping([2, 1])
    return geo


def _raster_lonlat(inverse, forward, coords, radius):
    # Some projections return wrapped longitudes for positions off the map.
    # Only positions that project back onto themselves are usable. PROJ loses
    # about half its digits next to a pole, up to 1e-8 of the body radius.
    ll = _raster_xy(inverse, coords)
    back = _raster_xy(forward, ll)
    tolerance = max(1e-6 * np.abs(coords).max(), 1e-7 * radius)
    with np.errstate(invalid="ignore"):
        ll[~(np.abs(back - coords).max(axis=1) <= tolerance)] = np.nan
    return ll


def _raster_ring(gt, width, height, inset=0.):
    """Closed ring along the outer pixel edges, or through the outer pixel centers for inset 0.5."""
    return np.array([gdal.ApplyGeoTransform(gt, x, y) for x, y in
                     [(inset, inset), (width - inset, inset), (width - inset, height - inset),
                      (inset, height - inset), (inset, inset)]])


def _raster_bounds(args, srs, gt, width, height, inset=0.):
    ring = _raster_ring(gt, width, height, inset)
    if args.units == "degrees" and srs.IsProjected():
        return _raster_degree_bounds(args, srs, ring, gt, width, height, inset)
    (xmin, ymin), (xmax, ymax) = ring.min(axis=0), ring.max(axis=0)
    return [xmin, ymax, xmax, ymin]


def _round_out(low, high, inner_low, inner_high, step, slack):
    """Grid lines enclosing low..high. Lines up to the inner bounds are close enough.

    slack covers floating-point error only.
    """
    def line_below(bound, inner):
        line = np.ceil((bound - slack) / step) * step
        return line if line <= inner + slack else line - step

    low = line_below(low, inner_low)
    high = -line_below(-high, -inner_high)
    # Both edges can reach the same line, such as one through the middle of a
    # single pixel. Enclose the raster rather than favor one side.
    return (low, high) if low < high else (low - step, high + step)


def _seam_longitude(srs, forward):
    """Central meridian of a projection that is cut open 180 degrees away from it."""
    center = _get_projection_center_lat_lon(srs)[1] or 0.
    lat = np.arange(-80., 81., 10.)
    # A west-positive CRS can state the parameter with the opposite sign.
    for lon in (center, -center):
        lon = 180. - (180. - lon) % 360
        west, near, east = (_raster_xy(forward, np.column_stack((np.full(len(lat), x), lat)))
                            for x in (lon - 180 + 1e-6, lon - 180 + 2e-6, lon + 180 - 1e-6))
        with np.errstate(invalid="ignore"):
            if (np.linalg.norm(east - west, axis=1) > 1000 * np.linalg.norm(near - west, axis=1)).any():
                return lon
    return None


def _raster_degree_bounds(args, srs, ring, gt, width, height, inset):
    """Geographic bounds of the ring, or None if no part of it can be inverse-projected."""
    geographic = _grid_geographic_crs(srs)
    inverse = osr.CoordinateTransformation(srs, geographic)
    forward = osr.CoordinateTransformation(geographic, srs)
    # Cylindrical x is affine in longitude. Calibrate in native map units
    # so PROJ's longitude wrap cannot move a vertex to another map sheet.
    method = srs.GetAttrValue("PROJECTION") or ""
    if method in ("Equirectangular", "Mercator_1SP", "Mercator_2SP"):
        center = srs.GetNormProjParm("central_meridian", 0.)
        ref = _raster_xy(forward, np.array([[center, 0.], [center + 1., 0.]]))
        step = ref[1, 0] - ref[0, 0]
        if not np.isfinite(step) or step == 0:
            raise ValueError("Cannot determine the reference longitude scale.")
        args.cylinder = (center, ref[0, 0], step)
        lon = center + (ring[:, 0] - ref[0, 0]) / step
        y = ring[:, 1]
        if method == "Equirectangular":
            poles = _raster_xy(forward, np.array([[center, -90.], [center, 90.]]))
            y = np.clip(y, *sorted(poles[:, 1]))
        ll = _raster_xy(inverse, np.column_stack((np.full(len(y), ref[0, 0]), y)))
        lat = ll[:, 1]
        if not np.isfinite(lat).all():
            raise ValueError("Cannot determine the reference latitude range.")
        return [lon.min(), lat.max(), lon.max(), lat.min()]

    args.seam = seam = _seam_longitude(srs, forward)

    def lonlat(coords):
        return _raster_lonlat(inverse, forward, coords, srs.GetSemiMajor())

    # Latitude and longitude have no extremum inside the usable part of the
    # raster except at a pole, so follow the outline of that part.
    def ring_points(t):
        i = np.floor(t).astype(int) % 4
        return ring[i] + (t % 1)[:, None] * (ring[i + 1] - ring[i])

    t = np.arange(1024) / 256
    inverse_gt = gdal.InvGeoTransform(gt)
    # Find a usable position to search from if parts of the ring are off the
    # map. Also sample the point on each edge nearest the projection center.
    # A narrow limb can fall entirely between regular samples, even on a
    # sheared raster where clamping pixel coordinates misses the disk.
    fraction = np.arange(33) / 32
    u, v = np.meshgrid(*(inset + (n - 2 * inset) * fraction for n in (width, height)))
    u, v = u.ravel(), v.ravel()
    lat, lon = _get_projection_center_lat_lon(srs)
    x, y = _raster_xy(forward, np.array([[lon or 0., lat or 0.]]))[0]
    if np.isfinite([x, y]).all():
        edges = np.diff(ring, axis=0)
        length2 = (edges * edges).sum(axis=1)
        along = (([x, y] - ring[:-1]) * edges).sum(axis=1)
        fraction = np.divide(along, length2, out=np.zeros(4), where=length2 > 0)
        t = np.unique(np.append(t, (np.arange(4) + fraction.clip(0, 1)) % 4))
        x, y = gdal.ApplyGeoTransform(inverse_gt, x, y)
        u = np.append(u, np.clip(x, inset, width - inset))
        v = np.append(v, np.clip(y, inset, height - inset))
    mesh = np.column_stack((gt[0] + u * gt[1] + v * gt[2], gt[3] + u * gt[4] + v * gt[5]))
    mesh = np.vstack([mesh, ring_points(t)])
    mesh = mesh[np.isfinite(lonlat(mesh)).all(axis=1)]
    if not len(mesh):
        return None
    anchor = mesh[np.linalg.norm(mesh - mesh.mean(axis=0), axis=1).argmin()]

    def outline(t):
        """Positions along the ring, moved toward the anchor onto the edge of the map."""
        xy = ring_points(t)
        ll = lonlat(xy)
        bad = np.flatnonzero(~np.isfinite(ll).all(axis=1))
        if len(bad):
            ray = xy[bad] - anchor
            low, size = np.zeros(len(bad)), 1.
            for _ in range(13):
                size /= 16
                s = low[:, None] + size * np.arange(1, 16)
                ok = lonlat((anchor + s[..., None] * ray[:, None]).reshape(-1, 2))
                ok = np.isfinite(ok).all(axis=1).reshape(s.shape)
                low += size * np.logical_and.accumulate(ok, axis=1).sum(axis=1)
            xy[bad] = anchor + low[:, None] * ray
            ll[bad] = lonlat(xy[bad])
        if seam is not None:
            # Both edges of the map share a longitude. Use the nearer one.
            offset = (ll[:, 0] - seam + 180) % 360 - 180
            edge = np.flatnonzero(np.abs(offset) > 180 - 1e-6)
            if len(edge):
                east, west = (np.linalg.norm(_raster_xy(forward, np.column_stack(
                    (np.full(len(edge), seam + side * (180 - 1e-9)), ll[edge, 1]))) - xy[edge], axis=1)
                    for side in (1, -1))
                offset[edge] = np.where(east <= west, 1, -1) * np.abs(offset[edge])
            ll[:, 0] = seam + offset
        for x, y in edge_poles:
            # A pole on the outline has no longitude of its own.
            ll[np.linalg.norm(xy - (x, y), axis=1) <= pole_radius, 0] = np.nan
        return ll

    pixel = min(np.hypot(gt[1], gt[4]), np.hypot(gt[2], gt[5]))
    # Exclude only coordinate noise at the pole, never whole pixels of a long strip.
    pole_radius = min(0.001 * pixel, max(1e-7, 64 * np.finfo(float).eps * np.abs(ring).max()))
    tolerance = 2e-9 * (width + height) + 1e-15 * np.abs(ring).max() / pixel
    edge_poles, poles, all_longitudes = [], [], False
    for pole in (-90., 90.):
        xy = _raster_xy(forward, np.array([[0., pole], [90., pole]]))
        if not np.isfinite(xy).all() or np.linalg.norm(xy[0] - xy[1]) > 1e-7:
            continue
        u, v = gdal.ApplyGeoTransform(inverse_gt, *xy[0])
        depth = min(u - inset, width - inset - u, v - inset, height - inset - v)
        if depth >= -tolerance:
            poles.append(pole)
            if depth <= tolerance:
                edge_poles.append(xy[0])
            else:
                all_longitudes = True

    ll = outline(t)
    known = np.isfinite(ll[:, 0])
    t, ll = t[known], ll[known]
    if not len(ll):
        return None
    if seam is None:
        # Start after the largest jump, which can cross a pole on the outline.
        jumps = np.abs((np.diff(ll[:, 0], append=ll[0, 0]) + 180) % 360 - 180)
        t, ll = (np.roll(w, -jumps.argmax() - 1, axis=0) for w in (t, ll))
        ll[:, 0] = np.unwrap(ll[:, 0], period=360)
    # Collect the highest samples toward the west, north, east and south.
    sides = ((0, -1), (1, 1), (0, 1), (1, -1))
    peaks = []
    for axis, sign in sides:
        value = sign * ll[:, axis]
        peak = np.flatnonzero((value >= np.roll(value, 1)) & (value >= np.roll(value, -1)))
        peaks.append(peak[np.argsort(-value[peak], kind="stable")[:4]])
    side = np.repeat(np.arange(4), [len(peak) for peak in peaks])
    peak = np.concatenate(peaks)
    axis, sign = np.array(sides)[side].T
    best, at = sign * ll[peak, axis], t[peak]
    # Longitudes across a pole are half a turn apart. Align new positions with
    # the middle of the interval, where rounding cannot pick the wrong turn.
    middle = (ll[:, 0].min() + ll[:, 0].max()) / 2
    # Narrow the search around all of them at once.
    row = np.arange(len(peak))
    size = 1 / 256
    for _ in range(6):
        near = at[:, None] + size * np.arange(-8, 9) / 8
        found = outline(near.ravel()).reshape(near.shape + (2,))
        if seam is None:
            found[..., 0] += 360 * np.round((middle - found[..., 0]) / 360)
        score = np.where(np.isfinite(found[..., 0]), sign[:, None] * found[row, :, axis], -np.inf)
        i = row, score.argmax(axis=1)
        at = np.where(score[i] > best, near[i], at)
        best = np.maximum(best, score[i])
        size /= 8
    west, north, east, south = (sign * best[side == k].max() for k, (_, sign) in enumerate(sides))
    south, north = min([south] + poles), max([north] + poles)
    if seam is not None:
        if all_longitudes:
            west, east = seam - 180, seam + 180
    else:
        # Prefer a single continuous interval. A region around 180 degrees fits
        # 0..360 even if inverse projection returned negative western longitudes.
        turn = west - ((west + 180) % 360 - 180)
        west, east = west - turn, east - turn
        if all_longitudes or east - west >= 360 - 1e-9:
            west, east = -180., 180.
        elif east > 360:
            west, east = west - 360, east - 360
    return [float(v) for v in (west, min(north, 90.), east, max(south, -90.))]


def _check_geographic_units(srs):
    if srs.IsGeographic() and _degrees_per_unit(srs.GetAngularUnits()) != 1:
        raise ValueError(
            f"Geographic output CRS must use degrees (got '{srs.GetAngularUnitsName()}'). "
            "Use a degree-based geographic CRS or a projected CRS."
        )


def _is_equidistant_cylindrical(srs):
    """Tell whether PROJ uses this projection, except for the regular spherical method."""
    wkt = export_wkt2_2019(srs)
    nodes = _projected_crs_node(wkt)
    if nodes is None:
        return False
    conversion = wkt[nodes[1]]
    projection = re.search(r'(?:^|\s)\+?proj\s*=\s*(\S+)', _own_proj_string(srs) or "")
    if projection:
        return projection[1] == "eqc"
    # The regular forms of the method and of its spherical variant (1029, formerly 9823)
    for name, codes, answer in (("", "1028", True), (r" \(Spherical\)", "1029|9823", False)):
        if re.search(rf'METHOD\["Equidistant[ _]Cylindrical{name}"(?:,\s*ID\["EPSG",\s*(?:{codes})\])?\]', conversion):
            return answer
    # PROJ accepts many other names and identifiers, so compare coordinates.
    # An unknown datum keeps GDAL from looking for grid files online.
    datum = 'DATUM["x",ELLIPSOID["x",6378137,298.257223563]]'
    geographic, projected = osr.SpatialReference(), osr.SpatialReference()
    geographic.ImportFromWkt(
        f'GEOGCRS["x",{datum},CS[ellipsoidal,2],AXIS["longitude",east],AXIS["latitude",north],'
        'ANGLEUNIT["degree",0.0174532925199433]]')
    projected.ImportFromWkt(
        f'PROJCRS["x",BASEGEOGCRS["x",{datum}],{conversion},CS[Cartesian,2],AXIS["x",east],AXIS["y",north],'
        'LENGTHUNIT["metre",1]]')
    for crs in (geographic, projected):
        crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    try:
        transform = osr.CoordinateTransformation(geographic, projected)
        points = [transform.TransformPoint(*point)[:2] for point in ((10, 0), (10, 30), (10, 60), (20, 0), (20, 60))]
    except RuntimeError:
        points = [(math.nan, math.nan)]
    if not np.isfinite(points).all():
        # Many projections cannot convert all these points. Only EPSG 1028 is certain without them.
        return bool(re.search(r'METHOD\[.*?\bID\["EPSG",\s*0*1028\b', conversion, re.DOTALL))
    (x0, y0), (_, y30), (x60, y60), (east0, _), (east60, _) = points
    # Meridians 10 and 20 degrees east are equally far apart at any latitude. Parallels are evenly
    # spaced with the spherical formulas and follow the meridian arc with the ellipsoidal ones.
    return abs((east60 - x60) - (east0 - x0)) < 1e-3 and (
        abs(y60 - 2 * y30 + y0) < 1e-3
        or abs(y30 - y0 - 3320113.3979) < 1e-3 and abs(y60 - y0 - 6654072.8195) < 1e-3)


def _check_equidistant_cylindrical(srs):
    """Reject degree grids that PROJ < 9.8.0 would silently place with spherical formulas."""
    version = (osr.GetPROJVersionMajor(), osr.GetPROJVersionMinor(), osr.GetPROJVersionMicro())
    if version < (9, 8, 0) and srs.GetInvFlattening() and _is_equidistant_cylindrical(srs):
        raise RuntimeError(
            "Degree grids in an ellipsoidal Equidistant Cylindrical CRS require PROJ >= 9.8.0 "
            f"(found {'.'.join(map(str, version))}). Earlier versions use spherical formulas. "
            'For Conda, run: conda install -c conda-forge gdal "proj>=9.8.0"'
        )


def _vector_frame(args):
    ds = gdal.OpenEx(args.vector, gdal.OF_VECTOR)
    if ds is None or not ds.GetLayerCount():
        raise ValueError("Cannot read vector dataset.")
    if args.vector_layer is None and ds.GetLayerCount() != 1:
        raise ValueError("Select an input layer with --vector-layer.")
    layer = ds.GetLayerByName(args.vector_layer) if args.vector_layer is not None else ds.GetLayer(0)
    if layer is None or (args.vector_layer is not None and layer.GetName() != args.vector_layer):
        raise ValueError(f"Unknown vector layer: {args.vector_layer}")
    srs = layer.GetSpatialRef()
    if not srs or srs.GetName() == "Undefined geographic SRS":
        raise ValueError("Vector layer requires a CRS.")
    # Stored extents can be stale, and spatial indexes can round coordinates.
    if args.fid is None:
        features = layer
    else:
        feature = layer.GetFeature(args.fid)
        if feature is None or feature.GetFID() != args.fid:
            raise ValueError(f"Unknown vector FID: {args.fid}")
        features = (feature,)
        args.details["fid"] = args.fid
        _emit(f"Reference FID: {args.fid}")
    bounds = None
    for feature in features:
        geometry = feature.GetGeometryRef()
        if geometry is None or geometry.IsEmpty():
            continue
        x0, x1, y0, y1 = geometry.GetEnvelope()
        if bounds is None:
            bounds = (x0, x1, y0, y1)
        else:
            bounds = (min(bounds[0], x0), max(bounds[1], x1), min(bounds[2], y0), max(bounds[3], y1))
    if not bounds or not np.isfinite(bounds).all() or bounds[0] >= bounds[1] or bounds[2] >= bounds[3]:
        raise ValueError("Vector layer requires a finite bounding box with positive width and height.")
    left, right, bottom, top = bounds
    args.details.update(mode="vector", vector=os.path.basename(args.vector), vector_layer=layer.GetName())
    _emit(f"Reference vector: {args.vector} ({layer.GetName()})")
    # Map the unit square to the envelope for the shared footprint calculations.
    return srs.Clone(), (left, right - left, 0., top, 0., bottom - top), 1, 1


def _prepare_reference(args, outfile):
    kind = "vector" if args.vector is not None else "raster"
    # Compare plain paths and GDAL names such as GPKG:"path":table and vrt://path?options.
    path = re.sub(r"^(?:vrt://|GPKG:|SQLITE:|GTI:)+", "", args.reference, flags=re.I)
    candidates = [args.reference]
    if path != args.reference:
        path = path.replace('"', '')
        candidates.append(path)
        candidates.extend(path[:m.start()] for m in re.finditer("[:?]", path))
    if any(Path(name).resolve() == Path(outfile).resolve() for name in candidates if name):
        raise ValueError(f"Choose an output path different from the input {kind}.")
    if args.vector is not None:
        srs, gt, width, height = _vector_frame(args)
    else:
        ds = gdal.OpenEx(args.raster, gdal.OF_RASTER)
        if ds is None or not ds.RasterCount:
            raise ValueError("Cannot read raster. Select a georeferenced raster dataset.")
        srs = ds.GetSpatialRef()
        gt = ds.GetGeoTransform(can_return_null=True)
        if gt is None or not np.isfinite(gt).all() or gt[1] * gt[5] == gt[2] * gt[4]:
            raise ValueError("Raster requires an invertible affine geotransform.")
        width, height = ds.RasterXSize, ds.RasterYSize
        ds = None
        args.details.update(mode="raster", raster=os.path.basename(args.raster),
                            raster_size=[width, height], raster_geotransform=list(gt),
                            raster_tolerance=args.raster_tolerance)
        _emit(f"Reference raster: {args.raster}")
    if not srs or not (srs.IsProjected() or _is_geographic(srs)):
        raise ValueError(f"{kind.title()} requires a geographic or projected CRS. Assign a CRS or use -srs and -e.")
    if srs.IsCompound():
        srs.StripVertical()
    if srs.ExportToWkt(["FORMAT=WKT2_2019"]).startswith("BOUNDCRS["):
        source = json.loads(srs.ExportToPROJJSON())["source_crs"]
        srs.SetFromUserInput(json.dumps(source))
    _check_geographic_units(srs)
    _check_proj_string(srs)
    _check_projection(srs)
    if args.units == "degrees":
        _check_equidistant_cylindrical(srs)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in _raster_ring(gt, width, height):
        ring.AddPoint_2D(x, y)
    args.footprint = ogr.Geometry(ogr.wkbPolygon)
    args.footprint.AddGeometry(ring)
    args.srs = export_wkt2_2019(srs)
    args.extent = _raster_bounds(args, srs, gt, width, height)
    if args.extent is None:
        raise ValueError(f"{kind.title()} has no usable coordinate extent.")
    # Grid lines between these bounds and the outer edges are within the
    # tolerance, which never exceeds half a pixel so all pixel centers stay inside.
    west, north, east, south = args.extent
    dx, dy = args.grid
    inner_west, inner_north, inner_east, inner_south = args.extent
    # Numerical error only: a few units in the last place of the bounds, or
    # projection noise far below both the grid spacing and the pixel size.
    slack_x, slack_y = (
        max(16 * np.finfo(float).eps * max(abs(low), abs(high), step),
            min(1e-9 * step, 1e-6 * (high - low) / (2 * max(width, height))))
        for low, high, step in ((west, east, dx), (south, north, dy)))
    inner = _raster_bounds(args, srs, gt, width, height, 0.5) if args.raster_tolerance else None
    # No pixel center may be usable even if part of the outer pixels is.
    if inner is not None:
        inner_west, inner_north, inner_east, inner_south = inner
        if args.units == "degrees":
            # Compare longitudes on the same turn.
            turn = 360 * round((west + east - inner_west - inner_east) / 720)
            inner_west, inner_east = inner_west + turn, inner_east + turn
        inner_west = min(inner_west, west + args.raster_tolerance * dx)
        inner_east = max(inner_east, east - args.raster_tolerance * dx)
        inner_south = min(inner_south, south + args.raster_tolerance * dy)
        inner_north = max(inner_north, north - args.raster_tolerance * dy)
    if args.units == "degrees":
        if not srs.IsProjected() or args.cylinder:
            # Limit the grid before estimating its size or sampling parallels.
            if west >= 360 - 1e-9:
                raise ValueError(f"No usable {kind} longitude range at or below 360 degrees.")
            # Check the original edges before rounding. A coarse regional
            # raster can overshoot 360 by less than half a pixel too.
            rounded_globe = (
                args.raster is not None and not gt[2] and not gt[4]
                and any(max(abs(west - start), abs(east - (start + 360))) <= (east - west) / (2 * width)
                        for start in (0, -180))
                and max(abs(south + 90), abs(north - 90)) <= (north - south) / (2 * height)
            )
            if inner_east > 360 + 1e-9 and not rounded_globe:
                _emit(f"WARNING: {kind.title()} extends beyond 360 degrees longitude. "
                      "No grid will be generated beyond 360 degrees.", file=sys.stderr)
            elif east - west > 360 + 1e-9 and not rounded_globe:
                _emit(f"WARNING: {kind.title()} spans more than 360 degrees longitude. "
                      "The grid covers only one longitude cycle.", file=sys.stderr)
            east = min(east, 360.)
            if east - west > 360:
                west = 0. if west + east >= 180 else -180.
                east = west + 360
        args.extent = list(map(float, (west, min(90., north), east, max(-90., south))))
    if args.extent[0] >= args.extent[2] or args.extent[3] >= args.extent[1]:
        raise ValueError(f"{kind.title()} has no usable coordinate extent.")
    # Use the same bounds for previews, metadata and output.
    west, north, east, south = args.extent
    xmin, xmax = _round_out(west, east, inner_west, inner_east, dx, slack_x)
    ymin, ymax = _round_out(south, north, inner_south, inner_north, dy, slack_y)
    if args.units == "degrees":
        left, right = (-np.inf, 360.) if args.seam is None else (args.seam - 180, min(args.seam + 180, 360.))
        # A map limit can collapse a snapped interval. Retry just that axis
        # without snapping, also preserving full turns.
        if max(left, xmin) >= min(right, xmax) or xmax - xmin < 360 - 1e-9 <= east - west:
            xmin, xmax = _round_out(west, east, west, east, dx, slack_x)
        xmin, xmax = max(left, xmin), min(right, xmax)
        if xmax - xmin > 360 + 1e-9:
            xmin, xmax = west, east

        def limit_latitude(low, high):
            if (srs.GetAttrValue("PROJECTION") or "").startswith("Mercator_"):
                # At or within 1e-6 degrees of a pole, stop at the raster edge.
                return (south if low <= -90 + 1e-6 else low, north if high >= 90 - 1e-6 else high)
            return max(-90., low), min(90., high)

        ymin, ymax = limit_latitude(ymin, ymax)
        if ymin >= ymax:
            ymin, ymax = limit_latitude(*_round_out(south, north, south, north, dy, slack_y))
    if xmin >= xmax or ymin >= ymax:
        raise ValueError(f"{kind.title()} has no usable coordinate extent.")
    # Adding zero turns -0.0 into 0.0.
    args.extent = [float(v) + 0. for v in (xmin, ymax, xmax, ymin)]


def _projected_runs(coords, transform, cylinder, seam=None):
    if cylinder:
        center, x0, step = cylinder
        # Obtain y on the central meridian even for unwrapped longitudes.
        xy = _raster_xy(transform, np.column_stack((np.full(len(coords), center), coords[:, 1])))
        xy[:, 0] = x0 + (coords[:, 0] - center) * step
        if not np.isfinite(xy).all():
            raise ValueError("Cannot project the grid in this latitude range.")
        yield xy
        return
    if seam is not None:
        # PROJ can place both edges of the map on the same side. Stay just inside.
        lon = np.clip(coords[:, 0], seam - 180 + 1e-9, seam + 180 - 1e-9)
        coords = np.column_stack((lon, coords[:, 1]))
    xy = _raster_xy(transform, coords)
    valid = np.isfinite(xy).all(axis=1)
    # A projection seam can have finite coordinates on both sides. A forward
    # midpoint then falls near one endpoint instead of near the chord midpoint.
    mid = _raster_xy(transform, (coords[1:] + coords[:-1]) / 2)
    with np.errstate(invalid="ignore"):
        left = np.linalg.norm(mid - xy[:-1], axis=1)
        right = np.linalg.norm(mid - xy[1:], axis=1)
    connected = (valid[:-1] & valid[1:] & np.isfinite(mid).all(axis=1)
                 & (np.maximum(left, right) <= 10 * np.minimum(left, right) + 1e-8))
    starts = np.flatnonzero(connected & ~np.r_[False, connected[:-1]])
    ends = np.flatnonzero(connected & ~np.r_[connected[1:], False]) + 2
    for start, end in zip(starts, ends):
        yield xy[start:end]


def _store_grid_line(args, layer, feat, coords, transform=None):
    runs = [coords] if transform is None else _projected_runs(np.asarray(coords), transform, args.cylinder, args.seam)
    for run in runs:
        line = ogr.Geometry(ogr.wkbLineString)
        for x, y in run:
            line.AddPoint_2D(float(x), float(y))
        feat.SetFID(-1)
        feat.SetGeometry(line)
        layer.CreateFeature(feat)


def _check_meters_units(args):
    """Validate -u meters: the target CRS must be projected with the metre as linear unit."""
    srs = osr.SpatialReference()
    srs.SetFromUserInput(args.srs)
    if srs.IsProjected() != 1:
        raise RuntimeError(
            "-u meters requires a projected target CRS, but the given CRS is not projected.\n"
            "Use a projected CRS (e.g. polar stereographic) or omit -u to use degrees."
        )
    factor = srs.GetLinearUnits()
    if abs(factor - 1.0) > 1e-9:
        raise RuntimeError(
            f"-u meters requires a projected CRS whose linear unit is the metre "
            f"(got '{srs.GetLinearUnitsName()}', {factor} m per unit)."
        )


def _meter_ticks(vmin, vmax, step, eps=1e-9):
    """Integer multiples of step inside [vmin, vmax] (grid anchored at 0)."""
    k0 = int(np.ceil(vmin / step - eps))
    k1 = int(np.floor(vmax / step + eps))
    return np.arange(k0, k1 + 1, dtype=float) * step


def _meter_samples(vmin, vmax, res):
    """Sample positions from vmin to vmax (both included) spaced by res."""
    samples = np.arange(vmin, vmax, res, dtype=float)
    if samples.size > 1 and vmax - samples[-1] < 1e-9 * max(1.0, abs(vmax)):
        samples = samples[:-1]
    return np.append(samples, vmax)


def _write_meters_grid(args, outfile, ogr_driver_name, ds_create_opts, is_gpkg,
                       t_srs_i, applied_overrides, terminal_width):
    """Write an easting/northing grid (-u meters) directly in the projected CRS."""
    xstep, ystep = args.grid
    xres, yres = args.res
    ulx, uly, lrx, lry = args.extent
    xmin, xmax = min(ulx, lrx), max(ulx, lrx)
    ymin, ymax = min(lry, uly), max(lry, uly)
    xmajor, ymajor = args.major if args.major is not None else (None, None)

    ignored = [
        name for name, on in (
            ("-nde", args.no_duplicate_endpoint),
            ("-skipf", args.skipfailures),
            ("-p", args.partial_reprojection),
        ) if on
    ]
    if ignored:
        _emit(
            f"NOTE: {', '.join(ignored)} ignored with -u meters (no reprojection is performed).",
            file=sys.stderr,
            flush=True,
        )

    xs = _meter_ticks(xmin, xmax, xstep)
    ys = _meter_ticks(ymin, ymax, ystep)
    if xs.size == 0 and ys.size == 0:
        raise RuntimeError(
            f"No grid line falls inside the extent (x: {xmin}..{xmax}, y: {ymin}..{ymax}) "
            f"for the grid size ({xstep}, {ystep}) m."
        )

    layer_name = args.layer if args.layer is not None else "grid"

    drv_mem = ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")
    if drv_mem is None:
        raise RuntimeError("OGR driver 'MEM' is not available in this GDAL build.")
    ds_mem = drv_mem.CreateDataSource("mem")
    if ds_mem is None:
        raise RuntimeError("Failed to create in-memory datasource.")
    layer = ds_mem.CreateLayer(layer_name, geom_type=ogr.wkbLineString, srs=t_srs_i)
    if layer is None:
        raise RuntimeError("Failed to create in-memory layer.")

    _emit(export_pretty_wkt(t_srs_i))
    _emit("=" * terminal_width)

    layer.CreateField(ogr.FieldDefn("row_no", ogr.OFTInteger))
    for name in ("x", "y"):
        field = ogr.FieldDefn(name, ogr.OFTReal)
        field.SetWidth(18)
        field.SetPrecision(3)
        layer.CreateField(field)
    layer.CreateField(ogr.FieldDefn("grid_type", ogr.OFTString))

    def add_line(row, x=None, y=None, major=None, points=()):
        feat = ogr.Feature(layer.GetLayerDefn())
        feat.SetField("row_no", int(row))
        if x is None:
            feat.SetFieldNull("x")
        else:
            feat.SetField("x", float(x))
        if y is None:
            feat.SetFieldNull("y")
        else:
            feat.SetField("y", float(y))
        if major is None:
            feat.SetFieldNull("grid_type")
        else:
            feat.SetField("grid_type", "major" if major else "minor")
        _store_grid_line(args, layer, feat, points)

    x_samples = _meter_samples(xmin, xmax, xres)
    y_samples = _meter_samples(ymin, ymax, yres)

    row = 1
    for i, y in enumerate(ys):
        progress_bar(i, ys, "Processing Northings: ")
        add_line(
            row, y=y,
            major=None if ymajor is None else _is_multiple(y, ymajor),
            points=[(px, y) for px in x_samples],
        )
        row += 1
    _emit()

    for i, x in enumerate(xs):
        progress_bar(i, xs, "Processing Eastings: ")
        add_line(
            row, x=x,
            major=None if xmajor is None else _is_multiple(x, xmajor),
            points=[(x, py) for py in y_samples],
        )
        row += 1
    _emit()

    _emit("=" * terminal_width)
    _emit(f"Meter grid (no reprojection): {_srs_id_label(t_srs_i)}\n")

    gdal.VectorTranslate(
        outfile,
        ds_mem,
        options=gdal.VectorTranslateOptions(
            format=ogr_driver_name,
            layers=[layer_name],
            layerName=layer_name,
            datasetCreationOptions=ds_create_opts,
            layerCreationOptions=["SPATIAL_INDEX=YES"],
        ),
    )

    if args.result.output_format != "geoparquet":
        _update_output_crs(outfile, t_srs_i, is_gpkg, applied_overrides)

    _emit("=" * terminal_width)

    layer = None
    ds_mem = None


_NON_INTERACTIVE_BACKENDS = {"agg", "cairo", "pdf", "pgf", "ps", "svg", "template"}


def _geom_parts(geom):
    """Yield (flat geometry type, geometry) for every point / line part of geom."""
    gtype = ogr.GT_Flatten(geom.GetGeometryType())
    if gtype in (ogr.wkbPoint, ogr.wkbLineString):
        yield gtype, geom
    else:
        for k in range(geom.GetGeometryCount()):
            yield from _geom_parts(geom.GetGeometryRef(k))


def _plot_ply_quick_view(fig, outfile, points, polylines):
    from mpl_toolkits.mplot3d.art3d import Line3DCollection

    lines = [points[indices] for indices in polylines]
    lower = np.min([line.min(axis=0) for line in lines], axis=0)
    upper = np.max([line.max(axis=0) for line in lines], axis=0)
    ax = fig.add_subplot(projection="3d")
    # Set bounds explicitly because the polylines may have different lengths.
    ax.add_collection(Line3DCollection(lines, colors="0.3", linewidths=0.7), autolim=False)
    ax.auto_scale_xyz(*zip(lower, upper))
    limits = ax.get_xlim3d(), ax.get_ylim3d(), ax.get_zlim3d()
    ax.set_box_aspect([high - low for low, high in limits])
    ax.set(xlabel="X", ylabel="Y", zlabel="Z", title=os.path.basename(outfile))


def _show_quick_view_window(plt, fig, outfile, *, block=None):
    try:
        fig.canvas.manager.set_window_title(f"mkgraticule Quick View - {os.path.basename(outfile)}")
    except Exception:
        pass
    _emit("Quick View window opened (close the window to finish).", flush=True)
    plt.show(block=block)


def _show_quick_view(outfile, ply_preview=None):
    """Open a window showing the whole grid written to outfile (-q/--qview).

    The output file is already written when this runs, so any problem here is
    reported as a warning and does not change the exit status.
    """
    try:
        import matplotlib
        import matplotlib.pyplot as plt
        from matplotlib.collections import LineCollection
    except ImportError:
        _emit(
            "WARNING: -q/--qview requires matplotlib (e.g. 'conda install -c conda-forge matplotlib'); "
            "Quick View skipped.",
            file=sys.stderr,
            flush=True,
        )
        return

    try:
        backend = matplotlib.get_backend().lower()
        if backend in _NON_INTERACTIVE_BACKENDS:
            _emit(
                f"WARNING: -q/--qview needs an interactive matplotlib backend (current: '{backend}'); "
                "Quick View skipped.",
                file=sys.stderr,
                flush=True,
            )
            return

        if ply_preview is not None:
            fig = plt.figure(figsize=(9, 7))
            _plot_ply_quick_view(fig, outfile, *ply_preview)
            _show_quick_view_window(plt, fig, outfile, block=True)
            return

        ds = ogr.Open(outfile)
        if ds is None:
            raise RuntimeError(f"cannot open '{outfile}'")

        major, minor, plain, points = [], [], [], []
        srs = None
        for i in range(ds.GetLayerCount()):
            lyr = ds.GetLayerByIndex(i)
            if srs is None:
                srs = lyr.GetSpatialRef()
            has_type = lyr.GetLayerDefn().GetFieldIndex("grid_type") >= 0
            for feat in lyr:
                geom = feat.GetGeometryRef()
                if geom is None or geom.IsEmpty():
                    continue
                grid_type = feat.GetField("grid_type") if has_type else None
                bucket = major if grid_type == "major" else minor if grid_type == "minor" else plain
                for gtype, part in _geom_parts(geom):
                    if gtype == ogr.wkbPoint:
                        points.append((part.GetX(), part.GetY()))
                    elif part.GetPointCount() >= 2:
                        bucket.append(np.array(part.GetPoints(), dtype=float)[:, :2])
        ds = None

        if not (major or minor or plain or points):
            _emit("WARNING: nothing to show in Quick View (no features written).", file=sys.stderr, flush=True)
            return

        fig, ax = plt.subplots(figsize=(9, 7))
        for segs, color, width in ((minor, "0.6", 0.5), (plain, "0.3", 0.7), (major, "0.05", 1.1)):
            if segs:
                ax.add_collection(LineCollection(segs, colors=color, linewidths=width))
        if points:
            px, py = zip(*points)
            ax.scatter(px, py, s=14, c="tab:red", zorder=3)
        ax.autoscale()
        ax.set_aspect("equal")
        if srs is not None and srs.IsProjected() == 1:
            unit = srs.GetLinearUnitsName()
            ax.set_xlabel(f"Easting ({unit})")
            ax.set_ylabel(f"Northing ({unit})")
        else:
            ax.set_xlabel("Longitude (degrees)")
            ax.set_ylabel("Latitude (degrees)")
        ax.set_title(os.path.basename(outfile))
        _show_quick_view_window(plt, fig, outfile)
    except Exception as exc:
        _emit(f"WARNING: Quick View failed: {exc}", file=sys.stderr, flush=True)


def _generation_metadata(args, crs_wkt=None):
    fmt_key, _, default_ext, _, _ = _resolve_output_format(args.outfile, args.format)
    outfile = args.outfile
    if os.path.splitext(outfile)[-1].lower() not in _EXT_FORMAT_MAP:
        outfile += default_ext
    record = {
        "version": __version__,
        "implementation": "Python",
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "command": args.command,
        "invocation": args.invocation,
        "outfile": os.path.basename(outfile),
        "format": fmt_key,
        "units": args.units,
        "extent": args.extent,
        "grid": args.grid,
        "res": args.res,
        "no_duplicate_endpoint": args.no_duplicate_endpoint if args.units == "degrees" else False,
    }
    if fmt_key == "ply":
        for key in ("input_mesh", "origin", "far_scale", "offset_distance", "offset_fraction",
                    "batch_size", "allow_slow_raycast", "color", "tube_radius", "tube_segments"):
            if args.axes is not None and key in ("input_mesh", "far_scale", "batch_size", "allow_slow_raycast"):
                continue
            record[key] = os.path.basename(args.input_mesh) if key == "input_mesh" and args.input_mesh else getattr(args, key)
    else:
        record.update(srs=os.path.basename(args.srs) if os.path.isabs(args.srs) else args.srs, crs_wkt=crs_wkt, layer=args.layer or "grid", major=args.major,
                      override_lat_orig=args.lat_orig, override_lat_sp=args.lat_sp, override_lat_sp2=args.lat_sp2)
        if args.units == "degrees":
            record.update(skipfailures=args.skipfailures, partial_reprojection=args.partial_reprojection)
        for name, value in re.findall(r'PARAMETER\["([^"]+)",\s*([-+0-9.eE]+)', crs_wkt or ""):
            record["crs_parameter_" + re.sub(r"[^a-z0-9]", "", name.lower())] = float(value)

    record.update(args.details)
    def text_value(value):
        if isinstance(value, dict) or (isinstance(value, list) and value and isinstance(value[0], dict)):
            return json.dumps(value, ensure_ascii=True, sort_keys=True)
        if value is None:
            return ""
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, float):
            return f"{value:.15g}"
        if isinstance(value, (list, tuple)):
            return " ".join(text_value(item) for item in value)
        return str(value)

    return {key: text_value(value) for key, value in record.items()}


def _load_pyarrow():
    message = ("GeoParquet 2.0 output requires pyarrow >= 21.\n"
               "For the Conda package, run: conda update -c conda-forge mkgraticule-planet gdal\n"
               'Otherwise, run: python -m pip install "pyarrow>=21"')
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        raise RuntimeError(message) from None
    if int(pa.__version__.split(".")[0]) < 21:
        raise RuntimeError(message)

    return pa, pq


def _write_geoparquet(source, destination, args, pa, pq):
    crs = json.loads(args.parquet_crs.ExportToPROJJSON())

    # The GeoArrow extension type makes Arrow write Parquet's GEOMETRY logical type.
    class WKB(pa.ExtensionType):
        def __arrow_ext_serialize__(self):
            return json.dumps({"crs": crs}).encode()

    types = {ogr.OFTInteger: pa.int32(), ogr.OFTInteger64: pa.int64(),
             ogr.OFTReal: pa.float64(), ogr.OFTString: pa.string()}
    fields = {"source_layer": pa.string(), "source_fid": pa.int64()}
    rows = []
    geometry_types = set()
    extents = []
    ds = ogr.Open(source)
    for layer in ds:
        for field in layer.schema:
            fields[field.GetName()] = types[field.GetType()]
        for feature in layer:
            geom = feature.GetGeometryRef()
            if geom is not None:
                geometry_types.add({"POINT": "Point", "LINESTRING": "LineString"}[geom.GetGeometryName()])
                if not geom.IsEmpty():
                    extents.append(geom.GetEnvelope())
            rows.append(dict(feature.items(), source_layer=layer.GetName(), source_fid=feature.GetFID(),
                             geometry=bytes(geom.ExportToIsoWkb()) if geom is not None else None))
    geom = feature = layer = ds = None
    fields["geometry"] = WKB(pa.binary(), "geoarrow.wkb")
    xmin, xmax, ymin, ymax = zip(*extents)
    column = {"encoding": "WKB", "geometry_types": sorted(geometry_types), "crs": crs,
              "bbox": [min(xmin), min(ymin), max(xmax), max(ymax)]}
    geo = {"version": "2.0.0", "primary_column": "geometry", "columns": {"geometry": column}}
    metadata = {"geo": json.dumps(geo)}
    if args.metadata:
        metadata["mkgraticule_metadata"] = json.dumps(args.result.metadata)
    table = pa.Table.from_pylist(rows, schema=pa.schema(fields, metadata=metadata))
    pq.write_table(table, destination, compression="zstd")
    if pq.read_metadata(destination).num_rows != len(rows):
        raise RuntimeError("Unexpected GeoParquet feature count.")


def _inspect_output(path, args):
    """Read back saved features rather than reporting the input sequences."""
    ds = ogr.Open(path)
    if ds is None:
        raise RuntimeError("Cannot read the generated output.")
    layer_name = args.layer or "grid"
    point_name = f"{args.layer}_point" if args.layer else "point"
    counts = {"lines": 0, "points": 0, "empty": 0}
    fields = ("y", "x") if args.units == "meters" else ("lat", "lon")
    counts.update({field: 0 for field in fields})
    layer = ds.GetLayerByName(layer_name)
    if layer is None:
        ds = None
        raise RuntimeError("The generated output has no grid layer.")
    crs_wkt = export_wkt2_2019(args.parquet_crs if args.result.output_format == "geoparquet" else layer.GetSpatialRef())
    for feat in layer:
        counts["lines"] += 1
        geom = feat.GetGeometryRef()
        counts["empty"] += int(geom is None or geom.IsEmpty())
        for field in fields:
            counts[field] += int(feat.GetField(field) is not None)
    points = ds.GetLayerByName(point_name)
    if points is not None:
        counts["points"] = points.GetFeatureCount()
    # Release all borrowed handles before raising, so Windows can remove staging.
    geom = feat = layer = points = ds = None
    if counts["lines"] == counts["empty"]:
        raise RuntimeError("No non-empty grid lines were saved; the existing output is unchanged. Try a smaller -g interval.")
    return counts, crs_wkt


def _print_dry_run(args, outfile, fmt_key, srs=None):
    _emit(f"Dry run: {outfile}")
    _emit(f"Format: {fmt_key}; units: {args.units}")
    if fmt_key != "ply":
        _emit(f"CRS: {args.srs}")
    else:
        _emit(f"Coordinates: {args.details.get('coordinate_unit', 'input mesh coordinates')} (PLY)")
    if srs is not None:
        args.details["crs_wkt"] = export_wkt2_2019(srs)
        _emit(export_pretty_wkt(srs))
    extent = (f"{v:.15g}" for v in args.extent) if args.reference is not None else map(str, args.extent)
    _emit(f"Extent (xmin ymax xmax ymin): {' '.join(extent)}")
    _emit(f"Grid: {args.grid}; resolution: {args.res}; major: {args.major}")
    if fmt_key == "ply":
        if args.axes is not None:
            _emit(f"Analytic ellipsoid axes: {args.axes}")
        else:
            _emit(f"Input mesh: {args.input_mesh}")
        if args.axes is None:
            _emit("PLY size and fitted geometry are not estimated; mesh loading and ray casting are not performed.")
    else:
        lines, vertices = _estimate_grid(args)
        if lines == 0:
            raise RuntimeError("No grid line falls inside the extent.")
        _emit(f"Estimated lines: {lines:,}; vertices: {vertices:,}")
        _emit(f"Estimated geometry size: {_format_size(vertices * _BYTES_PER_VERTEX)} (approximate, before reprojection)")
    _emit(f"Metadata: {'enabled' if args.metadata else 'disabled'}")
    _emit("Existing output would be replaced." if os.path.exists(outfile) else "A new output would be created.")
    _emit("No files were written.")


def main():
    args = get_args()
    if args.list_bodies or args.kernel_info:
        store = _load_kernels(args.kernel_generic, args.kernel)
        for row in store.sources:
            _emit(f"[INFO] {row['order']}. {row['file']} ({row['source']})")
        if args.list_bodies:
            for code, name in _available_bodies(store).items():
                _emit(code, name or "", store.radii(code), "km")
        else:
            code, name, _ = _resolve_body(store, args.body)
            _emit(code, name or "", store.radii(code), "km")
        return
    _execute(args)


def _execute(args):
    start = time.perf_counter()
    fmt = _resolve_output_format(args.outfile, args.format)[0]
    args.result = GraticuleResult(Path(args.outfile), fmt)
    args.axes = None
    args.cylinder = args.seam = None
    args.details = {}
    with ExitStack() as stack:
        token = _output_state.set((args.verbose, args.result.warnings))
        stack.callback(_output_state.reset, token)
        for module in (gdal, ogr, osr):
            if hasattr(module, "ExceptionMgr"):
                stack.enter_context(module.ExceptionMgr())
            elif not module.GetUseExceptions():
                module.UseExceptions()
                stack.callback(module.DontUseExceptions)
        if args.kernel or args.kernel_generic:
            _prepare_kernel(args, fmt)
        _generate(args)
    args.result.metadata.update(args.details)
    args.result.elapsed_seconds = time.perf_counter() - start
    return args.result


def _prepare_kernel(args, fmt):
    store = _load_kernels(args.kernel_generic, args.kernel)
    code, name, version = _resolve_body(store, args.body)
    radii = store.radii(code)
    axes = effective_axes(radii, args.ellipsoid, fmt == "ply")
    latitude = args.latitude_type or ("planetocentric" if fmt == "ply" else "planetographic")
    unit = args.coordinate_unit or "km"
    history = [
        dict(order=index, line=line, operator=operator,
             values=tuple({"date": v.spelling} if isinstance(v, DateToken) else v for v in values))
        for index, line, operator, values in store.definitions[f"BODY{code}_RADII"]
    ]
    args.details.update(mode="analytic" if fmt == "ply" else "kernel-crs", kernel_reader="native",
                        reader_version="1", kernels=store.sources, body_id=code, body_name=name,
                        body_mapping_version=version, original_radii_km=radii, effective_radii_km=axes,
                        radii_definitions=history,
                        ellipsoid=args.ellipsoid or "native", latitude_type=latitude, longitude="positive-east")
    for row in store.sources:
        _emit(f"[INFO] {row['order']}. {row['file']} ({row['source']})")
    _emit(f"[INFO] Body: {name or code} ({code}), radii (km): {radii}")
    if fmt == "ply":
        args.axes = np.asarray(axes) * (1000 if unit == "m" else 1)
        args.latitude_type = latitude
        args.details.update(coordinate_unit=unit)
    else:
        args.srs = kernel_crs(name or f"NAIF {code}", axes, args.projection)
        args.details.update(coordinate_unit="m" if args.projection else "degrees")


def _generate(args):
    if args.metadata and args.layer == "mkgraticule_metadata":
        raise RuntimeError("Layer name 'mkgraticule_metadata' is reserved when --metadata is enabled.")
    fmt_key, _, default_ext, _, _ = _resolve_output_format(args.outfile, args.format)
    outfile = args.outfile
    if os.path.splitext(outfile)[-1].lower() not in _EXT_FORMAT_MAP:
        outfile += default_ext
    args.result.output_path = Path(outfile)
    if fmt_key == "geoparquet":
        arrow = _load_pyarrow()
    if args.reference is not None:
        _prepare_reference(args, outfile)
    if fmt_key != "ply":
        args.target_srs = osr.SpatialReference()
        args.target_srs.SetFromUserInput(args.srs)
        if args.reference is None:
            _check_geographic_units(args.target_srs)
            _check_proj_string(args.target_srs, args.srs)
            _check_projection(args.target_srs)
            if args.units == "degrees":
                _check_equidistant_cylindrical(args.target_srs)
    if args.units == "meters":
        if fmt_key == "ply":
            raise RuntimeError("-u meters is not supported with PLY output.")
        _check_meters_units(args)
    if not args.details:
        args.details["mode"] = "mesh" if fmt_key == "ply" else "crs"
    if args.dry_run:
        _run(args, outfile)
        args.result.metadata = _generation_metadata(args, args.details.get("crs_wkt"))
        return
    if fmt_key != "ply" or args.axes is not None:
        _confirm_output_size(args)
    outdir = os.path.abspath(os.path.dirname(outfile) or ".")
    os.makedirs(outdir, exist_ok=True)
    # Stage on the destination filesystem; a failed generation never truncates the old file.
    with tempfile.TemporaryDirectory(prefix=".mkgraticule-", dir=outdir) as staging:
        staged = os.path.join(staging, os.path.basename(outfile))
        source = staged + ".gpkg" if fmt_key == "geoparquet" else staged
        ply_preview = _run(args, source)
        counts = None
        if fmt_key != "ply":
            counts, crs_wkt = _inspect_output(source, args)
            args.result.feature_counts = counts
            args.result.metadata = _generation_metadata(args, crs_wkt)
            if fmt_key == "geoparquet":
                _write_geoparquet(source, staged, args, *arrow)
            elif args.metadata:
                with closing(sqlite3.connect(staged)) as con, con:
                    con.execute("CREATE TABLE mkgraticule_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                    con.executemany("INSERT INTO mkgraticule_metadata VALUES (?, ?)", args.result.metadata.items())
        if any(os.path.exists(outfile + suffix) for suffix in ("-wal", "-shm", "-journal")):
            raise RuntimeError("Output has SQLite journal files; close applications using it before retrying.")
        try:
            os.replace(staged, outfile)
        except PermissionError:
            raise RuntimeError(
                f"Cannot replace '{outfile}'; the existing output is unchanged. "
                "Close applications using it (such as QGIS) and retry."
            ) from None
        if args.qview and fmt_key == "geoparquet":
            _show_quick_view(source)
    _emit(f"Output: {outfile}")
    if counts is not None:
        if args.units == "meters":
            _emit(f"Saved Northing (y) lines: {counts['y']}")
            _emit(f"Saved Easting (x) lines: {counts['x']}")
        else:
            _emit(f"Saved latitude lines: {counts['lat']}")
            _emit(f"Saved longitude lines: {counts['lon']}")
        _emit(f"Saved line features: {counts['lines']} (empty: {counts['empty']})")
        _emit(f"Saved point features: {counts['points']}")
    if args.qview and fmt_key != "geoparquet":
        _show_quick_view(outfile, ply_preview)


def _run(args, outfile):
    terminal_width = 80
    try:
        terminal_width = os.get_terminal_size().columns
    except OSError:
        pass

    #########################################################################
    # Output format
    fmt_key, ogr_driver_name, _, ds_create_opts, is_gpkg = _resolve_output_format(args.outfile, args.format)

    if fmt_key == "ply":
        if args.axes is None and (args.input_mesh is None or not os.path.isfile(args.input_mesh)):
            raise RuntimeError("PLY output requires an existing --input-mesh/-mesh file.")
        if args.dry_run:
            _print_dry_run(args, outfile, fmt_key)
            return
        return _write_fitted_latlon_ply(args, outfile)

    drv_out = ogr.GetDriverByName(ogr_driver_name)
    if drv_out is None:
        raise RuntimeError(f"OGR driver '{ogr_driver_name}' is not available in this GDAL build.")

    _emit("=" * terminal_width)

    #########################################################################
    # Spatial reference
    t_srs_i = args.target_srs
    args.details.setdefault("coordinate_unit", t_srs_i.GetLinearUnitsName() if t_srs_i.IsProjected() else t_srs_i.GetAngularUnitsName())

    # Force traditional GIS axis order (x=lon, y=lat) for manual transformations
    if hasattr(osr, "OAMS_TRADITIONAL_GIS_ORDER"):
        t_srs_i.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

    overrides_requested = any(v is not None for v in (args.lat_orig, args.lat_sp, args.lat_sp2))
    applied_overrides = {}
    if overrides_requested:
        if _is_geographic(t_srs_i):
            raise RuntimeError("--lat-orig/--lat-sp/--lat-sp2 require a projected target CRS.")
        t_srs_i, applied_overrides = _override_projection_latitude_parameters(
            t_srs_i,
            lat_orig=args.lat_orig,
            lat_sp=args.lat_sp,
            lat_sp2=args.lat_sp2,
        )

    t_srs_geog = _grid_geographic_crs(t_srs_i) if args.units == "degrees" else None
    if t_srs_i.IsProjected() and t_srs_i.GetInvFlattening() != 0:
        grid_note = "Grid and -e use metres."
        if t_srs_geog is not None:
            grid_type = "planetocentric" if _has_planetocentric_latitudes(t_srs_geog) else "geodetic (planetographic)"
            grid_note = f"Grid and -e use {grid_type} latitudes."
        _emit(f"[INFO] Ellipsoidal base CRS. {grid_note} "
              "PROJ uses geodetic latitudes for the origin and standard parallels.")

    if fmt_key == "geoparquet":
        args.parquet_crs = t_srs_i
    _warn_about_qgis(t_srs_i)

    if args.units == "meters":
        if args.dry_run:
            _print_dry_run(args, outfile, fmt_key, t_srs_i)
            return
        _write_meters_grid(
            args, outfile, ogr_driver_name, ds_create_opts, is_gpkg,
            t_srs_i, applied_overrides, terminal_width,
        )
        return

    if _is_geographic(t_srs_i):
        projected = False
        proj_type = None
    else:
        projected = True
        proj_type = t_srs_i.GetAttrValue("PROJECTION")
        if proj_type is None:
            proj_type = "Unknown projection"

    west_positive = any(t_srs_geog.GetAxisOrientation(None, i) == osr.OAO_West for i in range(2))

    center_lat, center_lon = (None, None)
    if projected:
        center_lat, center_lon = _get_projection_center_lat_lon(t_srs_i)
        # PROJ's origin is geodetic. The point and its label use the grid's latitude type.
        if center_lat is not None and 0 < abs(center_lat) < 90 and _has_planetocentric_latitudes(t_srs_geog):
            ratio = t_srs_geog.GetSemiMinor() / t_srs_geog.GetSemiMajor()
            center_lat = math.degrees(math.atan(ratio ** 2 * math.tan(math.radians(center_lat))))
        if center_lat is None and proj_type == "Mercator_1SP":
            center_lat = 0.
        if center_lon is None:
            center_lon = 0.0

    #########################################################################
    # Grid / extent
    xstep, ystep = args.grid
    xres, yres = args.res
    ulx, uly, lrx, lry = args.extent

    if args.major is not None:
        xmajor, ymajor = args.major
    else:
        xmajor = ymajor = None

    xmin = min(ulx, lrx)
    xmax = max(ulx, lrx)
    ymin = min(lry, uly)
    ymax = max(lry, uly)
    if projected:
        _check_transformation(t_srs_geog, t_srs_i, (xmin, ymin, xmax, ymax))
        _check_grid_latitudes(t_srs_i, ymin, ymax)

    # Near-global extent check
    global_like = (
        xmin <= -170 and xmax >= 170 and
        ymin <= -80 and ymax >= 80
    )

    # Projection types that are likely to have limited valid domains for near-global extents
    domain_limited_projections = {
        "Stereographic",
        "Polar_Stereographic",
        "Orthographic",
        "Gnomonic",
        "Vertical_Perspective",
        "Azimuthal_Equidistant",
    }
    projection_is_domain_limited = proj_type in domain_limited_projections if projected else False

    # Warn/abort only for domain-limited projected CRS + near-global extent
    if projected and global_like and projection_is_domain_limited and args.reference is None:
        if not args.skipfailures:
            msg = (
                "Projected CRS with near-global extent detected.\n"
                "Some projection types (e.g., polar stereographic, orthographic) have limited valid domains, "
                "so global reprojection may fail.\n"
                "Restrict the geographic extent with -e (e.g., \"-e -180 -60 180 -90\").\n"
                "To force output, use -skipf/--skipfailures. "
                "Combining -skipf with -p/--partial-reprojection may allow partially valid geometries to be written."
            )
            _emit("\n" + msg + "\n", file=sys.stderr, flush=True)
            raise RuntimeError(msg)

        if args.skipfailures:
            _emit(
                "\nWARNING: Projected CRS with near-global extent.\n"
                "Some features may fall outside the projection domain and will be skipped "
                "because -skipf/--skipfailures is enabled.\n"
                "Consider restricting the extent with -e for a complete graticule in the target region "
                "(e.g., \"-e -180 -60 180 -90\").\n"
                "Alternatively, combining -skipf with -p/--partial-reprojection may allow partially valid geometries to be written.\n",
                file=sys.stderr,
            )

    if args.dry_run:
        _print_dry_run(args, outfile, fmt_key, t_srs_i)
        return

    # Latitudes / longitudes sequence
    if args.reference is not None:
        latitudes = _meter_ticks(ymin, ymax, ystep)
        longitudes = _meter_ticks(xmin, xmax, xstep)
    else:
        latitudes = np.arange(ymin, ymax + 1e-12, ystep, dtype=float)
        longitudes = np.arange(xmin, xmax + 1e-12, xstep, dtype=float)

    # Optional: remove duplicate endpoint meridian for full 360-degree longitude spans
    if args.no_duplicate_endpoint:
        span = xmax - xmin
        spans_full_360 = abs(span - 360.0) < 1e-9

        if spans_full_360 and longitudes.size > 1:
            # Drop the last endpoint, keep the first.
            # Examples:
            #   -180..180 -> keep -180, drop 180
            #    0..360   -> keep 0,    drop 360
            if abs(longitudes[0] - xmin) < 1e-9 and abs(longitudes[-1] - xmax) < 1e-9:
                longitudes = longitudes[:-1]

    #########################################################################
    # Create Layer in memory
    if args.layer is not None:
        layer_name = args.layer
        point_layer_name = f"{layer_name}_point"
    else:
        layer_name = "grid"
        point_layer_name = "point"

    point_layer = None

    ct_to_target = None
    if projected:
        try:
            ct_to_target = osr.CoordinateTransformation(t_srs_geog, t_srs_i)
        except Exception:
            ct_to_target = None
    
    drv_mem = ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")
    if drv_mem is None:
        raise RuntimeError("OGR driver 'MEM' is not available in this GDAL build.")

    ds_mem = drv_mem.CreateDataSource("mem")
    if ds_mem is None:
        raise RuntimeError("Failed to create in-memory datasource.")

    # VectorTranslate assumes visual axis order, which is ambiguous for westing.
    project_lines = projected and (args.reference is not None or west_positive)
    if project_lines and ct_to_target is None:
        raise RuntimeError("Cannot transform grid coordinates to the target CRS.")
    line_transform = ct_to_target if project_lines else None
    line_srs = t_srs_i if project_lines else t_srs_geog
    layer = ds_mem.CreateLayer(layer_name, geom_type=ogr.wkbLineString, srs=line_srs)
    if layer is None:
        raise RuntimeError("Failed to create in-memory layer.")

    # Print SRS (geographic base)
    _emit(export_pretty_wkt(t_srs_geog))

    _emit("=" * terminal_width)

    # Field definition
    field_defn = ogr.FieldDefn("row_no", ogr.OFTInteger)
    layer.CreateField(field_defn)

    field_lat = ogr.FieldDefn("lat", ogr.OFTReal)
    field_lat.SetWidth(10)
    field_lat.SetPrecision(3)
    layer.CreateField(field_lat)

    field_lon = ogr.FieldDefn("lon", ogr.OFTReal)
    field_lon.SetWidth(10)
    field_lon.SetPrecision(3)
    layer.CreateField(field_lon)

    layer.CreateField(ogr.FieldDefn("lat_90", ogr.OFTString))
    layer.CreateField(ogr.FieldDefn("lat_ns", ogr.OFTString))
    layer.CreateField(ogr.FieldDefn("lon_180", ogr.OFTString))
    layer.CreateField(ogr.FieldDefn("lon_ew", ogr.OFTString))
    layer.CreateField(ogr.FieldDefn("lon_360", ogr.OFTString))
    layer.CreateField(ogr.FieldDefn("lon_360e", ogr.OFTString))
    layer.CreateField(ogr.FieldDefn("lon_360w", ogr.OFTString))
    layer.CreateField(ogr.FieldDefn("grid_type", ogr.OFTString))

    #########################################################################
    # Create features: latitude lines
    row = 1
    for i, lat in enumerate(latitudes):
        progress_bar(i, latitudes, "Processing Latitudes: ")

        lon_samples = (_meter_samples(xmin, xmax, xres) if args.reference is not None
                       else np.arange(xmin, xmax + 1e-12, xres, dtype=float))
        sample_coords = [(float(lon), float(lat)) for lon in lon_samples]

        is_collapsed = False
        collapsed_target_xy = None

        # First, try the generic geometric collapse test
        if projected and ct_to_target is not None:
            is_collapsed, collapsed_target_xy = _collapsed_target_point(sample_coords, ct_to_target)

        # Fallback for true polar singularities:
        # if the target projection center is at a pole and this latitude matches that pole,
        # force a point at the transformed pole location even if all sampled line points failed.
        if (
            not is_collapsed
            and projected
            and center_lat is not None
            and center_lon is not None
            and abs(abs(center_lat) - 90.0) < 1e-9
            and abs(float(lat) - float(center_lat)) < 1e-9
            and ct_to_target is not None
        ):
            pole_xy = _transform_point_safe(ct_to_target, center_lon, center_lat)
            if pole_xy is not None:
                is_collapsed = True
                collapsed_target_xy = pole_xy

        if is_collapsed and collapsed_target_xy is not None:
            point_layer = _ensure_point_layer(ds_mem, point_layer, point_layer_name, t_srs_i)

            pt = ogr.Geometry(ogr.wkbPoint)
            pt.AddPoint(float(collapsed_target_xy[0]), float(collapsed_target_xy[1]))

            feat = ogr.Feature(point_layer.GetLayerDefn())
            feat.SetField("row_no", int(row))
            feat.SetField("lat", float(lat))
            feat.SetFieldNull("lon")

            feat.SetField("lat_90", lat_90_label(lat))
            feat.SetField("lat_ns", lat_ns_label(lat))
            feat.SetFieldNull("lon_180")
            feat.SetFieldNull("lon_ew")
            feat.SetFieldNull("lon_360")
            feat.SetFieldNull("lon_360e")
            feat.SetFieldNull("lon_360w")

            feat.SetField("point_role", "collapsed")
            
            pt.FlattenTo2D()
            feat.SetGeometry(pt)
            point_layer.CreateFeature(feat)
            
            feat = None
            row += 1
            continue

        feat = ogr.Feature(layer.GetLayerDefn())
        feat.SetField("row_no", int(row))
        feat.SetField("lat", float(lat))
        feat.SetFieldNull("lon")

        feat.SetField("lat_90", lat_90_label(lat))
        feat.SetField("lat_ns", lat_ns_label(lat))
        feat.SetFieldNull("lon_180")
        feat.SetFieldNull("lon_ew")
        feat.SetFieldNull("lon_360")
        feat.SetFieldNull("lon_360e")
        feat.SetFieldNull("lon_360w")

        if ymajor is None:
            feat.SetFieldNull("grid_type")
        else:
            feat.SetField("grid_type", "major" if _is_multiple(lat, ymajor) else "minor")

        _store_grid_line(args, layer, feat, sample_coords, line_transform)
        feat = None
        row += 1

    _emit()

    # Create features: longitude lines
    for i, lon in enumerate(longitudes):
        progress_bar(i, longitudes, "Processing Longitudes: ")

        lat_samples = (_meter_samples(ymin, ymax, yres) if args.reference is not None
                       else np.arange(ymin, ymax + 1e-12, yres, dtype=float))
        sample_coords = [(float(lon), float(lat)) for lat in lat_samples]

        is_collapsed = False
        collapsed_target_xy = None
        if projected and ct_to_target is not None:
            is_collapsed, collapsed_target_xy = _collapsed_target_point(sample_coords, ct_to_target)

        if is_collapsed and collapsed_target_xy is not None:
            point_layer = _ensure_point_layer(ds_mem, point_layer, point_layer_name, t_srs_i)

            pt = ogr.Geometry(ogr.wkbPoint)
            pt.AddPoint(float(collapsed_target_xy[0]), float(collapsed_target_xy[1]))

            feat = ogr.Feature(point_layer.GetLayerDefn())
            feat.SetField("row_no", int(row))
            feat.SetFieldNull("lat")
            _set_longitude_fields(feat, lon, west_positive, args.reference is not None)

            feat.SetFieldNull("lat_90")
            feat.SetFieldNull("lat_ns")
            feat.SetField("point_role", "collapsed")

            pt.FlattenTo2D()
            feat.SetGeometry(pt)
            point_layer.CreateFeature(feat)
            feat = None
            row += 1
            continue

        feat = ogr.Feature(layer.GetLayerDefn())
        feat.SetField("row_no", int(row))
        feat.SetFieldNull("lat")
        _set_longitude_fields(feat, lon, west_positive, args.reference is not None)

        feat.SetFieldNull("lat_90")
        feat.SetFieldNull("lat_ns")

        if xmajor is None:
            feat.SetFieldNull("grid_type")
        else:
            major_lon = 0. if abs(lon - 360.) < 1e-9 else lon
            feat.SetField("grid_type", "major" if _is_multiple(major_lon, xmajor) else "minor")

        _store_grid_line(args, layer, feat, sample_coords, line_transform)
        feat = None
        row += 1

    _emit()

    # Add a projection-center label point (in target CRS) if available
    if projected and ct_to_target is not None and center_lat is not None and center_lon is not None:
        center_target_xy = _transform_point_safe(ct_to_target, center_lon, center_lat)
        if args.reference is not None and center_target_xy is not None:
            point = ogr.Geometry(ogr.wkbPoint)
            point.AddPoint_2D(*center_target_xy)
            if not args.footprint.Intersects(point):
                center_target_xy = None

        if center_target_xy is not None:
            point_layer = _ensure_point_layer(ds_mem, point_layer, point_layer_name, t_srs_i)

            # Avoid duplicating the exact same point if a collapsed feature already exists there
            duplicate_center = False
            if point_layer.GetFeatureCount() > 0:
                for feat_existing in point_layer:
                    geom_existing = feat_existing.GetGeometryRef()
                    if geom_existing is None:
                        continue
                    x0, y0, _ = geom_existing.GetPoint()
                    if ((x0 - center_target_xy[0]) ** 2 + (y0 - center_target_xy[1]) ** 2) ** 0.5 <= 1e-8:
                        if feat_existing.GetField("point_role") == "center":
                            duplicate_center = True
                            break
                point_layer.ResetReading()

            if not duplicate_center:
                is_pole = center_lat is not None and abs(abs(center_lat) - 90) <= 1e-9
                _add_projection_center_point(
                    point_layer=point_layer,
                    row=int(1),
                    center_lat=center_lat,
                    center_lon=None if is_pole else center_lon,
                    center_target_xy=center_target_xy,
                    west_positive=west_positive,
                    raster=args.reference is not None,
                )
                row += 1

    #########################################################################
    # Write output
    _emit("=" * terminal_width)
    if projected:
        _emit(
            f"Reprojection (on export): "
            f"{_srs_id_label(t_srs_geog)} "
            f"=> {('custom CRS' if applied_overrides else _srs_id_label(t_srs_i))}\n"
        )
        if applied_overrides:
            override_parts = []
            if args.lat_orig is not None:
                override_parts.append(f"lat_orig={args.lat_orig}")
            if args.lat_sp is not None:
                override_parts.append(f"lat_sp={args.lat_sp}")
            if args.lat_sp2 is not None:
                override_parts.append(f"lat_sp2={args.lat_sp2}")
            _emit("Projection parameter overrides: " + ", ".join(override_parts) + "\n")
        _emit(export_pretty_wkt(t_srs_i))
    else:
        _emit(
            f"Export (no reprojection): "
            f"{_srs_id_label(t_srs_i)}\n"
        )

    # Passing an SRS object to VectorTranslate serializes it as WKT1.
    use_wkt2 = _needs_wkt2(t_srs_i)
    target = export_wkt2_2019(t_srs_i) if use_wkt2 else t_srs_i
    vt_opts = gdal.VectorTranslateOptions(
        format=ogr_driver_name,
        layers=[layer_name],   # <- main line layer only
        layerName=layer_name,
        dstSRS=target,
        # WKT1 loses the spherical axes of planetocentric geographic CRSs.
        srcSRS=export_wkt2_2019(line_srs) if use_wkt2 or projected and not project_lines else line_srs,
        datasetCreationOptions=ds_create_opts,
        layerCreationOptions=[
            "SPATIAL_INDEX=YES",
        ],
        skipFailures=args.skipfailures,
    )

    prev_partial = None
    if args.partial_reprojection:
        prev_partial = gdal.GetThreadLocalConfigOption("OGR_ENABLE_PARTIAL_REPROJECTION")
        gdal.SetThreadLocalConfigOption("OGR_ENABLE_PARTIAL_REPROJECTION", "TRUE")
        _emit(
            "NOTE: Partial reprojection enabled (-p/--partial-reprojection). "
            "Geometries may be truncated or split near projection domain limits.",
            file=sys.stderr,
            flush=True,
        )

    if args.skipfailures:
        gdal.PushErrorHandler(_quiet_gdal_reprojection_domain_errors())

    try:
        gdal.VectorTranslate(outfile, ds_mem, options=vt_opts)
    finally:
        if args.skipfailures:
            gdal.PopErrorHandler()

        if args.partial_reprojection:
            if prev_partial is None:
                gdal.SetThreadLocalConfigOption("OGR_ENABLE_PARTIAL_REPROJECTION", None)
            else:
                gdal.SetThreadLocalConfigOption("OGR_ENABLE_PARTIAL_REPROJECTION", prev_partial)

    # Write companion point layer if present
    if point_layer is not None and point_layer.GetFeatureCount() > 0:
        vt_point_opts = gdal.VectorTranslateOptions(
            format=ogr_driver_name,
            accessMode="update",
            layers=[point_layer_name],   # <- point layer only
            layerName=point_layer_name,
            srcSRS=target,
            dstSRS=target,
            layerCreationOptions=[
                "SPATIAL_INDEX=YES",
            ],
            skipFailures=args.skipfailures,
        )

        if args.skipfailures:
            gdal.PushErrorHandler(_quiet_gdal_reprojection_domain_errors())

        try:
            gdal.VectorTranslate(outfile, ds_mem, options=vt_point_opts)
        finally:
            if args.skipfailures:
                gdal.PopErrorHandler()

    # Post-run note only for domain-limited projected + near-global runs
    if projected and global_like and projection_is_domain_limited and args.reference is None:
        if args.skipfailures:
            _emit(
                "NOTE: Some graticule lines may be missing because they fell outside the projection domain.",
                file=sys.stderr,
                flush=True,
            )
        else:
            _emit(
                "NOTE: Reprojection may fail for near-global extents in some projected CRS. "
                "Use -e to restrict the extent, or -skipf/--skipfailures.",
                file=sys.stderr,
                flush=True,
            )

    if fmt_key != "geoparquet":
        _update_output_crs(outfile, t_srs_i, is_gpkg, applied_overrides)

    _emit("=" * terminal_width)

    #########################################################################
    # Cleanup
    layer = None
    point_layer = None
    ds_mem = None

def _entrypoint():
    try:
        main()
    except (OSError, RuntimeError, ValueError) as exc:
        raise SystemExit(f"mkgraticule: {exc}") from None


if __name__ == "__main__":
    _entrypoint()
