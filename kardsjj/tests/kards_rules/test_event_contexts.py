"""Offline observer fixtures. No game, account, save or existing deck is opened."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from kards_rules import event_contexts as contexts
from kards_rules.experimental.events import STIMULUS
from kards_rules.event_scenes import probe_event_scene
from kards_rules.validation import comparable


EVENT = "OnOtherCardPlayedFromHand"
DRAW = dict(op="call", fn="DrawCardFromDeck", args=[{"int": 1}, {"int": 1}])


def observer(event=EVENT, action=DRAW, *, tank=False):
    steps = []
    if tank:
        slot = dict(var="tank", scope="local")
        steps = [dict(i=10, op="call", fn="IsTank", args=[slot],
                      recv=dict(var="K2Node_Event_cardPlayed", scope="local"),
                      outs=[dict(param=0, slot="tank")]),
                 dict(i=20, op="jumpIfNot", cond=slot, to=40)]
    steps += [dict(deepcopy(action), i=30), dict(op="return", i=40)]
    return dict(definition=dict(type="infantry", attack=1, defense=3, kredits=2, faction="Britain",
                                usedTriggers=[event]),
                entrypoints={event: steps[0]["i"]}, steps=steps)


def effect_row(name, group):
    return next(row for row in group["samples"] if row["context"] == name)


class EventContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.programs = {
            "tank_observer": observer(tank=True),
            "nothing": observer(action=dict(op="call", fn="IsTank", args=[])),
            "unknown": observer(action=dict(op="call", fn="KardsJJ_NoSuchCall", args=[])),
        }
        cls.results = contexts.observe_contexts(cls.programs, {}, None, 41, {}, event=EVENT)

    def test_cause_is_a_tank_play_not_framework(self):
        group = self.results["tank_observer"]
        self.assertTrue(group["accepted"] and group["repeatable"] and group["added_context"])
        self.assertFalse(group["reference"]["accepted"])
        self.assertEqual(group["accepted_count"], 2)
        self.assertEqual(group["sha256"], group["replay_sha256"])
        for key, side in (("tank", 1), ("enemy_tank", 2)):
            row = effect_row(key, group)
            self.assertTrue(row["paired"] and row["settlement"] and row["accepted"])
            self.assertFalse(row["eligible"])
            self.assertEqual(row["grade"], "yellow")
            self.assertEqual(row["fixture"][0]["owner"], side)
            self.assertEqual(row["fixture"][0]["type"], "tank")
            self.assertEqual(row["fixture"][0]["faction"], "Britain")
            self.assertEqual(row["eventSubject"], 32)
            self.assertEqual(row["eventArguments"][0]["cardId"], 32)
            self.assertEqual(row["before"], row["control"]["before"])
            self.assertEqual(row["control"]["before"], row["control"]["after"])
            self.assertFalse(row["control"]["entryReached"])
            self.assertNotEqual(row["control"]["sceneAfter"], row["sceneAfter"])
        self.assertFalse(effect_row("fighter", group)["accepted"])

    def test_reference_reproduces_existing_observation(self):
        row = effect_row("reference", self.results["tank_observer"])
        reference = probe_event_scene(["tank_observer"], self.programs, seed=41,
                                      event=EVENT, scene="reference")[0]
        self.assertEqual(comparable(row, include_steps=True), comparable(reference, include_steps=True))

    def test_noop_and_unimplemented_are_not_effects(self):
        noop, missing = self.results["nothing"], self.results["unknown"]
        self.assertFalse(noop["accepted"] or missing["accepted"])
        row = effect_row("tank", noop)
        self.assertTrue(row["played"] and row["entryReached"])
        self.assertNotEqual(row["sceneBefore"], row["sceneAfter"])
        self.assertEqual(row["before"], row["after"])
        self.assertFalse(row["extraChange"] or row["settlement"] or row["paired"])
        self.assertIn("KardsJJ_NoSuchCall", effect_row("left", missing)["missing"])

    def test_negative_controls_are_required(self):
        sample = effect_row("tank", self.results["tank_observer"])
        for field, value in (("controlOnly", False), ("cursorAtWindow", 7), ("entryReached", True),
                             ("extraChange", True), ("dispatchCount", 2), ("eventSubject", 31),
                             ("windowCards", "wrong"), ("choicePending", True), ("truncated", True),
                             ("setupWarnings", ["warning"]), ("setupMissingDependencies", ["unknown"])):
            with self.subTest(field=field):
                subject = deepcopy(sample)
                subject["control"][field] = value
                self.assertFalse(contexts._review(subject, repeated=True)["accepted"])
        self.assertFalse(contexts._review(sample, repeated=False)["accepted"])
        changed = deepcopy(sample)
        changed["control"]["settledCards"] = changed["settledCards"]
        changed["control"]["sceneAfter"] = changed["sceneAfter"]
        self.assertFalse(contexts._review(changed, repeated=True)["accepted"])

    def test_enter_window_with_both_frontlines_and_alternate_method(self):
        event = "OnEnterPlay"
        result = contexts.observe_contexts({"entry": observer(event)}, {}, None, 21, {}, event=event)["entry"]
        for key, side in (("own_front", 1), ("enemy_front", 2)):
            row = effect_row(key, result)
            self.assertEqual({c["owner"] for c in row["fixture"] if c["location"] == 7}, {side})
            self.assertEqual(row["eventArguments"], [3])
            self.assertTrue(row["accepted"])
            self.assertFalse(row["control"]["played"])
        self.assertEqual(effect_row("method6", result)["eventArguments"], [6])
        self.assertTrue(effect_row("method6", result)["accepted"])
        self.assertEqual(effect_row("from_hand_mixed", result)["eventArguments"], [1])
        self.assertTrue(effect_row("from_hand_mixed", result)["played"])

    def test_verified_output_experiment_retains_the_original_warning(self):
        target = dict(var="destroyed", scope="local")
        damage = dict(op="call", fn="DamageCard", args=[{"int": 42}, {"int": 1}, {"int": 31},
                      {"bool": False}, {"bool": False}, {"bool": False}, target],
                      outs=[dict(param=6, slot="destroyed")])
        samples = {"trial": observer(action=damage, tank=True)}
        guarded = contexts.observe_contexts(samples, {}, None, 8, {}, event=EVENT)["trial"]
        self.assertFalse(guarded["accepted"])
        group = contexts.observe_contexts(samples, {}, None, 8, {"damage": {"output_slot": 6}},
                                          event=EVENT)["trial"]
        row = effect_row("tank", group)
        self.assertEqual(row["status"], "vm_warning")
        self.assertEqual(row["missing"], ["DamageCard"])
        self.assertTrue(row["accepted"] and row["warnings"] and row["experiment"]["matched"])
        self.assertEqual(row["experiment"]["modes"], ["damage", "damage"])
        self.assertEqual(group["mode_order"], ["baseline", "baseline", "damage", "damage"])

    def test_missing_or_ambiguous_inputs_fail_closed(self):
        subject = contexts.probe_contexts(["missing"], {}, event=EVENT)[0]
        self.assertEqual(subject["status"], "unbound_input")
        self.assertFalse(subject["samples"])
        with self.assertRaises(ValueError):
            contexts.probe_contexts(["observer"], {"observer": observer(), STIMULUS: observer()})
        for options in (dict(event="Unknown"), dict(mode="allow"), dict(contexts=["unknown"]),
                        dict(contexts=["tank", "tank"])):
            with self.subTest(options=options), self.assertRaises(ValueError):
                contexts.probe_contexts(["observer"], {"observer": observer()}, **options)

    def test_array_outputs_require_their_own_evidence(self):
        for fn in ("JSON_SetIntArray", "JSON_AddToIntArray"):
            row = {"status": "vm_warning", "warnings": [f"[!] {fn} 返回 null，输出槽未写入"]}
            self.assertFalse(contexts._modes(row, [], {"counter_outputs": True}))
            self.assertEqual(contexts._modes(row, [], {"counter_outputs": True, "array_outputs": True}),
                             contexts.DAMAGE)


if __name__ == "__main__":
    unittest.main()
