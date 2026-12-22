import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kicad_auto.comparison.diff_locations import Locations
from kicad_auto.comparison.diff_report import cells, navigation
from kicad_auto.comparison.kicad_diff import snapshot


class LocationTests(unittest.TestCase):
    def test_navigation_uses_both_revisions(self):
        old, new = Locations(), Locations()
        old.parts["R1"] = (4, 5)
        new.parts["R1"] = (55, 6)
        d = dict(category="Placement", item="R1", field="at", before=["4 5 0"], after=["55 6 0"])
        self.assertIn('data-bounds="[[4, 5, 4, 5], [55, 6, 55, 6]]"', navigation(d, (old, new)))
        self.assertEqual(navigation(d, None), "")

    def test_paired_label_target_is_specific_and_escaped(self):
        old, new = Locations(), Locations()
        key = "Wiring", "Sheet", "label"
        a = "(label '<X>' (at 10 12 0))"
        b = "(label '<X>' (at 14 12 0))"
        c = "(label 'GND' (at 99 98 0))"
        old.objects[key, a].append((10, 12))
        new.objects[key, b].append((14, 12))
        new.objects[key, c].append((99, 98))
        d = dict(category="Wiring", item="Sheet", field="label", before=[a], after=[b, c])
        output = cells(d, (old, new))
        self.assertIn('data-bounds="[[10, 12, 10, 12], [14, 12, 14, 12]]"', output)
        self.assertIn('data-bounds="[null, [99, 98, 99, 98]]"', output)
        self.assertNotIn("<X>", output)
        self.assertNotIn("data-bounds", cells(d))

    def index(self, text, suffix=".kicad_sch"):
        self.locations = Locations()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ("sample" + suffix)
            path.write_text(text)
            return snapshot(path, "cli", self.locations)

    def target(self, category, item, field, values=("changed",)):
        return self.locations.locate(dict(category=category, item=item, field=field), values)

    @patch("kicad_auto.comparison.kicad_diff.export_pins", return_value={})
    def test_pin_and_field(self, pins):
        self.index("""(kicad_sch (lib_symbols (symbol "lib:R"
          (symbol "R_1_1" (pin passive line (at -5 0 0) (number "2")))))
          (symbol (lib_id "lib:R") (at 40 50 90)
          (property "Reference" "R1") (property "Value" "2k" (at 41 51 0))))""")
        self.assertEqual(self.target("Components", "R1", "Value"), (40, 50, 40, 50))
        self.assertEqual(self.target("Electrical", "R1", "Pin 2 net"), (40, 55, 40, 55))
        self.assertEqual(self.target("Fields", "R1", "Value"), (41, 51, 41, 51))
        self.assertIsNone(self.target("Placement", "R1", "at", []))

    def test_rotated_pad_and_track(self):
        records = self.index(
            """(kicad_pcb (footprint "R" (at -20 50 90)
          (property "Reference" "R1") (pad "3" smd rect (at 2 1)))
          (segment (start -2 2) (end 1 8) (net "A")))""",
            ".kicad_pcb",
        )
        self.assertEqual(self.target("Electrical", "R1", "Pad 3 net"), (-19, 48, -19, 48))
        key = ("Copper", "A", "segment")
        self.assertEqual(self.target(*key, records[key]), (-2, 2, 1, 8))

    @patch("kicad_auto.comparison.kicad_diff.export_pins", return_value={})
    def test_individual_label_excludes_property_coordinates(self, pins):
        records = self.index("""(kicad_sch (label "GND" (at 4 5 0) (property "x" "x" (at 0 0 0)))
          (label "GND" (at 99 87 0)))""")
        key = ("Wiring", "Sheet", "label")
        self.assertEqual(self.target(*key, records[key][:1]), (4, 5, 4, 5))
        self.assertEqual(self.target(*key, records[key]), (4, 5, 99, 87))
        self.assertIsNone(self.target("Settings", "Sheet", "paper"))
