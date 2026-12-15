"""Verify payments, negative controls and independent replay of the reached instructions."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from kards_rules import alignment, inventory
from kards_rules.storage import digest


REPORT = ROOT / "data/kards-rules/27198077/27198077-54073f4a7c909a508fe2/report.json"
LOCAL = bool(shutil.which("dotnet") and REPORT.is_file() and inventory.STEAM.exists()
             and (alignment.HOME / "KLink.Bot").is_dir())
from unittest.mock import patch
from kards_rules import conditional_plays as cp
from kards_rules.conditional_plays import fixtures, evidence, oracle, payment


class StrictInterpreter(unittest.TestCase):
    def test_filter_needs_an_axis_and_a_non_targeted_effect(self):
        card = dict(entries={fixtures.EVENT: 10}, official_id=1, compiled=True,
                    dependencies=["ChangeDefense", "getTotalDefense"])
        self.assertTrue(fixtures.matches(card))
        self.assertFalse(fixtures.matches(dict(card, dependencies=["ChangeDefense"])))
        self.assertFalse(fixtures.matches(dict(card, entries=dict(card["entries"], OnEnterPlay=10))))
        self.assertFalse(fixtures.matches(dict(card, static=dict(select_target=True))))

    def test_boolean_is_not_an_integer(self):
        self.assertFalse(oracle.calculate("Greater_IntInt", [5, 5], {}))
        self.assertTrue(oracle.calculate("GreaterEqual_IntInt", [5, 5], {}))
        for fn, args in (("Greater_IntInt", [True, 1]), ("BooleanAND", [1, True]), ("Max", [3]),
                         ("Unknown", [1, 1])):
            with self.subTest(fn=fn), self.assertRaises(ValueError):
                oracle.calculate(fn, args, {})

    def test_unknown_instruction_and_back_edge_are_not_empty_results(self):
        for op, error in (("jump", "step_limit"), ("not-a-real-op", "unresolved_op")):
            pg = dict(steps=[dict(op=op, bo=0, i=0, to=0)], entrypoints={fixtures.EVENT: 0})
            vr = oracle.Replay(dict(units=[]), dict(name="test"), dict(programs={"test":pg}), 0)
            with self.assertRaisesRegex(ValueError, error):
                vr.run()


@unittest.skipUnless(LOCAL, "requires the client, pinned local snapshot and independent kernel")
class CurrentBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        report = json.loads(REPORT.read_bytes())
        if report["build"] != inventory._build(inventory.STEAM):
            raise unittest.SkipTest("client changed")
        cls.rows = {r["id"]: r for r in report["cards"]}
        cls.raw = {}
        check = evidence.assess
        def capture(scene, active, muted, trials, data, helpers, seed):
            if scene["owner"] == 1:
                key = (data["predicates"][scene["name"]]["kind"], scene["pack"])
                cls.raw[key] = (active[0], muted[0], data, seed)
            return check(scene, active, muted, trials, data, helpers, seed)
        with patch.object(evidence, "assess", capture):
            cls.batch = cp.observe(report["cards"], report["catalog"], report["helpers"], seed=27198077)

    def test_observed_and_refused_plays(self):
        info = cp.summary(self.batch)
        self.assertEqual(info, self.batch["summary"])
        for k, v in dict(tested=16, effect_cards=16, cases=144, accepted=48, steps=2004, marked=6,
                         checked=144, negative=96, denied=32, variable_only=16, staged=2,
                         synthetic_tag=2, incomplete={}, issues={}, unavailable={}).items():
            self.assertEqual(info[k], v, k)
        for key, group in self.batch["groups"].items():
            clone = deepcopy(group)
            evidence.pair(clone)
            self.assertEqual(digest(group), digest(clone))
            for s in group["samples"]:
                if s["accepted"]:
                    evidence.validate(s, self.rows[key])
                    self.assertFalse(s["effect_verified"] or s["eligible"])
                if s["scene"]["pack"] == "short":
                    self.assertFalse(s["target"]["acted"])
                    self.assertEqual(0, s["settlement"]["cost"])

    def test_negative_or_missing_mirror_withholds_entire_group(self):
        group = next(iter(self.batch["groups"].values()))
        for remove in (True, False):
            clone = deepcopy(group)
            if remove:
                clone["samples"] = [s for s in clone["samples"] if s["scene"]["pack"] != "short"]
            else:
                clone["samples"][1]["settlement"]["cost"] += 1
            evidence.pair(clone)
            self.assertFalse(clone["accepted"])
            self.assertFalse(any(s["accepted"] for s in clone["samples"]))

    def test_tampered_step_input_position_and_result(self):
        sample, _, data, seed = self.raw["mobilize", "two"]
        for what in ("path", "receiver", "out", "result", "movement"):
            v = deepcopy(sample)
            if what == "path":
                v["trace"][2]["pc"] += 1
            if what == "receiver":
                v["receipts"][-1]["subject"] = 42
            if what == "out":
                v["outputs"][0]["param"] += 1
            if what == "result":
                v["after"]["units"][0]["defense"] -= 1
            if what == "movement":
                v["moved"][0]["slot"] += 1
            with self.subTest(what=what), self.assertRaises(ValueError):
                paid, _ = payment.check(v, v["scene"], data, seed)
                oracle.Replay(paid, v["scene"], data, v["setup"]).compare(v)

    def test_prior_payment_is_not_a_free_flag(self):
        for key in (("order", "prior_order"), ("spent", "paid_move")):
            sample, _, data, seed = self.raw[key]
            v = deepcopy(sample)
            v["prepared"]["credits"] += 1
            with self.assertRaises(ValueError):
                payment.check(v, v["scene"], data, seed)

    def test_edge_marker_and_legal_witness(self):
        for edge in ("left", "right"):
            v, w, _, _ = self.raw[edge, "marked"]
            self.assertNotEqual(v["after"], w["after"])
            v, w, _, _ = self.raw[edge, "unmarked"]
            self.assertEqual(v["after"], w["after"])
        for pack in ("below", "equal", "above"):
            self.assertTrue(self.raw["hq", pack][0]["legal"])
