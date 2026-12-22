"""Build a grid placement and an SVG review sheet from functional blocks."""

import argparse
import json
import math
from collections import defaultdict
from html import escape
from pathlib import Path

from kicad_auto.drawing.connected_layout import arrange, span_report
from kicad_auto.drawing.generate import read_source
from kicad_auto.drawing.packing import GRID, collisions, pack_rows, shift
from kicad_auto.drawing.placement_patterns import pattern_frame, select
from kicad_auto.drawing.routing import footprint, pack
from kicad_auto.drawing.symbol_geometry import extract

LANES = ["Power", "Control", "Peripherals", "Interfaces", "Supply support"]
ROLES = {
    "battery power management": 0,
    "possible regulator": 0,
    "battery connector": 0,
    "USB-C connector": 0,
    "controller": 1,
    "debug connector": 1,
    "switch": 1,
    "connector": 1,
    "I2C device": 2,
    "transistor": 2,
    "matrix connector": 3,
    "ESD protection array": 3,
}


def groups(blocks, geometry, patterns):
    lanes = [[] for _ in LANES]
    parts = blocks["parts"]
    claimed = {r for pattern in patterns.values() for r in pattern["offsets"]}
    for title, pattern in patterns.items():
        lane = pattern.get("lane")
        if lane is None:
            lane = ROLES.get(parts[pattern["anchor"]]["role"], 2)
        lanes[lane].append((title, list(pattern["offsets"]), False))
    for anchor, refs in blocks["blocks"].items():
        refs = [r for r in refs if r not in claimed]
        if not refs:
            continue
        role = parts[anchor]["role"]
        lanes[ROLES.get(role, 2)].append((anchor + " / " + role, refs, False))
    for lane in lanes:
        lane.sort(key=lambda item: (-len(item[1]), item[0]))

    shared = defaultdict(list)
    for ref in blocks["unassigned"]:
        if ref in claimed:
            continue
        part = parts[ref]
        signals = [n for n in part["nets"] if n != "GND"]
        if part["basis"] == "rail only":
            key = (4, " + ".join(signals) or "Ground")
        elif any(n.startswith("COL") for n in signals):
            key = (3, "Matrix / shared")
        elif any(n.startswith("I2C") for n in signals):
            key = (2, "I2C / shared")
        else:
            key = (2, "Other / unassigned")
        shared[key].append(ref)
    for (lane, title), refs in sorted(shared.items()):
        lanes[lane].append((title, sorted(refs, key=lambda r: (parts[r]["nets"], r)), True))
    extra = sorted(geometry.keys() - parts.keys())
    if extra:
        lanes[4].append(("Schematic markers", extra, True))
    return lanes


def pin_labels(geo, x, y):
    # Fit labels inside large rectangular symbols, reserving half for each side.
    rectangles = [s for s in geo["shapes"] if s["kind"] == "rectangle"]
    if len(rectangles) != 1 or len(geo["pins"]) < 3:
        return []
    xs, ys = zip(*rectangles[0]["points"])
    left, right = min(xs), max(xs)
    middle = (left + right) / 2
    available = (right - left) / 2 - 0.85
    labels = []
    for pin in geo["pins"]:
        px, py = pin["at"]
        if left <= px <= right or not min(ys) < py < max(ys) or available < 2:
            continue
        label = pin["name"] or pin["number"]
        size = min(1.15, available / max(1, len(label) * 0.82))
        start = px < left
        edge = left + 0.6 if start else right - 0.6
        a, b = (edge, middle - 0.25) if start else (middle + 0.25, edge)
        labels.append(
            dict(
                text=label,
                size=size,
                x=x + edge,
                y=y + py,
                anchor="start" if start else "end",
                box=shift([a, py - 0.8, b, py + 0.8], x, y),
            )
        )
    return labels


def row_groups(refs, parts):
    """Keep capacitors sharing a pin and divider pairs contiguous in each section."""
    groups = {}
    for ref in refs:
        part = parts.get(ref, {})
        if part.get("basis") == "supply pad distance":
            key = ("supply", part["target"], part["supply_pin"])
        elif part.get("role") == "sense divider":
            key = ("divider", part["evidence"])
        else:
            key = ("single", ref)
        groups.setdefault(key, []).append(ref)
    return list(groups.values())


def layout(blocks, geometry, patterns=None):
    patterns = patterns or {}
    placed, sections, columns = {}, [], []
    x, height = 6, 0
    for label, lane in zip(LANES, groups(blocks, geometry, patterns)):
        if not lane:
            continue
        extents = {
            ref: [math.ceil(abs(n) / GRID) for n in geometry[ref]["extent"]]
            for _, refs, _ in lane
            for ref in refs
        }
        width = max(49, max(a + c + 6 for a, b, c, d in extents.values()))
        frames = {t: pattern_frame(patterns[t], extents, width - 6) for t, _, _ in lane if t in patterns}
        width = max([width] + [f[0] + 6 for f in frames.values()])
        columns.append(dict(name=label, x=x * GRID, width=width * GRID))
        y = 22
        for title, refs, pending in lane:
            top = y
            y += 7
            bundles = row_groups(refs, blocks["parts"])
            widths = {r: extents[r][0] + extents[r][2] for r in refs}
            rows = pack_rows(bundles, widths, width - 6, title == "Matrix / shared")
            if title in frames:
                rows = [refs]
            for row in rows:
                row_width = sum(extents[r][0] + extents[r][2] + 3 for r in row) - 3
                cursor = x + (width - row_width) // 2
                row_height = max(extents[r][1] + extents[r][3] for r in row)
                for ref in row:
                    if ref in placed:
                        raise ValueError(f"Duplicate placement {ref}")
                    left, up, right, down = extents[ref]
                    gx = (cursor + left) * GRID
                    gy = (y + up + (row_height - up - down) // 2) * GRID
                    if title in frames:
                        w, row_height, positions = frames[title]
                        dx, dy = positions[ref]
                        gx, gy = (x + (width - w) // 2 + dx) * GRID, (y + dy) * GRID
                    geo = geometry[ref]
                    boxes = {"body": shift(geo["body"], gx, gy)}
                    boxes.update({f["name"]: shift(f["box"], gx, gy) for f in geo["fields"]})
                    labels = pin_labels(geo, gx, gy)
                    for i, label in enumerate(labels):
                        boxes[f"pin_label_{i}"] = label["box"]
                    placed[ref] = dict(
                        pin_labels=labels,
                        at=[round(gx, 4), round(gy, 4)],
                        angle=geo["angle"],
                        boxes=boxes,
                        section=title,
                        pins=[dict(number=p["number"], at=shift(p["at"], gx, gy)) for p in geo["pins"]],
                    )
                    cursor += left + right + 3
                y += row_height + 3
            pattern = patterns.get(title)
            if pattern and "sides" in pattern:
                pattern = dict(pattern, offsets=frames[title][2])
            sections.append(
                dict(
                    title=title,
                    pending=pending,
                    references=refs,
                    row_groups=bundles,
                    pattern=pattern,
                    rect=[x * GRID, top * GRID, width * GRID, (y - top) * GRID],
                )
            )
            y += 2
        height = max(height, y + 5)
        x += width + 3
    if placed.keys() != geometry.keys():
        raise ValueError("Placement does not cover all symbols")
    return dict(
        source_sha256=blocks["source_sha256"],
        grid_mm=GRID,
        page_mm=[max(145, round((x + 3) * GRID, 4)), round(height * GRID, 4)],
        columns=columns,
        sections=sections,
        placements=placed,
        collisions=collisions(placed),
    )


def svg(plan, geometry):
    w, h = plan["page_mm"]
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}mm" height="{h}mm" viewBox="0 0 {w} {h}">',
        '<rect width="100%" height="100%" fill="#eef2f5"/>',
        '<g font-family="Arial, sans-serif" fill="#172f45">',
    ]

    def text(x, y, label, size, color="#172f45", anchor="start", weight=400):
        out.append(
            f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
            f'font-weight="{weight}" text-anchor="{anchor}">{escape(label)}</text>'
        )

    text(7.62, 10, "Symbol placement", 5.4, weight=700)
    text(
        w - 7.62,
        9.7,
        f"{len(geometry)} symbols   /   {len(plan['collisions'])} overlaps   /   {GRID} mm grid",
        2.7,
        anchor="end",
    )
    text(
        7.62,
        15,
        "Before routing    /    Blue denotes anchor groups. Amber denotes unassigned parts and markers.",
        2.3,
    )
    for column in plan["columns"]:
        text(column["x"], 24.5, column["name"], 3.6, weight=700)
    for section in plan["sections"]:
        x, y, width, height = section["rect"]
        color = "#98500e" if section["pending"] else "#006884"
        out.append(f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="1.4" fill="white"/>')
        centered = plan.get("connected")
        text(
            x + width / 2 if centered else x + 2.5,
            y + 6 if centered else y + 4.7,
            section["title"],
            min(2.35, (width - 5) / len(section["title"]) / 0.7),
            color,
            "middle" if centered else "start",
            weight=700,
        )
    for ref, item in plan["placements"].items():
        x, y = item["at"]
        out.append(f'<g transform="translate({x} {y})"><title>{escape(ref)}</title>')
        for shape in geometry[ref]["shapes"]:
            pts = " ".join(f"{a},{b}" for a, b in shape["points"])
            stroke = "#008a89" if shape["kind"] == "pin" else "#253c55"
            out.append(f'<polyline points="{pts}" fill="none" stroke="{stroke}" stroke-width="0.28"/>')
        for label in item["pin_labels"]:
            text(
                label["x"] - x,
                label["y"] - y + 0.32 * label["size"],
                label["text"],
                label["size"],
                "#38616e",
                label["anchor"],
            )
        for field in geometry[ref]["fields"]:
            a, b, c, d = field["box"]
            strong = field["name"] == "Reference"
            text(
                0,
                (b + d) / 2 + field["size"] * 0.36,
                field["text"],
                field["size"] * 1.2,
                "#142e48" if strong else "#41627c",
                "middle",
                700 if strong else 400,
            )
        out.append("</g>")
    return "\n".join(out + ["</g></svg>"])


def main(argv=None):
    parser = argparse.ArgumentParser(prog="kicad-auto layout", description=__doc__)
    parser.add_argument("schematic", type=Path)
    parser.add_argument("blocks", type=Path)
    parser.add_argument("--circuits", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    blocks = json.loads(args.blocks.read_text(encoding="utf8"))
    geometry = extract(args.schematic, blocks)
    patterns = {}
    if args.circuits:
        report = json.loads(args.circuits.read_text(encoding="utf8"))
        patterns = select(blocks, report, geometry, GRID)
        angles = {r: a for p in patterns.values() for r, a in p["angles"].items()}
        geometry = extract(args.schematic, blocks, angles)
    plan = layout(blocks, geometry, patterns)
    args.output.mkdir(exist_ok=True, parents=True)
    if args.circuits:
        _, symbols = read_source(args.schematic.read_bytes(), plan)
        origins, _ = pack(plan, symbols, measure_only=True)
        dimensions = {r: footprint(item, symbols[r][1])[0] for r, item in plan["placements"].items()}
        arrange(plan, blocks["parts"], origins, dimensions, symbols)
        (args.output / "connections.md").write_text(span_report(plan), encoding="utf8")
    (args.output / "layout.json").write_text(json.dumps(plan, indent=2), encoding="utf8")
    (args.output / "layout.svg").write_text(svg(plan, geometry), encoding="utf8")
    if plan["collisions"]:
        parser.error("Overlapping symbols or fields. Inspect layout.json.")
