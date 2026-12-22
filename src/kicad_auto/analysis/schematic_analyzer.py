#!/usr/bin/env python3
"""KiCad 10 schematic structural analyser (read-only).

Parses the KiCad S-expression tree, extracts placed symbols and embedded
library pin geometry, and associates global labels/no-connect markers with
symbol pins by transformed coordinates. It produces a connectivity-oriented
preview, not a rewritten schematic.

No third-party packages required (Python 3.10+).
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
from pathlib import Path

from kicad_auto.analysis.topology_grouping import rail_names
from kicad_auto.sexpr import (
    collect_library_pins,
    kid,
    kids,
    parse_sexpr,
    point_at,
    property_value,
    transform_pin,
    val,
)


def analyze(path: Path):
    source = path.read_text(encoding="utf-8")
    root = parse_sexpr(source)
    if root[0] != "kicad_sch":
        raise ValueError("Input is not a .kicad_sch file")
    libnode = kid(root, "lib_symbols")
    libdefs = {str(x[1]): x for x in kids(libnode, "symbol")} if libnode else {}
    placed = []
    pos_to_pins = collections.defaultdict(list)
    for sym in kids(root, "symbol"):
        libid = str(val(sym, "lib_id", ""))
        at = point_at(sym)
        if not at:
            continue
        ox, oy, angle = at
        unit = int(val(sym, "unit", "1"))
        ref = property_value(sym, "Reference")
        value = property_value(sym, "Value")
        pin_defs = collect_library_pins(libdefs[libid], unit) if libid in libdefs else []
        pins = []
        for pd in pin_defs:
            px, py = transform_pin(pd["x"], pd["y"], ox, oy, angle)
            item = {**pd, "sheet_x": px, "sheet_y": py}
            pins.append(item)
            pos_to_pins[(px, py)].append((ref, item))
        placed.append(
            {
                "reference": ref,
                "value": value,
                "lib_id": libid,
                "unit": unit,
                "x": ox,
                "y": oy,
                "rotation": angle,
                "pin_count": len(pins),
                "pins": pins,
            }
        )

    label_records = []
    for lab in kids(root, "global_label"):
        at = point_at(lab)
        name = str(lab[1]) if len(lab) > 1 else ""
        hits = pos_to_pins.get((round(at[0], 4), round(at[1], 4)), []) if at else []
        label_records.append(
            {
                "name": name,
                "x": at[0] if at else None,
                "y": at[1] if at else None,
                "orientation": at[2] if at else None,
                "matched_pins": [
                    {"reference": r, "pin": p["number"], "pin_name": p["name"]} for r, p in hits
                ],
            }
        )

    nc_records = []
    for nc in kids(root, "no_connect"):
        at = point_at(nc)
        hits = pos_to_pins.get((round(at[0], 4), round(at[1], 4)), []) if at else []
        nc_records.append(
            {
                "x": at[0] if at else None,
                "y": at[1] if at else None,
                "matched_pins": [
                    {"reference": r, "pin": p["number"], "pin_name": p["name"]} for r, p in hits
                ],
            }
        )

    # Labels sharing a name imply a candidate net. Candidate component groups
    # deliberately ignore high-fanout labels and common rails; these are
    # heuristics for review, not authoritative circuit-block boundaries.
    label_to_pins = collections.defaultdict(list)
    for lab in label_records:
        for hit in lab["matched_pins"]:
            label_to_pins[lab["name"]].append(hit)
    common = rail_names(label_to_pins)
    net_fanout = {name: len(pins) for name, pins in label_to_pins.items()}
    adj = collections.defaultdict(set)
    for name, pins in label_to_pins.items():
        refs = {p["reference"] for p in pins if p["reference"]}
        if name in common or len(refs) < 2 or len(refs) > 4:
            continue
        for r in refs:
            adj[r].update(refs - {r})
    seen = set()
    groups = []
    refs = [c["reference"] for c in placed if c["reference"]]
    for ref in refs:
        if ref in seen:
            continue
        todo = [ref]
        seen.add(ref)
        group = []
        while todo:
            u = todo.pop()
            group.append(u)
            for v in adj[u]:
                if v not in seen:
                    seen.add(v)
                    todo.append(v)
        if len(group) > 1:
            groups.append(sorted(group))
    groups.sort(key=lambda g: (-len(g), g[0]))

    matched_labels = sum(bool(x["matched_pins"]) for x in label_records)
    total_pin_count = sum(c["pin_count"] for c in placed)
    matched_nc = sum(bool(x["matched_pins"]) for x in nc_records)
    return {
        "schema_version": 2,
        "source_file": path.name,
        "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "counts": {
            "placed_symbols": len(placed),
            "library_pin_instances": total_pin_count,
            "global_labels": len(label_records),
            "global_labels_matching_symbol_pins": matched_labels,
            "global_labels_without_pin_match": len(label_records) - matched_labels,
            "no_connect_markers": len(nc_records),
            "no_connect_markers_matching_symbol_pins": matched_nc,
            "distinct_global_label_names": len(label_to_pins),
        },
        "components": placed,
        "global_labels": label_records,
        "no_connects": nc_records,
        "label_fanout": dict(sorted(net_fanout.items())),
        "candidate_groups": groups,
        "limitations": [
            "This version associates global labels and no-connect markers with symbol pins by coordinate.",
            "It does not yet resolve wires, junctions, local labels, hierarchical labels, sheet pins, or bus entries.",
            "A label not coincident with a symbol pin may be attached to a wire or may be dangling; inspect it before drawing conclusions.",
            "Candidate groups are heuristics, not final functional circuit boundaries.",
            "No schematic file is modified.",
        ],
    }


def markdown(data):
    c = data["counts"]
    out = [
        "# KiCad schematic analysis preview",
        "",
        f"- Source: `{data['source_file']}`",
        f"- Placed symbols: **{c['placed_symbols']}**",
        f"- Embedded library pin instances: **{c['library_pin_instances']}**",
        f"- Global labels: **{c['global_labels']}** ({c['global_labels_matching_symbol_pins']} coincide with symbol pins; {c['global_labels_without_pin_match']} do not)",
        f"- No-connect markers: **{c['no_connect_markers']}** ({c['no_connect_markers_matching_symbol_pins']} coincide with symbol pins)",
        f"- Distinct global-label names on pins: **{c['distinct_global_label_names']}**",
        "",
        "## Components",
        "",
        "| Ref | Value | Library symbol | Pins |",
        "|---|---|---|---:|",
    ]
    for x in sorted(data["components"], key=lambda x: x["reference"] or ""):
        out.append(f"| `{x['reference']}` | {x['value'] or ''} | `{x['lib_id']}` | {x['pin_count']} |")
    out += ["", "## Global-label fanout", "", "| Label | Matched pins | References |", "|---|---:|---|"]
    byname = collections.defaultdict(list)
    for lab in data["global_labels"]:
        for h in lab["matched_pins"]:
            byname[lab["name"]].append(f"{h['reference']}.{h['pin']}")
    for name, n in sorted(data["label_fanout"].items(), key=lambda x: (-x[1], x[0])):
        out.append(f"| `{name}` | {n} | {', '.join(byname[name])} |")
    out += [
        "",
        "## Candidate component associations",
        "",
        "These groups are generated from shared non-rail labels with limited fanout. They are starting points for review, not guaranteed functional blocks.",
        "",
    ]
    if data["candidate_groups"]:
        for i, g in enumerate(data["candidate_groups"], 1):
            out.append(f"{i}. " + ", ".join(f"`{x}`" for x in g))
    else:
        out.append("No multi-component groups detected.")
    out += ["", "## Labels not coincident with a symbol pin", ""]
    unmatched = [x for x in data["global_labels"] if not x["matched_pins"]]
    if unmatched:
        for x in unmatched:
            out.append(f"- `{x['name']}` at ({x['x']}, {x['y']})")
    else:
        out.append("None.")
    out += ["", "## Limitations", ""]
    out += [f"- {x}" for x in data["limitations"]]
    out += ["", ""]
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="kicad-auto analyze", description="Analyse a KiCad 10 schematic without modifying it."
    )
    ap.add_argument("schematic", type=Path)
    ap.add_argument("-o", "--output", type=Path, default=Path("reconstruction_analysis"))
    a = ap.parse_args(argv)
    d = analyze(a.schematic.resolve())
    a.output.mkdir(parents=True, exist_ok=True)
    (a.output / "analysis.json").write_text(json.dumps(d, indent=2), encoding="utf-8")
    (a.output / "analysis.md").write_text(markdown(d), encoding="utf-8")
    print(json.dumps(d["counts"], indent=2))
    print(f"\nWrote {a.output / 'analysis.json'} and {a.output / 'analysis.md'}")
    print("Read-only: source schematic was not modified.")
