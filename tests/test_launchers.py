import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class DirectLauncherTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="checkout test ")
        self.addCleanup(temp.cleanup)
        self.cwd = Path(temp.name)

    def launch(self, script, *args):
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        return subprocess.run(
            [sys.executable, "-S", ROOT / script, *args],
            cwd=self.cwd,
            env=env,
            capture_output=True,
            text=True,
        )

    def test_compare_without_install_or_kicad(self):
        demo = ROOT / "src/kicad_auto/examples/indicator"
        args = [demo / side / "indicator.kicad_pcb" for side in ("before", "after")]
        for name in ("comparison", "comparison-2"):
            result = self.launch("compare.py", *args, "--no-visual")
            self.assertEqual(result.returncode, 1, result.stderr)
            report = self.cwd / name / "comparison.json"
            self.assertEqual(json.loads(report.read_text())["type"], "PCB")

    def test_generate_infers_project_and_finds_stage_modules(self):
        source = self.cwd / "input.kicad_sch"
        source.write_text("(kicad_sch)")
        source.with_suffix(".kicad_pro").write_text("{}")
        result = self.launch("generate.py", source, "--cli", "deliberately-missing-cli")
        self.assertEqual(result.returncode, 1, result.stderr)
        log = (self.cwd / "generated/run.log").read_text()
        self.assertIn("kicad-auto connectivity: error:", log)
