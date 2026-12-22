"""Place rigid circuit groups by the span of inter-group pin connections."""

from collections import defaultdict
from itertools import combinations
from random import Random

from kicad_auto.drawing.packing import GRID, collisions, shift

# Grid coordinates on landscape A2. Reserve the bottom right for the title block.
PAGE = (15, 23, 452, 313)
TITLE = (310, 275, 460, 325)
GAP = 5


def bounds(origin, size):
    x, y = origin
    w, h = size
    return x, y, x + w, y + h


def intersects(a, b):
    return a[0] < b[2] + GAP and b[0] < a[2] + GAP and b[1] < a[3] + GAP and a[1] < b[3] + GAP


def validate(sizes, positions):
    if sizes.keys() != positions.keys():
        raise ValueError("Missing or extra circuit group")
    rectangles = []
    for key, size in sizes.items():
        if min(size) <= 0:
            raise ValueError(f"Invalid extent for {key}")
        rect = bounds(positions[key], size)
        if (
            rect[0] < PAGE[0]
            or rect[1] < PAGE[1]
            or rect[2] > PAGE[2]
            or rect[3] > PAGE[3]
            or intersects(rect, TITLE)
        ):
            raise ValueError(f"Outside drawing area: {key}")
        rectangles.append(rect)
    if any(intersects(a, b) for a, b in combinations(rectangles, 2)):
        raise ValueError("Overlapping circuit groups")


def links(points):
    """Reduce each group's pin cloud to its bounding box on each shared net."""
    nets = {}
    for net, groups in sorted(points.items()):
        if net in {"GND", "VDD"} or len(groups) < 2:
            continue
        nets[net] = {}
        for group, pins in groups.items():
            xs, ys = zip(*pins)
            nets[net][group] = min(xs), min(ys), max(xs), max(ys)
    return nets


def spans(nets, positions):
    lengths = {}
    for net, groups in nets.items():
        boxes = [
            (x + a, y + b, x + c, y + d)
            for group, (a, b, c, d) in groups.items()
            for x, y in [positions[group]]
        ]
        lengths[net] = (
            max(i[2] for i in boxes)
            - min(i[0] for i in boxes)
            + max(i[3] for i in boxes)
            - min(i[1] for i in boxes)
        )
    return lengths


def trial(sizes, nets, seed):
    """Seed the busiest group centrally. Relax placements at free rectangle edges."""
    neighbours = {g: [] for g in sizes}
    for net, groups in nets.items():
        for g in groups:
            neighbours[g].append(net)

    positions = {}
    rng = Random(seed)
    jitter = {g: rng.random() for g in sorted(sizes)}

    def locate(key, old=None):
        w, h = sizes[key]
        boxes = [bounds(p, sizes[g]) for g, p in positions.items()] + [TITLE]
        xs = {PAGE[0], PAGE[2] - w, (PAGE[0] + PAGE[2] - w) // 2}
        ys = {PAGE[1], PAGE[3] - h, (PAGE[1] + PAGE[3] - h) // 2}
        if old:
            xs.add(old[0])
            ys.add(old[1])
        for left, top, right, bottom in boxes:
            xs.update((left, right - w, left - GAP - w, right + GAP))
            ys.update((top, bottom - h, top - GAP - h, bottom + GAP))
        costs = []
        for net in neighbours[key]:
            a, b, c, d = nets[net][key]
            others = [
                (x + x1, y + y1, x + x2, y + y2)
                for g, (x1, y1, x2, y2) in nets[net].items()
                if g in positions
                for x, y in [positions[g]]
            ]
            if others:
                left = min(o[0] for o in others)
                top = min(o[1] for o in others)
                right = max(o[2] for o in others)
                bottom = max(o[3] for o in others)
                costs.append((left - a, top - b, right - c, bottom - d))
                xs.update((round(left - a), round(right - c)))
                ys.update((round(top - b), round(bottom - d)))

        # Sum increases in pin span. Use a small central bias to keep sparse
        # groups nearby without pulling unrelated circuits onto supply buses.
        def axis(values, start, end, width, axis_id):
            ranked = []
            for v in values:
                if start <= v <= end - width:
                    extra = sum(max(0, t[axis_id] - v) + max(0, v - t[axis_id + 2]) for t in costs)
                    centre = abs(2 * v + width - start - end)
                    ranked.append((extra * 16 + centre, v))
            return sorted(ranked)

        xcost = axis(xs, PAGE[0], PAGE[2], w, 0)
        ycost = axis(ys, PAGE[1], PAGE[3], h, 1)
        best = None
        for dx, x in xcost:
            active = [b for b in boxes if b[0] < x + w + GAP and x < b[2] + GAP]
            for dy, y in ycost:
                if best and dx + dy > best[0]:
                    break
                if not any(b[1] < y + h + GAP and y < b[3] + GAP for b in active):
                    candidate = dx + dy, y, x
                    if best is None or candidate < best:
                        best = candidate
                    break
        if best is None:
            raise ValueError(f"No free A2 rectangle for {key}")
        return best[2], best[1]

    remaining = set(sizes)
    order = []
    while remaining:

        def priority(g):
            connected = sum(any(p in positions for p in nets[n]) for n in neighbours[g])
            if not seed:
                return (-connected, -len(neighbours[g]), -sizes[g][0] * sizes[g][1], g)
            return (
                not neighbours[g],
                -(connected + 0.3 * len(neighbours[g]) + (1 + seed % 6) * jitter[g]),
                g,
            )

        key = min(remaining, key=priority)
        positions[key] = locate(key)
        order.append(key)
        remaining.remove(key)
    for _ in range(4):
        if seed:
            rng.shuffle(order)
        changed = False
        for key in reversed(order):
            old = positions.pop(key)
            positions[key] = locate(key, old)
            changed |= positions[key] != old
        if not changed:
            break
    validate(sizes, positions)
    return positions


def place(sizes, nets, baseline=None):
    """Try several deterministic insertion orders to avoid trapping small groups."""
    best = None
    count = min(32, max(1, 600 // max(1, len(sizes))))
    for seed in range(count):
        try:
            candidate = trial(sizes, nets, seed)
        except ValueError:
            continue
        distances = spans(nets, candidate)
        # Give long paths extra weight so a single isolated part is costly.
        cost = sum(d + d * d / 100 for d in distances.values())
        if baseline:
            cost += 4 * sum(max(0, d - baseline[net]) for net, d in distances.items())
        if best is None or cost < best[0]:
            best = cost, candidate
    if best is None:
        raise ValueError("Could not fit connected groups inside A2")
    return best[1]


def sections_by_signal(sections, parts):
    """Separate unrelated loose parts, without changing user-assigned blocks."""
    for section in sections:
        if section["title"] != "Other / unassigned":
            yield section
            continue
        for ref in section["references"]:
            signals = [n for n in parts[ref]["nets"] if n != "GND"]
            name = " / ".join(signals) or "unassigned"
            yield dict(section, title=f"{ref} / {name}", references=[ref], row_groups=[[ref]])


def arrange(plan, parts, origins, dimensions, symbols):
    """Translate complete measured sections. All calculations use grid units."""

    sections = list(sections_by_signal(plan["sections"], parts))
    sizes, original = {}, {}
    points = defaultdict(lambda: defaultdict(list))
    placements = plan["placements"]
    for section in sections:
        key = section["title"]
        if key in sizes:
            raise ValueError(f"Duplicate section {key}")
        boxes = []
        for ref in section["references"]:
            x, y, _ = origins[ref]
            a, b, c, d = dimensions[ref]
            boxes.append(
                (round(x / GRID) - a, round(y / GRID) - b, round(x / GRID) + c, round(y / GRID) + d)
            )
        left = min(b[0] for b in boxes) - 2
        top = min(b[1] for b in boxes) - 7
        width = max(max(b[2] for b in boxes) - left + 2, len(key) + 5)
        height = max(b[3] for b in boxes) - top + 2
        sizes[key] = width, height
        original[key] = left, top
        for ref in section["references"]:
            item = placements[ref]
            x, y, _ = origins[ref]
            for pin in item["pins"]:
                marker = symbols[ref][1][pin["number"]]
                if marker[0] == "global_label" and not ref.startswith("#"):
                    px, py = pin["at"]
                    points[marker[1]][key].append(
                        (
                            round((x + px - item["at"][0]) / GRID - left, 5),
                            round((y + py - item["at"][1]) / GRID - top, 5),
                        )
                    )

    if sorted(r for section in sections for r in section["references"]) != sorted(placements):
        raise ValueError("Each symbol must belong to exactly one section")
    nets = links(points)
    before = spans(nets, original)
    positions = place(sizes, nets, before)
    after = spans(nets, positions)
    for section in sections:
        key = section["title"]
        x, y = positions[key]
        w, h = sizes[key]
        section["rect"] = [round(v * GRID, 5) for v in (x, y, w, h)]
        for ref in section["references"]:
            item = placements[ref]
            old_x, old_y, side = origins[ref]
            target_x = old_x + (x - original[key][0]) * GRID
            target_y = old_y + (y - original[key][1]) * GRID
            dx, dy = target_x - item["at"][0], target_y - item["at"][1]
            item.update(at=[round(target_x, 5), round(target_y, 5)], section=key, side_fields=side)
            for pin in item["pins"]:
                pin["at"] = shift(pin["at"], dx, dy)
            for name, box in item["boxes"].items():
                item["boxes"][name] = shift(box, dx, dy)
            for label in item["pin_labels"]:
                label.update(x=label["x"] + dx, y=label["y"] + dy, box=shift(label["box"], dx, dy))

    plan.update(
        connected=True,
        columns=[],
        sections=sections,
        page_mm=[594, 420],
        collisions=collisions(placements),
        spans_mm={
            n: dict(
                previous=round(before[n] * GRID, 3),
                placed=round(after[n] * GRID, 3),
                groups=sorted(nets[n]),
            )
            for n in nets
        },
    )


def span_report(plan):
    lengths = plan["spans_mm"]
    lines = [
        "# Connections between groups",
        "",
        "Span is the width plus height of the rectangle around a net's pins in millimetres. "
        "It estimates how far a reader has to look. It does not measure routed copper or wire length.",
        "",
        "The same groups and pins are measured before and after placement. "
        "Ground, board-wide VDD, power flags and nets confined to one group are excluded.",
        "",
        "| Net | Column layout (mm) | Connected layout (mm) | Groups |",
        "|---|---:|---:|---|",
    ]
    for net, entry in sorted(lengths.items(), key=lambda pair: pair[1]["previous"] - pair[1]["placed"]):
        names = ", ".join(entry["groups"]).replace("|", r"\|")
        lines.append(f"| {net} | {entry['previous']:.2f} | {entry['placed']:.2f} | {names} |")
    return "\n".join(lines) + "\n"
