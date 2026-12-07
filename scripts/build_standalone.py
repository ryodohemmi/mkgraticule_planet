"""Build the readable, single-file CLI from the package implementation."""
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src/mkgraticule_planet"


def render():
    cli = (SRC / "_cli.py").read_text(encoding="utf-8")
    imports = cli[cli.index("from . import __version__"):cli.index("try:\n    from osgeo")]
    version = next(line for line in (SRC / "__init__.py").read_text(encoding="utf-8").splitlines()
                   if line.startswith("__version__ ="))
    kernels = (SRC / "_kernels.py").read_text(encoding="utf-8")
    kernels = kernels.replace('resources.files("mkgraticule_planet").joinpath("data")',
                              'Path(__file__).resolve().parent / "data"')
    # Standalone custom kernels need the body table even if only this script is copied.
    table = (SRC / "data/naif_body_ids.json").read_text(encoding="utf-8").strip()
    kernels = kernels.replace('json.loads(_data_root().joinpath("naif_body_ids.json").read_text(encoding="utf-8"))',
                              table)
    api = (SRC / "api.py").read_text(encoding="utf-8").replace("    from ._cli import _execute, _validate\n", "")
    modules = [version, api, kernels, (SRC / "_shape.py").read_text(encoding="utf-8"), (SRC / "_rust.py").read_text(encoding="utf-8")]
    return cli.replace(imports, "\n\n".join(modules) + "\n\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    output = ROOT / "standalone/mkgraticule_planet.py"
    source = render()
    if args.check:
        raise SystemExit(int(output.read_text(encoding="utf-8") != source))
    output.write_text(source, encoding="utf-8", newline="\n")
