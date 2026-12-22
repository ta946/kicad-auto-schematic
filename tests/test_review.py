import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from kicad_auto.analysis.review import compare, markdown


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.groups = dict(
            source_file="demo.kicad_sch",
            source_sha256="synthetic",
            interfaces=[
                dict(net="INPUT", anchors=["U1"], support_components=["R1", "R2"]),
                dict(net="OUTPUT", anchors=["U2"], support_components=["R2"]),
            ],
            rail_only_support=[dict(reference="C1", nets=["GND", "VDD"])],
            unassociated_support=[],
        )
        self.pcb = dict(
            source_schematic="demo.kicad_sch",
            source_pcb="demo.kicad_pcb",
            associations=[
                dict(
                    reference=ref,
                    nets=nets,
                    nearest_anchor="U2",
                    nearest_distance_mm=1.0,
                    proximity_confidence="high",
                )
                for ref, nets in [
                    ("C1", ["GND", "VDD"]),
                    ("R1", ["INPUT"]),
                    ("R2", ["INPUT", "OUTPUT"]),
                ]
            ],
        )

    def test_topology_and_placement(self):
        report = compare(self.groups, self.pcb)
        self.assertIn("revision unverified", markdown(report))
        parts = {row["reference"]: row for row in report["parts"]}
        self.assertEqual(len(parts), 3)
        self.assertEqual(parts["C1"]["status"], "rail only")
        self.assertEqual(parts["R1"]["status"], "nearest IC differs")
        self.assertEqual(set(parts["R2"]["interfaces"]), {"INPUT", "OUTPUT"})
        self.assertEqual(parts["R2"]["status"], "multiple interfaces")

    def test_missing_placement(self):
        self.pcb["associations"] = []
        self.assertEqual(compare(self.groups, self.pcb)["counts"], {"no PCB candidate": 3})

    def test_mixed_sources(self):
        self.groups["connectivity_source"] = "kicadxml"
        with self.assertRaisesRegex(ValueError, "different connectivity"):
            compare(self.groups, self.pcb)

    def test_netlist_pipeline(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            board = out / "board.kicad_pcb"
            board.write_text(
                '(kicad_pcb (footprint "R" (property "Reference" "R1") (at 1 1))'
                '(footprint "IC" (property "Reference" "U1") (at 1 2)))'
            )
            graph = dict(
                source_file="board.kicad_sch",
                source_sha256="test",
                components=[dict(reference=r, value=r) for r in ("U1", "R1")],
                nets={
                    "/local": [dict(reference=r, pin="1") for r in ("U1", "R1")],
                    "alone": [dict(reference="R1", pin="2")],
                },
            )
            path = out / "connectivity.json"
            path.write_text(json.dumps(graph))
            for script, args in [
                ("topology-grouping", [path]),
                ("pcb-association", [path, board]),
                ("review", [out / "grouping.json", out / "pcb_associations.json"]),
            ]:
                subprocess.run(
                    [sys.executable, "-m", "kicad_auto", script, *args, "--output", out], check=True
                )
            report = read(out / "review.json")
            self.assertEqual(report["counts"], {"same IC": 1})
            self.assertEqual(report["parts"][0]["placement"]["nets"], ["/local"])
            self.assertIn("Shared KiCad nets", markdown(report))

    def test_revision(self):
        self.pcb["source_sha256"] = "different"
        with self.assertRaisesRegex(ValueError, "hashes differ"):
            compare(self.groups, self.pcb)

    def test_pipeline_with_coincident_anchors(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            board = out / "test.kicad_pcb"
            board.write_text(
                "(kicad_pcb "
                + "".join(
                    f'(footprint "test" (property "Reference" "{ref}") (at 1 1))'
                    for ref in ["C1", "U1", "U2"]
                )
                + ")"
            )
            analysis = out / "analysis.json"
            analysis.write_text(
                json.dumps(
                    dict(
                        source_file="test.kicad_sch",
                        source_sha256="synthetic",
                        components=[dict(reference=r, value=r) for r in ("C1", "U1", "U2")],
                        global_labels=[
                            dict(name="VDD", matched_pins=[dict(reference=r, pin="1")])
                            for r in ("C1", "U1", "U2")
                        ],
                    )
                )
            )
            for script, args in [
                ("topology-grouping", [analysis]),
                ("pcb-association", [analysis, board]),
                ("review", [out / "grouping.json", out / "pcb_associations.json"]),
            ]:
                subprocess.run(
                    [sys.executable, "-m", "kicad_auto", script, *args, "--output", out], check=True
                )
            report = read(out / "review.json")
            self.assertTrue(report["hash_verified"])
            placed = [row["placement"] for row in report["parts"] if row["placement"]]
            self.assertEqual([p["proximity_confidence"] for p in placed], ["low"])
            self.assertGreater(
                len((out / "pcb_associations.md").read_text(encoding="utf8").splitlines()), 10
            )
