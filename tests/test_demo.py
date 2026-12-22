import argparse
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from kicad_auto.cli import add_cli_argument, main
from kicad_auto.demo import copy_example


class IndicatorDemoTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name) / "example with spaces"

    def test_copy_preserves_existing_work(self):
        copy_example(self.output)
        board = self.output / "after" / "indicator.kicad_pcb"
        self.assertTrue(board.is_file())
        self.assertEqual(len([p for p in self.output.rglob("*") if p.is_file()]), 15)
        board.write_text("changed")
        with self.assertRaises(FileExistsError):
            copy_example(self.output)
        self.assertEqual(board.read_text(), "changed")

    def test_reports_show_the_same_circuit_changes(self):
        parser = argparse.ArgumentParser()
        add_cli_argument(parser)
        cli = parser.parse_args([]).cli
        if not shutil.which(cli):
            self.skipTest("Requires KiCad CLI")
        self.assertEqual(main(["demo", "--output", str(self.output)]), 0)
        for kind, pin, category in (("schematic", "Pin", "Wiring"), ("pcb", "Pad", "Copper")):
            with self.subTest(kind=kind):
                folder = self.output / kind
                report = json.loads((folder / "comparison.json").read_text(encoding="utf8"))
                self.assertTrue(report["before"].startswith("before/"))
                self.assertTrue(report["after"].startswith("after/"))
                self.assertIn(category, report["counts"])
                changes = {
                    (d["item"], d["field"]): (d["before"], d["after"])
                    for d in report["differences"]
                    if d["category"] in report["important_categories"]
                }
                self.assertEqual(changes["TP1", f"{pin} 1 net"], (["/VIN"], ["/LED_A"]))
                self.assertEqual(changes["R1", "Value"], (["330"], ["680"]))
                self.assertIn("D1", {item for item, field in changes if field == "at"})
                html = (folder / "comparison.html").read_text(encoding="utf8")
                self.assertEqual(html.count("data:image/svg+xml;base64,"), 2)
                self.assertNotIn(str(self.output), html)
