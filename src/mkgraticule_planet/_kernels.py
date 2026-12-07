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
    return resources.files("mkgraticule_planet").joinpath("data")


def _body_table():
    return json.loads(_data_root().joinpath("naif_body_ids.json").read_text(encoding="utf-8"))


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
