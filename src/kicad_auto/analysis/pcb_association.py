#!/usr/bin/env python3
"""Associate schematic support components with nearby PCB anchors (review only)."""

import argparse
import json
import math
import re
from collections import defaultdict
from pathlib import Path

from kicad_auto.analysis.topology_grouping import rail_names
from kicad_auto.connectivity import connections
from kicad_auto.sexpr import kid, kids, parse_sexpr


def read_footprints(path):
    root = parse_sexpr(path.read_text(encoding="utf-8-sig"))
    out = {}
    for fp in kids(root, "footprint"):
        at = kid(fp, "at")
        if not at or len(at) < 3:
            continue
        props = {p[1]: p[2] for p in kids(fp, "property") if len(p) >= 3}
        ref = props.get("Reference")
        if not ref:
            continue
        if ref in out:
            raise ValueError(f"Duplicate PCB reference {ref}")
        x, y = float(at[1]), float(at[2])
        angle = float(at[3]) if len(at) > 3 else 0.0
        # KiCad board Y increases downward. Back-side pad offsets are already
        # mirrored in the board file. Pad rotation changes shape, not its centre.
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        layer = (kid(fp, "layer") or [None, None])[1]
        pads = []
        for pad in kids(fp, "pad"):
            offset = kid(pad, "at")
            if not offset or not pad[1]:
                continue
            dx, dy = float(offset[1]), float(offset[2])
            net = kid(pad, "net")
            pads.append(
                dict(
                    number=pad[1],
                    net=net[-1] if net else None,
                    x=x + c * dx + s * dy,
                    y=y - s * dx + c * dy,
                )
            )
        out[ref] = dict(x=x, y=y, rotation=angle, value=props.get("Value", ""), layer=layer, pads=pads)
    return out


def supply_pin(node, rail):
    if node["pin_type"] in {"power_in", "power_out"}:
        return True
    # Some passive pins use the supply name followed by their pin number.
    return node["pin_type"] == "passive" and node["pin_name"] in (rail, rail + "_" + node["pin"])


def supply_matches(graph, board):
    """Compare two-pin bypass/bulk capacitor pads with IC supply pins."""
    supplies = rail_names(graph["nets"]) - {"GND"}
    result = {}
    for comp in graph["components"]:
        ref = comp["reference"]
        pins = comp.get("pins", {})
        nets = set(pins.values())
        if (
            not re.fullmatch(r"C[0-9]+", ref)
            or len(pins) != 2
            or "GND" not in nets
            or not nets & supplies
        ):
            continue
        rail = next(iter(nets & supplies))
        cap = board.get(ref, {})
        evidence = result[ref] = dict(
            rail=rail,
            layer=cap.get("layer"),
            candidates=[],
            target=None,
            status="missing or mismatched capacitor pads",
        )
        pads = cap.get("pads", [])
        if (
            not pads
            or {p["number"] for p in pads} != set(pins)
            or any(pins[p["number"]] != p["net"] for p in pads)
        ):
            continue
        live = [p for p in pads if p["net"] == rail]
        best = {}
        missing = []
        for node in graph["nets"][rail]:
            ic, pin = node["reference"], node["pin"]
            if not re.fullmatch(r"U[0-9]+", ic) or not supply_pin(node, rail):
                continue
            fp = board.get(ic, {})
            lands = [p for p in fp.get("pads", []) if p["number"] == pin]
            if not lands or any(p["net"] != rail for p in lands):
                missing.append(f"{ic}.{pin}")
                continue
            for src in live:
                for dest in lands:
                    d = math.hypot(src["x"] - dest["x"], src["y"] - dest["y"])
                    if ic not in best or d < best[ic]["distance_mm"]:
                        best[ic] = dict(
                            anchor=ic,
                            pin=pin,
                            pin_name=node["pin_name"],
                            pin_type=node["pin_type"],
                            cap_pad=src["number"],
                            distance_mm=d,
                            layer=fp.get("layer"),
                        )
        ranked = sorted(best.values(), key=lambda row: (row["distance_mm"], row["anchor"]))
        evidence["candidates"] = ranked
        evidence["missing_pins"] = sorted(missing)
        if missing:
            evidence["status"] = "incomplete IC pad evidence"
        elif not ranked:
            evidence["status"] = "no eligible supply pin"
        elif cap.get("layer") not in {"F.Cu", "B.Cu"} or cap["layer"] != ranked[0]["layer"]:
            evidence["status"] = "opposite or unknown board side"
        elif ranked[0]["distance_mm"] > 3:
            evidence["status"] = "distant"
        elif len(ranked) > 1 and ranked[0]["distance_mm"] >= 0.8 * ranked[1]["distance_mm"]:
            evidence["status"] = "ambiguous"
        else:
            evidence["target"] = ranked[0]["anchor"]
            close = len(ranked) > 1 and ranked[1]["distance_mm"] - ranked[0]["distance_mm"] <= 0.5
            evidence["status"] = "possible shared use" if close else "candidate"
        for item in ranked:
            item["distance_mm"] = round(item["distance_mm"], 3)
    return result


def supply_table(matches):
    if not matches:
        return []

    def description(candidate):
        return (
            f"{candidate['anchor']}.{candidate['pin']} ({candidate['pin_name']}) "
            f"{candidate['distance_mm']:.2f} mm {candidate['layer']}"
        )

    lines = [
        "## Supply capacitor pad distances",
        "",
        "Distances run from the supply pad to a same-net IC supply pin. "
        "Copper paths and the capacitor's intended function require review.",
        "",
        "| Part | Rail | Side | Closest supply pin | Next IC | Suggested IC | Status |",
        "|---|---|---|---|---|---|---|",
    ]
    for ref, match in sorted(matches.items(), key=lambda pair: int(pair[0][1:])):
        choices = [description(c) for c in match["candidates"][:2]] + ["—", "—"]
        status = match["status"]
        if match.get("missing_pins"):
            status += " (" + ", ".join(match["missing_pins"]) + ")"
        lines.append(
            f"| {ref} | {match['rail']} | {match['layer'] or '—'} | {choices[0]} | "
            f"{choices[1]} | {match['target'] or '—'} | {status} |"
        )
    return lines + [""]


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="kicad-auto pcb-association",
    )
    ap.add_argument("analysis_json", type=Path)
    ap.add_argument("pcb", type=Path)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args(argv)
    a = json.loads(args.analysis_json.read_text(encoding="utf-8"))
    pos = read_footprints(args.pcb)
    comps = {c["reference"]: c for c in a["components"]}
    labels = defaultdict(set)
    for name, pins in connections(a):
        for p in pins:
            labels[p["reference"]].add(name)
    anchors = [r for r in comps if r.startswith("U") and r in pos]
    support = [r for r in comps if r.startswith(("R", "C", "L", "D")) and r in pos]
    result = []
    for ref in sorted(support):
        p = pos[ref]
        ranked = sorted((math.hypot(p["x"] - pos[u]["x"], p["y"] - pos[u]["y"]), u) for u in anchors)
        if not ranked:
            continue
        d1, u1 = ranked[0]
        d2, u2 = ranked[1] if len(ranked) > 1 else (None, None)
        ratio = (d1 / d2) if d2 else None
        # Heuristic confidence is deliberately conservative and explainable.
        confidence = "low"
        if d1 <= 2.5 and (d2 is None or d1 < d2 and d1 <= 0.65 * d2):
            confidence = "high"
        elif d1 <= 5.0 and (d2 is None or d1 < d2 and d1 <= 0.8 * d2):
            confidence = "medium"
        nets = sorted(labels.get(ref, set()))
        result.append(
            {
                "reference": ref,
                "value": comps[ref]["value"],
                "pcb_x_mm": p["x"],
                "pcb_y_mm": p["y"],
                "nets": nets,
                "nearest_anchor": u1,
                "nearest_distance_mm": round(d1, 3),
                "second_nearest_anchor": u2,
                "second_distance_mm": round(d2, 3) if d2 is not None else None,
                "distance_ratio": round(ratio, 3) if ratio is not None else None,
                "proximity_confidence": confidence,
                "interpretation": "Candidate placement association only; verify against circuit function and schematic net connectivity.",
            }
        )
    out = {
        "schema_version": 5,
        "source_schematic": a.get("source_file"),
        "source_sha256": a.get("source_sha256"),
        "source_pcb": args.pcb.name,
        "counts": {
            "pcb_footprints": len(pos),
            "schematic_components": len(comps),
            "placed_support_components": len(result),
            "high": sum(x["proximity_confidence"] == "high" for x in result),
            "medium": sum(x["proximity_confidence"] == "medium" for x in result),
            "low": sum(x["proximity_confidence"] == "low" for x in result),
        },
        "method": "Euclidean distance between footprint origins and nearest IC footprint origin; no electrical ownership inferred.",
        "associations": result,
        "limitations": [
            "Footprint-origin distance ignores pad locations, body dimensions, copper connectivity and board side.",
            "Nearest IC is only a candidate, especially for rail-only decoupling capacitors.",
            "No schematic or PCB files are modified.",
        ],
    }
    if "nets" in a:
        out["connectivity_source"] = "kicadxml"
        out["supply_matches"] = supply_matches(a, pos)
        out["method"] += " Supply capacitors also use same-net pad centre distances."
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "pcb_associations.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    lines = [
        "# PCB placement evidence (v1.1)",
        "",
        "This is a review aid, not a circuit-ownership determination.",
        "",
        f"- PCB footprints parsed: **{len(pos)}**",
        f"- Schematic support parts with PCB footprints: **{len(result)}**",
        f"- High / medium / low proximity candidates: **{out['counts']['high']} / {out['counts']['medium']} / {out['counts']['low']}**",
        "",
        *supply_table(out.get("supply_matches")),
        "## Footprint origins",
        "",
        "| Part | Value | Nearest IC | Distance | Next IC | Distance | Confidence | Nets |",
        "|---|---|---:|---:|---:|---:|---|---|",
    ]
    for x in result:
        lines.append(
            f"| {x['reference']} | {x['value']} | {x['nearest_anchor']} | {x['nearest_distance_mm']:.2f} mm | {x['second_nearest_anchor'] or '—'} | {str(x['second_distance_mm']) + ' mm' if x['second_distance_mm'] is not None else '—'} | {x['proximity_confidence']} | {', '.join(x['nets']) or '—'} |"
        )
    lines += [
        "",
        "## Interpretation rules",
        "",
        "- High: nearest IC within 2.5 mm and clearly closer than the next IC.",
        "- Medium: nearest IC within 5 mm and reasonably separated from the next IC.",
        "- Low: ambiguous or farther away.",
        "- These thresholds are starting heuristics, not universal PCB design rules.",
        "",
        "## Limitations",
        "",
    ] + [f"- {x}" for x in out["limitations"]]
    (args.output / "pcb_associations.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
