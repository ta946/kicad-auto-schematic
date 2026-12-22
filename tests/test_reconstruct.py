import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kicad_auto.reconstruct import reconstruct


class PipelineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="spaces in path ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.source = self.base / "input.kicad_sch"
        self.project = self.base / "settings.kicad_pro"
        self.source.write_bytes(b"original")
        self.project.write_bytes(b"settings")
        self.out = self.base / "new output"

    def test_existing_output_untouched(self):
        self.out.mkdir()
        marker = self.out / "run.json"
        marker.write_bytes(b"previous")
        with self.assertRaises(FileExistsError):
            reconstruct(self.source, self.project, self.out, "unused")
        self.assertEqual(marker.read_bytes(), b"previous")

    def test_failed_verification_withholds_draft(self):
        def fake_stage(command, **kwargs):
            self.assertEqual(command[1:3], ["-m", "kicad_auto"])
            stage = command[3]
            if stage == "generate":
                Path(command[-1]).write_bytes(b"unverified draft")
            if stage == "verify":
                self.assertEqual(Path(command[4]).read_bytes(), b"original")
                self.assertEqual(Path(command[5]).read_bytes(), b"unverified draft")
                self.assertNotEqual(Path(command[4]), self.source)
            return subprocess.CompletedProcess(command, int(stage == "verify"))

        with patch("kicad_auto.reconstruct.subprocess.run", side_effect=fake_stage):
            with self.assertRaises(subprocess.CalledProcessError):
                reconstruct(self.source, self.project, self.out, "unused")
        self.assertFalse((self.out / "reconstructed.kicad_sch").exists())
        self.assertEqual(self.source.read_bytes(), b"original")
        run = json.loads((self.out / "run.json").read_text())
        self.assertEqual(run["status"], "FAIL")
        self.assertEqual(
            [s["stage"] for s in run["steps"]],
            ["connectivity", "topology_grouping", "functional_blocks", "layout", "generate", "verify"],
        )

    def test_missing_input_leaves_no_run(self):
        with self.assertRaises(FileNotFoundError):
            reconstruct(self.source, self.project, self.out, "unused", pcb=self.base / "missing")
        self.assertFalse(self.out.exists())
