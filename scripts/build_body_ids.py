"""Extract NAIF's published table and check each entry against a clean toolkit."""
import argparse
import json
from pathlib import Path
import re

import spiceypy as spice


def build(document):
    rows = re.findall(r"^[ \t]*(-?\d+)[ \t]+'((?:[^'\n]|'')+)'", document, re.M)
    names = {}
    for code, quoted in rows:
        name = quoted.replace("''", "'")
        if spice.bodn2c(name) != int(code):
            raise ValueError(f"ID mismatch for {name}")
        names[name] = int(code)
    if "PHOBOS" not in names:
        raise ValueError("Missing NAIF body table")
    # The last alias for a code is its preferred name.
    for code in sorted(set(names.values())):
        name = spice.bodc2n(code)
        names.pop(name, None)
        names[name] = code
    return {"toolkit": spice.tkvrsn("TOOLKIT"), "names": names}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("naif_ids_html", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(build(args.naif_ids_html.read_text()), indent=2) + "\n",
                           encoding="utf-8", newline="\n")
