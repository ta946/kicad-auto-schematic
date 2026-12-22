"""Describe operating circuits without changing exclusive placement groups."""

import re
from collections import defaultdict

from kicad_auto.analysis.topology_grouping import rail_names


class Circuits:
    def __init__(self, graph, blocks):
        self.parts = blocks["parts"]
        self.blocks = blocks
        self.nodes = graph["nets"]
        self.rails = rail_names(self.nodes)
        self.supplies = self.rails - {"GND"}
        self.nets = {r: set(p["nets"]) for r, p in self.parts.items()}
        self.terminals = defaultdict(dict)
        for net, nodes in self.nodes.items():
            for node in nodes:
                name = node.get("pin_name", "")
                suffix = "_" + node["pin"]
                if name.endswith(suffix):
                    name = name[: -len(suffix)]
                if name:
                    self.terminals[node["reference"]][name] = net
        self.items = []
        self.membership = defaultdict(list)

    def on(self, net, role):
        return sorted(r for r, p in self.parts.items() if p["role"] == role and net in self.nets[r])

    def between(self, family, a, b):
        return sorted(
            r for r, nets in self.nets.items() if re.fullmatch(family + r"[0-9]+", r) and nets == {a, b}
        )

    def add(self, kind, key, roles, nets, description, missing=()):
        """Record only the terminals participating in this subcircuit."""
        identifier = f"{kind}/{key}"
        members = sorted({r for refs in roles.values() for r in refs})
        internal, boundary = {}, {}
        for net in sorted(set(nets)):
            inside, outside = [], []
            for node in self.nodes[net]:
                ref = node["reference"]
                (inside if ref in members else outside).append(f"{ref}.{node['pin']}")
            if not inside:
                raise ValueError(f"{identifier} does not touch {net}")
            if outside or net in self.rails:
                boundary[net] = dict(inside=sorted(inside), outside=sorted(outside))
            else:
                internal[net] = sorted(inside)
        for ref in members:
            self.membership[ref].append(identifier)
        self.items.append(
            dict(
                id=identifier,
                kind=kind,
                roles=roles,
                members=members,
                internal=internal,
                boundary=boundary,
                description=description,
                missing=list(missing),
            )
        )

    def indicators(self):
        for led, part in sorted(self.parts.items()):
            if part["role"] != "indicator":
                continue
            pins = self.terminals[led]
            a, k = pins.get("A"), pins.get("K")
            if not a or not k or a == k or {a, k} & self.rails:
                continue
            series = self.on(a, "LED series resistor")
            switches = [
                q
                for q in self.on(k, "transistor")
                if self.terminals[q].get("C") == k and self.terminals[q].get("E") == "GND"
            ]
            if len(series) != 1 or len(switches) != 1:
                continue
            resistor, switch = series[0], switches[0]
            control = self.terminals[switch].get("B")
            if not control or control not in self.nets[switch] or control in self.rails | {a, k}:
                continue
            rail = next(iter(self.nets[resistor] & self.supplies))
            self.add(
                "indicator",
                led,
                dict(series=series, led=[led], switch=switches),
                [rail, a, k, control, "GND"],
                f"{rail} → {resistor} → {led} → {switch} → GND. {control} drives the base.",
            )

    def dividers(self):
        for net in sorted(self.nodes.keys() - self.rails):
            low = self.between("R", net, "GND")
            high = [(r, s) for s in sorted(self.supplies) for r in self.between("R", net, s)]
            if len(high) != 1 or len(low) != 1:
                continue
            upper, rail = high[0]
            filters = self.between("C", net, "GND")
            description = f"{rail} → {upper} → {net} → {low[0]} → GND."
            if filters:
                description += f" {', '.join(filters)} shunts the midpoint to ground."
            self.add(
                "divider",
                net,
                dict(upper=[upper], lower=low, filter=filters),
                [rail, net, "GND"],
                description,
            )

    def supply_caps(self, ic, rail):
        # Membership is independent of the single placement target. A nearby
        # regulator output and its load can legitimately share one capacitor.
        caps = []
        for ref, match in sorted(self.blocks.get("supply_matches", {}).items()):
            if match["rail"] != rail or not match["target"]:
                continue
            count = 2 if match["status"] == "possible shared use" else 1
            if any(c["anchor"] == ic for c in match["candidates"][:count]):
                caps.append(ref)
        return caps

    def power(self):
        for ic, part in sorted(self.parts.items()):
            if not re.fullmatch(r"U[0-9]+", ic) or "GND" not in self.nets[ic]:
                continue
            rails = self.nets[ic] & self.supplies
            by_type = defaultdict(set)
            for rail in rails:
                for pin in self.nodes[rail]:
                    if pin["reference"] == ic:
                        by_type[pin.get("pin_type")].add(rail)
            for rail in sorted(rails):
                caps = self.supply_caps(ic, rail)
                if caps:
                    self.add(
                        "supply",
                        f"{ic}/{rail}",
                        dict(device=[ic], capacitors=caps),
                        [rail, "GND"],
                        f"{rail} to GND near {ic} through {', '.join(caps)}.",
                    )
            if (
                part["role"] == "possible regulator"
                and len(by_type["power_in"]) == 1
                and len(by_type["power_out"]) == 1
            ):
                (vin,) = by_type["power_in"]
                (vout,) = by_type["power_out"]
                if vin == vout:
                    continue
                inputs = self.supply_caps(ic, vin)
                outputs = self.supply_caps(ic, vout)
                gaps = [
                    f"{net} capacitor association"
                    for net, refs in ((vin, inputs), (vout, outputs))
                    if not refs
                ]
                self.add(
                    "regulator",
                    ic,
                    dict(regulator=[ic], input_caps=inputs, output_caps=outputs),
                    [vin, vout, "GND"],
                    f"{vin} → {ic} → {vout}.",
                    gaps,
                )
            if self.terminals[ic].get("SW") == "SW":
                inductors = self.on("SW", "converter inductor")
                if len(inductors) != 1:
                    continue
                coil = inductors[0]
                (output,) = self.nets[coil] & self.supplies
                if output not in by_type["power_out"]:
                    continue
                caps = self.supply_caps(ic, output)
                self.add(
                    "buck output",
                    ic,
                    dict(converter=[ic], inductor=[coil], output_caps=caps),
                    ["SW", output, "GND"],
                    f"{ic} switch pin → {coil} → {output}.",
                    [] if caps else ["output capacitor association"],
                )

    def protection(self):
        for connector, part in sorted(self.parts.items()):
            if part["role"] == "USB-C connector":
                for net in ("CC1", "CC2", "VBUS"):
                    roles = dict(connector=[connector], clamp=self.on(net, "shunt protection"))
                    if net != "VBUS":
                        roles["termination"] = self.on(net, "USB-C pull-down")
                    gaps = [role for role, refs in roles.items() if not refs]
                    self.add(
                        "USB-C",
                        f"{connector}/{net}",
                        roles,
                        [net, "GND"],
                        f"{net} at {connector}. Check the branches to ground.",
                        gaps,
                    )
            if part["role"] == "matrix connector":
                for net in sorted(self.nets[connector]):
                    if not net.startswith(("ROW", "COL")):
                        continue
                    arrays = [r for r in self.on(net, "ESD protection array") if "GND" in self.nets[r]]
                    roles = dict(connector=[connector], protection=arrays)
                    if net.startswith("COL"):
                        roles.update(
                            shunt=self.between("C", net, "GND"), pull_down=self.between("R", net, "GND")
                        )
                    gaps = [role for role, refs in roles.items() if not refs]
                    nets = [net] + (["GND"] if any(roles[k] for k in roles if k != "connector") else [])
                    self.add(
                        "matrix", f"{connector}/{net}", roles, nets, f"{connector} carries {net}.", gaps
                    )

    def pullups(self):
        data, clock = "I2C_SDA", "I2C_SCL"
        for rail in sorted(self.supplies):
            sda = self.between("R", data, rail)
            scl = self.between("R", clock, rail)
            if sda and scl:
                self.add(
                    "I2C pull-ups",
                    rail,
                    dict(data=sda, clock=scl),
                    [data, clock, rail],
                    f"{', '.join(sda)} pulls SDA and {', '.join(scl)} pulls SCL to {rail}.",
                )

    def support(self):
        for ref, part in sorted(self.parts.items()):
            role = part["role"]
            nets = self.nets[ref]
            if role == "battery power management" and "GND" in nets:
                if {"NTC", "ICHG", "VSYS"} <= nets:
                    roles = dict(
                        charger=[ref],
                        battery=self.on("NTC", "battery connector"),
                        temperature=self.on("NTC", "thermistor"),
                        current_set=self.between("R", "ICHG", "GND"),
                    )
                    self.add(
                        "charger",
                        ref,
                        roles,
                        ["VBAT", "NTC", "ICHG", "GND", "VBUS", "VSYS"],
                        f"{ref} links VBUS, VBAT and VSYS. NTC and ICHG identify the sensing and setting branches.",
                        [k for k, v in roles.items() if not v],
                    )
                for net in sorted(n for n in nets if n == "DEC" or n.endswith("_MODE")):
                    family = "C" if net == "DEC" else "R"
                    branch = self.between(family, net, "GND")
                    if branch:
                        self.add(
                            "configuration",
                            f"{ref}/{net}",
                            dict(device=[ref], shunt=branch),
                            [net, "GND"],
                            f"{net} at {ref} has a branch to ground.",
                        )
            if role == "I2C device" and "CRST" in nets:
                caps = self.between("C", "CRST", "GND")
                if caps:
                    self.add(
                        "sensor support",
                        ref,
                        dict(device=[ref], shunt=caps),
                        ["CRST", "GND"],
                        f"CRST at {ref} connects to a capacitor to ground.",
                    )
            if role == "rail link":
                loads = [
                    (rail, ic)
                    for rail in sorted(nets)
                    for ic in self.on(rail, "I2C device")
                    if self.supply_caps(ic, rail)
                ]
                for rail, ic in loads:
                    # Require a dedicated downstream rail with only this device as a load.
                    if any(r != ic and r.startswith("U") and rail in ns for r, ns in self.nets.items()):
                        continue
                    (feed,) = nets - {rail}
                    self.add(
                        "supply filter",
                        ref,
                        dict(series=[ref], load=[ic], shunt=self.supply_caps(ic, rail)),
                        [feed, rail, "GND"],
                        f"{feed} → {ref} → {rail} at {ic}.",
                    )
            if role == "debug connector":
                self.add(
                    "debug",
                    ref,
                    dict(connector=[ref]),
                    nets & {"SWDCLK", "SWDIO", "NRESET", "VDD", "GND"},
                    f"Follow SWD clock and data from {ref} to the controller.",
                )
            if role == "Schottky diode" and len(nets) == 2 and not nets & self.rails:
                grounded = {
                    n: [r for r in self.on(n, "switch") if self.nets[r] == {n, "GND"}] for n in nets
                }
                switched = [n for n in nets if grounded[n]]
                if len(switched) == 1:
                    contact = switched[0]
                    (signal,) = nets - {contact}
                    self.add(
                        "button",
                        ref,
                        dict(
                            diode=[ref], switch=grounded[contact], contacts=self.on(contact, "connector")
                        ),
                        [signal, contact, "GND"],
                        f"{ref} bridges {signal} and {contact}. The switch connects {contact} to ground.",
                    )

    def report(self):
        covered = {net for item in self.items for net in (*item["internal"], *item["boundary"])}
        remaining = {
            net: sorted(f"{p['reference']}.{p['pin']}" for p in nodes)
            for net, nodes in sorted(self.nodes.items())
            if len(nodes) > 1 and net not in covered and net not in self.rails
        }
        return dict(
            other_signals=remaining,
            schema_version=1,
            source_sha256=self.blocks["source_sha256"],
            values={r: p["value"] for r, p in sorted(self.parts.items())},
            circuits=self.items,
            shared={r: ids for r, ids in sorted(self.membership.items()) if len(ids) > 1},
            outside_patterns=sorted(self.parts.keys() - self.membership.keys()),
        )


def recognize_circuits(graph, blocks):
    if graph.get("source_sha256") != blocks["source_sha256"]:
        raise ValueError("Circuit graph and placement evidence differ")
    circuits = Circuits(graph, blocks)
    circuits.indicators()
    circuits.dividers()
    circuits.power()
    circuits.protection()
    circuits.pullups()
    circuits.support()
    return circuits.report()


def circuit_markdown(report):
    groups = defaultdict(list)
    for item in report["circuits"]:
        groups[item["kind"]].append(item)
    lines = [
        "# Operating circuits",
        "",
        "These are circuit candidates inferred from connectivity, symbol roles and available PCB evidence. "
        "A component may participate in multiple circuits and still have one placement.",
        "",
        "External endpoints show where to follow each signal. Supply and ground fanout is in circuits.json. "
        "Missing evidence describes the recognition rule and does not establish a design fault.",
        "",
    ]
    for kind in sorted(groups, key=lambda name: (name == "supply", name)):
        lines.extend([f"## {kind[0].upper() + kind[1:]}", ""])
        for item in groups[kind]:
            key = item["id"].split("/", 1)[1]
            lines += [f"### {key}", "", item["description"], ""]
            for role, refs in item["roles"].items():
                if refs:
                    parts = ", ".join(f"{r} ({report['values'][r]})" for r in refs)
                    lines.append(f"- {role.replace('_', ' ').capitalize()} — {parts}")
            for net, pins in item["internal"].items():
                lines.append(f"- Internal `{net}` — {', '.join(pins)}")
            supplies = rail_names(item["boundary"])
            for net, pins in item["boundary"].items():
                if net not in supplies:
                    lines.append(
                        f"- Follow `{net}` from {', '.join(pins['inside'])} to {', '.join(pins['outside'])}"
                    )
            rails = sorted(item["boundary"].keys() & supplies)
            for rail in rails:
                lines.append(f"- `{rail}` — " + ", ".join(item["boundary"][rail]["inside"]))
            if item["missing"]:
                lines.append("- **Check evidence** — " + ", ".join(item["missing"]))
            lines.append("")
    lines.extend(["## Other shared signals", ""])
    for net, pins in report["other_signals"].items():
        lines.append(f"- `{net}` — " + ", ".join(pins))
    if not report["other_signals"]:
        lines.append("None.")
    lines.extend(["", "## Shared components", ""])
    for ref, ids in report["shared"].items():
        lines.append(f"- **{ref}** — " + ", ".join(f"`{i}`" for i in ids))
    if not report["shared"]:
        lines.append("None identified.")
    lines += [
        "",
        "## Outside recognized patterns",
        "",
        ", ".join(report["outside_patterns"]) or "None.",
        "",
    ]
    return "\n".join(lines)
