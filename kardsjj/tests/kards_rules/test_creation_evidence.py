"""Collateral program isolation in an actual, temporary KLink driver over a synthetic pool."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_pool_choices as fixture
from test_catalog_contexts import HELPERS, OFFLINE, SOURCE, UNIT, _random, _spawn
from kards_rules import catalog_contexts as contexts, creation_evidence as audit, pool_choices, pool_trials
from kards_rules.creation_evidence import lifetime
from kards_rules.storage import digest


def target(entry="OnEndOfTurn"):
    return dict(entrypoints={entry: 10}, definition={}, steps=[
        dict(i=0, bo=0, op="pushFlow", to=30),
        dict(i=10, bo=10, op="call", fn="DrawCardFromDeck", args=[{"int": 1}, {"int": 1}]),
        dict(i=20, bo=20, op="popFlow"), dict(i=30, bo=30, op="return")])


class RegistrationTests(unittest.TestCase):
    def test_matrix_covers_exactly_possible_query_outcomes(self):
        rows = {"a": {"static": {"trigger_count": 1, "trigger_indices": [20]}},
                "b": {"static": {"trigger_count": 2, "trigger_indices": [18, 29]}}}
        summary = {key: dict(queries=[("modifiers", tag, tag) for tag in ("x", "y", "x")])
                   for key in rows}
        matrix = lifetime.controls(summary, rows, set(rows))
        self.assertEqual(len(matrix), 3 * 4)
        self.assertEqual(matrix[0], {"a": [], "b": []})
        self.assertIn({"a": ["x"], "b": ["x", "y"]}, matrix)
        self.assertNotIn({"a": ["x", "y"], "b": ["x", "y"]}, matrix)
        rows["a"]["static"]["trigger_indices"] = []
        with self.assertRaises(ValueError):
            lifetime.controls(summary, rows, set(rows))


@unittest.skipUnless(OFFLINE, "independent offline KLink required")
class RealCreationTests(unittest.TestCase):
    def setUp(self):
        fixture.DynamicChoices.setUp(self)
        self.targets()

    def targets(self, entry="OnEndOfTurn"):
        for key in self.rows:
            self.rows[key]["static"].update(trigger_indices=[], suppression_trigger_indices=[])
            if key == SOURCE:
                continue
            self.programs[key] = target(entry)
            self.rows[key].update(compiled=True, is_data_only=False, program_sha256=digest(self.programs[key]))
            self.rows[key]["static"].update(trigger_count=1, trigger_indices=[19], has_local_functions=True)

    def offer_trial(self):
        ref = pool_trials.observe(self.p, {SOURCE: self.programs[SOURCE]})
        result = pool_choices.run(self.p, self.programs, ref, rows=self.rows)
        return result, ref

    def test_initialization_effect_and_transient_move_are_not_ignored(self):
        original, ref = self.offer_trial()
        checksum = digest(original)
        review = audit.audit(self.p, self.rows, self.programs, original, observation=ref)
        self.assertEqual(checksum, digest(original))
        self.assertEqual(original["settled"], 0)
        self.assertEqual(review["accepted_count"], 3, [p["issue"] for p in review["results"][SOURCE]["paths"]])
        record = review["results"][SOURCE]["paths"][0]
        self.assertTrue(record["original_replayed"] and record["registration_invariant"])
        self.assertGreater(record["expected_controls"], 1)
        self.assertEqual(record["expected_controls"], len(record["controls"]))
        self.assertTrue(all(c["matched"] and c["sha256"] == c["replay_sha256"]
                            and c["raw_sha256"] == record["original_sha256"] for c in record["controls"]))
        name = record["registration_unknown"][0]
        trace = record["baseline"][name]
        created = original["results"][SOURCE]["paths"][0]["creations"][0]
        self.assertEqual([e["phase"] for e in trace["lifecycle"]], list(lifetime.PHASES))
        self.assertTrue(trace["reads"]["modifiers.UsedTriggers"])
        for mutation in (lambda t: t.update(vm_steps=1), lambda t: t.update(invocations=1),
                         lambda t: t.update(manual=True),
                         lambda t: t["lifecycle"][3].update(location="BoardHqLeft"),
                         lambda t: t["writes"].append(dict(property="Location", value="BoardHqLeft"))):
            changed = deepcopy(trace)
            mutation(changed)
            with self.assertRaises(ValueError):
                lifetime._identity(changed, created)
        profile = pool_choices._profile(self.p, self.rows, self.programs, name)[0]
        for field in ("post.Title", "post.UsedTriggers", "post.Unspecified"):
            changed = deepcopy(trace)
            changed["reads"][field] = changed["reads"].get(field, 0) + 1
            with self.assertRaises(ValueError):
                lifetime._fields(changed, self.p, profile, self.rows[name])

    def test_a_real_creating_observer_rejects_the_entire_assignment_family(self):
        self.targets("OnOtherCardCreatedAlterCard")
        original, ref = self.offer_trial()
        review = audit.audit(self.p, self.rows, self.programs, original, observation=ref)
        self.assertEqual(review["candidates"], 3)
        self.assertFalse(review["accepted_count"])
        for record in review["results"][SOURCE]["paths"]:
            self.assertTrue(record["original_replayed"])
            enabled = [c for c in record["controls"] if any("OnOtherCardCreatedAlterCard" in selected
                                                           for selected in c["mask"].values())]
            self.assertTrue(enabled)
            self.assertTrue(all(not c["matched"] for c in enabled))

    def test_no_reconsideration_with_stale_or_uncompiled_targets(self):
        original, ref = self.offer_trial()
        damaged = deepcopy(original)
        damaged["results"][SOURCE]["paths"][0]["trace_sha256"] = "stale"
        result = audit.audit(self.p, self.rows, self.programs, damaged, observation=ref)
        self.assertFalse(result["results"][SOURCE]["paths"][0]["accepted"])
        damaged["input_sha256"] = "other"
        with self.assertRaises(ValueError):
            audit.audit(self.p, self.rows, self.programs, damaged, observation=ref)
        for key in self.rows:
            if key != SOURCE:
                self.rows[key]["compiled"] = False
        original, ref = self.offer_trial()
        blocked = audit.audit(self.p, self.rows, self.programs, original, observation=ref)
        self.assertEqual(blocked["accepted_count"], 0)
        self.assertEqual(blocked["candidates"], 0)

    def test_actual_draw_and_secondary_hand_spawn(self):
        self.programs[SOURCE] = _random()
        self.rows[SOURCE]["program_sha256"] = digest(self.programs[SOURCE])
        original = contexts.observe(self.p, self.rows, self.programs, seeds=[2], helpers=HELPERS)
        reviewed = audit.audit(self.p, self.rows, self.programs, original, mode="draw", helpers=HELPERS)
        self.assertFalse(original["accepted_count"])
        self.assertEqual(reviewed["accepted_count"], 1, reviewed["results"][SOURCE]["paths"][0]["issue"])
        offer = fixture._program()
        offer["definition"]["waitForHandTarget"] = True
        offer["entrypoints"]["OnHandTargetSelected"] = 80
        offer["steps"].extend([dict(_spawn({"name": UNIT}, seen=True), i=80, bo=80),
                               dict(op="popFlow", i=90, bo=90)])
        self.rows[SOURCE]["static"].update(wait_for_hand_target=True)
        self.rows[SOURCE]["program_sha256"] = digest(offer)
        self.programs[SOURCE] = offer
        original = contexts.observe_offers(self.p, self.rows, self.programs, seeds=[2], helpers=HELPERS)
        result = audit.audit(self.p, self.rows, self.programs, original, mode="followup", helpers=HELPERS)
        self.assertGreaterEqual(result["accepted_count"], 2)
        for path in result["results"][SOURCE]["paths"]:
            if path["accepted"]:
                self.assertEqual(len(path["baseline"]), 2)
                self.assertEqual(path["expected_controls"], len(path["controls"]))
            else:
                self.assertEqual(path["issue"], "ambiguous_dependency")


if __name__ == "__main__":
    unittest.main()
