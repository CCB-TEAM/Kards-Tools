"""Offline end/start scheduling, original controls, mirrors and tamper rejection."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/"scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_veteran_profiles import _profile
from kards_rules import alignment, inventory, turn_contexts as td
from kards_rules.damage_contexts.fixtures import _anonymous
from kards_rules.storage import digest
from kards_rules.turn_contexts import _driver, bindings, evidence, fixtures as fx


KERNEL = bool(shutil.which("dotnet") and (alignment.HOME/"KLink.Bot").is_dir())
REPORT = ROOT/"data/kards-rules/27198077/27198077-431b2efa12d05cfa4ce9/report.json"


def synthetic():
    definitions = {p["id"]: p for p in _anonymous()}
    programs, tags = {}, {}
    for index, event in enumerate([fx.END, fx.START, fx.END]):
        name = "card_unit_turn_fixture_" + str(index)
        profile = _profile(name)
        profile["stats"]["defense"] = 9
        profile["observers"] = tags[name] = [event]
        definitions[name] = profile
        draw = dict(i=10, bo=10, op="call", fn="DrawCardsFromDeckBySide",
                    recv=dict(var="cardFunction", scope="instance"),
                    args=[dict(var="cardID", scope="instance"), dict(var="side", scope="instance"),
                          {"int": 1}, {"bool": False}, {"bool": False},
                          dict(var="cards", scope="local", element_type="Int"), {"float": 0.4}],
                    outs=[dict(slot="cards", param=5)])
        steps = [draw, dict(i=30, bo=30, op="return")] if index < 2 else [dict(i=10, bo=10, op="return")]
        programs[name] = dict(steps=steps, entrypoints={event: 10})
    data = dict(definitions=definitions, profiles=definitions, staged=programs, programs=programs, unbound=programs,
                tag_sites={}, tags=tags, opaque={}, unsupported={}, veterans={}, witnesses={})
    return data, fx.plan(sorted(programs), data)


class BindingChecks(unittest.TestCase):
    def setUp(self):
        slot = dict(var="hasTag", scope="local")
        call = dict(i=100, bo=100, op="call", fn=bindings.READ, outs=[],
                    recv=dict(var="inputCard", scope="local"),
                    args=[dict(struct=bindings.STRUCT, array=[dict(name="subtype.navy")]), slot])
        self.program = dict(steps=[call, dict(i=220, bo=220, op="jumpIfNot", cond=deepcopy(slot), to=290)])

    def test_only_single_local_boolean_consumed_immediately_is_eligible(self):
        candidate, sites = bindings.stage_tags(self.program)
        self.assertEqual(1, len(sites))
        self.assertEqual([], self.program["steps"][0]["outs"])
        self.assertEqual([dict(slot="hasTag", param=1)], candidate["steps"][0]["outs"])
        for mutation in (lambda p: p.update(local_inputs={"other": ["hasTag"]}),
                         lambda p: p.update(entrypoints={"other": 220}),
                         lambda p: p["steps"][0].update(bo=12),
                         lambda p: p["steps"][0]["args"][0].update(array=[dict(name="unknown")]),
                         lambda p: p["steps"][0]["args"][1].update(scope="instance"),
                         lambda p: p["steps"][1]["cond"].update(var="another"),
                         lambda p: p["steps"][1].update(op="jump"),
                         lambda p: p["steps"][0].update(outs=[dict(slot="another", param=0)])):
            changed = deepcopy(self.program)
            mutation(changed)
            self.assertEqual((changed, []), bindings.stage_tags(changed))

    def test_tag_derivation_requires_real_receiver_and_exact_output(self):
        site, = bindings.tag_sites(self.program)
        call = dict(fn=bindings.READ, source=31, subject=22, inputs=[["subtype.navy"], None], result=True,
                    start=1, end=1)
        row = dict(trace=[dict(pc=100), dict(pc=220)], receipts=[call], outputs=[])
        self.assertEqual(call, bindings.validate_tag(row, site, 22, True, original=True))
        output = dict(fn=bindings.READ, source=31, pc=100, slot="hasTag", param=1, value=True, result=True)
        row.update(outputs=[output])
        self.assertEqual(call, bindings.validate_tag(row, site, 22, True))
        for mutation in (lambda r: r["outputs"][0].update(value=1),
                         lambda r: r["outputs"][0].update(param=0),
                         lambda r: r["receipts"][0].update(subject=32),
                         lambda r: r["trace"][1].update(pc=221)):
            changed = deepcopy(row)
            mutation(changed)
            with self.assertRaises(ValueError):
                bindings.validate_tag(changed, site, 22, True)

    def test_revealed_accepts_only_missing_values_and_preserves_false(self):
        for flag in (False, True):
            raw = dict(source=31, flag=flag, was_null=True, raw=None, repaired=False, value=None)
            bindings.validate_reveal(dict(reveals=[raw]), flag, original=True)
            patched = dict(raw, repaired=True, value=flag)
            bindings.validate_reveal(dict(reveals=[patched]), flag)
            for update in (dict(raw=False), dict(source=1), dict(repaired=False), dict(value=int(flag))):
                with self.assertRaises(ValueError):
                    bindings.validate_reveal(dict(reveals=[dict(patched, **update)]), flag)

    def test_refuse_in_place_kernel_change(self):
        with self.assertRaisesRegex(ValueError, "requires_fresh_temporary_kernel"):
            bindings.stage_revealed(ROOT)

    def test_internal_temp_values_do_not_prove_an_effect(self):
        unit = dict(id=31, variables={}, fields={})
        prior = dict(units=[unit], seed=1, cursor=0)
        later = dict(units=[dict(unit, variables={"didPlay": False, "temp": 41})], seed=2, cursor=1)
        self.assertEqual((False, []), evidence._status({}, dict(before=prior, after=later), []))

    def test_each_mirror_requires_a_separate_negative_setup(self):
        original = dict(scene=dict(owner=1, choice=1), checked=True, negative_verified=False,
                        mirror_basis="equal", issues=[], counter_only=False, transition_observed=True,
                        experiment=dict(prior=dict(kind="air_target", control=dict(choice=0))),
                        settlement=dict(choices=[]))
        other = dict(original, scene=dict(owner=2, choice=1))
        controls = [dict(original, scene=dict(owner=i, choice=0), checked=False,
                         negative_verified=True, experiment={}, mirror_basis="negative") for i in (1, 2)]
        for rows, ok in (([original, other], False), ([original, other, controls[0]], False),
                         ([original, other, *controls], True)):
            group = dict(samples=[deepcopy(r) for r in rows])
            evidence.pair(group)
            self.assertEqual(ok, group["accepted"])


@unittest.skipUnless(KERNEL, "requires independent offline KLink")
class ActualTurns(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.cases = synthetic()
        arms = [arm for s in cls.cases for arm in (s, dict(s, enabled=False))]
        cls.rows, cls.sha = _driver.invoke(alignment.HOME, 137, list(cls.data["definitions"].values()),
                                          arms, cls.data["staged"])

    def sample(self, i, change=None, *, repeat=True):
        pair = [[deepcopy(batch["cases"][2*i+j]) for batch in self.rows] for j in range(2)]
        if change:
            for run in range(2 if repeat else 1):
                change(pair[0][run], pair[1][run])
        return evidence.assess(self.cases[i], *pair, [], [], [], self.data, {}, 137)

    def test_only_callback_draws_count_across_ordinary_draw_and_resource_updates(self):
        self.assertEqual(_driver.signature(alignment.HOME), self.sha)
        self.assertEqual(12, len(self.cases))
        for i in range(0, 12, 2):
            group = dict(samples=[self.sample(i), self.sample(i+1)])
            evidence.pair(group)
            self.assertEqual([[], []], [s["issues"] for s in group["samples"]])
            self.assertEqual(2 if i < 8 else 0, group["accepted_count"])
            for sample in group["samples"]:
                self.assertEqual(i >= 8, sample["negative_verified"])
                self.assertFalse(sample["effect_verified"] or sample["output_verified"] or sample["eligible"])

    def test_no_opposite_or_unequal_opposite_rejects_observation(self):
        first = self.sample(0)
        for supplement in ([], [dict(self.sample(1), mirror_basis="changed")], [deepcopy(first)]):
            group = dict(samples=[deepcopy(first), *supplement])
            evidence.pair(group)
            self.assertFalse(group["accepted"])
            self.assertTrue(group["samples"][0]["issues"])

    def test_replay_or_witness_tampering_is_not_a_change(self):
        self.assertEqual(["unstable_replay"], self.sample(0, lambda a, b: a.update(waiting=True),
                                                          repeat=False)["issues"])
        for mutation in (lambda a, b: a["windows"].append(a["windows"][0]),
                         lambda a, b: a["windows"][0]["after"].update(credits=100),
                         lambda a, b: b["initial"].update(credits=100),
                         lambda a, b: a["after"].update(turn=99),
                         lambda a, b: b["windows"][0].update(start=0),
                         lambda a, b: a["outputs"][0].update(value=[1]),
                         lambda a, b: a["receipts"][0].update(consumed=1),
                         lambda a, b: a["calls"].append("omitted(source)"),
                         lambda a, b: a.update(stop_further_actions=True),
                         lambda a, b: a.update(diagnostics=["additional"]),
                         lambda a, b: b.update(waiting=True)):
            sample = self.sample(0, mutation)
            self.assertFalse(sample["checked"])
            self.assertTrue(sample["issues"])

    def test_missing_one_hand_option_refuses_every_alternative(self):
        group = dict(samples=[])
        for i in range(3):
            for owner in (1, 2):
                sample = self.sample(owner-1)
                sample["scene"] = dict(sample["scene"], choice=i)
                sample["settlement"]["choices"] = [dict(cards=[51, 52, 61], target=[51, 52, 61][i])]
                group["samples"].append(sample)
        evidence.pair(group)
        self.assertEqual(6, group["accepted_count"])
        group["samples"].pop()
        evidence.pair(group)
        self.assertEqual(0, group["accepted_count"])


@unittest.skipUnless(KERNEL and REPORT.is_file() and inventory.STEAM.exists(), "requires pinned offline snapshot")
class TurnSnapshot(unittest.TestCase):
    def test_rebuild_and_check_current_compiled_programs(self):
        snapshot = json.loads(REPORT.read_bytes())
        if inventory._build(inventory.STEAM) != snapshot["build"]:
            raise unittest.SkipTest("client changed after the archived batch")
        before = digest(snapshot["cards"])
        result = td.observe(snapshot["cards"], snapshot["catalog"], snapshot["helpers"], seed=27198077)
        self.assertEqual(before, digest(snapshot["cards"]))
        self.assertEqual(result["driver_sha256"], td.context_info()["driver_sha256"])
        self.assertEqual(result["summary"], td.summary(result))
        summary = result["summary"]
        self.assertEqual(52, summary["tested"])
        self.assertEqual(334, summary["cases"])
        self.assertEqual(88, summary["checked"])
        self.assertEqual(44, summary["mirrors"])
        self.assertEqual(226, summary["negative"])
        self.assertEqual(20, sum(summary["issues"].values()))
        self.assertEqual(3, len(summary["unavailable"]))
        self.assertEqual(29, summary["effect_cards"])
        self.assertEqual(9, summary["counter_only_cards"])
        self.assertEqual(20, summary["board_or_resource_cards"])
        self.assertEqual({fx.END: 44, fx.START: 44}, summary["events"])
        self.assertEqual({"tag": 6, "is_revealed": 2}, summary["bindings"])
        self.assertEqual(6, summary["choices"])
        self.assertEqual(2*summary["mirrors"], summary["accepted"])
        self.assertEqual(digest(result["groups"]), "c53e045637023c5daefb4848a23d8f09d71f82f39743c8a9a6bc5a820c4b3e9a")
        for group in result["groups"].values():
            self.assertFalse(group["baseline"]["executable"])
            self.assertFalse(group["effect_verified"] or group["output_verified"] or group["eligible"])
            for record in group["samples"]:
                experiment = record["experiment"]
                self.assertEqual(experiment["repeats"], [experiment[name]["sha256"] for name in ("active", "control")])
                if not record["accepted"]:
                    continue
                self.assertFalse(record["issues"])
                self.assertTrue(record["transition_observed"] and record["checked"])
                self.assertFalse(record["eligible"] or record["effect_verified"] or record["output_verified"])
                self.assertTrue(record["difference"]["in_window"])
                self.assertTrue(record["difference"]["final_vs_control"])
                self.assertEqual(record["experiment"]["active"]["before_sha256"],
                                 record["experiment"]["control"]["before_sha256"])
                self.assertNotEqual(record["settlement"]["final_sha256"], record["settlement"]["withheld_sha256"])
                if record["experiment"].get("binding"):
                    original = record["experiment"]["binding"]
                    self.assertTrue(original["original_repeated"] and original["original_window_unchanged"])


if __name__ == "__main__":
    unittest.main()
