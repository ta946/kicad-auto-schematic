"""Shared command line options for KiCad-backed operations."""

import argparse
import shutil
from importlib import import_module

COMMANDS = {
    "demo": ("demo", "Create sample KiCad projects and two interactive comparisons"),
    "compare": ("comparison.compare_kicad", "Compare two schematic or PCB revisions"),
    "reconstruct": ("reconstruct", "Rebuild a schematic and verify the result"),
    "verify": ("verification.verify", "Check schematic equivalence and ERC"),
    "analyze": ("analysis.schematic_analyzer", "Inspect symbols and directly attached labels"),
    "connectivity": ("connectivity", "Export a validated schematic netlist"),
    "topology-grouping": ("analysis.topology_grouping", "Group interfaces by net"),
    "pcb-association": ("analysis.pcb_association", "Find nearby footprints and supply pads"),
    "review": ("analysis.review", "Review grouping and PCB evidence"),
    "functional-blocks": ("analysis.functional_blocks", "Recognize operating circuits"),
    "layout": ("drawing.layout", "Plan and preview symbol placement"),
    "generate": ("drawing.generate", "Write a new schematic from a layout"),
}


def main(argv=None):
    """Dispatch only the selected command, forwarding its options unchanged."""
    commands = "\n".join(f"  {name:20} {help_text}" for name, (_, help_text) in COMMANDS.items())
    parser = argparse.ArgumentParser(
        prog="kicad-auto",
        description="KiCad schematic and PCB tools",
        epilog=commands,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("command", choices=COMMANDS, metavar="COMMAND")
    parser.add_argument("arguments", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    module, _ = COMMANDS[args.command]
    return import_module(f"kicad_auto.{module}").main(args.arguments)


def add_cli_argument(parser):
    parser.add_argument(
        "--cli",
        default=shutil.which("kicad-cli") or "C:/Program Files/KiCad/10.0/bin/kicad-cli.exe",
        help="Path to the KiCad CLI executable",
    )
