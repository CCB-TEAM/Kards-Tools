import unittest
from unittest.mock import patch

from scripts.kards_rules import child_checks, derived


class ChildChecksTests(unittest.TestCase):
    def setUp(self):
        self.unit = dict(id="unit", official_id="u", sha256="u", segments=0, compiled=False, has_hand_entry=False,
                         static=dict(sha256="u", eligible_for_probe=False))
        self.parent = dict(id="parent", has_hand_entry=True, program_sha256="p", literal_cards=["unit"],
                           abi_changes=[dict(name=child_checks.BOARD)], dependencies=[child_checks.BOARD])
        self.rows = [self.parent, self.unit]
        self.allowed = {"unit": "u"}

    def test_extra_definition_is_not_inherited_by_other_tasks(self):
        with patch.object(child_checks.probes, "accepted", return_value=self.allowed):
            rows, limited = child_checks.inputs(self.rows, {"tested": 24})
        self.assertFalse(limited)
        self.assertFalse(self.unit["static"]["eligible_for_probe"])
        self.assertEqual(derived.plan(rows, set())[0]["derived/entry"]["static"], ["unit"])
        self.assertIn("derived/blocked", derived.plan(self.rows, set())[0])
        self.unit["sha256"] = "other"
        with patch.object(child_checks.probes, "accepted", return_value=self.allowed):
            with self.assertRaises(ValueError):
                child_checks.inputs(self.rows, {"tested": 24})

    def test_field_read_and_other_creation_methods_cannot_borrow_board_permission(self):
        with patch.object(child_checks.probes, "accepted", side_effect=[{}, self.allowed]):
            rows, limited = child_checks.inputs(self.rows, {"tested": 24})
        tasks, _ = derived.plan(rows, set(), board_only=limited)
        self.assertEqual(set(tasks), {"derived/support/parent"})
        self.assertFalse(derived.scene_plans({"scenes/c": {"scene": {"side": 1}}}, tasks, {}, {}))
        outcomes = {"parent": {"ok": True}}
        with patch.object(child_checks, "recompile", return_value={}), \
                patch.object(child_checks.probes, "receipt", return_value=False):
            child_checks.restrict(outcomes, tasks, {"tested": 24}, {"parent": {}}, None, {}, {})
        self.assertFalse(outcomes["parent"]["ok"])
        self.assertFalse(outcomes["parent"]["restricted_creation"])
        self.parent["dependencies"].append("SpawnCardInHandBySide")
        self.assertIn("derived/blocked", derived.plan(rows, set(), board_only=limited)[0])
        self.parent["dependencies"] = []
        self.parent["abi_changes"][0]["name"] = "SpawnNextToCard"
        self.assertIn("derived/blocked", derived.plan(rows, set(), board_only=limited)[0])

    def test_unchecked_restricted_path_never_reaches_report(self):
        self.parent.update(trial=dict(ok=True, derived=True, requestedSpawns=["unit"]))
        audit = dict(candidates={"unit": dict(sha256="u", scope="restricted", opaque=["tag"], blocked_by=[])}, results={})
        with patch.object(child_checks.probes, "summary", return_value={}):
            with self.assertRaisesRegex(ValueError, "限定子项"):
                child_checks.attach(dict(cards=self.rows), audit)


if __name__ == "__main__":
    unittest.main()
