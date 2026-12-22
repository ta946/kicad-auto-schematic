#!/usr/bin/env python3
"""Review-only functional interface grouping from KiCad analyzer JSON."""

import argparse
import json
from pathlib import Path

from kicad_auto.connectivity import connections

RAILS = {"GND", "VDD", "VBUS", "VBAT", "VSYS"}
SUPPORT_PREFIXES = ("R", "C", "L", "D", "#FLG")
ANCHOR_PREFIXES = ("U", "J", "SW", "Q")


def rail_names(nets):
    """Recognize named supply domains without hardcoding a project netlist."""
    return RAILS | {
        net
        for net in nets
        if net.startswith("VDD_") and not net.endswith(("_EN", "_SENSE", "_PG", "_OK"))
    }


def main(argv=None):
    ap = argparse.ArgumentParser(prog="kicad-auto topology-grouping", description=__doc__)
    ap.add_argument("analysis_json", type=Path)
    ap.add_argument("--output", type=Path, required=True)
    a = ap.parse_args(argv)
    data = json.loads(a.analysis_json.read_text(encoding="utf-8"))
    components = {c["reference"]: c for c in data["components"]}
    resolved = "nets" in data
    by_net = {}
    comp_nets = {r: set() for r in components}
    # The analyzer stores one record per placed global-label object, not one
    # record per electrical net. Merge every occurrence with the same name.
    for name, pins in connections(data):
        entry = by_net.setdefault(name, {"net": name, "refs": set(), "pins": []})
        for pin in pins:
            entry["refs"].add(pin["reference"])
            entry["pins"].append(pin)
            comp_nets.setdefault(pin["reference"], set()).add(name)
    for entry in by_net.values():
        entry["refs"] = sorted(entry["refs"])

    rails = rail_names(by_net)
    anchors = {r for r in components if r.startswith(ANCHOR_PREFIXES)}
    support = {r for r in components if r.startswith(SUPPORT_PREFIXES)}
    interfaces = []
    for name, item in sorted(by_net.items()):
        if name in rails:
            continue
        net_anchors = [r for r in item["refs"] if r in anchors]
        net_support = [r for r in item["refs"] if r in support]
        if not net_anchors:
            continue
        interfaces.append(
            {
                "net": name,
                "anchors": net_anchors,
                "support_components": net_support,
                "all_components": item["refs"],
                "pins": [
                    {"reference": p["reference"], "pin": p["pin"], "name": p.get("pin_name", "")}
                    for p in item["pins"]
                ],
            }
        )

    # Aggregate closely related nets only when they have exactly the same anchor set.
    # This groups multi-net interfaces (e.g. I2C SDA/SCL) without merging across rails.
    aggregate = {}
    for it in interfaces:
        key = tuple(it["anchors"])
        b = aggregate.setdefault(key, {"anchors": list(key), "nets": [], "support_components": set()})
        b["nets"].append(it["net"])
        b["support_components"].update(it["support_components"])
    groups = []
    for i, (key, b) in enumerate(sorted(aggregate.items(), key=lambda x: (x[0], x[1]["nets"])), 1):
        groups.append(
            {
                "id": f"IF{i:02d}",
                "anchors": b["anchors"],
                "nets": sorted(b["nets"]),
                "support_components": sorted(b["support_components"]),
                "anchor_values": {r: components[r]["value"] for r in b["anchors"]},
            }
        )

    # Passive parts that only touch rails are not assigned to an IC without PCB evidence.
    rail_only = []
    unassociated = []
    for ref in sorted(support):
        nets = sorted(comp_nets.get(ref, set()))
        nonrail = [n for n in nets if n not in rails]
        if not nets:
            unassociated.append({"reference": ref, "nets": [], "reason": "No shared net resolved."})
        elif not nonrail:
            rail_only.append(
                {
                    "reference": ref,
                    "nets": nets,
                    "reason": "Only rail connections; requires PCB proximity or circuit-pattern evidence.",
                }
            )
        elif not any(ref in x["support_components"] for x in interfaces):
            unassociated.append(
                {
                    "reference": ref,
                    "nets": nets,
                    "reason": "No non-rail labelled interface with an anchor.",
                }
            )

    # Cross-net support parts are explicitly reported rather than forced into one group.
    cross_net = []
    for ref in sorted(support):
        touching = [it["net"] for it in interfaces if ref in it["support_components"]]
        if len(touching) > 1:
            cross_net.append({"reference": ref, "nets": touching})

    out = {
        "schema_version": 4,
        "source_file": data.get("source_file"),
        "source_sha256": data.get("source_sha256"),
        "method": "per-net interface grouping; aggregates nets with identical anchor sets; rail-only components held for PCB evidence",
        "counts": {
            "components": len(components),
            "anchors": len(anchors),
            "support_components": len(support),
            "interfaces": len(interfaces),
            "aggregate_groups": len(groups),
            "rail_only_support": len(rail_only),
            "cross_net_support": len(cross_net),
        },
        "groups": groups,
        "interfaces": interfaces,
        "rail_only_support": rail_only,
        "unassociated_support": unassociated,
        "cross_net_support": cross_net,
        "limitations": [
            "Only global-label connectivity resolved by v0.2 is included.",
            "Wires, local labels, hierarchical labels, buses and multi-sheet connectivity are not parsed.",
            "Rail-only components need PCB placement evidence to associate them with nearby ICs.",
            "A support component may legitimately appear in more than one interface when it bridges nets.",
            "This is a review preview only; it does not modify the schematic or PCB.",
        ],
    }
    if resolved:
        out["connectivity_source"] = "kicadxml"
        out["limitations"][:2] = [
            "Interfaces use shared KiCad nets. Single-pin nets remain in connectivity.json.",
            "Rail classification uses the configured net names in topology_grouping.py.",
        ]
    a.output.mkdir(parents=True, exist_ok=True)
    (a.output / "grouping.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    lines = [
        "# Topology-based interface grouping preview (v0.4)",
        "",
        f"Source: `{out['source_file']}`",
        "",
        "## Summary",
        "",
        f"- Components: **{len(components)}**",
        f"- Anchor components: **{len(anchors)}**",
        f"- Support components: **{len(support)}**",
        f"- Named interfaces: **{len(interfaces)}**",
        f"- Aggregate groups (same anchor set): **{len(groups)}**",
        "",
        "Groups describe shared labelled interfaces, not exclusive ownership of passive parts.",
        "",
    ]
    if resolved:
        lines[0] = "# KiCad netlist interface grouping (v0.7)"
    for g in groups:
        anchor_text = ", ".join(f"{r} ({g['anchor_values'][r]})" for r in g["anchors"])
        lines += [
            f"## {g['id']}",
            "",
            f"**Anchors:** {anchor_text}",
            f"**Nets:** {', '.join(g['nets'])}",
            f"**Support parts:** {', '.join(g['support_components']) or 'None'}",
            "",
        ]
    lines += ["## Detailed net interfaces", "", "| Net | Anchors | Support parts |", "|---|---|---|"]
    for it in interfaces:
        lines.append(
            f"| `{it['net']}` | {', '.join(it['anchors'])} | {', '.join(it['support_components']) or '—'} |"
        )
    lines += ["", "## Rail-only support parts", ""]
    for x in rail_only:
        lines.append(f"- **{x['reference']}**: {', '.join(x['nets'])}")
    lines += ["", "## Components touching multiple named interfaces", ""]
    for x in cross_net:
        lines.append(f"- **{x['reference']}**: {', '.join(x['nets'])}")
    lines += ["", "## Limitations", ""] + [f"- {x}" for x in out["limitations"]]
    (a.output / "grouping_preview.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
