"""Present KiCad changes by field with focused, escaped before/after excerpts."""

import json
import re
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from html import escape
from pathlib import Path
from string import Template

PRIMARY = ("Electrical", "Components", "Wiring", "Placement", "Copper", "Pads", "Outline")


def asset(name):
    """Reports inline these local resources so they can be opened offline."""
    return (Path(__file__).with_name("assets") / name).read_text(encoding="utf8")


def field_group(d):
    category, field = d["category"], d["field"]
    if category == "Electrical":
        if field.startswith("Pin "):
            field = "Pin nets"
        elif field.startswith("Pad "):
            field = "Pad nets"
    elif category == "Pads":
        field = "Geometry"
    return category, field


def highlight(a, b, compact=True):
    """Keep exact punctuation and enough context to locate edits in long expressions."""
    if not a or not b:
        return tuple(f"<mark>{escape(t)}</mark>" if t else "—" for t in (a, b))
    tokens = [re.findall(r"\s+|[^\s()]+|[()]", text) for text in (a, b)]
    # Trim the shared ends before aligning repetitive library pin definitions.
    limit = min(map(len, tokens))
    start_index = 0
    while start_index < limit and tokens[0][start_index] == tokens[1][start_index]:
        start_index += 1
    tail = 0
    while tail < limit - start_index and tokens[0][-tail - 1] == tokens[1][-tail - 1]:
        tail += 1
    middle = [seq[start_index : len(seq) - tail] for seq in tokens]
    matcher = SequenceMatcher(None, *middle, autojunk=max(map(len, middle)) > 3000)
    out = [[], []]
    ops = [("equal", 0, start_index, 0, start_index)]
    for op, i, j, k, n in matcher.get_opcodes():
        ops.append((op, i + start_index, j + start_index, k + start_index, n + start_index))
    a_len, b_len = map(len, tokens)
    ops.append(("equal", a_len - tail, a_len, b_len - tail, b_len))
    for op, i, j, k, n in ops:
        for result, sequence, start, end in zip(out, tokens, (i, k), (j, n)):
            text = "".join(sequence[start:end])
            if op == "equal":
                if compact and len(text) > 112:
                    text = (
                        (text[:50] if start else "")
                        + " … "
                        + (text[-50:] if end < len(sequence) else "")
                    )
                result.append(escape(text))
            elif text:
                result.append(f"<mark>{escape(text)}</mark>")
            else:
                result.append('<span class="gap">∅</span>')
    return tuple("".join(items) for items in out)


LABEL = re.compile(r"""^\(\w+\s+('(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")""")
POINT = re.compile(r"\((at|xy) ([^ ()]+) ([^ ()]+)")


def wiring_keys(text):
    """Ignore nested property positions when locating a label on the sheet."""
    label = LABEL.match(text)
    geometry = text[label.end() :] if label else text
    points = POINT.findall(geometry.split("(property ", 1)[0])
    if points and points[0][0] == "at":
        points = points[:1]
    return (tuple(sorted(points)), label.group(1) if label else None)


def wiring_pairs(before, after):
    """Pair only unambiguous matches. Never assume sorted lists line up."""
    keys = [[wiring_keys(t) for t in side] for side in (before, after)]
    remaining = [set(range(len(side))) for side in keys]
    matches = {}
    # Exact geometry first, then unique label names, then shared wire ends.
    for mode in ("geometry", "label", "endpoint"):
        indexes = [defaultdict(list), defaultdict(list)]
        for index, side, pending in zip(indexes, keys, remaining):
            for i in pending:
                points, label = side[i]
                if mode == "geometry" and points:
                    index[points].append(i)
                if mode == "label" and label:
                    index[label].append(i)
                if mode == "endpoint":
                    for point in points:
                        if point[0] == "xy":
                            index[point].append(i)
        left, right = indexes
        candidates = {
            (left[k][0], right[k][0])
            for k in left.keys() & right.keys()
            if len(left[k]) == len(right[k]) == 1
        }
        outgoing = Counter(i for i, j in candidates)
        incoming = Counter(j for i, j in candidates)
        for i, j in candidates:
            if outgoing[i] == incoming[j] == 1:
                matches[i] = j
                remaining[0].remove(i)
                remaining[1].remove(j)
    for i in sorted(matches):
        yield before[i], after[matches[i]]
    for i in sorted(remaining[0]):
        yield before[i], ""
    for j in sorted(remaining[1]):
        yield "", after[j]


def navigation(d, locations, values=None):
    if not locations:
        return ""
    values = values or (d["before"], d["after"])
    boxes = [index.locate(d, side) for index, side in zip(locations, values)]
    if not any(boxes):
        return ""
    pin = d["category"] in ("Electrical", "Pads", "Wiring", "Copper")
    span = (4 if pin else 7) if locations[0].pcb else (25 if pin else 50)
    label = f"{d['item']} · {d['field']}"
    if d["category"] == "Wiring":
        names = [m.group(1)[1:-1] for side in values if len(side) == 1 and (m := LABEL.match(side[0]))]
        if names:
            label += " · " + " → ".join(dict.fromkeys(names))
    return (
        f' data-bounds="{json.dumps(boxes, allow_nan=False)}" data-span="{span}"'
        f' data-label="{escape(label)}" tabindex="0" title="Locate on overlay"'
    )


def wiring_cells(d, locations=None):
    pairs = list(wiring_pairs(d["before"], d["after"]))
    matched = sum(bool(a and b) for a, b in pairs)
    removed, added = len(d["before"]) - matched, len(d["after"]) - matched
    lines = []
    for a, b in pairs:
        link = navigation(d, locations, ([a] if a else [], [b] if b else []))
        left, right = highlight(a, b, compact=False)
        full = f"<span>{left}</span><span>{right}</span>"
        compact = full
        if max(len(a), len(b)) > 112:
            if a and b:
                left, right = highlight(a, b)
            else:
                # Show the label and location before repeated font and property data.
                def brief(text):
                    head = re.split(r" \((?:effects|property|stroke) ", text, maxsplit=1)[0]
                    return head + " …" if head != text else text

                left, right = highlight(brief(a), brief(b))
            compact = f"<span>{left}</span><span>{right}</span>"
        if compact != full:
            lines.append(
                f'<details class="pair"{link}><summary><i class="expand" title="Toggle full text"></i>{compact}</summary>'
                f"<section>{full}</section></details>"
            )
        else:
            lines.append(f'<div class="pair"{link}>{full}</div>')
    return (
        f'<td colspan="2" class="wiring"><small>{matched} paired · {removed} before only · '
        f'{added} after only</small><div class="paired" tabindex="0">{"".join(lines)}</div></td>'
    )


def cells(d, locations=None):
    texts = ["\n".join(v or "(empty)" for v in d[side]) for side in ("before", "after")]
    # Lists contain unmatched objects, with no guaranteed pairing between revisions.
    multiple = max(len(d["before"]), len(d["after"])) > 1
    if multiple and d["category"] == "Wiring":
        return wiring_cells(d, locations)
    if multiple:
        focus = [f"{len(d[s])} unmatched" for s in ("before", "after")]
    else:
        focus = highlight(*texts)
    result = []
    for i, (text, change) in enumerate(zip(texts, focus)):
        if not text:
            change = "—"
        elif multiple or len(text) > 112:
            if len(change) > 1800:
                change = f"<details><summary>Show highlighted edits</summary>{change}</details>"
            full = escape(text)
            if multiple and locations and d["category"] in ("Copper", "Drawing", "Outline"):
                entries = []
                for value in d[("before", "after")[i]]:
                    sides = ([], [])
                    sides[i].append(value)
                    attrs = navigation(d, locations, sides)
                    entries.append(f"<div{attrs}>{escape(value)}</div>")
                full = "".join(entries)
            change += f"<details><summary>Full text</summary>{full}</details>"
        result.append(f"<td><div>{change}</div></td>")
    return "".join(result)


def controls(changes, show_all):
    counts = Counter(field_group(d) for d in changes)
    keys = sorted(counts, key=lambda k: (PRIMARY.index(k[0]) if k[0] in PRIMARY else len(PRIMARY), k))
    ids = {key: i for i, key in enumerate(keys)}
    filters = []
    for category in dict.fromkeys(k[0] for k in keys):
        labels = []
        for key in keys:
            if key[0] != category:
                continue
            primary = category in PRIMARY
            checked = "checked" if show_all or primary else ""
            labels.append(
                f'<label><input type="checkbox" value="{ids[key]}" data-primary="{int(primary)}" '
                f"{checked}>{escape(key[1])} <small>{counts[key]}</small></label>"
            )
        filters.append(
            f'<div><b><label><input type="checkbox" class="group">{escape(category)}</label></b>'
            f"{''.join(labels)}</div>"
        )
    return ids, "".join(filters)


def html_report(report, visual="", show_all=False, locations=None):
    changes = report["differences"]
    ids, filters = controls(changes, show_all)
    rows = []
    for d in sorted(changes, key=lambda d: ids[field_group(d)]):
        index = ids[field_group(d)]
        hidden = "" if show_all or d["category"] in PRIMARY else "hidden"
        rows.append(f"""<tr data-filter="{index}" {hidden}{navigation(d, locations)}><td>{escape(d["category"])}</td>
        <th>{escape(d["item"])}</th><td>{escape(d["field"])}</td>{cells(d, locations)}</tr>""")
    hint = (
        "<small>Click a marked row or wiring entry to locate it on the overlay. "
        "Use ▸ to expand wiring text.</small>"
    )
    return Template(asset("report.html")).substitute(
        kind=escape(report["type"]),
        before=escape(report["before"]),
        after=escape(report["after"]),
        visual=visual,
        hint=hint if locations else "",
        filters=filters or "No differences found.",
        rows="".join(rows),
        css=asset("report.css"),
        overlay_js=asset("overlay.js") if visual else "",
        filters_js=asset("filters.js"),
    )
