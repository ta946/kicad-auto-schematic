import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from kicad_auto.comparison.compare_kicad import local_arguments, main
from kicad_auto.comparison.diff_report import cells, highlight, html_report, wiring_pairs
from tests.fixtures import BOARD, SCH


class CommandTests(unittest.TestCase):
    def test_reordered_wiring_and_added_label(self):
        first = "(global_label 'SDA' (at 4 5 0))"
        second = "(global_label 'SCL' (at 2 3 0))"
        moved = first.replace("4 5", "6 5")
        renamed = second.replace("SCL", "CLOCK")
        extra = "(global_label '<extra>' (at 8 9 0))"
        before, after = [first, second], [extra, renamed, moved]
        self.assertEqual(
            list(wiring_pairs(before, after)), [(first, moved), (second, renamed), ("", extra)]
        )
        body = cells(dict(category="Wiring", before=before, after=after))
        self.assertIn("<mark>6</mark>", body)
        self.assertIn("<mark>&#x27;CLOCK&#x27;</mark>", body)
        self.assertIn("&lt;extra&gt;", body)
        self.assertIn("2 paired", body)

    def test_shared_endpoint_and_ambiguous_labels(self):
        wire = "(wire (pts (xy 1 2) (xy 3 4)))"
        moved = wire.replace("3 4", "3 5")
        self.assertEqual(list(wiring_pairs([wire], [moved])), [(wire, moved)])
        labels = [f"(label 'GND' (at {i} 2 0))" for i in range(4)]
        pairs = list(wiring_pairs(labels[:2], labels[2:]))
        self.assertEqual(len(pairs), 4)
        self.assertFalse(any(a and b for a, b in pairs))

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.before = self.root / "before.kicad_pcb"
        self.after = self.root / "after.kicad_pcb"
        self.before.write_text(BOARD)
        self.after.write_text(BOARD)

    def command(self, *args):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return main([str(self.before), str(self.after), *args])

    def test_reports_and_protection(self):
        self.assertEqual(self.command(), 0)
        self.after.write_text(BOARD.replace("10k", "<new>"))
        self.assertEqual(self.command("--output", str(self.root)), 1)
        html = (self.root / "comparison.html").read_text(encoding="utf8")
        self.assertIn("&lt;new&gt;", html)
        report = json.loads((self.root / "comparison.json").read_text())
        self.assertEqual(report["differences"][0]["after"], ["<new>"])
        with self.assertRaises(SystemExit) as err:
            self.command("--output", str(self.root))
        self.assertEqual(err.exception.code, 2)

    def test_mixed_rejected(self):
        self.after = self.after.with_suffix(".kicad_sch")
        with self.assertRaises(SystemExit) as err:
            self.command()
        self.assertEqual(err.exception.code, 2)

    def test_local_shortcut_preserves_prior_reports(self):
        config = self.root / "compare.local.json"
        config.write_text(
            json.dumps(dict(default="pcb", pcb=[self.before.name, self.after.name], visual=False))
        )
        first = local_arguments(config)
        self.assertEqual(first[:2], [str(self.before), str(self.after)])
        self.assertNotIn("--visual", first)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(first), 0)
            second = local_arguments(config)
            self.assertEqual(main(second), 0)
        self.assertNotEqual(first[-1], second[-1])
        for args in (first, second):
            self.assertTrue((Path(args[-1]) / "comparison.html").is_file())

    def test_long_definition_focus(self):
        text = "(pin (at 2 3 0)) " * 500
        left, right = highlight(text + "(size 1 2)" + text, text + "(size 1 3)" + text)
        self.assertIn("<mark>2</mark>", left)
        self.assertIn("<mark>3</mark>", right)
        self.assertLess(len(left), 160)
        old, new = highlight("(font)", "(font <script>)")
        self.assertIn("∅", old)
        self.assertIn("&lt;script&gt;", new)

    def test_default_filters_and_all(self):
        self.after.write_text(BOARD.replace('"10k")', '"10k" (at 2 3))'))
        self.assertEqual(self.command(), 0)
        self.assertEqual(self.command("--all", "--output", str(self.root)), 1)
        report = json.loads((self.root / "comparison.json").read_text())
        self.assertEqual(report["counts"], {"Fields": 1})
        default = html_report(report)
        self.assertIn('data-filter="0" hidden', default)
        self.assertNotIn('data-filter="0" hidden', html_report(report, show_all=True))
        for action in ("Important only", "Select all", "Unselect all"):
            self.assertIn(action, default)

    def test_outline_visible_by_default(self):
        self.after.write_text(BOARD[:-1] + ' (gr_line (start 0 0) (end 1 1) (layer "Edge.Cuts")))')
        self.assertEqual(self.command(), 1)

    @patch("kicad_auto.comparison.kicad_diff.export_pins", return_value={})
    def test_schematic(self, pins):
        self.before = self.before.with_suffix(".kicad_sch")
        self.after = self.after.with_suffix(".kicad_sch")
        self.before.write_text(SCH)
        self.after.write_text(SCH.replace("10k", "20k"))
        self.assertEqual(self.command(), 1)
        self.assertEqual(pins.call_count, 2)

    @patch(
        "kicad_auto.comparison.overlay.render",
        return_value='<svg width="1" height="1" viewBox="0 0 1 1"/>',
    )
    def test_visual(self, render):
        self.assertEqual(self.command("--visual", "--output", str(self.root)), 0)
        html = (self.root / "comparison.html").read_text(encoding="utf8")
        self.assertEqual(html.count("data:image/svg+xml;base64,"), 2)
