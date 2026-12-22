"""Generate and verify an editable schematic. Run without paths to pick files."""

import sys

from src.launch import choose, fresh_folder, use_checkout


def main(argv):
    use_checkout()
    from kicad_auto.reconstruct import main as generate

    if not argv:
        source = choose("Select the source schematic", "*.kicad_sch")
        argv = [str(source)]
        if not source.with_suffix(".kicad_pro").is_file():
            project = choose("Select the project settings", "*.kicad_pro", source.parent)
            argv.extend(["--project", str(project)])
    return generate(argv, default_output=fresh_folder("generated"))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
