"""Mandatory in the CSPICE reference job. Every run owns its own kernel pool."""
import sys
import tempfile
import unittest
from pathlib import Path

import spiceypy as spice

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks"))
from validate_spice import compare
from mkgraticule_planet._kernels import DateToken, TextKernelStore, _resolve_body

PCK = ROOT / "src/mkgraticule_planet/data/generic_kernels/pck/pck00011.tpc"


class SpiceReference(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        spice.kclear()
        self.addCleanup(spice.kclear)

    def test_all_generic_values_and_body_names(self):
        result = compare([PCK])
        self.assertEqual(result["radii_bodies"], 95)
        self.assertEqual(result["variables"], 528)

    def test_assignment_order_types_names_and_masking(self):
        first = self.root / "constants"
        first.write_text("\\begindata\nX = (1D1, 2d0)\nX += 3E-1\nx = 5e+1\n"
                         "STRINGS = ( 'It''s', 'two //', ' elements' )\n\\begintext\nX = 999\n"
                         "\\begindata\nDATES = ( 10 @1972-JAN-1 )\nNAIF_BODY_NAME += ' Alias   X'\n"
                         "NAIF_BODY_CODE += -12345\n", newline="\r\n")
        last = self.root / "override.tf"
        last.write_text("KPL/FK\n\\begindata\nX = 7\nX += (8, 9)\n"
                        "NAIF_BODY_NAME += ('PHOBOS' 'New Moon' ' Alias   X')\n"
                        "NAIF_BODY_CODE += (1234 301 1234)\n")
        result = compare([PCK, first, last])
        self.assertEqual(result["retained_date_tokens"], 1)
        store = TextKernelStore()
        for path in (first,last):
            store.load(path)
            spice.furnsh(str(path))
        self.assertIsInstance(store.values["DATES"][1], DateToken)
        for spelling in (" aLiAs    x", "PHOBOS", "moon", "NEW MOON"):
            code, name, _ = _resolve_body(store, spelling)
            self.assertEqual(code, spice.bodn2c(spelling))
            self.assertEqual(name, spice.bodc2n(code))
        for code in (-12345, 401, 9901234, 1234):
            with spice.no_found_check():
                name, found = spice.bodc2n(code)
            self.assertEqual(_resolve_body(store, code)[1], name if found else None)

    def test_rejected_assignments(self):
        path = self.root / "invalid"
        for assignment in ("X=(1 'a')", "X=1\nX+='a'", "X=()", "X=4Q5"):
            with self.subTest(assignment=assignment):
                path.write_text("\\begindata\n" + assignment + "\n")
                with self.assertRaises(ValueError):
                    TextKernelStore().load(path)
                with self.assertRaises(spice.exceptions.SpiceyError):
                    spice.furnsh(str(path))
                spice.kclear()

    def test_unterminated_input_is_stricter_than_n0067(self):
        for assignment in ("X=(1, 2", "X='unfinished"):
            path = self.root / "unterminated"
            path.write_text("\\begindata\n" + assignment + "\n")
            spice.furnsh(str(path))
            with self.assertRaises(ValueError):
                TextKernelStore().load(path)
            spice.kclear()
