"""KiCad S-expression reader and shared symbol accessors."""

import json
import math
import re

TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|[()]|[^\s()]+')


def tokenize(src: str):
    # KiCad files may contain semicolon comments. Strip comments without
    # disturbing quoted strings, then tokenize S-expressions.
    cleaned = []
    in_q = False
    esc = False
    i = 0
    while i < len(src):
        c = src[i]
        if in_q:
            cleaned.append(c)
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_q = False
            i += 1
            continue
        if c == '"':
            in_q = True
            cleaned.append(c)
            i += 1
            continue
        if c == ";":
            while i < len(src) and src[i] not in "\r\n":
                i += 1
            cleaned.append("\n")
            continue
        cleaned.append(c)
        i += 1
    return TOKEN.findall("".join(cleaned))


class Quoted(str):
    """A quoted KiCad string, distinct from a bare atom during serialization."""


def parse_sexpr(src: str, preserve_quotes=False):
    toks = tokenize(src)
    stack = []
    root = None
    for t in toks:
        if t == "(":
            node = []
            if stack:
                stack[-1].append(node)
            stack.append(node)
        elif t == ")":
            if not stack:
                raise ValueError("Unexpected closing parenthesis")
            node = stack.pop()
            if not stack:
                root = node
        else:
            if not stack:
                raise ValueError("Atom outside an S-expression")
            if t.startswith('"'):
                try:
                    stack[-1].append(Quoted(json.loads(t)) if preserve_quotes else json.loads(t))
                except json.JSONDecodeError:
                    if preserve_quotes:
                        raise
                    stack[-1].append(t[1:-1])
            else:
                stack[-1].append(t)
    if stack:
        raise ValueError("Unclosed S-expression")
    if not isinstance(root, list):
        raise ValueError("No root S-expression")
    return root


def kids(node, key):
    return [x for x in node if isinstance(x, list) and x and x[0] == key]


def kid(node, key):
    return next(iter(kids(node, key)), None)


def val(node, key, default=None):
    x = kid(node, key)
    return x[1] if x and len(x) > 1 else default


def point_at(node):
    a = kid(node, "at")
    return (float(a[1]), float(a[2]), float(a[3]) if len(a) > 3 else 0.0) if a else None


def transform_pin(x, y, ox, oy, angle):
    # Library symbol coordinates use +Y upwards; schematic sheet coordinates
    # use +Y downwards. Rotate the converted screen vector by symbol angle.
    vx, vy = x, -y
    a = math.radians(angle)
    rx = vx * math.cos(a) - vy * math.sin(a)
    ry = vx * math.sin(a) + vy * math.cos(a)
    return (round(ox + rx, 4), round(oy + ry, 4))


def collect_library_pins(libdef, unit):
    """Combine common pins, unit-specific pins and pins directly on the library symbol."""
    pins = []
    for sub in kids(libdef, "symbol"):
        match = re.search(r"_(\d+)_\d+$", str(sub[1]))
        if match and int(match.group(1)) in (0, unit):
            pins.extend(kids(sub, "pin"))
    pins.extend(kids(libdef, "pin"))
    result = []
    for pin in pins:
        at = kid(pin, "at")
        if at:
            result.append(
                {
                    "number": str(val(pin, "number", "")),
                    "name": str(val(pin, "name", "")),
                    "x": float(at[1]),
                    "y": float(at[2]),
                    "electrical_type": str(pin[1]) if len(pin) > 1 else None,
                }
            )
    return result


def property_value(sym, name):
    for p in kids(sym, "property"):
        if len(p) > 2 and p[1] == name:
            return p[2]
    return None
