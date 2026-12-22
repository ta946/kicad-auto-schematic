import unittest

from kicad_auto.verification.equivalence import graph_checks, inventory_checks


def graph(*nets):
    refs = sorted(set("".join(nets)))
    return dict(
        missing_pins=[],
        components=[dict(reference=r, value="test", footprint="", lib_id="P") for r in refs],
        nets={
            f"N{i}": [dict(reference=r, pin="1", pin_name="", pin_type="passive") for r in group]
            for i, group in enumerate(nets)
        },
    )


class EquivalenceTests(unittest.TestCase):
    def test_order_independent(self):
        self.assertEqual(graph_checks(graph("AB", "C"), graph("BA", "C")), [])

    def test_split_and_merge(self):
        self.assertTrue(any("Open" in s for s in graph_checks(graph("AB"), graph("A", "B"))))
        self.assertTrue(any("Short" in s for s in graph_checks(graph("A", "B"), graph("AB"))))

    def test_swapped_pins_same_counts(self):
        issues = graph_checks(graph("AB", "CD"), graph("AC", "BD"))
        self.assertEqual(sum("Open" in s for s in issues), 2)
        self.assertEqual(sum("Short" in s for s in issues), 2)

    def test_missing_part(self):
        self.assertIn("Missing component B", graph_checks(graph("AB"), graph("A")))

    def test_isolated_pin(self):
        draft = graph("A")
        draft["nets"]["N0"][0]["pin_type"] += "+no_connect"
        self.assertTrue(graph_checks(graph("A"), draft))

    def test_marker_and_flag(self):
        before = {"no-connect": {"id": ("U1", "1")}, "power flag": {"#FLG1": "GND"}}
        after = {"no-connect": {"id": ("U1", "2")}, "power flag": {"#FLG1": "VBAT"}}
        self.assertEqual(len(inventory_checks(before, after)), 2)
