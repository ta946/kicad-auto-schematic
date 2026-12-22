"""Independent checks for KiCad XML exports and single-sheet symbol identity."""

from collections import defaultdict

from kicad_auto.drawing.symbol_geometry import measure
from kicad_auto.sexpr import kid, kids, parse_sexpr, point_at, property_value, val


def differences(label, before, after):
    issues = []
    for key in sorted(before.keys() | after.keys()):
        if key not in after:
            issues.append(f"Missing {label} {key}")
        elif key not in before:
            issues.append(f"Unexpected {label} {key}")
        elif before[key] != after[key]:
            issues.append(f"Changed {label} {key}")
    return issues


def graph_checks(source, draft):
    def index(graph):
        components = {
            c["reference"]: (c["value"], c["footprint"], c["lib_id"]) for c in graph["components"]
        }
        pins = {}
        names = {}
        for name, nodes in graph["nets"].items():
            for node in nodes:
                pin = (node["reference"], node["pin"])
                pins[pin] = node["pin_name"], node["pin_type"]
                names[pin] = name
        return components, pins, names

    a, pins_a, nets_a = index(source)
    b, pins_b, nets_b = index(draft)
    issues = differences("component", a, b) + differences("pin", pins_a, pins_b)
    for side, graph in (("source", source), ("draft", draft)):
        issues.extend(f"Unexported {side} pin {p}" for p in graph["missing_pins"])

    # Check both directions. A split is an open and a merge is a short,
    # even if the number of nets and the list of names are unchanged.
    for kind, left, right in (("Open", nets_a, nets_b), ("Short", nets_b, nets_a)):
        mapping = defaultdict(set)
        for pin in left.keys() & right.keys():
            mapping[left[pin]].add(right[pin])
        for net, peers in sorted(mapping.items()):
            if len(peers) > 1:
                issues.append(f"{kind} on {net} involving {', '.join(sorted(peers))}")
            elif kind == "Open" and net not in peers:
                issues.append(f"Renamed net {net} to {next(iter(peers))}")
    for ref, number in sorted(nets_a.keys() & nets_b.keys()):
        old, new = nets_a[ref, number], nets_b[ref, number]
        if old != new:
            issues.append(f"Pin {ref}.{number} moved from {old} to {new}")
    return issues


def inventory(raw):
    root = parse_sexpr(raw.decode("utf-8-sig"))
    if root[0] != "kicad_sch" or kid(root, "sheet"):
        raise ValueError("Expected a single-sheet KiCad schematic")
    libs = {lib[1]: lib for lib in kids(kid(root, "lib_symbols"), "symbol")}
    symbols, endpoints = {}, defaultdict(list)
    for sym in kids(root, "symbol"):
        ref = property_value(sym, "Reference")
        if not ref or ref in symbols or kid(sym, "mirror"):
            raise ValueError(f"Missing, repeated or mirrored reference {ref}")
        # Ignore placement and typography, retain identities, fields and instance data.
        symbols[ref] = [
            s[:3] if s[0] == "property" else s
            for s in sym[1:]
            if s[0] not in ("at", "fields_autoplaced")
        ]
        x, y, angle = point_at(sym)
        for p in measure(libs[val(sym, "lib_id")], sym, angle)["pins"]:
            dx, dy = p["at"]
            endpoints[round(x + dx, 5), round(y + dy, 5)].append((ref, p["number"]))

    markers = {}
    for marker in kids(root, "no_connect"):
        pins = endpoints[point_at(marker)[:2]]
        uuid = val(marker, "uuid")
        if not uuid or uuid in markers or len(pins) != 1:
            raise ValueError("Duplicate, ambiguous or detached no-connect marker")
        markers[uuid] = pins[0]

    # XML omits power flags. Trace their explicit wire segments to global labels.
    wires, labels = defaultdict(set), defaultdict(set)
    for wire in kids(root, "wire"):
        a, b = [tuple(map(float, pt[1:])) for pt in kids(kid(wire, "pts"), "xy")]
        wires[a].add(b)
        wires[b].add(a)
    for label in kids(root, "global_label"):
        labels[point_at(label)[:2]].add(label[1])
    flags = {}
    for pos, pins in endpoints.items():
        for ref, number in pins:
            if not ref.startswith("#FLG"):
                continue
            pending, seen, names = [pos], set(), set()
            while pending:
                current = pending.pop()
                if current not in seen:
                    seen.add(current)
                    pending.extend(wires[current])
                    names.update(labels[current])
            if len(names) != 1:
                raise ValueError(f"Expected one reachable global net for {ref}")
            flags[ref, number] = next(iter(names))
    return {
        "symbol": symbols,
        "library": libs,
        "no-connect": markers,
        "power flag": flags,
        "sheet": {"uuid": val(root, "uuid"), "instances": kid(root, "sheet_instances")},
    }


def inventory_checks(source, draft):
    return [issue for group in source for issue in differences(group, source[group], draft[group])]
