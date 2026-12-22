import unittest
from copy import deepcopy

from kicad_auto.verification.verify import erc_checks


class ERCTests(unittest.TestCase):
    def setUp(self):
        warning = dict(
            description="Test warning",
            type="pin_to_pin",
            severity="warning",
            items=[dict(uuid="pin1", description="U1.1", pos=dict(x=2, y=3))],
        )
        self.source = dict(
            included_severities=["error", "warning"],
            ignored_checks=[],
            kicad_version="10",
            sheets=[dict(uuid_path="/", violations=[warning])],
        )
        self.draft = deepcopy(self.source)
        self.issue = self.draft["sheets"][0]["violations"][0]

    def test_layout_change_ignored(self):
        self.issue["items"][0]["pos"]["x"] = 100
        self.assertEqual(erc_checks(self.source, self.draft), [])

    def test_same_count_different_pin(self):
        self.issue["items"][0]["uuid"] = "pin2"
        self.assertTrue(erc_checks(self.source, self.draft))

    def test_duplicate_warning(self):
        self.draft["sheets"][0]["violations"].append(self.issue)
        self.assertTrue(erc_checks(self.source, self.draft))

    def test_existing_error_blocks_freeze(self):
        self.issue["severity"] = "error"
        self.assertTrue(erc_checks(self.draft, self.draft))

    def test_disabled_rules(self):
        self.draft["ignored_checks"].append({"key": "pin_to_pin"})
        self.assertTrue(erc_checks(self.source, self.draft))
