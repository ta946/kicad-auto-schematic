import unittest

from kicad_auto.analysis.circuits import circuit_markdown, recognize_circuits
from kicad_auto.analysis.functional_blocks import build_blocks
from kicad_auto.analysis.topology_grouping import rail_names
from tests.fixtures import graph_of, indicator


def detect(graph):
    return recognize_circuits(graph, build_blocks(graph))["circuits"]


class CircuitTests(unittest.TestCase):
    def test_named_supply_and_control_signals(self):
        names = {"VDD_AUX", "VDD_EN", "VDD_AUX_SENSE", "VDD_PG", "VDD_OK"}
        self.assertEqual(rail_names(names) & names, {"VDD_AUX"})

    def test_switch_recognition_uses_connections(self):
        graph = graph_of(U1="IC INPUT GND", D1="D_Schottky INPUT CONTACT", SW1="SW CONTACT GND")
        (button,) = detect(graph)
        self.assertEqual(button["kind"], "button")
        self.assertEqual(button["roles"]["switch"], ["SW1"])

    def test_indicator_boundary(self):
        (circuit,) = detect(indicator())
        self.assertEqual(circuit["members"], ["D2", "Q7", "R99"])
        self.assertEqual(circuit["boundary"]["DRIVE"]["outside"], ["U9.2"])
        self.assertEqual(circuit["internal"]["P"], ["D2.2", "R99.2"])

    def test_reversed_led(self):
        g = indicator()
        next(n for n in g["nets"]["P"] if n["reference"] == "D2")["pin_name"] = "K"
        self.assertEqual(detect(g), [])

    def test_filtered_divider(self):
        g = graph_of(
            U1="IC GND VBAT ADC", R2="R ADC VBAT", R3="R GND ADC", C9="C ADC GND", C8="C VBAT GND"
        )
        (circuit,) = detect(g)
        self.assertEqual(circuit["roles"], dict(upper=["R2"], lower=["R3"], filter=["C9"]))
        self.assertEqual(circuit["boundary"]["ADC"]["outside"], ["U1.3"])

    def test_ambiguous_divider(self):
        g = graph_of(R1="R VDD TAP", R2="R VDD TAP", R3="R TAP GND", U1="IC TAP GND")
        self.assertEqual(detect(g), [])

    def test_regulator_needs_power_directions(self):
        graph = graph_of(U1="IC VDD VDD_AUX GND", U2="IC VDD VDD_AUX GND")
        self.assertFalse(detect(graph))
        for net, kind in (("VDD", "power_in"), ("VDD_AUX", "power_out")):
            graph["nets"][net][0]["pin_type"] = kind
        (item,) = detect(graph)
        self.assertEqual(item["id"], "regulator/U1")
        self.assertEqual(len(item["missing"]), 2)

    def test_shared_cap_does_not_move(self):
        g = graph_of(U1="IC VDD VDD_AUX GND", U2="IC VDD_AUX GND", C1="C VDD_AUX GND", C2="C VDD GND")
        g["nets"]["VDD"][0]["pin_type"] = "power_in"
        g["nets"]["VDD_AUX"][0]["pin_type"] = "power_out"
        blocks = build_blocks(g, overrides={"C1": "U2"})
        blocks["supply_matches"] = {
            "C1": dict(
                rail="VDD_AUX",
                target="U2",
                status="possible shared use",
                candidates=[dict(anchor="U2"), dict(anchor="U1")],
            )
        }
        report = recognize_circuits(g, blocks)
        self.assertIn("regulator/U1", report["shared"]["C1"])
        self.assertIn("supply/U2/VDD_AUX", report["shared"]["C1"])
        self.assertEqual(blocks["parts"]["C1"]["target"], "U2")
        self.assertNotIn("C1", blocks["blocks"]["U1"])

    def test_usb_protection_gaps(self):
        g = graph_of(
            J1="USB CC1 CC2 VBUS GND",
            R1="R CC1 GND",
            R2="R CC2 GND",
            D1="D_TVS CC1 GND",
            U1="IC VBUS GND",
        )
        items = {c["id"]: c for c in detect(g)}
        self.assertEqual(items["USB-C/J1/CC1"]["missing"], [])
        self.assertEqual(items["USB-C/J1/CC2"]["missing"], ["clamp"])
        self.assertEqual(items["USB-C/J1/VBUS"]["missing"], ["clamp"])

    def test_matrix_preserves_shared_array(self):
        g = graph_of(
            J2="connector COL1 ROW1",
            U1="ESD_ARRAY COL1 ROW1 GND",
            U3="IC COL1 ROW1 GND",
            R7="R COL1 GND",
            C6="C GND COL1",
        )
        report = recognize_circuits(g, build_blocks(g))
        self.assertEqual(report["shared"]["U1"], ["matrix/J2/COL1", "matrix/J2/ROW1"])
        column, row = report["circuits"]
        self.assertEqual(column["boundary"]["COL1"]["outside"], ["U3.1"])
        self.assertEqual(column["roles"]["shunt"], ["C6"])
        self.assertNotIn("shunt", row["roles"])

    def test_pullups_require_common_rail(self):
        g = graph_of(U1="IC VDD VBAT I2C_SDA I2C_SCL", R1="R I2C_SDA VDD", R2="R I2C_SCL VBAT")
        self.assertFalse(detect(g))

    def test_buck_output(self):
        g = graph_of(U1="IC SW VDD GND", L1="L SW VDD", C1="C VDD GND")
        g["nets"]["SW"][0]["pin_name"] = "SW"
        g["nets"]["VDD"][0]["pin_type"] = "power_out"
        (item,) = detect(g)
        self.assertEqual(item["roles"]["inductor"], ["L1"])
        self.assertEqual(item["missing"], ["output capacitor association"])

    def test_signal_outside_patterns(self):
        g = graph_of(U1="IC BUS GND A", U2="IC BUS GND")
        report = recognize_circuits(g, build_blocks(g))
        self.assertEqual(report["other_signals"], {"BUS": ["U1.1", "U2.1"]})
        self.assertIn("U1.1, U2.1", circuit_markdown(report))

    def test_mismatched_graph(self):
        g = indicator()
        blocks = build_blocks(g)
        blocks["source_sha256"] = "different"
        with self.assertRaisesRegex(ValueError, "differ"):
            recognize_circuits(g, blocks)

    def test_report_shows_control_and_rails(self):
        g = indicator()
        text = circuit_markdown(recognize_circuits(g, build_blocks(g)))
        self.assertIn("from Q7.1 to U9.2", text)
        self.assertIn("VSYS", text)
        self.assertIn("R99.1", text)
