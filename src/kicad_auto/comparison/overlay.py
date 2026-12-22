"""Export the two SVG layers into a shared coordinate frame."""

import json
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from base64 import b64encode
from html import escape
from pathlib import Path
from string import Template

from kicad_auto.comparison.diff_locations import geometry
from kicad_auto.comparison.diff_report import asset
from kicad_auto.sexpr import parse_sexpr


def board_frame(paths):
    """Use a common drawing window even if an outline or footprint moves."""
    points = []
    for path in paths:
        root = parse_sexpr(path.read_text(encoding="utf-8-sig"))
        for item in root[1:]:
            points.extend(geometry(item))
    if not points:
        return None
    x, y = zip(*points)
    return min(x) - 5, min(y) - 5, max(x) - min(x) + 10, max(y) - min(y) + 10


def render(path, cli, layers):
    with tempfile.TemporaryDirectory() as tmp:
        if path.suffix.lower() == ".kicad_sch":
            cmd = ["sch", "export", "svg", "--no-background-color", "-o", tmp + "/"]
        else:
            cmd = [
                "pcb",
                "export",
                "svg",
                "--mode-single",
                "--layers",
                layers,
                "--page-size-mode",
                "1",
                "-o",
                str(Path(tmp) / "board.svg"),
            ]
        subprocess.run(
            [cli, *cmd, "--black-and-white", "--exclude-drawing-sheet", str(path.resolve())],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        (svg,) = Path(tmp).glob("*.svg")
        return svg.read_text(encoding="utf8")


def overlay(args, board):
    images = [render(p, args.cli, args.layers) for p in (args.before, args.after)]
    frame = board_frame((args.before, args.after)) if board else None
    if frame:
        x, y, w, h = frame
        attrs = f'width="{w}mm" height="{h}mm" viewBox="{x} {y} {w} {h}"'
        images = [
            re.sub(r'width="[^"]+"\s+height="[^"]+"\s+viewBox="[^"]+"', attrs, s, count=1)
            for s in images
        ]
    boxes = [list(map(float, ET.fromstring(s).attrib["viewBox"].split())) for s in images]
    width, height = [max(b[i] for b in boxes) for i in (2, 3)]
    frame_data = json.dumps([[x, y, width, height] for x, y, _, _ in boxes])
    tags = []
    for svg, box, color, label in zip(images, boxes, ("#ff726f", "#48caff"), ("Before", "After")):
        encoded = b64encode(svg.replace("#000000", color).encode()).decode()
        tags.append(
            f'<img alt="{label}" style="width:{100 * box[2] / width}%" src="data:image/svg+xml;base64,{encoded}">'
        )
    note = "Layers " + escape(args.layers) if board else "Drawing sheet frame hidden"
    return Template(asset("overlay.html")).substitute(
        note=note, frames=frame_data, width=width, height=height, images="".join(tags)
    )
