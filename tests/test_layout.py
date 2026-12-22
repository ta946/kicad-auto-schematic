import unittest
import xml.etree.ElementTree as ET

from kicad_auto.drawing.layout import layout, row_groups, svg
from kicad_auto.drawing.packing import GRID, collisions, pack_rows
from kicad_auto.drawing.symbol_geometry import measure
from kicad_auto.sexpr import parse_sexpr


class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.lib = parse_sexpr("""(symbol R
            (symbol R_0_1 (rectangle (start -1 2) (end 1 -2)))
            (symbol R_1_1 (pin passive line (at 0 4 270) (length 2) (number 1)))
            (symbol R_2_1 (pin passive line (at 0 20 270) (length 2) (number 2))))""")
        self.sym = parse_sexpr("""(symbol (unit 1) (property Reference R1)
            (property Value "long field value") (property Hidden txt (effects (hide yes))))""")

    def test_rotation_and_units(self):
        geometry = measure(self.lib, self.sym, 90)
        self.assertEqual([pin["at"] for pin in geometry["pins"]], [[-4, 0]])
        self.assertEqual(geometry["body"], [-4.4, -1.4, 2.4, 1.4])

    def test_visible_fields(self):
        geometry = measure(self.lib, self.sym)
        value, ref = geometry["fields"]
        self.assertLess(ref["box"][3], value["box"][1])
        self.assertLess(value["box"][3], geometry["body"][1])
        self.assertLess(geometry["extent"][0], geometry["body"][0])

    def test_arc_extremum(self):
        lib = parse_sexpr("(symbol L (arc (start 0 1) (mid 1 0) (end 0 -1)))")
        self.assertAlmostEqual(measure(lib, self.sym)["body"][2], 1.4)

    def test_grid_and_render(self):
        geo = measure(self.lib, self.sym)
        geometry = {"U1": geo, "C1": geo, "#FLG1": geo}
        blocks = dict(
            source_sha256="test",
            blocks={"U1": ["U1"]},
            unassigned=["C1"],
            parts={"U1": dict(role="controller"), "C1": dict(basis="rail only", nets=["A&B"])},
        )
        plan = layout(blocks, geometry)
        self.assertEqual(plan["placements"].keys(), geometry.keys())
        self.assertEqual(plan["collisions"], [])
        for p in plan["placements"].values():
            for coord in p["at"]:
                self.assertAlmostEqual(coord / GRID, round(coord / GRID))
        ET.fromstring(svg(plan, geometry))
        blocks["blocks"]["U1"].append("C1")
        with self.assertRaisesRegex(ValueError, "Duplicate placement"):
            layout(blocks, geometry)

    def test_text_collision(self):
        p = {
            "R1": {"boxes": {"body": [0, 0, 2, 2], "Value": [0, 3, 6, 4]}},
            "U1": {"boxes": {"body": [5, 2, 7, 5]}},
        }
        self.assertEqual(collisions(p), [["R1.Value", "U1.body"]])

    def test_supply_pair_and_divider_wrap_together(self):
        cap = dict(basis="supply pad distance", target="U1", supply_pin="3")
        resistor = dict(role="sense divider", evidence="VBAT_SENSE")
        parts = dict(C1=cap, R1=resistor, C2=cap, R2=resistor)
        groups = row_groups(list(parts), parts)
        self.assertEqual(pack_rows(groups, dict.fromkeys(parts, 10), 36), [["C1", "C2"], ["R1", "R2"]])
