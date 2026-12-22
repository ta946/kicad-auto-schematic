"""Copy the LED indicator projects and render both comparisons in a new directory."""

import argparse
import shutil
from pathlib import Path

from kicad_auto.cli import add_cli_argument
from kicad_auto.comparison.compare_kicad import main as compare_main

SOURCE = Path(__file__).with_name("examples") / "indicator"
PROJECT_FILES = (
    "indicator.kicad_pro",
    "indicator.kicad_sch",
    "indicator.kicad_pcb",
    "fp-lib-table",
    "sym-lib-table",
)
FOOTPRINTS = ("Axial_7.62", "Header_1x02", "LED_5mm", "TestPoint")


def copy_example(output):
    # Copy only the shipped designs, even if KiCad has saved local settings alongside them.
    output.mkdir(parents=True, exist_ok=False)
    for side in ("before", "after"):
        (output / side).mkdir()
        for name in PROJECT_FILES:
            shutil.copyfile(SOURCE / side / name, output / side / name)
    library = Path("library")
    footprints = library / "Demo.pretty"
    (output / footprints).mkdir(parents=True)
    for path in [library / "Demo.kicad_sym", *(footprints / f"{name}.kicad_mod" for name in FOOTPRINTS)]:
        shutil.copyfile(SOURCE / path, output / path)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="kicad-auto demo", description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("demo"), help="New directory (default demo)")
    add_cli_argument(parser)
    args = parser.parse_args(argv)
    if not shutil.which(args.cli):
        parser.error("KiCad CLI not found. Use --cli to specify its location.")
    try:
        copy_example(args.output)
    except FileExistsError:
        parser.error(f"{args.output} already exists. Choose a fresh output directory.")
    except OSError as exc:
        parser.error(str(exc))

    for suffix, folder in (("sch", "schematic"), ("pcb", "pcb")):
        paths = [str(args.output / side / f"indicator.kicad_{suffix}") for side in ("before", "after")]
        # A comparison returns 1 for visible differences and raises SystemExit on errors.
        compare_main(
            [*paths, "--visual", "--cli", args.cli, "--output", str(args.output / folder)],
            relative_to=args.output,
        )
    return 0
