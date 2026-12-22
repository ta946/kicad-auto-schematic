"""Index physical positions for links from comparison rows to KiCad plots."""

import math
from collections import defaultdict

from kicad_auto.sexpr import collect_library_pins, kid, kids, point_at, val


def local_point(origin, x, y):
    """Rotate offsets expressed in page coordinates about the insertion point."""
    ox, oy, angle = origin
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return round(ox + c * x + s * y, 6), round(oy - s * x + c * y, 6)


def geometry(node):
    for key in ("at", "start", "mid", "center", "end"):
        for p in kids(node, key):
            yield float(p[1]), float(p[2])
    for group in [node, *kids(node, "polygon")]:
        for pts in kids(group, "pts"):
            for p in kids(pts, "xy"):
                yield float(p[1]), float(p[2])


def bounds(points):
    if not points:
        return None
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


class Locations:
    def __init__(self):
        self.pcb = False
        self.parts = {}
        self.fields = defaultdict(list)
        self.objects = defaultdict(list)
        self.libs = {}

    def libraries(self, root):
        self.pcb = root[0] == "kicad_pcb"
        self.libs = {lib[1]: lib for lib in kids(kid(root, "lib_symbols") or [], "symbol")}

    def part(self, node, owner, ref, unit):
        origin = point_at(node)
        if not origin:
            return
        self.parts[owner] = origin[:2]
        pcb = node[0] == "footprint"
        for prop in kids(node, "property"):
            at = point_at(prop)
            if at:
                pos = local_point(origin, *at[:2]) if pcb else at[:2]
                self.fields["Fields", owner, prop[1]].append(pos)
        if pcb:
            for pad in kids(node, "pad"):
                at = point_at(pad)
                if at:
                    pos = local_point(origin, *at[:2])
                    name = "Pad " + (pad[1] or "(unnumbered)")
                    self.fields["Pads", owner, name].append(pos)
                    self.fields["Electrical", owner, name + " net"].append(pos)
            return

        lib_id = val(node, "lib_id")
        self.fields["Library", lib_id, "Definition"].append(origin[:2])
        lib = self.libs.get(val(node, "lib_name", lib_id))
        if lib:
            mirror = val(node, "mirror")
            for pin in collect_library_pins(lib, int(unit)):
                x, y = local_point(origin, pin["x"], -pin["y"])
                if mirror == "x":
                    y = 2 * origin[1] - y
                elif mirror == "y":
                    x = 2 * origin[0] - x
                self.fields["Electrical", ref, f"Pin {pin['number']} net"].append((x, y))

    def locate(self, change, values):
        if not values:
            return None
        category, item, field = key = change["category"], change["item"], change["field"]
        points = [p for value in values for p in self.objects.get((key, value), [])]
        if not points:
            points = self.fields.get(key)
        if not points and category in (
            "Components",
            "Fields",
            "Placement",
            "Electrical",
            "Pads",
            "Drawing",
        ):
            if item in self.parts:
                points = [self.parts[item]]
        return bounds(points)
