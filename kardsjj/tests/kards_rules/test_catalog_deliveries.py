"""A catalog offer only counts when the chosen instance actually reaches the paying side."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from kards_rules import alignment, inventory, catalog_deliveries as delivery
from kards_rules.catalog_deliveries import evidence, fixtures as fx, replay
from kards_rules.storage import digest


REPORT = ROOT / "data/kards-rules/27198077/27198077-5eb74a2c6e1728b0cccf/report.json"
LOCAL = bool(shutil.which("dotnet") and REPORT.is_file() and inventory.STEAM.exists()
             and (alignment.HOME / "KLink.Bot").is_dir())



class DeliveryShapes(unittest.TestCase):
    def test_literal_or_deferred_weather_request_is_not_a_paid_delivery(self):
        r = dict(entries={fx.PLAY: 10}, dependencies=[fx.SELECT, fx.ACTIVE])
        self.assertTrue(fx.matches(r))
        for method in r["dependencies"]:
            self.assertFalse(fx.matches(dict(r, dependencies=[method])))
        self.assertFalse(fx.matches(dict(r, entries={})))
        self.assertFalse(fx.matches(dict(r, dependencies=r["dependencies"]+["SpawnCardInHandBySide"])))

    def test_two_choices_are_ordered_and_slot_boundary_keeps_source_at_last_slot(self):
        meta = dict(cost=1, flag="hasChosen", board="tag", witness="source", label="tag", extra=["unknown"])
        scenes = list(fx.cases("anonymous", meta, 37, "marker"))
        self.assertEqual(len(scenes), 28)
        for owner in (1, 2):
            own = [s for s in scenes if s["owner"] == owner]
            self.assertEqual([tuple(s["picks"]) for s in own if s["mode"] == "normal"],
                             [(a, b) for a in range(3) for b in range(3)])
            full, = (s for s in own if s["mode"] == "last_slot")
            self.assertEqual([m["slot"] for m in full["markers"] if m["location"] == owner+2], list(range(8)))
            opposite, = (s for s in own if s["mode"] == "other_side")
            self.assertEqual(opposite["markers"][0]["owner"], 3-owner)
            self.assertEqual(opposite["markers"][0]["location"], 7-owner)
        batch, links = delivery._batch(scenes, dict(predicates={"anonymous": meta}))
        self.assertEqual(len(set(map(digest, batch))), len(batch))
        self.assertEqual(len(links), len(scenes))
        for scene, link in zip(scenes, links, strict=True):
            self.assertEqual({label: batch[pos] for label, pos in link.items()}, dict(fx.arms(scene, meta)))
        other = list(fx.cases("anonymous", dict(meta, boundary_index=2), 37, "marker"))
        for before, after in zip(scenes, other, strict=True):
            if before["mode"] in ("normal", "insufficient"):
                self.assertEqual(before, after)
            else:
                self.assertEqual(after, dict(before, picks=[2]))

    def test_unbound_subscriptions_are_rejected(self):
        fields = dict(trigger_count=1, suppression_trigger_count=0, trigger_indices=[2])
        pg = dict(entrypoints={"observed": 2})
        legacy = {"child": dict(usedTriggers=["observed"], suppressionExceptionTriggers=[])}
        self.assertEqual(fx._observers("child", pg, fields, legacy), ["observed"])
        for changed in ({}, {"entrypoints": {"different": 2}}):
            self.assertIsNone(fx._observers("child", changed, fields, legacy))
        self.assertIsNone(fx._observers("child", pg, dict(fields, trigger_count=2), legacy))
        self.assertIsNone(fx._observers("child", pg, dict(fields, suppression_trigger_count=1), legacy))


@unittest.skipUnless(LOCAL, "requires the archived snapshot, matching content and independent kernel")
class CurrentDeliveries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        prior = json.loads(REPORT.read_bytes())
        if inventory._build(inventory.STEAM) != prior["build"]:
            raise unittest.SkipTest("installed build differs")
        cls.helpers = prior["helpers"]
        cls.rows = {r["id"]: r for r in prior["cards"]}
        cls.original = digest(prior["cards"])
        cls.runs = {}
        actual = evidence.assess

        def capture(scene, groups, data, helpers):
            name = scene["id"]
            key = data["predicates"][name]["family"], scene["mode"]
            if key not in cls.runs:
                cls.runs[key] = scene, groups[0], data
            return actual(scene, groups, data, helpers)

        with patch.object(evidence, "assess", capture):
            cls.result = delivery.observe(prior["cards"], prior["catalog"], prior["helpers"], seed=27198077)
        cls.after = digest(prior["cards"])
        cls.groups = cls.result["groups"]

    def test_summary_and_non_activation(self):
        result = self.result
        self.assertEqual(self.original, self.after)
        self.assertEqual(delivery.context_info()["driver_sha256"], result["driver_sha256"])
        self.assertEqual(delivery.summary(result), result["summary"])
        for k, v in dict(tested=5, cases=88, checked=60, accepted=60, mirrors=30, isolated=6, negative=22,
                         effect_cards=5, accepted_cards_received=108, paid=60, reserve_sensitive=6,
                         changed_reserve_picks=2, changed_tag_offers=16, changed_tag_picks=16).items():
            self.assertEqual(result["summary"][k], v, k)
        for k in ("eligible", "live_verified", "effect_verified", "output_verified",
                  "label_verified", "pool_membership_verified", "future_events_verified"):
            self.assertFalse(result[k])
        self.assertEqual({g["predicate"]["family"] for g in self.groups.values()}, {"single", "repeat", "board", "hq"})

    def test_mirror_and_price_include_declined_selection(self):
        for n, g in self.groups.items():
            clone = deepcopy(g)
            evidence.pair(clone)
            self.assertEqual(g, clone)
            self.assertTrue(g["accepted"])
            for s in g["samples"]:
                if s["accepted"]:
                    evidence.validate(s, self.rows[n])
                    self.assertEqual(s["grade"], "yellow")
                    for which in ("official", "client"):
                        arms = s["settlement"][which]
                        primary, control = arms["native"], arms["decline"]
                        self.assertEqual(primary["payment"]["paid"], self.rows[n]["cost"])
                        self.assertEqual(primary["menu_sha256"], control["menu_sha256"])
                        self.assertEqual(primary["choices"][:1], control["choices"])
                        self.assertNotEqual(primary["after_sha256"], control["after_sha256"])
                        self.assertTrue(primary["selected"])
                        self.assertFalse(control["selected"])
                        self.assertFalse(primary["pending"])
                        self.assertIs(control["pending"], g["predicate"]["wait"])
                        if g["predicate"]["flag"]:
                            self.assertEqual(primary["queued"], [[31], []])
                            self.assertEqual(primary["selected"][:1], arms["muted"]["selected"])
                elif s["issues"]:
                    self.assertIn("uncompiled_dependency", s["issues"])
                    self.assertFalse(s["checked"])
                else:
                    self.assertTrue(s["negative_verified"])
                    info = s["settlement"]["official"]["native"]
                    if s["scene"]["mode"] == "last_slot":
                        self.assertEqual(info["selected"][0]["slot"], 8)
                        self.assertEqual(info["assignments"], 2)
                        self.assertEqual(len(info["choices"]), 1)
                    elif s["scene"]["mode"] == "insufficient":
                        self.assertEqual(info["before_sha256"], info["after_sha256"])

    def test_raw_window_queue_and_instance_mutations(self):
        for key, action in (
            (("board", "normal"), lambda r: r["writes"][4].update(target=31)),
            (("board", "normal"), lambda r: r["completions"][0]["after"].update(variables={})),
            (("repeat", "normal"), lambda r: r["windows"][0]["after"].update(queue=[])),
            (("repeat", "normal"), lambda r: r["completions"][1]["created"].update(id=7001)),
            (("repeat", "normal"), lambda r: r["menus"][1].update(index=2)),
            (("repeat", "normal"), lambda r: r["assignments"][1].update(immediate=None)),
            (("repeat", "last_slot"), lambda r: r["assignments"][1].update(queued=1)),
            (("repeat", "last_slot"), lambda r: r["before"]["cards"][2]["card"].update(slot=0)),
            (("single", "normal"), lambda r: r["menus"][0]["choices"][0].update(bound=True)),
            (("single", "normal"), lambda r: r["completions"][0].update(completion=None)),
            (("hq", "normal"), lambda r: r["writes"][-1].update(value=True)),
            (("hq", "normal"), lambda r: r["final"]["hq"][0].clear()),
            (("hq", "normal"), lambda r: r["pins"].append({})),
            (("hq", "normal"), lambda r: r["choices"][0].update(costs=[])),
            (("hq", "normal"), lambda r: r["evidence"]["reads"][0]["ids"].reverse()),
        ):
            scene, runs, data = self.runs[key]
            altered = deepcopy(runs["native"])
            action(altered)
            with self.assertRaises(ValueError):
                replay.verify(runs["native"]["scene"], altered, data, 0)

    def test_alternate_and_counter_readback_cannot_substitute_primary(self):
        scene, batch, data = self.runs["repeat", "normal"]
        for edit in (lambda runs: runs["typed"]["patches"][0].update(typed=False),
                     lambda runs: runs["muted"]["windows"][0].update(end=777),
                     lambda runs: runs["altered"].update(altered=[]),
                     lambda runs: runs["decline"]["offers"][0].update(index=0),
                     lambda runs: runs["native"].update(missing=[])):
            altered = deepcopy(batch)
            edit(altered)
            with self.assertRaises(ValueError):
                replay.receipts(scene, altered, data, 0, self.helpers)

    def test_recomputed_digest_does_not_approve_invalid_receipts(self):
        tested = next(g for g in self.groups.values() if g["predicate"]["family"] == "repeat")
        for edit in (lambda t: t["official"]["native"]["selected"][0].update(created_id=7002),
                     lambda t: t["official"]["native"]["payment"].update(paid=0),
                     lambda t: t["client"].pop("decline"),
                     lambda t: t["client"]["muted"].update(queued=[[31]]),
                     lambda t: t["official"]["native"].update(flags=[]),
                     lambda t: t["client"]["native"]["patches"][0].update(param=1),
                     lambda t: t["differences"].update(tags=[])):
            group = deepcopy(tested)
            row = group["samples"][0]
            edit(row["settlement"])
            row["record_sha256"] = evidence._stamp(row)
            evidence.pair(group)
            self.assertFalse(group["accepted"])
        group = deepcopy(tested)
        group["samples"] = [s for s in group["samples"] if s["scene"]["mode"] != "last_slot"]
        group["cases_sha256"] = digest([s["scene"] for s in group["samples"]])
        evidence.pair(group)
        self.assertFalse(group["accepted"])


if __name__ == "__main__":
    unittest.main()
