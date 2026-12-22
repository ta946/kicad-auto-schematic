"""Measure embedded KiCad shapes and reposition visible fields for a layout preview."""

import hashlib
import math
import re

from kicad_auto.sexpr import kid, kids, parse_sexpr, point_at, property_value, val


def xy(node):
    return float(node[1]), float(node[2])


def arc_points(node):
    # Sample the circular arc passing through the three KiCad control points.
    (x, y), (u, v), (a, b) = [xy(kid(node, k)) for k in ("start", "mid", "end")]
    u, v, a, b = u - x, v - y, a - x, b - y
    d = 2 * (u * b - v * a)
    if abs(d) < 1e-10:
        return [(x, y), (x + a, y + b)]
    cx = ((u * u + v * v) * b - (a * a + b * b) * v) / d
    cy = ((a * a + b * b) * u - (u * u + v * v) * a) / d
    start = math.atan2(-cy, -cx)
    sweep = (math.atan2(b - cy, a - cx) - start) % math.tau
    if d < 0:
        sweep -= math.tau
    radius = math.hypot(cx, cy)
    return [
        (x + cx + radius * math.cos(t), y + cy + radius * math.sin(t))
        for t in (start + sweep * i / 32 for i in range(33))
    ]


def bounds(points, pad=0):
    xs, ys = zip(*points)
    return [min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad]


def measure(lib, symbol, angle=0):
    unit = int(val(symbol, "unit", 1))
    shapes, pins = [], []
    rotation = math.radians(angle)

    def project(x, y):
        return [
            round(x * math.cos(rotation) - y * math.sin(rotation), 5),
            round(-x * math.sin(rotation) - y * math.cos(rotation), 5),
        ]

    for sub in [lib] + kids(lib, "symbol"):
        if sub is not lib:
            match = re.search(r"_(\d+)_(\d+)$", sub[1])
            if not match or int(match[1]) not in (0, unit) or int(match[2]) not in (0, 1):
                continue
        for item in sub:
            if not isinstance(item, list):
                continue
            tag = item[0]
            if tag == "rectangle":
                x, y = xy(kid(item, "start"))
                a, b = xy(kid(item, "end"))
                pts = [(x, y), (a, y), (a, b), (x, b), (x, y)]
            elif tag == "polyline":
                pts = [xy(p) for p in kids(kid(item, "pts"), "xy")]
            elif tag == "circle":
                x, y = xy(kid(item, "center"))
                radius = float(val(item, "radius"))
                pts = [
                    (x + radius * math.cos(i * math.pi / 16), y + radius * math.sin(i * math.pi / 16))
                    for i in range(33)
                ]
            elif tag == "arc":
                pts = arc_points(item)
            elif tag == "pin":
                x, y, direction = point_at(item)
                length = float(val(item, "length", 0))
                t = math.radians(direction)
                pts = [(x, y), (x + length * math.cos(t), y + length * math.sin(t))]
                pins.append(dict(number=val(item, "number"), name=val(item, "name"), at=project(x, y)))
            elif tag in ("text", "text_box", "bezier", "image"):
                raise ValueError(f"Unsupported graphic {tag} in {lib[1]}")
            else:
                continue
            shapes.append(dict(kind=tag, points=[project(*p) for p in pts]))
    if not shapes:
        raise ValueError(f"No geometry for {lib[1]}")
    body = bounds([pt for shape in shapes for pt in shape["points"]], 0.4)
    fields = []
    bottom = body[1] - 0.7
    for field in reversed(kids(symbol, "property")):
        effects = kid(field, "effects") or []
        if val(effects, "hide") == "yes" or not field[2]:
            continue
        size = kid(kid(effects, "font") or [], "size") or ["size", "1.27", "1.27"]
        height, width = float(size[1]), float(size[2])
        half = max(width, len(field[2]) * width * 0.58)
        box = [-half, bottom - 1.5 * height, half, bottom]
        fields.append(dict(name=field[1], text=field[2], size=height, box=box))
        bottom = box[1] - 0.35
    boxes = [body] + [field["box"] for field in fields]
    extent = bounds([pt for box in boxes for pt in (box[:2], box[2:])])
    return dict(angle=angle, shapes=shapes, pins=pins, body=body, fields=fields, extent=extent)


def extract(path, blocks, angles=None):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != blocks["source_sha256"]:
        raise ValueError("Schematic does not match block input")
    root = parse_sexpr(raw.decode("utf-8-sig"))
    libraries = {lib[1]: lib for lib in kids(kid(root, "lib_symbols"), "symbol")}
    result = {}
    for symbol in kids(root, "symbol"):
        ref = property_value(symbol, "Reference")
        if ref in result:
            raise ValueError(f"Multiple instances of {ref} need unit-aware placement")
        if ref not in blocks["parts"] and not ref.startswith("#"):
            raise ValueError(f"Unknown reference {ref}")
        role = blocks["parts"].get(ref, {}).get("role")
        angle = 90 if role in ("LED series resistor", "rail link", "converter inductor") else 0
        angle = (angles or {}).get(ref, angle)
        result[ref] = measure(libraries[val(symbol, "lib_id")], symbol, angle)
    if blocks["parts"].keys() - result.keys():
        raise ValueError("Block input contains missing symbols")
    return result
