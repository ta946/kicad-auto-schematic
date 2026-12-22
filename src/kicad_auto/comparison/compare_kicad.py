"""Compare two KiCad schematics or two PCBs, in before and after order."""

import argparse
import json
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from kicad_auto.cli import add_cli_argument
from kicad_auto.comparison.diff_locations import Locations
from kicad_auto.comparison.diff_report import PRIMARY, html_report
from kicad_auto.comparison.kicad_diff import differences, snapshot
from kicad_auto.comparison.overlay import overlay


def local_arguments(path):
    """Load the optional no-argument shortcut, keeping all design paths local."""
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict):
        raise ValueError("Expected a comparison configuration object")
    profile = config.get("default", "schematic")
    if profile not in ("schematic", "pcb"):
        raise ValueError("Choose schematic or pcb as the default comparison")
    pair = config.get(profile)
    if not isinstance(pair, list) or len(pair) != 2 or not all(isinstance(p, str) and p for p in pair):
        raise ValueError(f"Expected two paths for {profile}")
    output = path.parent / config.get("output", "comparison")
    if output.exists():
        output = Path(tempfile.mkdtemp(prefix="revision-", dir=output))
    args = [str(path.parent / p) for p in pair] + ["--output", str(output)]
    if config.get("visual", True):
        args.append("--visual")
    return args


def write_reports(args, report, locations):
    """Write both representations from the same comparison result."""
    args.output.mkdir(parents=True, exist_ok=True)
    html, data = [args.output / ("comparison." + ext) for ext in ("html", "json")]
    if html.exists() or data.exists():
        raise ValueError("Report already exists. Choose a fresh output directory.")
    visual = overlay(args, report["type"] == "PCB") if args.visual else ""
    page = html_report(report, visual, args.all, locations if visual else None)
    with html.open("x", encoding="utf8") as stream:
        stream.write(page)
    with data.open("x", encoding="utf8") as stream:
        json.dump(report, stream, indent=2)
    print(html)


def compare(args, *, relative_to=None):
    def display_path(path):
        return str(path.resolve()) if relative_to is None else path.relative_to(relative_to).as_posix()

    board = args.before.suffix.lower() == ".kicad_pcb"
    locations = (Locations(), Locations()) if args.visual else (None, None)
    changes = differences(
        snapshot(args.before, args.cli, locations[0]), snapshot(args.after, args.cli, locations[1])
    )
    visible = [d for d in changes if args.all or d["category"] in PRIMARY]
    counts = Counter(d["category"] for d in changes)
    report = dict(
        type="PCB" if board else "Schematic",
        before=display_path(args.before),
        after=display_path(args.after),
        counts=counts,
        important_categories=PRIMARY,
        differences=changes,
    )
    if args.output:
        write_reports(args, report, locations)
    print(
        f"{report['type']} comparison | {len(visible)} of {len(changes)} changed fields and groups shown"
    )
    for category, count in Counter(d["category"] for d in visible).items():
        print(f"  {category}  {count}")
    if not args.output:
        for d in visible:
            print(f"{d['item']}  {d['field']}  {d['before']} -> {d['after']}")
    return int(bool(visible))


def main(argv=None, *, relative_to=None, default_output=None):
    direct = default_output is not None
    parser = argparse.ArgumentParser(
        prog="compare.py" if direct else "kicad-auto compare",
        description=__doc__,
        epilog="Run without paths to pick files, or use --demo for the example projects."
        if direct
        else None,
    )
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument(
        "--output",
        type=Path,
        default=default_output,
        help="Write comparison.html and comparison.json here",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Include secondary details in the initial view and exit status",
    )
    parser.add_argument(
        "--visual", action="store_true", default=direct, help="Embed a KiCad SVG overlay in HTML"
    )
    parser.add_argument(
        "--no-visual", dest="visual", action="store_false", help="Skip the drawing overlay"
    )
    parser.add_argument(
        "--layers",
        default="F.Cu,B.Cu,F.Silkscreen,B.Silkscreen,Edge.Cuts",
        help="Comma-separated PCB layers for the overlay",
    )
    add_cli_argument(parser)
    if argv is None:
        argv = sys.argv[1:]
    local = Path("compare.local.json")
    if not argv and local.is_file():
        try:
            argv = local_arguments(local)
        except (OSError, ValueError, TypeError) as exc:
            parser.error(f"{local}: {exc}")
    args = parser.parse_args(argv)
    suffix = args.before.suffix.lower()
    if suffix not in (".kicad_sch", ".kicad_pcb") or args.after.suffix.lower() != suffix:
        parser.error("Supply two .kicad_sch files or two .kicad_pcb files")
    if args.visual and not args.output:
        parser.error("--visual requires --output")
    try:
        return compare(args, relative_to=relative_to)
    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
        ET.ParseError,
        subprocess.CalledProcessError,
    ) as exc:
        parser.error(str(exc))
