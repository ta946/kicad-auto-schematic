"""Reconstruct and verify a directly labelled KiCad schematic in one run."""

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

from kicad_auto.cli import add_cli_argument
from kicad_auto.verification.verify import digest


def reconstruct(source, project, output, cli, pcb=None, overrides=None):
    inputs = {"source": source, "project": project, "pcb": pcb, "overrides": overrides}
    data = {name: path.read_bytes() for name, path in inputs.items() if path}
    output.mkdir(parents=True, exist_ok=False)
    stages = output / "analysis"
    stages.mkdir()
    manifest = dict(
        status="running",
        inputs={name: dict(file=inputs[name].name, sha256=digest(raw)) for name, raw in data.items()},
        steps=[],
    )

    def save():
        (output / "run.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")

    def run(script, *args, destination=stages):
        print(f"Running {script}", flush=True)
        command = [
            sys.executable,
            "-m",
            "kicad_auto",
            script.replace("_", "-"),
            *args,
            "--output",
            destination,
        ]
        with (output / "run.log").open("ab") as log:
            log.write(f"\n--- {script} ---\n".encode())
            log.flush()
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
        manifest["steps"].append(dict(stage=script, exit_code=result.returncode))
        save()
        result.check_returncode()

    save()
    try:
        with tempfile.TemporaryDirectory() as folder:
            temp = Path(folder)
            original = temp / "source.kicad_sch"
            settings = temp / "source.kicad_pro"
            original.write_bytes(data["source"])
            settings.write_bytes(data["project"])
            graph = stages / "connectivity.json"
            run("connectivity", original, "--cli", cli)
            run("topology_grouping", graph)
            options = []
            if pcb:
                board = temp / "board" / pcb.name
                board.parent.mkdir()
                board.write_bytes(data["pcb"])
                run("pcb_association", graph, board)
                run("review", stages / "grouping.json", stages / "pcb_associations.json")
                options.extend(["--review", stages / "review.json"])
            if overrides:
                choices = temp / "overrides.json"
                choices.write_bytes(data["overrides"])
                options.extend(["--overrides", choices])
            run("functional_blocks", graph, *options)
            run("layout", original, stages / "blocks.json", "--circuits", stages / "circuits.json")
            draft = temp / "draft.kicad_sch"
            run(
                "generate",
                original,
                stages / "layout.json",
                "--report",
                stages / "wiring.json",
                destination=draft,
            )
            results = output / "verification"
            run(
                "verify",
                original,
                draft,
                "--project",
                settings,
                "--cli",
                cli,
                "--freeze",
                destination=results,
            )
            report = json.loads((results / "verification.json").read_text(encoding="utf8"))
            archive = results / "verified.zip"
            checksum = digest(archive.read_bytes())
            if (
                report["status"] != "PASS"
                or report["source"]["sha256"] != digest(data["source"])
                or report["draft"]["sha256"] != digest(draft.read_bytes())
                or checksum != (results / "verified.sha256").read_text().split()[0]
            ):
                raise ValueError("Verification output did not match the current run")
            with ZipFile(archive) as z:
                if (
                    z.testzip()
                    or z.read("reconstructed.kicad_sch") != draft.read_bytes()
                    or z.read("reconstructed.kicad_pro") != data["project"]
                ):
                    raise ValueError("Archive contents differ from verified inputs")
            (output / "reconstructed.kicad_sch").write_bytes(draft.read_bytes())
            (output / "reconstructed.kicad_pro").write_bytes(data["project"])
            manifest.update(
                status="PASS",
                schematic_sha256=report["draft"]["sha256"],
                archive_sha256=checksum,
                kicad_version=report["version"],
            )
    except Exception:
        manifest["status"] = "FAIL"
        raise
    finally:
        save()


def main(argv=None, *, default_output=None):
    direct = default_output is not None
    parser = argparse.ArgumentParser(
        prog="generate.py" if direct else "kicad-auto reconstruct", description=__doc__
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("--project", required=not direct, type=Path)
    parser.add_argument("--pcb", type=Path)
    parser.add_argument("--overrides", type=Path)
    parser.add_argument("--output", required=not direct, default=default_output, type=Path)
    add_cli_argument(parser)
    args = parser.parse_args(argv)
    if args.project is None:
        args.project = args.source.with_suffix(".kicad_pro")
        if not args.project.is_file():
            parser.error("No matching project found. Pass --project path/to/design.kicad_pro")
    try:
        reconstruct(**vars(args))
    except subprocess.CalledProcessError as exc:
        parser.exit(1, f"{exc.cmd[3]} failed. See {args.output / 'run.log'}\n")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print("Verified", args.output / "reconstructed.kicad_sch")
