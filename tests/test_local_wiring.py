import unittest

from kicad_auto.drawing.local_wiring import MAX_LENGTH, candidates, distance, find_link, segment


class SearchTests(unittest.TestCase):
    def test_straight_link(self):
        a, b = (0, 0), (8, 0)
        self.assertEqual(find_link(a, b, set(), {a: {(1, 0)}, b: {(9, 0)}}), ((a, b), b))

    def test_facing_labels_force_detour(self):
        a, b = (0, 0), (10, 0)
        path, keep = find_link(a, b, set(), {a: {(1, 0)}, b: {(9, 0)}})
        self.assertEqual(len(path), 4)
        self.assertIn(keep, (a, b))

    def test_avoid_crossing_or_give_up(self):
        a, b = (0, 0), (12, 0)
        wall = set(segment((6, -4), (6, 4)))
        path, _ = find_link(a, b, wall, {a: set(), b: set()})
        self.assertEqual(len(path), 4)
        for p, q in zip(path, path[1:]):
            self.assertTrue(wall.isdisjoint(segment(p, q)))
        self.assertIsNone(find_link(a, b, set(segment((6, -10), (6, 10))), {a: set(), b: set()}))

    def test_bound_and_orthogonality(self):
        for end in [(20, 10), (0, 40), (9, 0), (-4, -4)]:
            paths = list(candidates((0, 0), end))
            self.assertTrue(paths)
            for path in paths:
                self.assertLessEqual(sum(distance(p, q) for p, q in zip(path, path[1:])), MAX_LENGTH)
                for p, q in zip(path, path[1:]):
                    self.assertTrue(p != q and (p[0] == q[0] or p[1] == q[1]))
        for end in [(49, 0), (0, 0)]:
            self.assertFalse(list(candidates((0, 0), end)))


class RoutingTests(unittest.TestCase):
    def build(self, points, obstacle=None):
        from kicad_auto.drawing.generate import set_at
        from kicad_auto.drawing.routing import draw
        from kicad_auto.sexpr import parse_sexpr

        root = parse_sexpr("(kicad_sch (uuid 00000000-0000-0000-0000-000000000001))")
        placements, symbols = {}, {}
        for ref, name, x, y, angle in points:
            x, y = round(x * 1.27, 5), round(y * 1.27, 5)
            marker = ["global_label", name, ["at", x, y, angle], ["effects", ["font", ["size", 1, 1]]]]
            root.append(marker)
            symbols[ref] = (["symbol", ["at", x, y, 0]], {"1": marker})
            placements[ref] = dict(
                pins=[dict(at=[x, y])], boxes={"body": [x - 0.2, y - 0.2, x + 0.2, y + 0.2]}
            )
        if obstacle:
            root.append(obstacle)
        plan = dict(
            grid_mm=1.27,
            connected=True,
            placements=placements,
            sections=[dict(title=r, references=[r]) for r in symbols],
        )
        return root, draw(root, symbols, [], set_at, plan)

    def test_direct_and_one_name(self):
        from kicad_auto.sexpr import kids

        root, report = self.build([("U1", "A", 20, 30, 270), ("C1", "A", 35, 30, 270)])
        self.assertEqual(report["after"], 1)
        self.assertEqual(len(report["links"][0]["path_mm"]), 2)
        self.assertEqual([label[1] for label in kids(root, "global_label")], ["A"])

    def test_aligned_tee_and_no_cycle(self):
        from kicad_auto.sexpr import kids

        root, report = self.build(
            [("R1", "X", 20, 30, 90), ("R2", "X", 36, 30, 90), ("R3", "X", 52, 30, 90)]
        )
        self.assertEqual(len(report["links"]), 2)
        self.assertEqual(len(kids(root, "junction")), 1)
        self.assertEqual(report["after"], 1)

    def test_no_long_or_unrelated_connections(self):
        for a, b, x in [("A", "B", 34), ("VDD", "VDD", 35), ("GND", "GND", 36), ("A", "A", 99)]:
            _, report = self.build([("U1", a, 20, 30, 0), ("U2", b, x, 30, 180)])
            self.assertEqual(report["after"], 2)

    def test_heading_and_off_grid(self):
        head = [
            "text",
            "Heading",
            ["at", 30 * 1.27, 32 * 1.27, 0],
            ["effects", ["font", ["size", 9, 9]]],
        ]
        _, report = self.build([("U1", "A", 20, 30, 270), ("U2", "A", 46, 30, 270)], head)
        self.assertEqual(report["links"], [])
        _, report = self.build([("U1", "A", 20.3, 30, 270), ("U2", "A", 46, 30, 270)])
        self.assertIn("fallback", report)

    def test_centered_heading_reserves_both_sides(self):
        from kicad_auto.drawing.local_wiring import keepouts

        head = ["text", "Heading", ["at", 30, 32, 0], ["effects", ["font", ["size", 2, 2]]]]
        cells = keepouts(["kicad_sch", head], {}, {"placements": {}}, 1)
        self.assertIn((24, 32), cells)
        self.assertIn((36, 32), cells)
        self.assertNotIn((40, 32), cells)
        head[-1].append(["justify", "left"])
        cells = keepouts(["kicad_sch", head], {}, {"placements": {}}, 1)
        self.assertNotIn((24, 32), cells)
        self.assertIn((40, 32), cells)
