"""Counterfactual and replay checks on an anonymous parent program in real KLink."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_veteran_profiles import _profile
from kards_rules import veteran_contexts as contexts, veteran_profiles as vp, veteran_trials as vt
from kards_rules.veteran_contexts import _driver, fixtures, verification
from kards_rules.storage import digest


NAME = "card_unit_fixture_veteran"
VARIANT = NAME + "_vet"


def _inputs():
    profiles = {NAME: dict(_profile(NAME), sha256="a"), VARIANT: dict(_profile(VARIANT, promoted=True), sha256="b"),
                "fixture_infantry": _profile("fixture_infantry")}
    programs = {NAME: dict(steps=[
        dict(i=10, bo=10, op="call", fn=vp.MAKE, args=[{"self": True}, {"var": "made", "scope": "local"}],
             outs=[dict(slot="made", param=1)]), dict(i=20, bo=20, op="return")], entrypoints={vp.MOVE: 10})}
    proof = dict(fn=vp.MAKE, index=10, slot="made", type="num", arity=2, param=1, routine=2, callee=212)
    helpers = {"helpers": {vp.MAKE: dict(routine=212, signature=["object", "out:num"], output_slot=1,
                                           output_type="num")}}
    identity = dict(id=NAME, variant=VARIANT, records_sha256=["a", "b"], identity=True,
                    legacy_fields_match=True, legacy_differences={})
    return profiles, programs, {NAME: [proof]}, helpers, dict(control="plain", results={NAME: identity})


class VeteranPlanning(unittest.TestCase):
    def test_only_missing_calls_are_a_blocker(self):
        self.assertTrue(contexts._blocked({"samples": [{"missing": ["MakeVeteran<未核对目标形态>"]}]}))
        self.assertTrue(contexts._blocked({"trigger": {"missing": ["MakeVeteran"]}}))
        self.assertFalse(contexts._blocked({"events": ["ZActionMakeVeteran"], "missing": []}))

    def test_order_target_callbacks_are_bound_even_outside_the_caller_batch(self):
        order, control = "fixture_command", "plain"
        pg = dict(entrypoints={"OnPlayedFromHand": 10}, steps=[dict(op="return", i=10)])
        programs = {order: pg, NAME: pg, control: pg}
        profiles = {k: _profile(k) for k in programs}
        profiles[order]["stats"]["kind"] = "order"
        rows = {k: dict(program_sha256=digest(pg)) for k in programs}
        audit = dict(results={NAME: dict(identity=True)}, build="test", control=control)
        with patch.object(fixtures, "_extra_dependencies") as bind, \
                patch.object(fixtures.static_evidence, "load_reference", return_value={"live": {}}), \
                patch.object(fixtures.vt, "_definitions", return_value=[]):
            fixtures.prepare([order], audit, profiles, programs, rows, {}, None, None)
        self.assertEqual(set(bind.call_args.args[0]), {order, NAME, control})

    def test_unmatched_child_metadata_cannot_supply_a_target(self):
        child = "card_event_synthetic"
        pg = dict(steps=[dict(fn=fixtures.HAND, args=[{"int": 1}, {"name": child}])])
        raw = dict(sha256="a", reference_match=True, reference_pinned=True,
                   differing_fields=[], trigger_count=0, suppression_trigger_count=0,
                   custom_name_indices={}, has_local_functions=False)
        rows = {child: dict(sha256="a", static=raw, is_data_only=True)}
        for bad in ({"sha256": "b"}, {"reference_match": False}, {"trigger_count": 1}, {}):
            profiles = {}
            with patch.object(fixtures.alignment, "load_index", return_value=({}, None)), \
                    patch.object(fixtures.analysis, "read_record", return_value=b""), \
                    patch.object(fixtures.static_evidence, "load_reference", return_value={}), \
                    patch.object(fixtures.static_evidence, "compare_record", return_value=dict(raw, **bad)):
                fixtures._extra_dependencies([NAME], profiles, {NAME: pg}, rows, None, None, {}, "test")
            self.assertEqual(child in profiles, not bad)

    def test_return_repair_requires_the_same_existing_return(self):
        source = {NAME: dict(steps=[dict(i=0, op="pushFlow", to=9), dict(i=9, op="return")],
                             entrypoints={vp.MOVE: 4})}
        sample = dict(restores={NAME: {vp.MOVE: 9}})
        self.assertEqual(contexts._restores([sample, sample], source), sample["restores"])
        for changed in (dict(restores={NAME: {vp.MOVE: 10}}), dict(restores={NAME: {"unused": 9}})):
            with self.assertRaises(ValueError):
                contexts._restores([changed, changed], source)
            with self.assertRaises(ValueError):
                contexts._restores([sample, changed], source)


@unittest.skipUnless(shutil.which("dotnet") and (vp.alignment.HOME / "KLink.Bot").is_dir(),
                     "requires local KLink")
class VeteranActions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profiles, cls.programs, cls.proofs, cls.helpers, cls.audit = _inputs()
        cls.cases = [vt._scene(NAME, "move", side, enabled=enabled) for side in (1, 2) for enabled in (True, False)]
        cls.runs, _ = _driver.invoke(vp.alignment.HOME, 123, list(cls.profiles.values()), cls.cases, cls.programs)

    def assess(self, side=1, mutate=None, *, programs=None, proofs=None, audit=None):
        index = 2 * (side - 1)
        active, idle = ([deepcopy(r["cases"][i]) for r in self.runs] for i in (index, index + 1))
        if mutate:
            for mode, (a, b) in enumerate(zip(active, idle, strict=True)):
                mutate(a, b, mode)
        return verification.assess(self.cases[index], active, idle, audit or self.audit, self.profiles,
                                   programs or self.programs, self.programs,
                                   self.proofs if proofs is None else proofs, self.helpers, 123)

    def test_move_in_both_directions_remains_local_evidence(self):
        before = digest(self.runs)
        group = dict(samples=[self.assess(1), self.assess(2)])
        contexts._pair(group)
        self.assertEqual(group["accepted_count"], 2)
        for result in group["samples"]:
            self.assertEqual(result["grade"], "yellow")
            self.assertEqual(result["target"]["event"], vp.MOVE)
            self.assertEqual(result["target"]["zone"], 7)
            self.assertEqual(result["target"]["variant"], VARIANT)
            self.assertTrue(result["baseline"]["diagnostics"])
            self.assertTrue(result["experiment"]["matched"])
            self.assertEqual(result["experiment"]["active_credits"]["paid"], 1)
            self.assertEqual(result["baseline"]["missing"][0]["param"], 1)
            self.assertEqual(result["settlement"]["armed"]["attack"], 5)
            self.assertEqual(result["settlement"]["control"]["attack"], 1)
            self.assertFalse(result["eligible"] or result["effect_verified"] or result["output_verified"])
        self.assertEqual(before, digest(self.runs))
        self.assertEqual(group["samples"][0]["mirror_sha256"], group["samples"][1]["mirror_sha256"])
        group["samples"][1]["target"]["applied"]["attack"] += 1
        contexts._pair(group)
        self.assertFalse(group["accepted"])
        self.assertFalse(any(s["accepted"] for s in group["samples"]))

    def test_wrong_object_variant_zone_and_cost_fail_even_if_repeated(self):
        for mutation in (
            lambda a: a["dispatch"][0].update(candidate="absent"),
            lambda a: a["dispatch"][0].update(signature=False),
            lambda a: a["dispatch"][0]["before"].update(id=42),
            lambda a: a["dispatch"][0]["after"].update(slot=2),
            lambda a: a["output_frames"][0].update(body="OnDestroyed"),
            lambda a: verification._effects(a)[0]["template"].update(attack=99),
            lambda a: verification._effects(a)[0]["unit"].update(zone=5),
            lambda a: verification._effects(a)[0]["unit"].update(words=["Veteran"]),
            lambda a: a["after"].update(credits=12),
            lambda a: a["after"].update(seed=999),
            lambda a: a.update(variant_fallbacks=1),
            lambda a: a.update(truncated=True),
            lambda a: a.update(faults=1),
            lambda a: a["actions"].append("ZActionMakeVeteran"),
            lambda a: a["state_issues"].update({"opaque": 1}),
        ):
            with self.subTest(mutation=mutation):
                self.assertFalse(self.assess(mutate=lambda a, b, i: mutation(a))["checked"])

    def test_output_perturbation_is_not_substitute_for_static_proof(self):
        self.assertFalse(self.assess(proofs={NAME: []})["checked"])
        altered = deepcopy(self.programs)
        altered[NAME]["steps"].append(dict(i=40, bo=40, op="jumpIfNot", cond=dict(var="made", scope="local"), to=20))
        self.assertFalse(self.assess(programs=altered)["checked"])
        for mutate in (
            lambda a, b, i: a["outputs"][-1].update(value=False) if i >= 2 else None,
            lambda a, b, i: a["evidence"][0].update(forced=0) if i == 3 else None,
            lambda a, b, i: a["dispatch"][0].update(original_null=False),
            lambda a, b, i: a["after"].update(credits=0) if i == 1 else None,
            lambda a, b, i: a["missing"][0].update(param=2) if i < 2 else None,
        ):
            with self.subTest(mutate=mutate):
                self.assertFalse(self.assess(mutate=mutate)["checked"])

    def test_incomplete_or_unmatched_negative_is_refused(self):
        audit = deepcopy(self.audit)
        audit["results"][NAME]["records_sha256"][1] = "other"
        self.assertFalse(self.assess(audit=audit)["checked"])
        for mutate in (
            lambda a, b, i: b["dispatch"][0].update(candidate=VARIANT),
            lambda a, b, i: b["dispatch"][0]["after"].update(flag=True),
            lambda a, b, i: b["actions"].append("ZActionMakeVeteran"),
            lambda a, b, i: b.update(waiting=True),
            lambda a, b, i: b["before"].update(credits=5),
            lambda a, b, i: b["scene"].update(enabled=True),
        ):
            with self.subTest(mutate=mutate):
                self.assertFalse(self.assess(mutate=mutate)["checked"])
        single = dict(samples=[self.assess()])
        contexts._pair(single)
        self.assertFalse(single["accepted"])


if __name__ == "__main__":
    unittest.main()
