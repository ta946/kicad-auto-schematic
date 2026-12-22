import hashlib
import unittest

from kicad_auto.drawing.generate import read_source, serialize, set_at
from kicad_auto.drawing.routing import draw
from kicad_auto.sexpr import kid, kids, parse_sexpr, val


class GenerationTests(unittest.TestCase):
    def test_quoted_atoms(self):
        sample = '(symbol "R" (property "Value" "12") (unit 1) (pin "π"))'
        encoded = serialize(parse_sexpr(sample, preserve_quotes=True))
        self.assertIn("(unit 1)", encoded)
        self.assertIn('(property "Value" "12")', encoded)
        self.assertEqual(parse_sexpr(encoded), parse_sexpr(sample))

    def test_refuse_unhandled_wiring(self):
        source = b"(kicad_sch (wire))"
        with self.assertRaisesRegex(ValueError, "Unsupported sheet"):
            read_source(source, dict(source_sha256=hashlib.sha256(source).hexdigest()))

    def test_stale_layout(self):
        with self.assertRaisesRegex(ValueError, "hashes differ"):
            read_source(b"", dict(source_sha256="stale"))

    def test_parallel_branches(self):
        def route(names):
            root = parse_sexpr("(kicad_sch (uuid 00000000-0000-0000-0000-000000000001))")
            symbols = {}
            for i, name in enumerate(names):
                x = 10 * i
                marker = parse_sexpr(f"""(global_label "{name}" (at {x} 10 90)
                                      (effects (font (size 1 1))))""")
                root.append(marker)
                symbols[f"C{i}"] = parse_sexpr(f"(symbol (at {x} 14 0))"), {"1": marker}
            plan = dict(sections=[dict(title="bank", references=list(symbols))])
            draw(root, symbols, [], set_at, plan)
            return root

        root = route(["VDD"] * 3)
        self.assertEqual(len(kids(root, "junction")), 1)
        self.assertEqual(len(kids(root, "wire")), 5)
        self.assertEqual(len(kids(root, "global_label")), 1)
        self.assertEqual(root, route(["VDD"] * 3))
        for wire in kids(root, "wire"):
            a, b = kids(kid(wire, "pts"), "xy")
            self.assertTrue(a[1] == b[1] or a[2] == b[2])
            self.assertGreater(val(kid(wire, "stroke"), "width"), 0)
        split = route(["VDD", "GND", "VDD"])
        self.assertEqual(len(kids(split, "wire")), 3)
        self.assertEqual(len(kids(split, "global_label")), 3)
        self.assertFalse(kids(split, "junction"))
