import unittest
from unittest.mock import patch

from kicad_auto.analysis.circuits import recognize_circuits
from kicad_auto.analysis.functional_blocks import build_blocks
from kicad_auto.drawing.placement_patterns import frame, pattern_frame, select
from kicad_auto.drawing.routing import pack
from tests.fixtures import graph_of, indicator


def component(*positions):
    return dict(angle=0, pins=[dict(number=str(i), at=xy) for i, xy in enumerate(positions, 1)])


class PatternTests(unittest.TestCase):
    def test_led_collector_alignment(self):
        graph = indicator()
        blocks = build_blocks(graph)
        geometry = {
            "D2": component((-3, 0), (3, 0)),
            "Q7": component((-4, 0), (2, 4), (2, -4)),
            "R99": component((0, -3), (0, 3)),
        }
        report = recognize_circuits(graph, blocks)
        (pattern,) = select(blocks, report, geometry, 1).values()
        self.assertEqual(pattern["angles"], {"R99": 0, "D2": 90})
        self.assertEqual(pattern["offsets"]["Q7"][0], -2)
        self.assertEqual(pattern["links"], [["R99", "D2", "P"], ["D2", "Q7", "N"]])

    def test_divider_and_override(self):
        graph = graph_of(U1="IC GND VBAT ADC", R1="R ADC VBAT", R2="R ADC GND", C1="C GND ADC")
        geometry = dict.fromkeys(["R1", "R2", "C1"], component((0, -3), (0, 3)))
        blocks = build_blocks(graph)
        report = recognize_circuits(graph, blocks)
        (pattern,) = select(blocks, report, geometry, 1).values()
        self.assertEqual(pattern["angles"], {"R1": 180, "R2": 0, "C1": 180})
        self.assertEqual(pattern["offsets"]["R2"][1], pattern["offsets"]["C1"][1])
        for target in (None, "U1"):
            custom = build_blocks(graph, overrides={"C1": target})
            self.assertEqual(select(custom, report, geometry, 1), {})

    def test_frame_accounts_for_fields(self):
        self.assertEqual(
            frame({"R1": [-1, 5], "C1": [5, 5]}, {"R1": [3, 4, 2, 1], "C1": [1, 2, 6, 4]}),
            (15, 8, {"R1": [3, 4], "C1": [9, 4]}),
        )

    def test_supply_side_and_unique_shared_placement(self):
        graph = graph_of(U1="IC VDD GND", U2="IC VDD GND", C1="C VDD GND", C2="C VDD GND")
        blocks = build_blocks(graph)
        for ref in ("C1", "C2"):
            blocks["parts"][ref].update(basis="supply pad distance", target="U1", supply_pin="1")
            blocks["blocks"]["U1"].append(ref)
            blocks["unassigned"].remove(ref)
        blocks["supply_matches"] = {
            r: dict(
                target="U1",
                rail="VDD",
                status="possible shared use",
                candidates=[dict(anchor="U1"), dict(anchor="U2")],
            )
            for r in ("C1", "C2")
        }
        report = recognize_circuits(graph, blocks)
        geometry = dict(
            U1=component((-7, 5), (7, 5)),
            U2=component((7, 5), (-7, 5)),
            C1=component((0, -3), (0, 3)),
            C2=component((0, -3), (0, 3)),
        )
        (pattern,) = select(blocks, report, geometry, 1).values()
        _, _, offsets = pattern_frame(pattern, dict.fromkeys(geometry, [5, 5, 5, 5]), 84)
        self.assertEqual(set(offsets), {"U1", "C1", "C2"})
        self.assertLess(offsets["C1"][0], offsets["U1"][0])
        self.assertGreater(offsets["C2"][1] - offsets["C1"][1], 10)

    def test_pullups_supply_up(self):
        g = graph_of(U1="IC VDD I2C_SCL I2C_SDA", R1="R I2C_SCL VDD", R2="R VDD I2C_SDA")
        blocks = build_blocks(g)
        for ref in ("R1", "R2"):
            blocks["parts"][ref].update(target=None, basis="shared")
            blocks["unassigned"].append(ref)
            blocks["blocks"]["U1"].remove(ref)
        geo = dict.fromkeys(["R1", "R2"], component((0, -3), (0, 3)))
        (pattern,) = select(blocks, recognize_circuits(g, blocks), geo, 1).values()
        self.assertEqual(pattern["angles"], {"R1": 180, "R2": 0})

    def test_usb_parallel_branches(self):
        g = graph_of(
            J1="USB CC1 CC2 VBUS GND",
            D1="D_TVS CC1 GND",
            D2="D_TVS CC2 GND",
            R1="R CC1 GND",
            R2="R CC2 GND",
            U1="IC VBUS GND",
        )
        blocks = build_blocks(g)
        geo = dict.fromkeys(["R1", "R2", "D1", "D2"], component((0, -3), (0, 3)))
        (pattern,) = select(blocks, recognize_circuits(g, blocks), geo, 1).values()
        pos = pattern["offsets"]
        self.assertEqual(pos["D1"][1], pos["R1"][1])
        self.assertNotEqual(pos["D1"][1], pos["R2"][1])

    def test_usb_supply_clamp_has_its_own_channel(self):
        g = graph_of(
            J1="USB CC1 CC2 VBUS GND",
            D1="D_TVS CC1 GND",
            D2="D_TVS CC2 GND",
            D3="D_TVS VBUS GND",
            R1="R CC1 GND",
            R2="R CC2 GND",
            U1="IC VBUS GND",
        )
        blocks = build_blocks(g)
        geo = dict.fromkeys(["R1", "R2", "D1", "D2", "D3"], component((0, -3), (0, 3)))
        (pattern,) = select(blocks, recognize_circuits(g, blocks), geo, 1).values()
        pos = pattern["offsets"]
        self.assertGreater(pos["D3"][1], pos["D2"][1])
        self.assertLess(pos["D3"][0], pos["J1"][0])
        for clamp in ("D1", "D2"):
            self.assertGreaterEqual(pos["D3"][0] - pos[clamp][0], 18)

    def test_compact_spacing_and_overflow(self):
        refs = [f"R{i}" for i in range(10)]
        plan = dict(
            collisions=[],
            columns=[dict(name="column", x=0)],
            sections=[dict(rect=[0], references=[r], title=r) for r in refs],
            placements=dict.fromkeys(refs, {}),
        )
        symbols = dict.fromkeys(refs, (None, {}))
        with patch("kicad_auto.drawing.routing.footprint", return_value=([2, 8, 2, 8], True)):
            self.assertEqual(pack(plan, symbols), pack(plan, symbols, section_gap=3))
        with patch("kicad_auto.drawing.routing.footprint", return_value=([2, 20, 2, 20], True)):
            with self.assertRaisesRegex(ValueError, "exceeds available"):
                pack(plan, symbols)

    def test_stale_circuit_report(self):
        with self.assertRaisesRegex(ValueError, "different schematics"):
            select(dict(source_sha256="new"), dict(source_sha256="old"), {}, 1)
