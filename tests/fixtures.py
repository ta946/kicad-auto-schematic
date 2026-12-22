"""Reusable synthetic circuits and KiCad snippets."""

from collections import defaultdict


def graph_of(**parts):
    components = []
    nets = defaultdict(list)
    for ref, spec in parts.items():
        symbol, *names = spec.split()
        pins = {str(i): name for i, name in enumerate(names, 1)}
        components.append(dict(reference=ref, value=symbol, lib_id="Device:" + symbol, pins=pins))
        for pin, name in pins.items():
            nets[name].append(dict(reference=ref, pin=pin))
    return dict(components=components, nets=nets, source_sha256="example")


def indicator():
    g = graph_of(U9="IC VSYS DRIVE GND", R99="R VSYS P", D2="LED N P", Q7="NPN DRIVE GND N")
    for nodes in g["nets"].values():
        for p in nodes:
            names = {"D2": ["K", "A"], "Q7": ["B", "E", "C"]}.get(p["reference"])
            if names:
                p["pin_name"] = names[int(p["pin"]) - 1] + "_" + p["pin"]
    return g


BOARD = """(kicad_pcb (footprint "Lib:R" (at 1 2 90) (property "Reference" "R1")
(property "Value" "10k") (layer "F.Cu") (pad "1" smd rect (net "GND") (size 1 1)))
(segment (start 0 0) (end 1 2) (width 0.2) (layer "F.Cu") (net "GND") (uuid "old")))"""
SCH = """(kicad_sch (symbol (lib_id "Device:R") (at 2 3 0)
(property "Reference" "R1") (property "Value" "10k"))
(wire (pts (xy 1 2) (xy 2 2))))"""
