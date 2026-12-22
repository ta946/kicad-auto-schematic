"""Verify two single-sheet KiCad designs using fresh exports under identical settings."""

import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from kicad_auto.cli import add_cli_argument
from kicad_auto.connectivity import export_graph
from kicad_auto.verification.equivalence import graph_checks, inventory, inventory_checks


def digest(data):
    return hashlib.sha256(data).hexdigest()


def findings(erc):
    result = Counter()
    for sheet in erc["sheets"]:
        for violation in sheet["violations"]:
            items = sorted((item["uuid"], item["description"]) for item in violation["items"])
            key = (
                sheet["uuid_path"],
                violation["severity"],
                violation["type"],
                violation["description"],
                tuple(items),
            )
            result[key] += 1
    return result


def erc_checks(before, after):
    issues = []
    for key in ("included_severities", "ignored_checks", "kicad_version"):
        if before[key] != after[key]:
            issues.append(f"ERC configuration differs for {key}")
    if not {"error", "warning"} <= set(after["included_severities"]):
        issues.append("Incomplete ERC severity coverage")
    old, new = findings(before), findings(after)
    for finding, count in new.items():
        _, severity, kind, description, items = finding
        regressions = count if severity == "error" else count - old[finding]
        if regressions > 0:
            targets = ", ".join(item[1] for item in items)
            issues.append(f"ERC {severity} {kind} ({regressions}) {description} {targets}")
    return issues


def export(cli, folder, raw, project):
    folder.mkdir()
    path = folder / "reconstructed.kicad_sch"
    path.write_bytes(raw)
    path.with_suffix(".kicad_pro").write_bytes(project)
    graph = export_graph(path, cli)
    erc = folder / "erc.json"
    subprocess.run([cli, "sch", "erc", "--format", "json", "-o", erc, path], check=True)
    return graph, json.loads(erc.read_text(encoding="utf8"))


def summary(graph, inv, erc, raw):
    counts = Counter(v["severity"] for s in erc["sheets"] for v in s["violations"])
    return dict(
        sha256=digest(raw),
        **graph["counts"],
        symbols=len(inv["symbol"]),
        no_connects=len(inv["no-connect"]),
        flags=len(inv["power flag"]),
        errors=counts["error"],
        warnings=counts["warning"],
    )


def markdown(report):
    lines = [
        "# Schematic verification",
        "",
        "**" + report["status"] + "**",
        "",
        f"KiCad {report['version']} exported both drawings with the same project settings.",
        "",
        "| Check | Source | Reconstructed |",
        "|---|---:|---:|",
    ]
    for key, count in report["source"].items():
        if key != "sha256":
            lines.append(f"| {key.replace('_', ' ').capitalize()} | {count} | {report['draft'][key]} |")
    lines += ["", "## Differences requiring attention", ""]
    lines.extend(["- " + s for s in report["issues"]] or ["None detected."])
    lines += ["", "## Draft ERC findings", ""]
    lines.extend([f"- {key} ({n})" for key, n in report["erc_types"].items()] or ["None."])
    lines += [
        "",
        "The check covers electrical connectivity and symbol identity. "
        "Review page layout and existing warnings separately.",
        "",
        "## SHA-256 fingerprints",
        "",
    ]
    for key in ("source", "draft"):
        lines.append(f"- {key.capitalize()} `{report[key]['sha256']}`")
    lines.append(f"- Project `{report['project_sha256']}`")
    return "\n".join(lines) + "\n"


def verify(source, draft, project, output, cli, freeze=False):
    if output.exists():
        raise FileExistsError("Choose a new verification directory")
    a, b = inventory(source), inventory(draft)
    issues = inventory_checks(a, b)
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        ga, ea = export(cli, tmp / "source", source, project)
        gb, eb = export(cli, tmp / "draft", draft, project)
        issues.extend(graph_checks(ga, gb))
        issues.extend(erc_checks(ea, eb))
        report = dict(
            status="FAIL" if issues else "PASS",
            version=eb["kicad_version"],
            source=summary(ga, a, ea, source),
            draft=summary(gb, b, eb, draft),
            project_sha256=digest(project),
            issues=issues,
            erc_types=Counter(v["type"] for s in eb["sheets"] for v in s["violations"]),
        )
        output.mkdir(parents=True, exist_ok=False)
        (output / "verification.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        (output / "verification.md").write_text(markdown(report), encoding="utf8")
        for side in ("source", "draft"):
            shutil.copyfile(tmp / side / "erc.json", output / f"{side}_erc.json")
        if freeze and not issues:
            pdf = output / "reconstructed.pdf"
            subprocess.run(
                [cli, "sch", "export", "pdf", "-o", pdf, tmp / "draft" / "reconstructed.kicad_sch"],
                check=True,
            )
            archive = output / "verified.zip"
            with ZipFile(archive, "x", compression=ZIP_DEFLATED) as z:
                z.writestr("reconstructed.kicad_sch", draft)
                z.writestr("reconstructed.kicad_pro", project)
                for name in (
                    "verification.json",
                    "verification.md",
                    "source_erc.json",
                    "draft_erc.json",
                    pdf.name,
                ):
                    z.write(output / name, name)
            (output / "verified.sha256").write_text(
                digest(archive.read_bytes()) + "  verified.zip\n", encoding="ascii"
            )
        return report


def main(argv=None):
    parser = argparse.ArgumentParser(prog="kicad-auto verify", description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("draft", type=Path)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path, help="New directory for this run")
    parser.add_argument("--freeze", action="store_true")
    add_cli_argument(parser)
    args = parser.parse_args(argv)
    try:
        if args.source.samefile(args.draft):
            parser.error("Provide two separate drawings")
        result = verify(
            args.source.read_bytes(),
            args.draft.read_bytes(),
            args.project.read_bytes(),
            args.output,
            args.cli,
            args.freeze,
        )
    except (ValueError, OSError, KeyError, ET.ParseError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    print(result["status"], *result["issues"], sep="\n")
    if result["issues"]:
        raise SystemExit(1)
