"""Export a KiCad schematic as a validated component, pin and net graph."""

import argparse
import hashlib
import json
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from kicad_auto.cli import add_cli_argument


def parse_export(root):
    libraries = {}
    for part in root.findall("libparts/libpart"):
        pins = {pin.attrib["num"] for pin in part.findall("pins/pin")}
        for name in [part.attrib["part"]] + [a.text for a in part.findall("aliases/alias")]:
            libraries[part.attrib["lib"], name] = pins

    components = {}
    for comp in root.findall("components/comp"):
        ref = comp.attrib["ref"]
        if ref in components:
            raise ValueError(f"Duplicate reference {ref}")
        source = comp.find("libsource")
        if source is None:
            raise ValueError(f"Missing library source for {ref}")
        key = source.attrib["lib"], source.attrib["part"]
        if key not in libraries:
            raise ValueError(f"Unknown library part for {ref}: {key}")
        components[ref] = dict(
            reference=ref,
            value=comp.findtext("value", ""),
            footprint=comp.findtext("footprint", ""),
            lib_id=":".join(key),
            pins={pin: None for pin in sorted(libraries[key])},
        )
    if not components:
        raise ValueError("No exported components")

    nets = {}
    for net in root.findall("nets/net"):
        name = net.attrib["name"]
        if not name or name in nets:
            raise ValueError(f"Empty or duplicate net name {name!r}")
        nodes = []
        for node in net.findall("node"):
            ref, pin = node.attrib["ref"], node.attrib["pin"]
            if ref not in components or pin not in components[ref]["pins"]:
                raise ValueError(f"Unknown pin {ref}.{pin} in {name}")
            mapping = components[ref]["pins"]
            if mapping[pin] is not None:
                raise ValueError(f"Duplicate pin {ref}.{pin} in {mapping[pin]} and {name}")
            mapping[pin] = name
            nodes.append(
                dict(
                    reference=ref,
                    pin=pin,
                    pin_name=node.get("pinfunction", ""),
                    pin_type=node.get("pintype", ""),
                )
            )
        if not nodes:
            raise ValueError(f"Empty net {name}")
        nets[name] = nodes

    missing = [
        f"{ref}.{pin}"
        for ref, comp in components.items()
        for pin, name in comp["pins"].items()
        if name is None
    ]
    singles = [name for name, nodes in nets.items() if len(nodes) == 1]
    return dict(
        schema_version=7,
        components=list(components.values()),
        nets=nets,
        missing_pins=missing,
        single_pin_nets=singles,
        counts=dict(
            components=len(components),
            nets=len(nets),
            single_pin_nets=len(singles),
            exported_pins=sum(map(len, nets.values())),
            missing_pins=len(missing),
        ),
    )


def export_graph(path, cli, *, allow_empty=False):
    """Export the specified schematic in its own project context, then validate the XML."""
    with tempfile.TemporaryDirectory() as tmp:
        xml = Path(tmp) / "nets.xml"
        subprocess.run(
            [
                cli,
                "sch",
                "export",
                "netlist",
                "--format",
                "kicadxml",
                "-o",
                str(xml),
                str(path.resolve()),
            ],
            check=True,
        )
        root = ET.parse(xml).getroot()
    if allow_empty and not root.findall("components/comp"):
        return None
    return parse_export(root)


def connections(data):
    """Yield shared nets or legacy global-label occurrences."""
    if data.get("missing_pins"):
        raise ValueError("Incomplete pin export. Resolve missing pins before grouping.")
    if "nets" in data:
        for name, nodes in data["nets"].items():
            if len(nodes) > 1:
                yield name, nodes
    else:
        for label in data["global_labels"]:
            yield label["name"], label.get("matched_pins", [])


def main(argv=None):
    parser = argparse.ArgumentParser(prog="kicad-auto connectivity", description=__doc__)
    parser.add_argument("schematic", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    add_cli_argument(parser)
    args = parser.parse_args(argv)
    path = args.schematic.resolve()
    try:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        graph = export_graph(path, args.cli)
        graph.update(source_file=path.name, source_sha256=digest)
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "connectivity.json").write_text(json.dumps(graph, indent=2), encoding="utf-8")
        print(json.dumps(graph["counts"], indent=2))
        if graph["missing_pins"]:
            parser.error("Pins absent from export: " + ", ".join(graph["missing_pins"]))
    except (OSError, subprocess.CalledProcessError, KeyError, ValueError, ET.ParseError) as exc:
        parser.error(str(exc))
