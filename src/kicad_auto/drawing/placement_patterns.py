"""Local circuit placement patterns in grid steps, shared by preview and A2 packing."""

import math

from kicad_auto.analysis.topology_grouping import rail_names


def terminals(item):
    nets = {}
    for net, pins in {**item["boundary"], **item["internal"]}.items():
        for endpoint in pins["inside"] if isinstance(pins, dict) else pins:
            ref, pin = endpoint.rsplit(".", 1)
            nets[ref, pin] = net
    return nets


def stack(item, geometry, grid):
    """Specify an ordered vertical path and a parallel lower branch for a divider."""
    roles = item["roles"]
    led = item["kind"] == "indicator"
    keys = ("series", "led", "switch") if led else ("upper", "lower")
    if any(len(roles[k]) != 1 for k in keys) or len(roles.get("filter", [])) > 1:
        return None
    chain = [roles[k][0] for k in keys]
    nets = terminals(item)
    rails = rail_names(nets.values())
    offsets, angles, links = {}, {}, []
    previous = None
    for i, ref in enumerate(chain + roles.get("filter", [])):
        geo = geometry[ref]
        pin_nets = {p["number"]: nets.get((ref, p["number"])) for p in geo["pins"]}
        signals = set(pin_nets.values()) - rails - {None}
        if i == 0:
            if len(signals) != 1:
                return None
            previous = next(iter(signals))
        targets = [p for p in geo["pins"] if pin_nets[p["number"]] == previous]
        if len(targets) != 1:
            return None
        px, py = targets[0]["at"]
        if led and i == 2:
            # Align the collector rather than the transistor origin with the LED.
            if py >= 0 or abs(px / grid - round(px / grid)) > 1e-5:
                return None
            offsets[ref] = [-round(px / grid), 30]
        else:
            if len(geo["pins"]) != 2 or not (px or py):
                return None
            bearing = math.degrees(math.atan2(-py, px))
            angle = (geo["angle"] + (270 if i == 0 else 90) - bearing) % 360
            if not math.isclose(angle % 90, 0, abs_tol=1e-5):
                return None
            angles[ref] = round(angle) % 360
            offsets[ref] = [23 if i >= len(chain) else 0, 14 if i else 0]
        if 0 < i < len(chain):
            links.append([chain[i - 1], ref, previous])
        if led and i == 1:
            others = signals - {previous}
            if len(others) != 1:
                return None
            previous = next(iter(others))
    return dict(offsets=offsets, angles=angles, links=links)


def select(blocks, report, geometry, grid):
    if report["source_sha256"] != blocks["source_sha256"]:
        raise ValueError("Circuit report and blocks refer to different schematics")
    patterns = {}
    claimed = set()
    for item in report["circuits"]:
        if item["kind"] not in ("indicator", "divider") or item["missing"]:
            continue
        refs = set(item["members"])
        if refs & claimed or any(blocks["parts"][r]["basis"] == "override" for r in refs):
            continue
        if any(set(blocks["blocks"].get(r, [])) - refs for r in refs):
            continue
        pattern = stack(item, geometry, grid)
        if pattern and set(pattern["offsets"]) == refs:
            pattern.update(id=item["id"], lane=2 if item["kind"] == "indicator" else 1)
            name = "LED driver" if item["kind"] == "indicator" else "Voltage divider"
            patterns[name + " / " + item["id"].split("/", 1)[1]] = pattern
            claimed.update(refs)
    for item in report["circuits"]:
        if item["kind"] != "I2C pull-ups" or item["missing"]:
            continue
        refs = item["members"]
        if len(refs) != 2 or any(r in claimed or r not in blocks["unassigned"] for r in refs):
            continue
        if any(blocks["parts"][r]["basis"] == "override" for r in refs):
            continue
        rail = item["id"].split("/", 1)[1]
        angles = {r: face_up(geometry[r], r, rail, terminals(item)) for r in refs}
        if None in angles.values():
            continue
        patterns["I2C pull-ups / " + rail] = dict(
            id=item["id"], lane=2, angles=angles, offsets={refs[0]: [0, 0], refs[1]: [24, 0]}, links=[]
        )
        claimed.update(refs)
    add_usb(patterns, claimed, blocks, report, geometry)
    add_supplies(patterns, claimed, blocks, report, geometry, grid)
    return patterns


def face_up(geo, ref, rail, nets):
    pins = [p for p in geo["pins"] if nets.get((ref, p["number"])) == rail]
    if len(pins) != 1 or len(geo["pins"]) != 2:
        return None
    x, y = pins[0]["at"]
    if not (x or y) or (x and y):
        return None
    return (geo["angle"] + 90 - round(math.degrees(math.atan2(-y, x)))) % 360


def add_usb(patterns, claimed, blocks, report, geometry):
    """Place each termination in parallel with the clamp on its CC net."""
    for ic, refs in blocks["blocks"].items():
        if blocks["parts"][ic]["role"] != "USB-C connector":
            continue
        channels = {
            c["id"].split("/")[-1]: c
            for c in report["circuits"]
            if c["kind"] == "USB-C" and c["roles"]["connector"] == [ic]
        }
        if not {"CC1", "CC2"} <= channels.keys():
            continue
        offsets = {ic: [0, 0]}
        angles = {}
        for net, y in (("CC1", -10), ("CC2", 10), ("VBUS", 23)):
            c = channels.get(net)
            if not c or c["missing"]:
                continue
            roles = c["roles"]
            row = roles["clamp"] + roles.get("termination", [])
            if len(roles["clamp"]) != 1 or len(row) != (1 if net == "VBUS" else 2):
                continue
            for i, r in enumerate(row):
                if r in claimed or blocks["parts"][r]["basis"] == "override":
                    continue
                if r not in refs and r not in blocks["unassigned"]:
                    continue
                angle = face_up(geometry[r], r, net, terminals(c))
                if angle is not None:
                    angles[r] = angle
                    # Leave a vertical channel beyond the clamp's value and
                    # put the VBUS clamp beneath the connector's supply pins.
                    offsets[r] = [-10 if net == "VBUS" else -29 - 23 * i, y]
        if set(refs) <= offsets.keys() and len(angles) >= 4:
            patterns[ic + " / USB-C protection"] = dict(
                id="USB-C/" + ic, lane=0, offsets=offsets, angles=angles, links=[]
            )
            claimed.update(offsets)


def add_supplies(patterns, claimed, blocks, report, geometry, grid):
    # Shared supplies can occur in several circuits. Only the selected pin's
    # anchor may place each capacitor. Explicit placements stay in their block.
    filters = {
        c["roles"]["load"][0]: c
        for c in report["circuits"]
        if c["kind"] == "supply filter" and not c["missing"]
    }
    supplies = [c for c in report["circuits"] if c["kind"] == "supply"]
    for ic, members in blocks["blocks"].items():
        if ic in claimed or not any(c["roles"]["device"] == [ic] for c in supplies):
            continue
        sides = {"left": [], "right": []}
        angles, links = {}, []
        pins = {p["number"]: p["at"] for p in geometry[ic]["pins"]}
        for c in supplies:
            if c["roles"]["device"] != [ic]:
                continue
            rail = c["id"].split("/")[-1]
            for ref in c["roles"]["capacitors"]:
                part = blocks["parts"][ref]
                if ref not in members or part["basis"] != "supply pad distance" or ref in claimed:
                    continue
                px, py = pins[part["supply_pin"]]
                angle = face_up(geometry[ref], ref, rail, terminals(c))
                if not px or angle is None:
                    continue
                angles[ref] = angle
                branch = [ref]
                f = filters.get(ic)
                if f and f["roles"]["shunt"] == [ref]:
                    (series,) = f["roles"]["series"]
                    (feed,) = set(blocks["parts"][series]["nets"]) - {rail}
                    rotation = face_up(geometry[series], series, feed, terminals(f))
                    if (
                        series in blocks["unassigned"]
                        and series not in claimed
                        and blocks["parts"][series]["basis"] != "override"
                        and rotation is not None
                    ):
                        branch.insert(0, series)
                        angles[series] = rotation
                        links.append([series, ref, rail])
                sides["left" if px < 0 else "right"].append([round(py / grid), branch])
        if not angles:
            continue
        extras = [r for r in members if r != ic and r not in angles and r not in claimed]
        refs = [ic, *angles, *extras]
        title = ic + " / " + blocks["parts"][ic]["role"]
        patterns[title] = dict(
            id="supply/" + ic,
            anchor=ic,
            sides=sides,
            extras=extras,
            angles=angles,
            links=links,
            offsets=dict.fromkeys(refs),
        )
        claimed.update(refs)


def supply_offsets(pattern, extents, limit):
    """Fit capacitors to the pin side, spreading crowded pins along the body."""
    ic = pattern["anchor"]
    offsets = {ic: [0, 0]}
    for side, rows in pattern["sides"].items():
        if not rows:
            continue
        left = side == "left"
        inner = max(extents[r][2 if left else 0] for _, refs in rows for r in refs)
        x = (extents[ic][0 if left else 2] + inner + 1) * (-1 if left else 1)
        targets = [
            (y - 15 * (len(refs) - 1 - i), r) for y, refs in sorted(rows) for i, r in enumerate(refs)
        ]
        previous = None
        for target, ref in targets:
            y = target
            if previous:
                y = max(y, offsets[previous][1] + extents[previous][3] + extents[ref][1] + 1)
            offsets[ref] = [x, y]
            previous = ref
        # Centre a stack of nearby supply pins around its desired pin heights.
        delta = round(sum(offsets[r][1] - t for t, r in targets) / len(targets))
        for _, ref in targets:
            offsets[ref][1] -= delta

    left = min(x - extents[r][0] for r, (x, y) in offsets.items())
    bottom = max(y + extents[r][3] for r, (x, y) in offsets.items())
    cursor = left
    top = bottom + 3
    for r in pattern["extras"]:
        a, b, c, d = extents[r]
        if cursor + a + c > left + limit:
            cursor, top = left, bottom + 3
        offsets[r] = [cursor + a, top + b]
        cursor += a + c + 3
        bottom = max(bottom, top + b + d)
    return offsets


def pattern_frame(pattern, extents, limit):
    offsets = supply_offsets(pattern, extents, limit) if "sides" in pattern else pattern["offsets"]
    return frame(offsets, extents)


def frame(offsets, extents):
    """Translate a local pattern into a positive bounding box including text."""
    left = min(x - extents[r][0] for r, (x, y) in offsets.items())
    top = min(y - extents[r][1] for r, (x, y) in offsets.items())
    right = max(x + extents[r][2] for r, (x, y) in offsets.items())
    bottom = max(y + extents[r][3] for r, (x, y) in offsets.items())
    return right - left, bottom - top, {r: [x - left, y - top] for r, (x, y) in offsets.items()}
