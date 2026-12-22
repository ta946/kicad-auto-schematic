"""Short orthogonal links between labelled wire ends on the schematic grid."""

import math
from collections import Counter, defaultdict
from itertools import chain, combinations

from kicad_auto.sexpr import kid, kids, point_at

MAX_LENGTH = 48
DETOUR = 6


def distance(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def cost(path):
    return sum(distance(a, b) for a, b in zip(path, path[1:])), len(path)


def segment(a, b):
    """All grid points on a closed horizontal or vertical segment."""
    x, y = a
    u, v = b
    if x != u and y != v:
        raise ValueError("Diagonal segment")
    dx, dy = (u > x) - (u < x), (v > y) - (v < y)
    return [(x + dx * i, y + dy * i) for i in range(distance(a, b) + 1)]


def candidates(a, b):
    """Shortest paths first. Prefer a centred jog over a bend next to a pin."""
    x, y = a
    u, v = b
    if a == b or distance(a, b) > MAX_LENGTH:
        return
    if x == u or y == v:
        yield (a, b)
    else:
        yield (a, (x, v), b)
        yield (a, (u, y), b)
    paths = []
    for transpose, start, end in ((False, x, u), (True, y, v)):
        if (transpose and x == u) or (not transpose and y == v):
            continue
        for n in range(min(start, end) - DETOUR, max(start, end) + DETOUR + 1):
            if n in (start, end):
                continue
            path = (a, (x, n), (u, n), b) if transpose else (a, (n, y), (n, v), b)
            length = sum(distance(p, q) for p, q in zip(path, path[1:]))
            if length <= MAX_LENGTH:
                paths.append((length, abs(2 * n - start - end), path))
    for _, _, path in sorted(paths):
        yield path


def find_link(a, b, blocked, label_cells, labels=None):
    """Keep one existing label visible and never touch other marked grid cells."""
    for path in candidates(a, b):
        interior = set(chain.from_iterable(segment(p, q) for p, q in zip(path, path[1:])))
        interior.difference_update((a, b))
        if not interior.isdisjoint(blocked):
            continue
        for keep in labels or (a, b):
            if interior.isdisjoint(label_cells[keep]):
                return path, keep
    return None


def rectangle(box, grid, margin=0.8):
    left, top, right, bottom = box
    return {
        (x, y)
        for x in range(math.ceil((left - margin) / grid), math.floor((right + margin) / grid) + 1)
        for y in range(math.ceil((top - margin) / grid), math.floor((bottom + margin) / grid) + 1)
    }


def keepouts(root, symbols, plan, grid):
    blocked = set()
    for ref, item in plan["placements"].items():
        blocked.update(rectangle(item["boxes"]["body"], grid))
        for field in kids(symbols[ref][0], "property"):
            box = item["boxes"].get(field[1])
            if not box:
                continue
            x, y, _ = point_at(field)
            w, h = box[2] - box[0], (box[3] - box[1]) / 2
            left = x if item["side_fields"] else x - w / 2
            blocked.update(rectangle((left, y - h, left + w, y + h), grid))
    for heading in kids(root, "text"):
        x, y, _ = point_at(heading)
        size = float(kid(kid(kid(heading, "effects"), "font"), "size")[1])
        width = len(heading[1]) * size
        if not kid(kid(heading, "effects"), "justify"):
            x -= width / 2
        blocked.update(rectangle((x, y - size, x + width, y + size), grid))
    return blocked


def label_area(label, grid):
    x, y, angle = point_at(label)
    edge = x + (1 if angle == 0 else -1) * (len(label[1]) * 1.05 + 2.5)
    cells = rectangle((min(x, edge), y - 1.1, max(x, edge), y + 1.1), grid, 0.6)
    # A vertical branch can leave the tip of a horizontal label.
    return {p for p in cells if p[0] != round(x / grid)}


def reposition_label(a, b, blocked, marker, grid):
    """Try a free side of a terminal or bend when both original labels obstruct the path."""
    for path in candidates(a, b):
        line = set(chain.from_iterable(segment(p, q) for p, q in zip(path, path[1:])))
        if not (line - {a, b}).isdisjoint(blocked):
            continue
        for point in (a, b, *path[1:-1]):
            for angle in (180, 0):
                at = ["at", round(point[0] * grid, 5), round(point[1] * grid, 5), angle]
                cells = label_area(["global_label", marker[1], at], grid)
                if cells.isdisjoint(blocked) and cells.isdisjoint(line):
                    return path, point, at, cells
    return None


def route(root, symbols, plan, wire, uid):
    """Extend the generated stubs only where the entire route is clear."""
    grid = plan["grid_mm"]
    labels = kids(root, "global_label")
    report = dict(before=len(labels), after=len(labels), links=[], skipped=[])
    owners = {id(marker): r for r, (_, pins) in symbols.items() for marker in pins.values()}
    occupied = keepouts(root, symbols, plan, grid)
    # Keep detours and relocated label text inside the A2 drawing frame.
    occupied.update(rectangle((393, 349, 594, 420), grid))
    for x in (9, 459):
        occupied.update(segment((x, 8), (x, 322)))
    for y in (8, 322):
        occupied.update(segment((9, y), (459, y)))
    degree = Counter()
    neighbours = defaultdict(set)

    def snap(point):
        return tuple(round(v / grid) for v in point)

    def mm(p):
        return tuple(round(v * grid, 5) for v in p)

    for line in kids(root, "wire"):
        raw = [tuple(map(float, node[1:])) for node in kids(kid(line, "pts"), "xy")]
        a, b = map(snap, raw)
        if [mm(a), mm(b)] != raw:
            report["fallback"] = "Off-grid wire geometry"
            return report
        occupied.update(segment(a, b))
        degree.update((a, b))
        neighbours[a].add(b)
        neighbours[b].add(a)

    groups = defaultdict(list)
    markers, areas = {}, {}
    for label in labels:
        point = snap(point_at(label)[:2])
        if point in markers or not degree[point]:
            report["fallback"] = "Ambiguous or detached label"
            return report
        markers[point] = label
        areas[point] = label_area(label, grid)
        if label[1] not in ("VDD", "GND") and not owners[id(label)].startswith("#"):
            groups[label[1]].append(point)

    # A label can sit at either end of an existing branch. Trace only
    # explicit wire endpoints and never add a branch on a pin or a four-way join.
    pins = {snap(pin["at"]) for item in plan["placements"].values() for pin in item["pins"]}
    roots = {}
    pairs = []
    for net, points in groups.items():
        for point in points:
            pending = [point]
            while pending:
                node = pending.pop()
                if node in roots:
                    continue
                roots[node] = point
                pending.extend(sorted(neighbours[node]))
        terminals = [p for p in roots if roots[p] in points and p not in pins and degree[p] < 3]
        for a, b in combinations(sorted(terminals), 2):
            if roots[a] != roots[b] and distance(a, b) <= MAX_LENGTH:
                pairs.append((distance(a, b), net, a, b))

    for _, net, a, b in sorted(pairs):
        first, second = roots[a], roots[b]
        if first == second or max(degree[a], degree[b]) >= 3:
            continue
        blocked = occupied.copy()
        for point, cells in areas.items():
            if point not in (first, second):
                blocked.update(cells)
        result = find_link(a, b, blocked, areas, (first, second))
        moved = None
        if not result or len(result[0]) > 2:
            moved = reposition_label(a, b, blocked, markers[first], grid)
        if result and (not moved or cost(result[0]) <= cost(moved[0])):
            path, keep = result
            moved = None
        elif moved:
            path, keep, at, cells = moved
        else:
            report["skipped"].append(dict(net=net, ends=[mm(a), mm(b)]))
            continue
        refs = [owners[id(markers[p])] for p in (first, second)]
        drop = first if keep == second else second
        root.remove(markers.pop(drop))
        del areas[drop]
        if moved:
            retained = second if drop == first else first
            label = markers.pop(retained)
            kid(label, "at")[:] = at
            kid(kid(label, "effects"), "justify")[1] = "right" if at[-1] == 180 else "left"
            markers[keep] = label
            del areas[retained]
            areas[keep] = cells
        for node, owner in roots.items():
            if owner in (first, second):
                roots[node] = keep
        for start, end in zip(path, path[1:]):
            wire(mm(start), mm(end))
            occupied.update(segment(start, end))
        for endpoint in (a, b):
            degree[endpoint] += 1
            if degree[endpoint] == 3:
                pos = mm(endpoint)
                root.append(
                    [
                        "junction",
                        ["at", *pos],
                        ["diameter", 1.016],
                        ["color", 0, 0, 0, 0],
                        uid("junction", pos),
                    ]
                )
        report["links"].append(dict(net=net, refs=refs, path_mm=list(map(mm, path)), label_mm=mm(keep)))
    report["after"] = len(markers)
    return report
