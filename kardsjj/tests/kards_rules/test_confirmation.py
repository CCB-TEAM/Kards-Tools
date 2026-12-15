"""Cross-check gates for paid play, paired upgrades, receiver identity and read-only queries."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import analysis, predicate_trials as paid, query_checks, revision, upgrade_checks as up
from kards_rules import updates, validation, viewer
from kards_rules.predicate_trials import audit, scenes


def offer():
    return dict(id="subject", official_id="record", grade="red", executable=False,
                program_sha256="program", sha256="static", compiled=True, has_hand_entry=True,
                entries={"OnPlayedFromHand": 10}, assumptions=[], trial={"status": "effect_not_observed"},
                static=dict(reference_match=True, select_target=True,
                            stats=dict(kind="order", cost=2, attack=0, defense=0)))


def trial():
    board = dict(hands=[[31], []], decks=[[], []], discards=[[], []], cost=2, kredits=12,
                 location=3, zone="hand", hq=[20, 20], resources=[12, 12, 12], flags={}, units=[])
    start = [dict(id=1, name="card_location_berlin", location=5, owner=1, defense=20, slot=0),
             dict(id=41, name="card_location_berlin", location=6, owner=2, defense=20, slot=0),
             dict(id=31, name="subject", location=3, owner=1, slot=0, attack=0, defense=0, kredits=2)]
    moved = dict(board, hands=[[], []], discards=[[31], []], zone="discard", location=8, kredits=10)
    after = deepcopy(start)
    after[2]["location"] = 8
    normal = dict(label="target", name="subject", seed=12, entry=10, entryCount=1, skipped=1, atStart=start,
                  before=board, after=moved, atEnd=after, checkedInputs=[], events=["played"], canPlay=True,
                  played=True, target=41, entryReached=False, status="entry_not_reached", calls=[], steps=[],
                  guardCalls=["GetTargetedCard(subject#31)"], ok=False, faults=0, choicePending=False,
                  truncated=False, error=None, warnings=[], localRuns={}, dependencies=[], restoredReturns={})
    damaged = deepcopy(after)
    damaged[1]["defense"] = 18
    return dict(normal, control=deepcopy(normal), status="observed_effect", skipped=0, steps=[10, 15],
                entryReached=True, ok=True, extraChange=True, after=dict(moved, hq=[20, 18]), atEnd=damaged,
                calls=["DamageCard(subject#31)"], experimental=True, eligible=False, mode="baseline")


class ConditionEvidence(unittest.TestCase):
    def setUp(self):
        self.row = offer()
        self.scene = scenes._case("target", {}, {}, expected=True, preferred=41)
        self.test = dict(cases={"subject": [self.scene]}, definitions={}, seed=12, programs={"subject": {}})
        self.trial = trial()

    def assess(self, again=None):
        def bundle(t):
            return {"subject": {"target": t}}
        with patch.object(paid, "exercise", side_effect=[bundle(self.trial), bundle(again or deepcopy(self.trial))]):
            return paid.assess(self.test, {"subject": self.row}, {}, {})

    def test_effect_with_normal_payment_control_and_unchanged_source(self):
        groups = self.assess()
        self.assertTrue(groups["subject"]["accepted"])
        batch = dict(groups=groups, seed=12, build=revision.BASE, summary=audit.summarize(groups, {}),
                     failures={}, eligible=False, live_verified=False)
        report = dict(cards=[self.row])
        paid.attach(report, batch)
        self.assertEqual(self.row["grade"], "yellow")
        self.assertFalse(analysis.field_only(self.row))
        self.assertEqual(next(analysis.observed_paths(self.row))["delta"], dict(
            ids=[41], fields=["hq"], paid=2, normal_zone="discard"))
        self.assertEqual(self.row["trial"]["status"], "effect_not_observed")
        with self.assertRaises(ValueError):
            paid.attach(report, batch)
        tampered = offer()
        tampered["trial"]["status"] = "vm_warning"
        with self.assertRaises(ValueError):
            paid.attach({"cards": [tampered]}, batch)

    def test_no_payment_only_and_no_ambiguous_or_altered_control(self):
        for k, v in (("skipped", 0), ("target", 1), ("warnings", ["unknown"]),
                     ("calls", ["DamageCard(subject#31)"]), ("entryReached", True)):
            with self.subTest(k=k):
                self.trial = trial()
                self.trial["control"][k] = v
                self.assertFalse(self.assess()["subject"]["accepted"])
        self.trial = trial()
        for k in ("after", "atEnd"):
            self.trial[k] = deepcopy(self.trial["control"][k])
        self.trial["after"]["flags"] = {"31": "counter"}
        self.assertFalse(self.assess()["subject"]["accepted"])
        self.trial = trial()
        self.trial["control"]["after"]["kredits"] += 1
        self.assertFalse(self.assess()["subject"]["accepted"])

    def test_unknown_inputs_replay_and_spawn_do_not_count(self):
        other = trial()
        other["atEnd"][1]["defense"] += 1
        self.assertFalse(self.assess(other)["subject"]["accepted"])
        for key, val in (("requestedSpawns", ["child"]), ("calls", ["MakeVeteran(subject#31)"]),
                         ("calls", ["IsExile(subject#31)"]), ("entry", 14), ("target", 1), ("seed", 10),
                         ("checkedInputs", [{"name": "foreign"}])):
            with self.subTest(k=key):
                self.trial = dict(trial(), **{key: val})
                self.assertFalse(self.assess()["subject"]["accepted"])

    def test_negative_requires_unmoved_cards_and_no_other_target(self):
        self.scene["expected"] = False
        t = self.trial
        t.update(played=False, canPlay=None, status="no_legal_target", target=None, calls=[], entryCount=0,
                 steps=[], control=None, entryReached=False, after=t["before"], atEnd=deepcopy(t["atStart"]))
        self.assertTrue(self.assess()["subject"]["samples"][0]["rejected"])
        t["atEnd"][0]["slot"] += 1
        self.assertFalse(self.assess()["subject"]["guards_equal"])
        t.update(atEnd=t["atStart"], target=1)
        self.assertFalse(self.assess()["subject"]["guards_equal"])

    def test_generated_fixtures_both_sides_exact_slots_and_markers(self):
        defs, marks = {}, {}
        a = scenes._card(defs, marks, damage=1, tag="attribute", attacked=True, keywords=["Guard"])
        b = scenes._card(defs, marks, "order", cost=0)
        scene = scenes._case("mixed", defs, marks, hand=[b], slot=1, left=[a], front=1, deck=[b])
        pieces, hands, decks = audit.expected_inputs(scene, defs)
        self.assertEqual(hands, [[10, 31], [50]])
        self.assertEqual(decks, [[20], [60]])
        self.assertEqual([p["location"] for p in pieces], [7, 3, 1, 4, 2])
        self.assertEqual(pieces[0]["defense"], 3)
        self.assertEqual(pieces[1]["defense"], 0)
        with self.assertRaises(ValueError):
            scenes._card(defs, marks, "order", damage=1, defense=1)

    def test_read_only_query_does_not_imply_paid_result(self):
        record = dict(query_verified=True, scope="synthetic_local_query", depends_on_symbols=True,
                      effect_verified=False, live_verified=False, static_sha256="static", program_sha256="program",
                      replay_equal=True, samples=2, missing_pc=[], status="conditional", outputs=[False, True])
        batch = dict(results={"subject": {"CanPlayFromHand": record}})
        query_checks.attach({"cards": [self.row]}, batch)
        self.assertFalse(self.row["executable"])
        for key, value in (("program_sha256", "old"), ("outputs", [True]), ("replay_equal", False),
                           ("effect_verified", True), ("missing_pc", [10])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                query_checks.attach({"cards": [offer()]},
                                    {"results": {"subject": {"CanPlayFromHand": dict(record, **{key: value})}}})

    def test_projection_does_not_embed_raw_scene_or_control(self):
        group = self.assess()["subject"]
        s = group["samples"][0]
        s["scene"]["secret"] = "never-embed"
        s["control"]["after"]["hands"] = [["never-embed"], []]
        s["checkedInputs"] = [dict(cardId=41, name="never-embed", type="location", owner=2)]
        result = viewer._card(dict(self.row, predicate_tests=group), None)
        self.assertNotIn("never-embed", json.dumps(result))
        self.assertEqual(result["paid"]["paths"][0]["owner"], 2)


class ReceiverAndUpgrade(unittest.TestCase):
    def test_consumed_address_not_just_method_or_body(self):
        program = {"steps": [dict(i=10, fn="GetOppositeSide"), dict(i=50, fn="GetOppositeSide", recv={"var": "unit"})]}
        for pc in (10, 50):
            item = dict(steps=[pc], calls=["GetOppositeSide(self#31)"], ok=True, status="observed_effect")
            validation.check_receivers({"k": program}, {"k": item})
            self.assertEqual(item["ok"], pc == 10)
        local = {"locals": {"CanPlayFromHand": program["steps"]}}
        self.assertTrue(validation.receiver_hits(local, dict(outputs=[dict(fn="GetOppositeSide", index=50)])))
        self.assertFalse(validation.receiver_hits(local, dict(outputs=[dict(fn="Other", index=50)])))

    def test_pair_bound_to_actual_missing_and_dependency(self):
        row = dict(offer(), dependencies=["MakeVeteran"], trial=dict(events=["ZActionMakeVeteran"]))
        self.assertFalse(up.plan([row], {"veteran-actions": {}}))
        row["trial"]["missing"] = ["MakeVeteran<未核对目标形态>"]
        self.assertEqual(up.plan([row], {"veteran-actions": {}})["confirmation/upgrades"]["previous"],
                         {"subject": {"trial": row["trial"]}})
        row.update(upgrades=dict(samples=[dict(scene=dict(witness="witness"), target=dict(
            name="ally", variant="ally_vet"), settlement=dict(created=dict(name="child")))]))
        self.assertEqual(updates.dependencies(row), {"MakeVeteran", "ally", "ally_vet", "witness", "child"})

    def test_return_modes_require_sites_or_proved_damage_slot(self):
        t = dict(status="vm_warning", entryReached=True, extraChange=True)
        self.assertFalse(validation.required_modes(dict(t, missing=["ChangeAttack"]), [], {"source": True}))
        self.assertEqual(validation.required_modes(dict(t, missing=["ChangeAttack"]), [1], {"source": True}),
                         ("bool0", "bool1", "bool0"))
        self.assertFalse(validation.required_modes(dict(t, missing=["DamageCard"]), [1], {"source": True}))
        self.assertEqual(validation.required_modes(dict(t, missing=["DamageCard"]), [], {"damage": {"output_slot": 6}}),
                         ("damage", "damage"))


class SideComparisons(unittest.TestCase):
    def setUp(self):
        self.row = dict(id="x", grade="red", compiled=True, executable=False, assumptions=[], program_sha256="e")
        self.site = dict(id="x", program_sha256="e", pc=1, method="GetOppositeSide", consumer="IsSideActive")
        self.source = dict(build=revision.BASE, seed=3, probe_sha256="b", isolate={"x": [self.site]})
        self.report = {"cards": [self.row]}

    def result(self, *, branch=False):
        self.kind = "branch" if branch else "effect"
        cases = []
        for owner in [1, 2]:
            original = dict(played=False, active=True, receivers=[1], sides=[owner], damage=[],
                            trace_sha256="d0", state_sha256="z0")
            test = dict(original, sides=[3-owner], trace_sha256="d1", active=False)
            if not branch:
                test.update(played=True, state_sha256="z1", damage=[
                    dict(fn="DamageCard", before=4, after=2, target=9, destroyed=False)])
            cases.append(dict(original=original, candidate=test, case="opposing_unit", owner=owner, active=owner,
                              result=self.kind, subject=9, synthetic_marker=branch))
        status = "branch_only" if branch else "offline_effect"
        group = dict(site=self.site, live_verified=False, complete=False, cases=cases, status=status,
                     counts={self.kind: 2})
        return dict(build=revision.BASE, seed=3, scope="paired_synthetic_contexts", live_verified=False,
                    label_inferred=True, probe_sha256="p", repeat_runs=2, receiver_probe_sha256="b",
                    summary=dict(isolated=1, statuses={status: 1}, pairs=2, whole_cards_verified=0,
                                 outcomes={self.kind: 2}), results=dict(x=group))

    def attach(self, batch):
        from kards_rules import confirmation
        confirmation._attach_contexts(self.report, {"x": self.row}, self.source, batch)

    def test_branch_comparison_alone_is_not_counted(self):
        self.attach(self.result(branch=True))
        self.assertFalse(self.row["executable"])
        self.assertEqual(list(analysis.observed_paths(self.row)), [])
        self.assertEqual(self.report["receiver_scenarios"]["gained"], 0)

    def test_effect_requires_real_change_in_both_directions(self):
        for mutation in (lambda c: c.update(owner=2), lambda c: c.update(synthetic_marker=True),
                         lambda c: c["candidate"].update(state_sha256="z0"),
                         lambda c: c["candidate"]["damage"][0].update(after=0),
                         lambda c: c["candidate"].update(played=False)):
            batch = self.result()
            mutation(batch["results"]["x"]["cases"][0])
            with self.assertRaises(ValueError):
                self.attach(batch)
            self.assertFalse(self.row["executable"])
        self.attach(self.result())
        self.assertEqual(len(list(analysis.observed_paths(self.row))), 2)
        self.assertEqual(self.row["grade"], "yellow")
        self.assertEqual(updates.dependencies(self.row), {"GetOppositeSide", "IsSideActive"})

    def test_already_counted_card_is_not_added_again(self):
        self.row.update(executable=True, grade="yellow", counter_only=True)
        self.attach(self.result())
        self.assertEqual(self.report["receiver_scenarios"]["gained"], 0)
        self.assertFalse(analysis.field_only(self.row))
