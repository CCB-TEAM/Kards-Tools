from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import deployment, inventory
from kards_rules.alignment import HOME
from kards_rules.flow import reachable, hand_scope
from kards_rules.static_evidence import inspect_static


class Scope(unittest.TestCase):
    def test_correct_branch_target_and_flow_stack(self):
        rows = [{"bo": 0, "op": "pushFlow", "to": 99},
                {"bo": 10, "op": "pushFlow", "to": 80},
                {"bo": 20, "op": "jumpIfNot", "to": 50},
                {"bo": 30, "op": "popFlow"}, {"bo": 40, "op": "call", "fn": "unused"},
                {"bo": 50, "op": "jump", "to": 30}, {"bo": 60, "op": "return"},
                {"bo": 80, "op": "popFlow"}, {"bo": 99, "op": "return"}]
        self.assertEqual([s["bo"] for s in reachable(rows, 10)], [10, 20, 30, 50, 80, 99])
        rows[5]["to"] = 12
        with self.assertRaises(ValueError):
            reachable(rows, 10)

    def test_different_event_does_not_supply_a_dependency(self):
        program = {"entrypoints": {"OnPlayedFromHand": 12, "OnDestroyed": 55},
                   "steps": [{"bo": 12, "op": "call", "fn": "Private"},
                             {"bo": 16, "op": "return"},
                             {"bo": 55, "op": "call", "fn": "SpawnCardInHandBySide",
                              "args": [{"name": "card_example"}]},
                             {"bo": 80, "op": "return"}],
                   "locals": {"Private": [{"bo": 0, "op": "call", "fn": "GetTotal"},
                                          {"bo": 16, "op": "return"}]}}
        scope = hand_scope(program)
        self.assertTrue(scope["complete"])
        self.assertEqual(scope["functions"], ["GetTotal", "Private"])
        self.assertFalse(scope["literals"])
        program["steps"][1]["op"] = "popFlow"
        self.assertFalse(hand_scope(program)["complete"])

    def test_zero_cost_has_no_fabricated_negative_input(self):
        profile = dict(id="test", stats=dict(cost=0))
        scenes = list(deployment.cases(profile, 0))
        self.assertEqual(len(scenes), 8)
        self.assertGreaterEqual(min(s["kredits"] for s in scenes), 0)

    def test_ordinary_placement_contract_has_no_implicit_modifiers(self):
        self.assertEqual(deployment.place(2, 2, 3, 6, 6),
                         dict(allowed=True, balance=0, location=6, slot=4))
        for owner, active, used, balance, cost in ((1, 2, 0, 9, 2), (1, 1, 4, 6, 3), (2, 2, 1, 2, 3)):
            result = deployment.place(owner, active, used, balance, cost)
            self.assertEqual(result, dict(allowed=False, balance=balance, location=None, slot=0))
        for invalid in (True, -1, 5, None):
            with self.assertRaises(ValueError):
                deployment.place(1, 1, invalid, 9, 2)


@unittest.skipUnless(inventory.STEAM.exists() and HOME.exists(), "requires local KLink and Steam")
class Deployment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profiles = {k: v for k, v in inspect_static()["cards"].items() if v["eligible_for_probe"]}
        cls.tests = deployment.verify(cls.profiles, HOME, 27198077)

    def test_legal_rejected_and_mirror(self):
        self.assertEqual(len(self.tests), 87)
        self.assertEqual(sum(t["scenarios"] for t in self.tests.values()), 868)
        for key, t in self.tests.items():
            with self.subTest(key=key):
                self.assertTrue(t["ok"], t["issues"])
                self.assertFalse(t["effect_verified"])
                self.assertEqual(t["legal"], 4)
                self.assertEqual(t["illegal"], t["scenarios"]-4)
                self.assertTrue(t["examples"]["legal"]["unresolved"])

    def test_mismatched_slot_and_early_unknown_rejected(self):
        key = next(iter(self.tests))
        profile = self.profiles[key]
        scene = next(deployment.cases(profile, 27198077))
        example = self.tests[key]["examples"]["legal"]
        for mutation in ("slot", "unknown", "other"):
            clone = deepcopy(example)
            if mutation == "slot":
                clone["after"]["card"]["slot"] += 1
            elif mutation == "unknown":
                clone["unresolvedAtMove"] = 1
            else:
                clone["unresolved"]["UnknownCall"] = 1
            with self.assertRaises(ValueError):
                deployment.check(scene, profile, clone)

    def test_missing_mirror_or_boundary_does_not_release(self):
        cards = [dict(id=k, deployment=deepcopy(v), static=self.profiles[k]) for k,v in self.tests.items()]
        report = dict(cards=cards, seed=27198077, code={"deployment":"a", "kernel/Deployment.cs":"b"},
            deployment=dict(attempted=87, passed=87, cases=868, verified_legal=348, verified_illegal=520))
        self.assertTrue(all(deployment.contract(report)[0].values()))
        cards[0]["deployment"]["checks"].pop()
        self.assertFalse(deployment.contract(report)[0]["deploy_boundaries"])


if __name__ == "__main__":
    unittest.main()
