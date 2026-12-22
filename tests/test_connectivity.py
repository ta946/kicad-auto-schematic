import unittest
import xml.etree.ElementTree as ET

from kicad_auto.connectivity import connections, parse_export


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.root = ET.fromstring("""
        <export>
          <libparts><libpart lib="Device" part="R"><pins>
            <pin num="1"/><pin num="2"/>
          </pins></libpart></libparts>
          <components>
            <comp ref="R1"><libsource lib="Device" part="R"/></comp>
            <comp ref="R2"><libsource lib="Device" part="R"/></comp>
          </components>
          <nets>
            <net name="/sheet/local"><node ref="R1" pin="1"/><node ref="R2" pin="1"/></net>
            <net name="isolated"><node ref="R1" pin="2" pintype="passive+no_connect"/></net>
          </nets>
        </export>""")

    def test_pin_index_and_isolation(self):
        graph = parse_export(self.root)
        self.assertEqual(graph["missing_pins"], ["R2.2"])
        self.assertEqual(graph["components"][0]["pins"]["1"], "/sheet/local")
        self.assertEqual(graph["nets"]["isolated"][0]["pin_type"], "passive+no_connect")
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            list(connections(graph))
        ET.SubElement(self.root.find("nets/net"), "node", ref="R2", pin="2")
        graph = parse_export(self.root)
        self.assertEqual(list(dict(connections(graph))), ["/sheet/local"])

    def test_duplicate_assignment(self):
        self.root.find("nets/net/node").set("pin", "2")
        with self.assertRaisesRegex(ValueError, "Duplicate pin"):
            parse_export(self.root)

    def test_unknown_pin(self):
        self.root.find("nets/net/node").set("pin", "3")
        with self.assertRaisesRegex(ValueError, "Unknown pin"):
            parse_export(self.root)
