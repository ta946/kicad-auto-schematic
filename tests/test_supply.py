import tempfile
import unittest
from pathlib import Path

from kicad_auto.analysis.pcb_association import read_footprints, supply_matches, supply_pin


def pad(number, net, x):
    return dict(number=number, net=net, x=x, y=0)


class SupplyTests(unittest.TestCase):
    def setUp(self):
        self.graph = dict(
            components=[dict(reference="C1", pins={"1": "VDD", "2": "GND"})],
            nets={
                "VDD": [
                    dict(reference=ic, pin=pin, pin_name=name, pin_type=kind)
                    for ic, pin, name, kind in [
                        ("U1", "1", "VDD", "power_in"),
                        ("U1", "2", "EN", "input"),
                        ("U2", "A", "OUT", "power_out"),
                    ]
                ]
            },
        )
        self.board = {
            "C1": dict(layer="F.Cu", pads=[pad("1", "VDD", 0), pad("2", "GND", 2)]),
            "U1": dict(layer="F.Cu", pads=[pad("1", "VDD", 1), pad("2", "VDD", 0.1)]),
            "U2": dict(layer="F.Cu", pads=[pad("A", "VDD", 2)]),
        }

    def match(self):
        return supply_matches(self.graph, self.board)["C1"]

    def test_rotated_back_pad(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.kicad_pcb"
            path.write_text("""(kicad_pcb (footprint "C" (layer "B.Cu") (at 10 20 90)
                 (property "Reference" "C1")
                 (pad "1" smd rect (at 1 2 180) (net 3 "VDD"))))""")
            fp = read_footprints(path)["C1"]
            self.assertEqual(fp["layer"], "B.Cu")
            self.assertEqual(fp["pads"][0], dict(number="1", net="VDD", x=12, y=19))

    def test_signal_input_and_ground_excluded(self):
        candidate = self.match()["candidates"][0]
        self.assertEqual((candidate["pin"], candidate["distance_mm"]), ("1", 1))

    def test_passive_supply(self):
        self.assertTrue(supply_pin(dict(pin_type="passive", pin_name="VBAT_1", pin="1"), "VBAT"))
        self.assertFalse(supply_pin(dict(pin_type="passive", pin_name="MODE", pin="15"), "VBAT"))

    def test_wrong_cap_net(self):
        self.board["C1"]["pads"][1]["net"] = "VBUS"
        self.assertIsNone(self.match()["target"])

    def test_wrong_ic_net(self):
        self.board["U1"]["pads"][0]["net"] = "VBUS"
        self.assertEqual(self.match()["missing_pins"], ["U1.1"])
        self.assertIsNone(self.match()["target"])

    def test_tie_and_nearby_output(self):
        self.board["U2"]["pads"][0]["x"] = 1
        self.assertIsNone(self.match()["target"])
        self.board["U2"]["pads"][0]["x"] = 1.4
        self.assertEqual(self.match()["target"], "U1")
        self.assertEqual(self.match()["status"], "possible shared use")

    def test_opposite_side(self):
        self.board["U1"]["layer"] = "B.Cu"
        self.assertIsNone(self.match()["target"])

    def test_distance_limit(self):
        for fp in ("U1", "U2"):
            self.board[fp]["pads"][0]["x"] += 4
        self.assertEqual(self.match()["status"], "distant")
