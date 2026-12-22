"""Build a separate KiCad drawing from a directly labelled, single-sheet schematic."""

import argparse
import hashlib
import json
import textwrap
from pathlib import Path

from kicad_auto.drawing.routing import draw, pack
from kicad_auto.sexpr import (
    Quoted,
    collect_library_pins,
    kid,
    kids,
    parse_sexpr,
    point_at,
    property_value,
    val,
)


def serialize(node, depth=0):
    if isinstance(node, Quoted):
        return json.dumps(str(node), ensure_ascii=False)
    if not isinstance(node, list):
        return str(node)
    indent = "\n" + "\t" * (depth + 1)
    body = "".join(
        (indent if isinstance(item, list) else " " if i else "") + serialize(item, depth + 1)
        for i, item in enumerate(node)
    )
    return "(" + body + ("\n" + "\t" * depth if isinstance(node[-1], list) else "") + ")"


def set_at(node, x, y, angle=None):
    at = kid(node, "at")
    at[:] = ["at", round(x, 5), round(y, 5)]
    if angle is not None:
        at.append(int(angle) % 360)


def read_source(raw, plan):
    if hashlib.sha256(raw).hexdigest() != plan["source_sha256"]:
        raise ValueError("Layout and schematic hashes differ")
    root = parse_sexpr(raw.decode("utf-8-sig"), preserve_quotes=True)
    allowed = {
        "version",
        "generator",
        "generator_version",
        "uuid",
        "paper",
        "title_block",
        "lib_symbols",
        "symbol",
        "global_label",
        "no_connect",
        "sheet_instances",
        "embedded_fonts",
    }
    unsupported = {item[0] for item in root[1:]} - allowed
    if unsupported:
        raise ValueError(f"Unsupported sheet elements: {sorted(unsupported)}")
    if val(root, "paper") != "A2":
        raise ValueError("Generation currently targets A2 sheets")
    markers = {}
    for marker in kids(root, "global_label") + kids(root, "no_connect"):
        pos = point_at(marker)[:2]
        if pos in markers:
            raise ValueError(f"Multiple markers at {pos}")
        markers[pos] = marker
    libs = {lib[1]: lib for lib in kids(kid(root, "lib_symbols"), "symbol")}
    symbols = {}
    for sym in kids(root, "symbol"):
        ref = property_value(sym, "Reference")
        x, y, angle = point_at(sym)
        if angle or kid(sym, "mirror") or ref in symbols:
            raise ValueError(f"Unsupported input orientation or repeated reference {ref}")
        pins = {}
        for pin in collect_library_pins(libs[val(sym, "lib_id")], int(val(sym, "unit", 1))):
            pos = round(x + pin["x"], 5), round(y - pin["y"], 5)
            if pos not in markers or pin["number"] in pins:
                raise ValueError(f"Expected a unique label or no-connect for {ref}.{pin['number']}")
            pins[pin["number"]] = markers.pop(pos)
        if ref not in plan["placements"]:
            raise ValueError(f"No placement for {ref}")
        placement = plan["placements"][ref]
        if sorted(pins) != sorted(p["number"] for p in placement["pins"]):
            raise ValueError(f"Pin set differs for {ref}")
        symbols[ref] = sym, pins
    if markers or symbols.keys() != plan["placements"].keys():
        raise ValueError("Unmatched markers or placements")
    return root, symbols


def relocate(symbol, placement, x, y, side):
    sym, markers = symbol
    angle = placement["angle"]
    ox, oy = placement["at"]
    set_at(sym, x, y, angle)
    for field in kids(sym, "property"):
        box = placement["boxes"].get(field[1])
        if box is None:
            set_at(field, x, y, 0)
            continue
        effects = kid(field, "effects")
        justify = kid(effects, "justify")
        if justify:
            effects.remove(justify)
        if side:
            right = placement["boxes"]["body"][2] - ox
            effects.append(["justify", "right" if angle in (90, 180) else "left"])
            set_at(
                field,
                x + right + 1,
                y + (box[1] + box[3]) / 2 - placement["boxes"]["body"][1] + 2.54,
                angle % 180,
            )
        else:
            set_at(field, x, y + (box[1] + box[3]) / 2 - oy, angle % 180)
    for pin in placement["pins"]:
        marker = markers[pin["number"]]
        px, py = pin["at"]
        direction = point_at(marker)[2] + angle if marker[0] == "global_label" else None
        set_at(marker, x + px - ox, y + py - oy, direction)


def generate(raw, plan, report=None):
    root, symbols = read_source(raw, plan)
    origins, headings = pack(plan, symbols)
    for ref, placement in plan["placements"].items():
        relocate(symbols[ref], placement, *origins[ref])
    title = kid(root, "title_block")
    if title:
        comments = kids(title, "comment")
        lines = [line for comment in comments for line in textwrap.wrap(comment[2], 83)]
        if len(comments) < len(lines) <= 4:
            for comment in comments:
                title.remove(comment)
            title.extend(["comment", i, Quoted(line)] for i, line in enumerate(lines, 1))
    routes = draw(root, symbols, headings, set_at, plan)
    if report is not None and routes:
        report.update(routes)
    return serialize(root) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="kicad-auto generate", description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("layout", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.output.suffix != ".kicad_sch":
        parser.error("Choose a new .kicad_sch output file")
    try:
        plan = json.loads(args.layout.read_text(encoding="utf8"))
        report = {}
        drawing = generate(args.source.read_bytes(), plan, report)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf8") as stream:
            stream.write(drawing)
        if args.report:
            with args.report.open("x", encoding="utf8") as stream:
                json.dump(report, stream, indent=2)
    except (ValueError, OSError, KeyError) as exc:
        parser.error(str(exc))
