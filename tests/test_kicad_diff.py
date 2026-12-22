import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kicad_auto.comparison.kicad_diff import differences, pin_index, snapshot
from tests.fixtures import BOARD, SCH


class RevisionTests(unittest.TestCase):
    def compare(self, a, b, suffix=".kicad_pcb"):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ("design" + suffix)
            path.write_text(a)
            first = snapshot(path, "cli")
            path.write_text(b)
            return differences(first, snapshot(path, "cli"))

    def test_decimal_precision_and_text(self):
        formatted = BOARD.replace("1 2 90", "1.00 2.0 90.0").replace("0.2)", "2e-1)")
        self.assertEqual(self.compare(BOARD, formatted), [])
        self.assertTrue(self.compare(BOARD, formatted.replace("2e-1", "0.20000000001")))
        (row,) = self.compare(BOARD.replace("10k", "1.0"), BOARD.replace("10k", "1"))
        self.assertEqual(row["field"], "Value")

    @patch("kicad_auto.comparison.kicad_diff.export_pins", return_value={})
    def test_omitted_defaults_and_empty_fields(self, pins):
        extra = '(body_style 1) (in_pos_files yes) (property "Description" "" (at 1 1 0))'
        revised = SCH.replace("(at 2 3 0)", "(at 2.00 3) " + extra)
        self.assertFalse(self.compare(SCH, revised, ".kicad_sch"))
        self.assertTrue(self.compare(SCH, revised.replace("files yes", "files no"), ".kicad_sch"))
        self.assertTrue(self.compare(SCH, revised.replace('""', '"new"'), ".kicad_sch"))

    def test_only_isolated_no_connect_names_are_ignored(self):
        def pin(name, count=1, kind="passive+no_connect"):
            return pin_index(
                dict(
                    components=[dict(reference="U3", pins={"2": name})],
                    nets={name: [dict(pin_type=kind)] * count},
                )
            )

        old = "unconnected-(U3-RESV-Pad2)"
        self.assertEqual(pin(old), pin("unconnected-(U3-NC-Pad2)"))
        self.assertNotEqual(pin(old), pin("GND"))
        self.assertNotEqual(pin(old), pin(old, 2))
        self.assertNotEqual(pin(old), pin(old, kind="passive"))

    def test_physical_and_electrical(self):
        changed = (
            BOARD.replace("1 2 90", "3 4 180")
            .replace("0.2)", "0.3)")
            .replace('"GND"', '"VDD"', 1)
            .replace("10k", "20k")
            .replace("size 1", "size 2")
        )
        self.assertEqual(
            {d["category"] for d in self.compare(BOARD, changed)},
            {"Placement", "Copper", "Electrical", "Components", "Pads"},
        )

    def test_ids_net_codes_and_repetition(self):
        self.assertFalse(self.compare(BOARD, BOARD.replace("old", "new")))
        old = BOARD.replace("(kicad_pcb", '(kicad_pcb (net 1 "GND")').replace('(net "GND")', "(net 1)")
        self.assertFalse(self.compare(old, old.replace("(net 1", "(net 2")))
        (row,) = self.compare(
            BOARD, BOARD.replace("(pad", '(pad "1" smd rect (net "GND") (size 1 1)) (pad')
        )[:1]
        self.assertEqual(row["after"], ["GND"])

    @patch("kicad_auto.comparison.kicad_diff.export_pins")
    def test_moved_symbol_and_net(self, pins):
        pins.side_effect = [{"R1": {"1": "GND"}}, {"R1": {"1": "VCC"}}]
        diff = self.compare(SCH, SCH.replace("2 3 0", "3 3 0").replace("xy 1", "xy 0"), ".kicad_sch")
        self.assertEqual([r["category"] for r in diff], ["Electrical", "Placement", "Wiring"])
        self.assertEqual(diff[0]["field"], "Pin 1 net")
