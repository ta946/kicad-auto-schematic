import unittest

from kicad_auto.analysis.functional_blocks import build_blocks, recognize
from tests.fixtures import graph_of


class BlockTests(unittest.TestCase):
    def test_shared_bus(self):
        result = recognize(graph_of(U1="IC VDD I2C_SDA", U2="IC VDD I2C_SDA", R1="R I2C_SDA VDD"))
        r = result["parts"]["R1"]
        self.assertEqual(r["role"], "I2C pull-up")
        self.assertIsNone(r["target"])
        self.assertEqual(r["candidates"], ["U1", "U2"])

    def test_bridge(self):
        result = recognize(graph_of(U1="IC A", U2="IC B", D1="D A B"))
        self.assertEqual(result["parts"]["D1"]["basis"], "shared")
        self.assertEqual(len(result["interfaces"]), 2)

    def test_passive_path(self):
        parts = recognize(graph_of(U1="IC VDD", R1="R VDD A", D1="LED A K", Q1="NPN K"))["parts"]
        self.assertEqual(parts["R1"]["target"], "Q1")
        self.assertEqual(parts["R1"]["role"], "LED series resistor")

    def test_divider(self):
        parts = recognize(
            graph_of(U1="IC GND VBAT VBAT_SENSE", R1="R VBAT VBAT_SENSE", R2="R GND VBAT_SENSE")
        )["parts"]
        self.assertEqual(parts["R1"]["role"], "sense divider")
        self.assertEqual(parts["R2"]["role"], "sense divider")


class PlacementTests(unittest.TestCase):
    def setUp(self):
        self.graph = graph_of(U1="IC VDD GND", U2="IC GND", C1="C VDD GND")
        self.placement = dict(nearest_anchor="U1", proximity_confidence="medium", nearest_distance_mm=3)
        self.review = dict(
            hash_verified=True,
            source_sha256="example",
            source_pcb="test",
            connectivity_source="kicadxml",
            parts=[
                dict(
                    reference="C1",
                    placement=self.placement,
                    labelled_nets=["VDD", "GND"],
                    status="rail only",
                )
            ],
        )

    def test_supply_match_required(self):
        self.assertEqual(build_blocks(self.graph, self.review)["blocks"]["U1"], ["U1", "C1"])
        self.placement["nearest_anchor"] = "U2"
        self.assertEqual(build_blocks(self.graph, self.review)["unassigned"], ["C1"])
        self.placement.update(nearest_anchor="U1", proximity_confidence="low")
        self.assertEqual(build_blocks(self.graph, self.review)["unassigned"], ["C1"])

    def test_stale_review(self):
        self.review["source_sha256"] = "different"
        with self.assertRaisesRegex(ValueError, "Regenerate"):
            build_blocks(self.graph, self.review)

    def test_override_and_release(self):
        moved = build_blocks(self.graph, self.review, {"C1": "U2"})
        self.assertEqual(moved["parts"]["C1"]["original_target"], "U1")
        self.assertEqual(moved["blocks"]["U2"], ["U2", "C1"])
        self.assertEqual(moved["parts"]["C1"]["nets"], ["GND", "VDD"])
        released = build_blocks(self.graph, self.review, {"C1": None})
        self.assertEqual(released["unassigned"], ["C1"])
        for invalid in [{"C1": "U3"}, {"U1": "U2"}, {"C3": None}]:
            with self.assertRaises(ValueError):
                build_blocks(self.graph, self.review, invalid)

    def test_shared_override_keeps_interface(self):
        graph = graph_of(U1="IC A", U2="IC A", R1="R A GND")
        before = build_blocks(graph)
        after = build_blocks(graph, overrides={"R1": "U1"})
        self.assertEqual(before["interfaces"], after["interfaces"])
        self.assertEqual(after["parts"]["R1"]["candidates"], ["U1", "U2"])

    def test_new_pad_evidence_takes_priority_over_origin(self):
        self.graph = graph_of(U1="IC VDD GND", U2="IC VDD GND", C1="C VDD GND")
        evidence = dict(rail="VDD", target="U2", candidates=[dict(anchor="U2", pin="1", distance_mm=1)])
        self.review["supply_matches"] = {"C1": evidence}
        result = build_blocks(self.graph, self.review)
        self.assertEqual(result["parts"]["C1"]["target"], "U2")
        self.assertEqual(build_blocks(self.graph, self.review, {"C1": None})["unassigned"], ["C1"])
        evidence["target"] = None
        self.assertEqual(build_blocks(self.graph, self.review)["unassigned"], ["C1"])
