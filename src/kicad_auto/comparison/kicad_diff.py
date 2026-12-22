"""Build comparable records from KiCad schematic and board revisions."""

import re
from collections import Counter, defaultdict
from decimal import Decimal

from kicad_auto.comparison.diff_locations import geometry
from kicad_auto.connectivity import export_graph
from kicad_auto.sexpr import Quoted, kid, kids, parse_sexpr, val


def export_pins(path, cli):
    graph = export_graph(path, cli, allow_empty=True)
    return pin_index(graph) if graph else {}


def pin_index(graph):
    # KiCad synthesizes a name from the pin function for isolated no-connects.
    # Never mask a real net, or one shared by multiple terminals.
    nc = {
        name
        for name, nodes in graph["nets"].items()
        if name.startswith("unconnected-(")
        and len(nodes) == 1
        and "no_connect" in nodes[0]["pin_type"].split("+")
    }
    return {
        c["reference"]: {pin: "(no connect)" if name in nc else name for pin, name in c["pins"].items()}
        for c in graph["components"]
    }


def numeric(atom):
    """Canonicalize bare numbers exactly. Quoted values and identifiers are text."""
    if isinstance(atom, Quoted) or not re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", atom):
        return atom
    value = Decimal(atom)
    if not value:
        return "0"
    if abs(value.adjusted()) > 1000:
        return atom
    number = format(value, "f")
    return number.rstrip("0").rstrip(".") if "." in number else number


def net_name(node, codes):
    net = kid(node, "net")
    if not net:
        return ""
    if len(net) == 3 or isinstance(net[1], Quoted):
        return net[-1]
    if net[1] not in codes:
        raise ValueError(f"Unknown net code {net[1]}")
    return codes[net[1]]


def describe(node, codes):
    """Retain ordered coordinates and geometry, ignoring generated IDs and fill caches."""
    if not isinstance(node, list):
        return repr(str(node)) if isinstance(node, Quoted) else numeric(node)
    if node[0] in ("uuid", "tstamp", "filled_polygon", "fill_segments", "instances"):
        return ""
    if node[0] == "net":
        return f"(net {net_name([node], codes)!r})"
    return "(" + " ".join(filter(None, (describe(v, codes) for v in node))) + ")"


def group_name(tag):
    if tag in ("segment", "via", "arc", "zone"):
        return "Copper"
    if tag in (
        "wire",
        "junction",
        "no_connect",
        "label",
        "global_label",
        "hierarchical_label",
        "bus",
        "bus_entry",
        "bus_alias",
    ):
        return "Wiring"
    if tag in ("title_block", "paper", "setup", "general", "layers"):
        return "Settings"
    return "Drawing"


def snapshot(path, cli, locations=None):
    root = parse_sexpr(path.read_text(encoding="utf-8-sig"), preserve_quotes=True)
    pcb = path.suffix.lower() == ".kicad_pcb"
    if not root or root[0] != ("kicad_pcb" if pcb else "kicad_sch"):
        raise ValueError(f"Wrong KiCad file type in {path}")
    if pcb and kids(root, "module"):
        raise ValueError("Legacy board modules are unsupported")
    if not pcb and kid(root, "sheet"):
        raise ValueError("Compare single-sheet schematics only")
    codes = {n[1]: n[2] for n in kids(root, "net") if len(n) == 3}
    codes["0"] = ""
    records = defaultdict(list)
    if locations is not None:
        locations.libraries(root)
    seen = set()
    for node in root[1:]:
        tag = node[0]
        if tag in ("uuid", "version", "generator", "generator_version", "sheet_instances"):
            continue
        if tag == "lib_symbols":
            for lib in kids(node, "symbol"):
                records["Library", lib[1], "Definition"].append(describe(lib, codes))
            continue
        if tag == "net":
            records["Electrical", "Board", "Net"].append(node[-1])
            continue
        if tag not in ("footprint", "symbol"):
            category = group_name(tag)
            owner = net_name(node, codes) or val(node, "layer", "Board" if pcb else "Sheet")
            if pcb and owner == "Edge.Cuts" and tag.startswith("gr_"):
                category = "Outline"
            key = category, owner, tag
            record = describe(node, codes)
            records[key].append(record)
            if locations is not None:
                locations.objects[key, record].extend(geometry(node))
            continue

        props = {p[1]: p[2] for p in kids(node, "property")}
        for t in kids(node, "fp_text"):
            if t[1] in ("reference", "value"):
                props.setdefault(t[1].capitalize(), t[2])
        ref = props.get("Reference")
        unit = val(node, "unit", "1")
        if not ref or (ref, unit) in seen:
            raise ValueError(f"Missing or duplicate reference {ref!r}, unit {unit}")
        seen.add((ref, unit))
        owner = ref if unit == "1" else f"{ref} (unit {unit})"
        if locations is not None:
            locations.part(node, owner, ref, unit)
        records["Components", owner, "Footprint" if pcb else "Symbol"].append(
            node[1] if pcb else val(node, "lib_id", "")
        )
        for field, value in props.items():
            if field != "Reference" and value != "":
                records["Components", owner, field].append(value)
        for item in node[1:]:
            if not isinstance(item, list):
                continue
            name = item[0]
            if item in (["body_style", "1"], ["in_pos_files", "yes"]):
                continue
            if name in (
                "uuid",
                "tstamp",
                "lib_id",
                "unit",
                "instances",
                "path",
                "sheetfile",
                "sheetname",
                "fields_autoplaced",
            ):
                continue
            if name == "pad":
                number = item[1] or "(unnumbered)"
                records["Electrical", owner, f"Pad {number} net"].append(net_name(item, codes))
                shape = [v for v in item if not isinstance(v, list) or v[0] != "net"]
                records["Pads", owner, f"Pad {number}"].append(describe(shape, codes))
            elif name == "property":
                if item[2] != "":
                    records["Fields", owner, item[1]].append(describe(["style", *item[3:]], codes))
            elif name in ("at", "mirror", "layer"):
                values = [numeric(v) for v in item[1:]]
                if name == "at" and len(values) == 2:
                    values.append("0")
                records["Placement", owner, name].append(" ".join(values))
            else:
                records[
                    "Components" if name in ("dnp", "in_bom", "on_board", "attr") else "Drawing",
                    owner,
                    name,
                ].append(describe(item, codes))
    if not pcb:
        for ref, pins in export_pins(path, cli).items():
            for pin, net in pins.items():
                records["Electrical", ref, f"Pin {pin} net"].append(net or "(unexported)")
    return records


def differences(before, after):
    """Cancel unchanged objects, including duplicates, before comparing each group."""
    result = []
    for key in sorted(before.keys() | after.keys()):
        a, b = Counter(before.get(key, [])), Counter(after.get(key, []))
        left, right = sorted((a - b).elements()), sorted((b - a).elements())
        if left or right:
            category, owner, field = key
            result.append(dict(category=category, item=owner, field=field, before=left, after=right))
    return result
