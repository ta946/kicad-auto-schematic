#!/usr/bin/env python3
"""Compare labelled interfaces and PCB proximity without assigning ownership."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from kicad_auto.analysis.pcb_association import supply_table


def compare(grouping, pcb):
    if not grouping.get("source_file") or grouping["source_file"] != pcb.get("source_schematic"):
        raise ValueError("Reports refer to different or missing schematic filenames")
    source = grouping.get("connectivity_source", "global_labels")
    if source != pcb.get("connectivity_source", "global_labels"):
        raise ValueError("Reports use different connectivity sources")
    digest = pcb.get("source_sha256")
    if digest and digest != grouping.get("source_sha256"):
        raise ValueError("Schematic hashes differ. Regenerate both reports.")
    interfaces = defaultdict(dict)
    for interface in grouping["interfaces"]:
        for ref in interface["support_components"]:
            interfaces[ref][interface["net"]] = interface["anchors"]

    other = {
        part["reference"]: part["nets"]
        for key in ("rail_only_support", "unassociated_support")
        for part in grouping[key]
    }
    rails = {part["reference"] for part in grouping["rail_only_support"] if part["nets"]}
    placements = {part["reference"]: part for part in pcb["associations"]}
    if len(placements) != len(pcb["associations"]):
        raise ValueError("Duplicate PCB association")
    unexpected = placements.keys() - interfaces.keys() - other.keys()
    if unexpected:
        raise ValueError(f"Unknown support parts: {sorted(unexpected)}")

    rows = []
    for ref in sorted(interfaces.keys() | other.keys()):
        if ref.startswith("#FLG"):
            continue
        placement = placements.get(ref)
        nets = interfaces.get(ref, {})
        ics = {anchor for anchors in nets.values() for anchor in anchors if anchor.startswith("U")}
        if placement is None:
            status = "no PCB candidate"
        else:
            if not nets.keys() <= set(placement["nets"]) or (
                ref in other and set(other[ref]) != set(placement["nets"])
            ):
                raise ValueError(f"Label mismatch for {ref}. Regenerate both reports.")
            nearest = placement["nearest_anchor"]
            if len(nets) > 1:
                status = "multiple interfaces"
            elif not ics:
                status = "rail only" if ref in rails else "no labelled IC"
            elif nearest not in ics:
                status = "nearest IC differs"
            elif len(ics) > 1:
                status = "shared IC interface"
            else:
                status = "same IC"
        rows.append(
            {
                "reference": ref,
                "status": status,
                "interfaces": nets,
                "labelled_nets": placement["nets"] if placement else other.get(ref, list(nets)),
                "placement": placement,
            }
        )
    return {
        "supply_matches": pcb.get("supply_matches", {}),
        "schema_version": 6,
        "connectivity_source": source,
        "source_file": grouping["source_file"],
        "source_pcb": pcb["source_pcb"],
        "hash_verified": bool(digest),
        "source_sha256": digest,
        "counts": dict(Counter(row["status"] for row in rows)),
        "parts": rows,
    }


def markdown(report):
    scope = (
        "Shared KiCad nets are compared."
        if report["connectivity_source"] == "kicadxml"
        else "Only resolved global labels are compared."
    )
    lines = [
        "# Interface and PCB review",
        "",
        f"Schematic `{report['source_file']}` and board `{report['source_pcb']}`",
        "",
        f"{scope} Distance confidence applies to footprint "
        "origins alone. Review circuit function before assigning any part.",
        "",
    ]
    if not report["hash_verified"]:
        lines += ["**Schematic revision unverified.** The PCB report lacks a schematic hash.", ""]
    lines.extend(supply_table(report.get("supply_matches")))
    for status, count in report["counts"].items():
        lines += [
            f"## {status[0].upper() + status[1:]} ({count})",
            "",
            "| Part | Interfaces or labels | Nearest IC origin | Proximity confidence |",
            "|---|---|---|---|",
        ]
        for row in report["parts"]:
            if row["status"] != status:
                continue
            p = row["placement"]
            labels = ", ".join(
                f"{net} ({', '.join(anchors)})" for net, anchors in row["interfaces"].items()
            )
            labels = (labels or ", ".join(row["labelled_nets"]) or "—").replace("|", r"\|")
            nearest = f"{p['nearest_anchor']} ({p['nearest_distance_mm']:.2f} mm)" if p else "—"
            confidence = p["proximity_confidence"] if p else "—"
            lines.append(f"| {row['reference']} | {labels} | {nearest} | {confidence} |")
        lines.append("")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="kicad-auto review", description=__doc__)
    parser.add_argument("grouping", type=Path)
    parser.add_argument("pcb_associations", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = compare(
            json.loads(args.grouping.read_text(encoding="utf-8")),
            json.loads(args.pcb_associations.read_text(encoding="utf-8")),
        )
    except (KeyError, ValueError) as error:
        parser.error(str(error))
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "review.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (args.output / "review.md").write_text(markdown(report), encoding="utf-8")
