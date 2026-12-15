"""Explicit weather orders never establish how Forecast or auto-play dispatch them."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from kards_rules import alignment, inventory, weather_choices as weather
from kards_rules.weather_choices import chain, evidence, fixtures as fx, replay
from kards_rules.storage import digest


REPORT = ROOT / "data/kards-rules/27198077/27198077-5eb74a2c6e1728b0cccf/report.json"
LOCAL = bool(shutil.which("dotnet") and REPORT.is_file() and inventory.STEAM.exists()
             and (alignment.HOME / "KLink.Bot").is_dir())


class WeatherGuards(unittest.TestCase):
    def test_predicate_rejects_single_step_chain(self):
        entries = {fx.PLAY: 2, fx.ANSWER: 13, fx.START: 21}
        deps = {fx.SELECT, "GetAllActiveStaticCards", fx.SPAWN, "GetCardFromID", "IsSideActive"}
        row = dict(entries=entries, dependencies=sorted(deps))
        self.assertTrue(fx.matches(row))
        for event in entries:
            self.assertFalse(fx.matches(dict(row, entries={k: v for k, v in entries.items() if k != event})))
        for dep in deps:
            self.assertFalse(fx.matches(dict(row, dependencies=sorted(deps-{dep}))))

    def test_independent_matrix_covers_same_option_and_full_hand(self):
        scenes = list(fx.cases("anonymous", 5, "marker"))
        self.assertEqual(len(scenes), 22)
        self.assertEqual(len(set(map(digest, scenes))), 22)
        self.assertEqual(sum(len(list(fx.arms(s))) for s in scenes), 96)
        for side in (1, 2):
            own = [s for s in scenes if s["owner"] == side]
            self.assertEqual([(a, b) for a in range(3) for b in range(3)],
                             [tuple(s["picks"]) for s in own if s["mode"] == "normal"])
            full, = (s for s in own if s["mode"] == "full")
            self.assertEqual([m["slot"] for m in full["markers"] if m["location"] == side+2], list(range(8)))
            self.assertEqual([s["picks"] for s in own if s["mode"] == "decline"], [[-1, -1]])

    def test_unsupported_receiver_and_unused_result_are_not_interchangeable(self):
        step = dict(fn="GetCardFromID", recv=fx.LIBRARY,
                    args=[dict(int=55), dict(var="reply", scope="local")], outs=[dict(param=1, slot="reply")])
        self.assertEqual(chain._check_call(step), "reply")
        for changed in (dict(step, recv=None), dict(step, outs=[dict(param=0, slot="reply")]),
                        dict(step, args=[dict(int=55), dict(var="reply", scope="instance")])):
            with self.assertRaises(ValueError):
                chain._check_call(changed)

    def test_missing_slots_can_never_promote_labels(self):
        proof = dict(unresolved=["many", "one", "unknown"], stress={"changes_output": True}, observed={"test": 0},
                     draws=[dict(low=0, high=0)])
        fields = {k: dict(status="count_changed", slots=list(range(i))) for i, k in enumerate(("one", "many"), 1)}
        fields["unknown"] = dict(status="layout_unknown")
        with patch.object(fx, "Query") as evaluator:
            evaluator.return_value.evaluate.return_value = dict(observed=proof["observed"], draws=[dict(low=0, high=1)])
            result = fx.stress({}, proof, {}, {}, {}, fields, {}, dict(labels=["type", "a", "b", "c"]))
        self.assertFalse(result["label_verified"])
        self.assertFalse(result["limited_change"])
        self.assertTrue(result["range_change"])
        self.assertEqual(result["possible"], ["many", "unknown"])
        self.assertEqual(evaluator.call_count, 6)


@unittest.skipUnless(LOCAL, "requires archived client inputs and the independent local kernel")
class CurrentSnapshot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        prior = json.loads(REPORT.read_bytes())
        if inventory._build(inventory.STEAM) != prior["build"]:
            raise unittest.SkipTest("installed build differs from archive")
        cls.rows = {r["id"]: r for r in prior["cards"]}
        cls.original = digest(prior["cards"])
        real = evidence.assess
        cls.trace = {}

        def capture(scene, experiments, data):
            sample = real(scene, experiments, data)
            if scene["mode"] == "normal" and scene["picks"] == [1, 2] and scene["owner"] == 1:
                if "normal" not in cls.trace or sample["settlement"]["arms"]["native"]["end_guards"]:
                    cls.trace["normal"] = (scene, experiments[0], data)
            elif scene["owner"] == 1 and scene["mode"] != "normal":
                cls.trace[scene["mode"]] = (scene, experiments[0], data)
            return sample

        with patch.object(evidence, "assess", side_effect=capture):
            cls.result = weather.observe(prior["cards"], prior["catalog"], prior["helpers"], seed=27198077)
        cls.after = digest(prior["cards"])
        cls.groups = cls.result["groups"]

    def test_repeat_all_orders_both_reserve_lists_and_both_sides(self):
        self.assertEqual(self.original, self.after)
        self.assertEqual(weather.context_info()["driver_sha256"], self.result["driver_sha256"])
        self.assertEqual(self.result["summary"], weather.summary(self.result))
        for k, v in dict(tested=3, cases=66, checked=54, accepted=54, mirrors=27, negative=12, variants=288,
                         isolated=0, overflow=6, different_picks=36, effect_cards=3).items():
            self.assertEqual(self.result["summary"][k], v, k)
        self.assertFalse(self.result["automatic_play_verified"])
        self.assertFalse(self.result["label_verified"])
        self.assertFalse(self.result["live_verified"])
        self.assertFalse(self.result["eligible"])
        self.assertEqual(len(self.result["program_hashes"]), 12)
        scope = self.result["slot_scope"]
        self.assertEqual(scope["examined"], 1745)
        self.assertEqual(len(scope["multiple_slots"]), 12)
        self.assertEqual(len(scope["possible"]), 9)
        self.assertFalse(scope["unknown"])
        self.assertFalse(scope["partition_verified"])
        self.assertTrue(self.result["summary"]["bounded_union_matches"])
        for n, group in self.groups.items():
            self.assertFalse(group["issues"])
            self.assertEqual(group["accepted_count"], 18)
            for sample in group["samples"]:
                self.assertEqual(sample["experiment"], [sample["experiment"][0]]*4)
                if sample["accepted"]:
                    evidence.validate(sample, self.rows[n])
                    self.assertNotEqual(sample["grade"], "blue")
                else:
                    self.assertTrue(sample["negative_verified"])

    def test_guarded_weather_children_and_choice_overwrite(self):
        scene, runs, data = self.trace["normal"]
        native = replay.verify(next(fx.arms(scene)), runs[0], data, 0)
        self.assertGreater(native["end_guards"], 0)
        self.assertEqual(native["saved"], [7001, 7002])
        self.assertEqual(native["held"], [7002, 7002, None, None, None])
        self.assertEqual([r["name"] for r in native["deliveries"]], [native["selected"][1]["name"]])
        for group in self.groups.values():
            uncertainty = group["predicate"]["uncertainty"]
            self.assertEqual(len(uncertainty["unresolved"]), 11)
            self.assertEqual(len(uncertainty["possible"]), 1)
            self.assertFalse(uncertainty["possible_if_ordered"])
            self.assertEqual(uncertainty["slot_scope_sha256"], digest(self.result["slot_scope"]))
            self.assertTrue(uncertainty["limited_change"])
            self.assertTrue(uncertainty["range_change"])
            self.assertFalse(uncertainty["label_verified"])
            for sample in group["samples"]:
                arms = sample["settlement"]["arms"]
                if sample["accepted"]:
                    self.assertEqual(arms["skip_last"]["saved"], [7001, 7001])
                    self.assertFalse(arms["skip_all"]["deliveries"])
                    self.assertEqual(arms["single"]["saved"], [7001])
                    self.assertEqual(arms["skip_turn"]["held"], [7002]*4+[None])
                    self.assertEqual(arms["skip_turn"]["deliveries"][0]["turn"], 11)
                elif sample["scene"]["mode"] == "full":
                    self.assertFalse(arms["native"]["deliveries"][0]["received"])
                else:
                    self.assertFalse(arms["native"]["deliveries"])

    def test_raw_trace_changes_fail_even_if_all_arms_completed(self):
        scene, runs, data = self.trace["normal"]
        for edit in (lambda z: z.update(preludes=0), lambda z: z.update(programs_executed=0),
                     lambda z: z["choices"][1]["entered"]["state"].update(pending=False),
                     lambda z: z["evidence"]["reads"][0]["ids"].reverse(),
                     lambda z: z["pins"][0].update(value=False), lambda z: z["pins"][2].update(same=False),
                     lambda z: z["events"][-1]["args"].__setitem__(2, 7001),
                     lambda z: z["windows"][2].update(side=2), lambda z: z["lookups"].clear(),
                     lambda z: z["windows"][0]["after"].update(source={}),
                     lambda z: z["addresses"][-1].update(pc=0),
                     lambda z: z["turns"][1]["state"].update(active=1),
                     lambda z: z["turns"][3].update(weather=True),
                     lambda z: z["turns"][4].update(auto=[9001]),
                     lambda z: z["after"]["cards"][-1]["card"].update(slot=0)):
            modified = deepcopy(runs[0])
            edit(modified)
            with self.assertRaises(ValueError):
                replay.verify(next(fx.arms(scene)), modified, data, 0)

    def test_full_hand_and_decline_cannot_turn_into_positive_receipts(self):
        for mode, alter in (("decline", lambda r: r["offers"][0].update(index=0)),
                            ("full", lambda r: r["before"]["cards"][2]["card"].update(slot=0)),
                            ("full", lambda r: r["turns"][2]["state"]["cards"][-1].update(location=3))):
            scene, runs, data = self.trace[mode]
            modified = deepcopy(runs[0])
            alter(modified)
            with self.assertRaises(ValueError):
                replay.verify(next(fx.arms(scene)), modified, data, 0)

    def test_incomplete_mirrors_or_missing_boundaries_reject_the_matrix(self):
        for mode in ("decline", "normal", "full"):
            group = deepcopy(next(iter(self.groups.values())))
            group["samples"].remove(next(s for s in group["samples"] if s["scene"]["mode"] == mode))
            group["cases_sha256"] = digest([s["scene"] for s in group["samples"]])
            evidence.pair(group)
            self.assertTrue(group["issues"])
            self.assertFalse(group["accepted"])
            self.assertFalse(any(r["accepted"] for r in group["samples"]))

    def test_tampered_conditional_evidence_stays_red_even_with_a_recomputed_digest(self):
        for alter in (lambda t: t.update(automatic_play_verified=True),
                      lambda t: t.update(experiment=[]),
                      lambda t: t["settlement"]["uncertainty"].update(label_verified=True),
                      lambda t: t["settlement"]["choices"][1].update(end_cursor=-1),
                      lambda t: t["settlement"]["arms"].pop("single"),
                      lambda t: t["settlement"]["arms"]["skip_turn"]["deliveries"][0].update(turn=9),
                      lambda t: t["settlement"]["arms"]["skip_last"].update(saved=[7001, 7002]),
                      lambda t: t["settlement"]["selected"][1].update(created_id=7001),
                      lambda t: t["settlement"]["arms"]["native"]["deliveries"][0].update(created=7002)):
            group = deepcopy(next(iter(self.groups.values())))
            sample = group["samples"][0]
            alter(sample)
            sample["record_sha256"] = evidence._stamp(sample)
            evidence.pair(group)
            self.assertFalse(group["accepted"])
            self.assertTrue(group["issues"])


if __name__ == "__main__":
    unittest.main()
