"""Compare two schematics or two boards. Run without paths to pick files."""

import sys
import webbrowser
from pathlib import Path

from src.launch import choose, fresh_folder, use_checkout


def main(argv):
    use_checkout()
    from kicad_auto.comparison.compare_kicad import main as compare

    if argv[:1] == ["--demo"]:
        from kicad_auto.demo import main as demo

        return demo(argv[1:])
    if not argv and Path("compare.local.json").is_file():
        return compare([])
    interactive = not argv
    if interactive:
        before = choose("Before - select a schematic or PCB", "*.kicad_sch *.kicad_pcb")
        after = choose("After - select the revised file", "*" + before.suffix, before.parent)
        argv = [str(before), str(after)]
    folder = fresh_folder("comparison")
    status = compare(argv, default_output=folder)
    if interactive:
        webbrowser.open((folder / "comparison.html").resolve().as_uri())
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
