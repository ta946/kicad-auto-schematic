import unittest

from kicad_auto.drawing.connected_layout import arrange, links, place, spans, validate


class ConnectedTests(unittest.TestCase):
    def test_pin_span(self):
        points = {"A": {"u": [(1, 2), (5, 2)], "v": [(2, 3)]}, "internal": {"u": [(0, 0)]}}
        points.update(GND=points["A"], VDD=points["A"], VBUS=points["A"])
        nets = links(points)
        self.assertEqual(spans(nets, {"u": (5, 5), "v": (10, 10)}), {"A": 12, "VBUS": 12})

    def test_deterministic_and_connected(self):
        sizes = {g: (42, 24) for g in "ABCD"}
        nets = links({"X": {"A": [(42, 10)], "D": [(0, 10)]}})
        result = place(sizes, nets)
        self.assertEqual(place(dict(reversed(list(sizes.items()))), nets), result)
        self.assertEqual(spans(nets, result)["X"], 5)

    def test_invalid_rectangles(self):
        for pos in [(10, 10), (401, 286), (440, 30), (20, 40)]:
            with self.assertRaises(ValueError):
                validate({"a": (40, 30), "b": (30, 30)}, {"a": (20, 40), "b": pos})

    def test_translate_whole_groups_and_split_unrelated_parts(self):
        from kicad_auto.drawing.routing import pack

        placements = {}
        symbols = {}
        for i, r in enumerate(["U1", "C1", "R1", "R2"]):
            placements[r] = dict(
                at=[0, 0],
                boxes={"body": [-1, -1, 1, 1]},
                pin_labels=[],
                pins=[dict(number="1", at=[1.27, 0])],
            )
            symbols[r] = (None, {"1": ["global_label", "X" if i % 2 else "Y"]})
        parts = dict(R1=dict(nets=["GND", "Y"]), R2=dict(nets=["X", "GND"]))
        plan = dict(
            placements=placements,
            sections=[
                dict(title="Pair", references=["U1", "C1"]),
                dict(title="Other / unassigned", references=["R1", "R2"]),
            ],
        )
        origins = {r: (1.27 * (20 + 15 * i), 25.4, False) for i, r in enumerate(placements)}
        arrange(plan, parts, origins, dict.fromkeys(placements, [3] * 4), symbols)
        final, headings = pack(plan, symbols)
        self.assertEqual(len(headings), 3)
        for section, (title, col, row, size) in zip(plan["sections"], headings):
            x, y, width, _ = section["rect"]
            self.assertAlmostEqual(col * 1.27, x + width / 2)
            self.assertAlmostEqual(row * 1.27, y + 4 * 1.27)
            self.assertLess(len(title) * size, width)
        self.assertAlmostEqual(final["C1"][0] - final["U1"][0], 15 * 1.27)
        self.assertNotEqual(placements["R1"]["section"], placements["R2"]["section"])
        for item in placements.values():
            self.assertAlmostEqual(item["pins"][0]["at"][0] - item["at"][0], 1.27)
        self.assertEqual(set(plan["spans_mm"]), {"X", "Y"})
