"""Compare the supported local pool values with CSPICE in an isolated process."""
import argparse
from pathlib import Path
import json
import math
import re

import spiceypy as spice

from mkgraticule_planet._kernels import DateToken, TextKernelStore, _body_names


def compare(paths):
    spice.kclear()
    store = TextKernelStore()
    try:
        for path in paths:
            spice.furnsh(str(path))
            store.load(path)
        names = set(spice.gnpool("*", 0, 100000, 81))
        if names != set(store.values):
            raise AssertionError(f"pool names differ: {names.symmetric_difference(store.values)}")
        _, preferred, _ = _body_names(store)
        dates = strings = radii = numeric = 0
        max_relative = 0.
        for key, native in store.values.items():
            count, kind = spice.dtpool(key)
            assert count == len(native), key
            if kind == "C":
                expected = list(spice.gcpool(key, 0, count, 81))
                assert [v.rstrip() for v in native] == expected, key
                strings += 1
                continue
            expected = spice.gdpool(key, 0, count)
            for value, ref in zip(native, expected):
                if isinstance(value, DateToken):
                    dates += 1
                else:
                    assert math.isclose(value, ref, rel_tol=2e-15, abs_tol=0), (key, value, ref)
                    if ref:
                        max_relative = max(max_relative, abs(value - ref) / abs(ref))
            numeric += 1
            match = re.fullmatch(r"BODY(-?\d+)_RADII", key)
            if match:
                code = int(match[1])
                assert len(native) == 3 and tuple(spice.bodvcd(code, "RADII", 3)[1]) == native
                with spice.no_found_check():
                    canonical, found = spice.bodc2n(code)
                assert preferred.get(code) == (canonical if found else None), (code, canonical)
                radii += 1
        aliases, preferred, version = _body_names(store)
        for name, code in aliases.items():
            assert spice.bodn2c(name) == code, name
        for code, name in preferred.items():
            assert spice.bodc2n(code) == name, (code, name)
        return dict(sources=store.sources, variables=len(names), numeric_variables=numeric,
                    string_variables=strings, retained_date_tokens=dates, radii_bodies=radii,
                    verified_names=len(aliases), verified_preferred=len(preferred), max_relative_error=max_relative,
                    toolkit=spice.tkvrsn("TOOLKIT"), spiceypy=spice.__version__, reader="1")
    finally:
        spice.kclear()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernels", nargs="+", type=Path)
    print(json.dumps(compare(parser.parse_args().kernels), indent=2))
