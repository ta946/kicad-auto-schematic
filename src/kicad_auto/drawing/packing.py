"""Grid, collision checks and row packing shared by preview and routing."""

from itertools import combinations

GRID = 1.27


def shift(box, x, y):
    return [round(n + d, 5) for n, d in zip(box, (x, y, x, y))]


def collisions(placements):
    hits = []
    items = [(ref, name, box) for ref, p in placements.items() for name, box in p["boxes"].items()]
    for (r, f, a), (s, g, b) in combinations(items, 2):
        # Pin text belongs inside its own symbol body.
        if r == s and (
            (f == "body" and g.startswith("pin_label_")) or (g == "body" and f.startswith("pin_label_"))
        ):
            continue
        if max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3]):
            hits.append([r + "." + f, s + "." + g])
    return hits


def pack_rows(groups, widths, limit, matrix=False):
    rows = [[]]
    used = 0
    for group in groups:
        total = sum(widths[r] + 3 for r in group) - 3
        if used and used + total > limit and total <= limit:
            rows.append([])
            used = 0
        for ref in group:
            if widths[ref] > limit:
                raise ValueError(f"{ref} exceeds column width")
            if used + widths[ref] > limit or (matrix and len(rows[-1]) == 2):
                rows.append([])
                used = 0
            rows[-1].append(ref)
            used += widths[ref] + 3
    return rows
