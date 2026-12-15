"""Checks on top of the real callback drivers. These require neither KLink nor a local archive."""
from copy import deepcopy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import analysis, event_checks as ev, revision, updates, viewer
from kards_rules.storage import digest


def fixture():
    name, event = "card_unit_event_fixture", "OnOtherCardDealDamage"
    limits = dict(eligible=False, effect_verified=False, output_verified=False)
    card = dict(id=name, official_id=12, grade="red", executable=False, compiled=True, literal_cards=[],
                entries={event: 7, "OnCardRevealed": 9}, assumptions=[], trial={"ok": False})
    outcome = dict(calculated=2, input=2, settled=2, final_sha256="after", hq=[20, 20], moves=[],
                   finished=False, reactions=["JSON_SetInt"])
    test = dict(limits, target=dict(numeric=False, event=event, calls=[dict(fn=event)]), settlement=outcome,
                experiment=dict(repeats=["a", "b"], trials=[], active=dict(sha256="a", after_sha256="after"),
                    control=dict(sha256="b", after_sha256="other"),
                    withheld=dict(outcome, final_sha256="other", reactions=[])),
                checked=True, transition_observed=True, negative_verified=False, mirror_basis="same", issues=[])
    group = dict(limits, name=name, baseline=dict(grade="red", executable=False, sections=["trial"],
        sha256=digest(dict(trial=card["trial"]))), samples=[dict(deepcopy(test),
            scene=dict(name=name, owner=i, enabled=True, amount=2, event=event, zone="current",
                       receiving="card_unit_reference", dealing="fixture_ally")) for i in (1, 2)])
    ctx = ev.damage_contexts
    ctx.evidence.pair(group)
    batch = dict(limits, build=revision.BASE, live_verified=False, registration_inferred=True, groups={name:group},
                 mode_order=list(ctx.MODES), perturbation_order=list(ctx.TRIALS))
    batch["summary"] = ctx.summary(batch)
    return dict(cards=[card]), dict(damage=batch), group


class EventChecks(unittest.TestCase):
    def test_plan_only_current_compiled_red_entries(self):
        card = fixture()[0]["cards"][0]
        jobs = {"veteran-actions": {}}
        self.assertFalse(ev.plan([card], jobs, "new"))
        self.assertFalse(ev.plan([card], {}, revision.BASE))
        rows = [card, dict(card, id="handled", executable=True), dict(card, id="changed", compiled=False),
                dict(card, id="inactive", official_id=None)]
        result = ev.plan(rows, jobs, revision.BASE)
        self.assertEqual(set(result), {ev.PREFIX + k for k in ("damage", "reveal")})
        self.assertTrue(all(set(job["previous"]) == {card["id"]} for job in result.values()))

    def test_field_only_projection_and_witnesses(self):
        report, batches, group = fixture()
        original = deepcopy(group)
        ev.attach(report, batches)
        row = report["cards"][0]
        self.assertEqual(group, original)
        self.assertEqual(row["grade"], "yellow")
        self.assertTrue(analysis.field_only(row))
        self.assertEqual(report["damage_checks"]["gained"], 1)
        self.assertIn("card_unit_reference", updates.dependencies(row))
        self.assertNotIn("fixture_ally", updates.dependencies(row))
        paths = viewer._card(row, None)["damage"]["paths"]
        self.assertEqual(len(paths), 1)
        self.assertTrue(paths[0]["fields"])
        self.assertEqual(paths[0]["baseline"], 2)

    def test_refuses_changed_prior_mirror_driver_scope_or_repetition(self):
        for mutation in ("prior", "mirror", "repeats", "grade", "summary", "settlement", "entry"):
            with self.subTest(mutation=mutation):
                report, batches, group = fixture()
                sample = group["samples"][0]
                if mutation == "prior":
                    report["cards"][0]["trial"]["ok"] = True
                elif mutation == "mirror":
                    sample["mirror_basis"] = "changed"
                elif mutation == "repeats":
                    sample["experiment"]["repeats"][0] = "changed"
                elif mutation == "grade":
                    sample["eligible"] = True
                elif mutation == "summary":
                    batches["damage"]["summary"]["accepted"] += 1
                elif mutation == "settlement":
                    sample["settlement"]["final_sha256"] = "other"
                else:
                    report["cards"][0]["entries"] = {}
                with self.assertRaises(ValueError):
                    ev.attach(report, batches)
                self.assertFalse(report["cards"][0]["executable"])

    def test_numeric_or_additional_action_is_not_a_counter(self):
        sample = fixture()[2]["samples"][0]
        sample["settlement"]["reactions"].append("ChangeDefense")
        self.assertFalse(ev._field_only(sample))
        sample["settlement"]["reactions"].pop()
        sample["target"]["numeric"] = True
        self.assertFalse(ev._field_only(sample))
        with self.assertRaises(ValueError):
            ev._damage(sample, None)

    def test_countermeasure_credit_activation_and_dispatch_are_independent(self):
        tag = ev.counter_contexts.declarations.COUNTER
        row = dict(local_events={tag: 0})
        trial = dict(scene=dict(muted=False, parent="card_event_order", counter="card_event_response"),
                     target=dict(reached=True, entry=0, steps=[0], deliveries=[{}], event=tag),
                     active=dict(fn="PlayCard", after_sha256="a"), control=dict(after_sha256="b"),
                     experiment=dict(active=["a","a"], muted=["b","b"], scalar=["x","y","x"],
                                     matched=True, control_touched=True, disabled_entry_only=True),
                     settlement=dict(changes=[{}], synthetic_counter=False,
                                     dependencies=["card_event_order", "card_event_response"],
                                     activation=dict(armed=True, intercepted=True, credits=[12,9])))
        ev._counter(trial, row)
        for k, value in (("intercepted",False), ("credits",[12,12]), ("armed",False)):
            changed = deepcopy(trial)
            changed["settlement"]["activation"][k] = value
            with self.assertRaises(ValueError):
                ev._counter(changed, row)
        trial["scene"]["counter"] = None
        with self.assertRaises(ValueError):
            ev._counter(trial, row)
        trial["settlement"].update(synthetic_counter=True, activation=None)
        trial["active"]["fn"] = "GotchaTriggered"
        ev._counter(trial, row)

    def test_reveal_only_compares_current_entry_and_actual_controls(self):
        t = dict(scene=dict(muted=False, parent="card_unit_origin"),
                 target=dict(event="OnCardRevealed", entry=23, reached=True, steps=[23]),
                 settlement=dict(changes=[dict(id=31, values={"attack": [2, 4]})], dependencies=["card_unit_child"]),
                 experiment=dict(active=["a","a"], muted=["b","b"], scalar=["x","y","x"], matched=True,
                                 control_touched=True, disabled_entry_only=True))
        row = dict(entries={"OnCardRevealed": 23}, reveal_contexts=dict(samples=[t]))
        ev._reveal(t, row)
        self.assertEqual(viewer._callback(t, "reveal")["changes"], ["实例 31 攻击 2 → 4"])
        self.assertTrue({"card_unit_origin", "card_unit_child"} <= set(updates.dependencies(row)))
        t["experiment"]["scalar"][2] = "z"
        with self.assertRaises(ValueError):
            ev._reveal(t, row)


if __name__ == "__main__":
    unittest.main()
