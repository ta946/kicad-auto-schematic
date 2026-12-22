"""A2 routing for the directly labelled placement model."""

from collections import defaultdict
from math import ceil
from uuid import UUID, uuid5

from kicad_auto.drawing.local_wiring import route
from kicad_auto.drawing.packing import GRID, pack_rows
from kicad_auto.drawing.placement_patterns import pattern_frame
from kicad_auto.sexpr import Quoted, kid, point_at, val

WIDTH = 84  # grid steps available in each of five columns


def footprint(placement, markers):
    """Reserve room for fields, short leads and outward-facing global labels."""
    x, y = placement["at"]
    left, top, right, bottom = placement["boxes"]["body"]
    left, top, right, bottom = x - left, y - top, right - x, bottom - y
    side = False
    for marker in markers.values():
        if marker[0] != "global_label":
            continue
        direction = (point_at(marker)[2] + placement["angle"]) % 360
        length = 4.8 + len(marker[1]) * 0.95
        if direction == 0:
            right = max(right, placement["boxes"]["body"][2] - x + length)
        elif direction == 180:
            left = max(left, x - placement["boxes"]["body"][0] + length)
        else:
            side = True
            left = max(left, length)
            if direction == 90:
                top = max(top, y - placement["boxes"]["body"][1] + 5)
            else:
                bottom = max(bottom, placement["boxes"]["body"][3] - y + 5)
    fields = [
        box
        for name, box in placement["boxes"].items()
        if name != "body" and not name.startswith("pin_label_")
    ]
    width = max((box[2] - box[0] for box in fields), default=0)
    if side:
        right = max(right, placement["boxes"]["body"][2] - x + width + 2)
        top = max(top, 4)
    else:
        left, right = max(left, width / 2), max(right, width / 2)
        top += 2.54 * len(fields) + 1
    return [ceil(n / GRID) for n in (left, top, right, bottom)], side


def pack(plan, symbols, section_gap=6, measure_only=False):
    if plan.get("connected"):
        if plan["collisions"] or plan["placements"].keys() != symbols.keys():
            raise ValueError("Invalid connected placement")
        origins = {r: (*item["at"], item["side_fields"]) for r, item in plan["placements"].items()}
        headings = []
        for section in plan["sections"]:
            x, y, width, _ = section["rect"]
            title = section["title"]
            size = min(1.778, round((width - 4) / len(title), 3))
            headings.append((title, (x + width / 2) / GRID, round(y / GRID) + 4, size))
        return origins, headings
    if plan["collisions"] or len(plan["columns"]) > 5:
        raise ValueError("Need a collision-free layout of up to five columns")
    origins = {}
    headings = []
    for index, column in enumerate(plan["columns"]):
        x = 14 + index * 87
        y = 22
        headings.append((column["name"], x, 16, 2.54))
        for section in plan["sections"]:
            if section["rect"][0] != column["x"]:
                continue
            headings.append((section["title"], x, y + 2, 1.524))
            y += 6
            refs = section["references"]
            boxes = {r: footprint(plan["placements"][r], symbols[r][1]) for r in refs}
            if section.get("pattern"):
                w, h, positions = pattern_frame(
                    section["pattern"], {r: b[0] for r, b in boxes.items()}, WIDTH
                )
                if w > WIDTH:
                    raise ValueError(f"Pattern {section['title']} exceeds column width")
                for ref, (dx, dy) in positions.items():
                    if ref in origins:
                        raise ValueError(f"Duplicate section member {ref}")
                    origins[ref] = round((x + dx) * GRID, 5), round((y + dy) * GRID, 5), boxes[ref][1]
                y += h + 3 + section_gap
                continue
            widths = {r: size[0] + size[2] for r, (size, _) in boxes.items()}
            bundles = section.get("row_groups", [[r] for r in refs])
            for names in pack_rows(bundles, widths, WIDTH, section["title"] == "Matrix / shared"):
                row = [(r, *boxes[r]) for r in names]
                cursor = x
                up = max(size[1] for _, size, _ in row)
                down = max(size[3] for _, size, _ in row)
                for ref, (a, b, c, d), side in row:
                    if ref in origins:
                        raise ValueError(f"Duplicate section member {ref}")
                    origins[ref] = (round((cursor + a) * GRID, 5), round((y + up) * GRID, 5), side)
                    cursor += a + c + 3
                y += up + down + 3
            y += section_gap
        if not measure_only and y * GRID > (354 if index >= 3 else 405):
            if section_gap > 3:
                return pack(plan, symbols, section_gap=3)
            raise ValueError(f"{column['name']} exceeds available A2 height ({y * GRID} mm)")
    if origins.keys() != symbols.keys():
        raise ValueError("Incomplete section membership")
    return origins, headings


def draw(root, symbols, headings, set_at, plan):
    namespace = UUID(val(root, "uuid"))

    def uid(*key):
        return ["uuid", Quoted(str(uuid5(namespace, repr(key))))]

    def wire(a, b):
        if a == b or (a[0] != b[0] and a[1] != b[1]):
            raise ValueError(f"Invalid wire {a} to {b}")
        root.append(
            [
                "wire",
                ["pts", ["xy", *a], ["xy", *b]],
                ["stroke", ["width", 0.254], ["type", "default"]],
                uid("wire", a, b),
            ]
        )

    for title, col, row, size in headings:
        effects = ["effects", ["font", ["size", size, size], ["bold", "yes"]]]
        if not plan.get("connected"):
            effects.append(["justify", "left"])
        root.append(
            [
                "text",
                Quoted(title),
                ["exclude_from_sim", "no"],
                ["at", round(col * GRID, 5), round(row * GRID, 5), 0],
                effects,
                uid("heading", col, row),
            ]
        )

    rows = {}
    for section in plan["sections"]:
        if section["title"] == "Other / unassigned":
            continue
        extras = (section.get("pattern") or {}).get("extras", [])
        for ref in section["references"]:
            if ref in extras:
                continue
            x, y, _ = point_at(symbols[ref][0])
            rows.setdefault((section["title"], y), []).append((x, ref))
    adjacency = set()
    for row in rows.values():
        refs = [ref for _, ref in sorted(row)]
        adjacency.update(zip(refs, refs[1:]))

    branches = defaultdict(list)
    for ref, (sym, markers) in symbols.items():
        for marker in markers.values():
            if marker[0] != "global_label":
                continue
            x, y, angle = point_at(marker)
            dx, dy = {0: (1, 0), 90: (0, -1), 180: (-1, 0), 270: (0, 1)}[angle]
            end = round(x + 2 * GRID * dx, 5), round(y + 2 * GRID * dy, 5)
            wire((x, y), end)
            direction = 180 if dy else angle
            set_at(marker, *end, direction)
            effects = kid(marker, "effects")
            kid(kid(effects, "font"), "size")[1:] = [1.0, 1.0]
            justify = kid(effects, "justify")
            if justify:
                effects.remove(justify)
            effects.append(["justify", "right" if direction == 180 else "left"])
            # Horizontal buses above/below neighbours, vertical buses along IC sides.
            key = (dy, end[1]) if dy else (0, ref, dx, end[0])
            branches[key].append((end, marker, ref))

    # Join only explicitly selected facing pins. Keep one label to retain the
    # original net name. The lower stub can also meet a horizontal filter leg.
    by_ref = {
        (ref, marker[1], key[0]): (end, marker)
        for key, branch in branches.items()
        if key[0]
        for end, marker, ref in branch
    }
    tees = set()
    for section in plan["sections"]:
        for top, bottom, net in (section.get("pattern") or {}).get("links", []):
            a, upper = by_ref[top, net, 1]
            b, lower = by_ref[bottom, net, -1]
            if a[0] != b[0] or a[1] >= b[1]:
                raise ValueError(f"Cannot join facing pins for {top} and {bottom}")
            wire(a, b)
            root.remove(upper)
            tees.add(b)

    for key, branch in branches.items():
        branch.sort(key=lambda item: item[0])
        previous_join = False
        for (a, first, r), (b, second, s) in zip(branch, branch[1:]):
            adjacent = (r, s) in adjacency if key[0] else round(b[1] - a[1], 5) == 2 * GRID
            join = first[1] == second[1] and adjacent
            if join:
                wire(a, b)
                root.remove(second)
                if previous_join or a in tees:
                    root.append(
                        [
                            "junction",
                            ["at", *a],
                            ["diameter", 1.016],
                            ["color", 0, 0, 0, 0],
                            uid("junction", a),
                        ]
                    )
            previous_join = join

    if plan.get("connected"):
        return route(root, symbols, plan, wire, uid)
