"""Suggest functional blocks from KiCad connectivity without changing the circuit."""

import argparse
import json
import re
from pathlib import Path

from kicad_auto.analysis.circuits import circuit_markdown, recognize_circuits
from kicad_auto.analysis.pcb_association import supply_table
from kicad_auto.analysis.topology_grouping import rail_names

GROUND = {"GND"}


def kind(ref):
    return re.sub(r"[0-9]+$", "", ref)


def role(component, nets, peers):
    """Return a candidate function and the observations behind it."""
    ref = component["reference"]
    symbol = component["lib_id"].split(":")[-1]
    family = kind(ref)
    rails = rail_names(nets)
    signals = nets - rails
    power = (nets & rails) - GROUND
    grounded = bool(nets & GROUND)
    if family == "U":
        if {"VBAT", "VBUS", "SW"} <= nets:
            return "battery power management", "battery, input and switch nets"
        if {"SWDIO", "SWDCLK"} <= nets:
            return "controller", "SWD debug interface"
        if {"I2C_SDA", "I2C_SCL"} <= nets:
            return "I2C device", "shared clock and data"
        if symbol.upper().startswith(("TPD4E", "ESD_ARRAY")):
            return "ESD protection array", symbol
        if grounded and len(power) == 2 and not signals:
            return "possible regulator", "two supply rails and ground"
    if family == "J":
        if {"CC1", "CC2", "VBUS"} <= nets:
            return "USB-C connector", "CC pair and VBUS"
        if {"SWDIO", "SWDCLK"} <= nets:
            return "debug connector", "SWD clock and data"
        if "VBAT" in nets:
            return "battery connector", "battery rail"
        if any(n.startswith("ROW") for n in nets) and any(n.startswith("COL") for n in nets):
            return "matrix connector", "row and column nets"
    if family == "SW":
        return "switch", symbol
    if family == "Q":
        return "transistor", symbol
    if family == "J":
        return "connector", symbol
    if family == "D":
        if symbol == "D_Schottky":
            return "Schottky diode", symbol
        if symbol.startswith("LED"):
            return "indicator", symbol
        if symbol in {"D_TVS", "D_Zener"} and grounded:
            return "shunt protection", symbol + " to ground"
    if len(nets) == 2 and len(component["pins"]) == 2:
        if family == "C" and grounded:
            if power:
                return "supply bypass or bulk capacitor", "supply to ground"
            return "signal shunt capacitor", "non-rail net to ground"
        if family == "L" and power and "SW" in signals:
            return "converter inductor", "switch node to supply"
        if family == "R":
            if len(power) == 2:
                return "rail link", "between supply rails"
            if signals and grounded:
                signal = next(iter(signals))
                if signal in {"CC1", "CC2"}:
                    return "USB-C pull-down", signal + " to ground"
                if "NTC" in component["value"].upper():
                    return "thermistor", "NTC value"
                if signal.startswith("COL"):
                    return "possible pull-down", signal + " to ground"
                return "ground resistor", signal + " to ground"
            if signals and power:
                signal = next(iter(signals))
                if signal in {"I2C_SDA", "I2C_SCL"}:
                    return "I2C pull-up", signal + " to supply"
                if any(p["lib_id"].split(":")[-1].startswith("LED") for p in peers[signal]):
                    return "LED series resistor", "LED terminal to supply"
                return "supply resistor", signal + " to supply"
    return "other", symbol


def recognize(graph):
    if graph.get("missing_pins"):
        raise ValueError("Incomplete pin export")
    components = {c["reference"]: c for c in graph["components"]}
    anchors = {r for r in components if kind(r) in {"U", "J", "Q", "SW"}}
    members = {
        n: {p["reference"] for p in nodes} for n, nodes in graph["nets"].items() if len(nodes) > 1
    }
    peers = {n: [components[r] for r in refs] for n, refs in members.items()}
    rails = rail_names(members)
    interfaces = []
    for net, refs in sorted(members.items()):
        if net not in rails:
            interfaces.append(
                dict(net=net, anchors=sorted(refs & anchors), support=sorted(refs - anchors))
            )

    parts = {}
    for ref, comp in sorted(components.items()):
        nets = set(comp["pins"].values()) & members.keys()
        function, reason = role(comp, nets, peers)
        signals = nets - rails
        direct = {r for n in signals for r in members[n] if r in anchors}
        # Follow passive-only junctions by one hop, e.g. the LED anode resistor.
        via = set()
        for n in signals:
            if members[n] & anchors:
                continue
            for peer in peers[n]:
                if peer["reference"] == ref or kind(peer["reference"]) not in {"R", "D", "L"}:
                    continue
                for adjacent in (set(peer["pins"].values()) & members.keys()) - rails:
                    via.update(members[adjacent] & anchors)
        rail_candidates = {r for n in (nets & rails) - GROUND for r in members[n] if r in anchors}
        candidates = direct | via if signals else rail_candidates
        if ref in anchors:
            target, basis = ref, "anchor"
        elif not signals:
            target, basis = None, "rail only" if nets else "isolated"
        elif len(candidates) == 1:
            target, basis = next(iter(candidates)), "direct" if direct else "via passive"
        else:
            target, basis = None, "shared" if candidates else "unresolved"
        parts[ref] = dict(
            value=comp["value"],
            role=function,
            evidence=reason,
            nets=sorted(nets),
            direct_anchors=sorted(direct - {ref}),
            candidates=sorted(candidates - {ref}),
            target=target,
            basis=basis,
        )

    # A pair of resistors on opposite rails may form a divider.
    for net, refs in members.items():
        if net in rails or not net.endswith("_SENSE"):
            continue
        pair = [parts[r] for r in refs if kind(r) == "R"]
        if len(pair) == 2 and {p["role"] for p in pair} == {"ground resistor", "supply resistor"}:
            for p in pair:
                p.update(role="sense divider", evidence=f"resistor pair from supply to ground via {net}")
    return dict(source_sha256=graph["source_sha256"], parts=parts, interfaces=interfaces)


def build_blocks(graph, review=None, overrides=None):
    result = recognize(graph)
    parts = result["parts"]
    blocks = {ref: [ref] for ref, p in parts.items() if p["basis"] == "anchor"}
    if review is not None:
        if (
            review.get("connectivity_source") != "kicadxml"
            or not review.get("hash_verified")
            or not graph.get("source_sha256")
            or graph["source_sha256"] != review.get("source_sha256")
        ):
            raise ValueError("Regenerate the review from this connectivity graph")
        result["source_pcb"] = review["source_pcb"]
        result["supply_matches"] = review.get("supply_matches", {})
        for ref, evidence in result["supply_matches"].items():
            part = parts[ref]
            if part["role"] != "supply bypass or bulk capacitor" or evidence["rail"] not in part["nets"]:
                raise ValueError(f"Unexpected supply evidence for {ref}")
            target = evidence["target"]
            if target is not None:
                best = evidence["candidates"][0]
                if (
                    target not in part["candidates"]
                    or target != best["anchor"]
                    or not any(
                        node["reference"] == target and node["pin"] == best["pin"]
                        for node in graph["nets"][evidence["rail"]]
                    )
                ):
                    raise ValueError(f"Unexpected supply pin for {ref}")
                part.update(
                    target=target,
                    basis="supply pad distance",
                    supply_pin=best["pin"],
                    supply_distance_mm=best["distance_mm"],
                )
        for row in review["parts"]:
            ref = row["reference"]
            if ref not in parts or sorted(row["labelled_nets"]) != parts[ref]["nets"]:
                raise ValueError(f"Review nets differ for {ref}")
            part = parts[ref]
            part["review_status"] = row["status"]
            placement = row["placement"]
            if placement is None:
                continue
            nearest = placement["nearest_anchor"]
            confidence = placement["proximity_confidence"]
            part.update(
                nearest=nearest, proximity=confidence, distance_mm=placement["nearest_distance_mm"]
            )
            # Legacy reviews lack pad evidence. Never override a rejected pad match.
            if (
                ref not in result["supply_matches"]
                and part["role"] == "supply bypass or bulk capacitor"
                and part["basis"] == "rail only"
                and nearest in part["candidates"]
                and confidence in {"medium", "high"}
            ):
                part.update(target=nearest, basis="supply and proximity")

    if overrides is None:
        overrides = {}
    if not isinstance(overrides, dict):
        raise ValueError("Overrides must map references to anchors or null")
    for ref, target in overrides.items():
        if ref not in parts or ref in blocks:
            raise ValueError(f"Expected a support reference, got {ref}")
        if target is not None and (not isinstance(target, str) or target not in blocks):
            raise ValueError(f"Unknown anchor {target} for {ref}")
        part = parts[ref]
        part.update(
            original_target=part["target"], original_basis=part["basis"], target=target, basis="override"
        )

    unassigned = []
    for ref, part in parts.items():
        if ref in blocks:
            continue
        if part["target"] is None:
            unassigned.append(ref)
        else:
            blocks[part["target"]].append(ref)
    result.update(
        blocks=blocks, unassigned=unassigned, schema_version=8, source_file=graph.get("source_file")
    )
    return result


def markdown(result):
    parts = result["parts"]
    lines = [
        "# Functional block proposals",
        "",
        "Targets suggest placement only. Shared nets and conflicting PCB observations remain visible.",
        "",
        "## Anchor blocks",
        "",
        "| Anchor | Value | Candidate role | Support |",
        "|---|---|---|---|",
    ]
    for anchor, members in result["blocks"].items():
        part = parts[anchor]
        value = part["value"].replace("|", r"\|")
        lines.append(f"| {anchor} | {value} | {part['role']} | {', '.join(members[1:]) or '—'} |")
    lines += [
        "",
        *supply_table(result.get("supply_matches")),
        "## Support parts",
        "",
        "| Part | Candidate role | Nets | Target | Basis | Nearest IC origin | Review |",
        "|---|---|---|---|---|---|---|",
    ]
    for ref, part in parts.items():
        if ref in result["blocks"]:
            continue
        nearest = f"{part['nearest']} ({part['proximity']})" if "nearest" in part else "—"
        nets = ", ".join(part["nets"]).replace("|", r"\|")
        lines.append(
            f"| {ref} | {part['role']} | {nets} | {part['target'] or '—'} | "
            f"{part['basis']} | {nearest} | {part.get('review_status', '—')} |"
        )
    lines += ["", "## Shared interfaces", ""]
    for interface in result["interfaces"]:
        if len(interface["anchors"]) > 1:
            anchors = ", ".join(interface["anchors"])
            support = ", ".join(interface["support"]) or "none"
            suffix = f" Support parts include {support}." if interface["support"] else ""
            lines.append(f"- `{interface['net']}` connects {anchors}.{suffix}")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="kicad-auto functional-blocks", description=__doc__)
    parser.add_argument("graph", type=Path)
    parser.add_argument("--review", type=Path)
    parser.add_argument("--overrides", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    def read(path):
        return json.loads(path.read_text(encoding="utf-8-sig")) if path else None

    try:
        graph = read(args.graph)
        result = build_blocks(graph, read(args.review), read(args.overrides))
        report = recognize_circuits(graph, result)
    except (ValueError, KeyError, OSError) as exc:
        parser.error(str(exc))
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "circuits.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    (args.output / "circuits.md").write_text(circuit_markdown(report), encoding="utf8")
    (args.output / "blocks.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    (args.output / "blocks.md").write_text(markdown(result), encoding="utf8")
