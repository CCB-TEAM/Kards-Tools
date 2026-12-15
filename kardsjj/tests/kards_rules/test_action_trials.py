import sys
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import action_trials, histories
from kards_rules.validation import observed, comparable


class NumericResponse(unittest.TestCase):
    def setUp(self):
        self.event = "OnCardDealDamage_ModifyDamageDealt"
        self.trial = dict(name="fixture", scene="normal", event=self.event, localEntry=True, isCalculation=True,
                          returnedChange=True, dispatchCount=1, inputAmount=3, settledAmount=6, extraChange=True,
                          callbackInputs=dict(toCard=dict(cardId=42), damage=3, fromAttack=True, fromFight=False),
                          dealerId=31, receiverId=42, callbackOutputs=dict(newDamage=6),
                          outputAssignments=["set newDamage = 6"], ok=True, stimulusAccepted=True,
                          experimental=True, eligible=False, before={"kredits": 9}, after={"kredits": 9},
                          entryReached=True, nestedDispatch=False, triggerTrace=["trigger"], calls=[])

    def test_numeric_needs_consumption_and_write(self):
        self.assertTrue(observed(self.trial, experimental=True))
        for bad in ({"event": "other"}, {"dispatchCount": 2}, {"localEntry": False},
                    {"outputAssignments": []}, {"outputAssignments": ["set newDamage = 7"]},
                    {"outputAssignments": ["set newDamage = 6", "set newDamage = 2"]},
                    {"settledAmount": 3}, {"settledAmount": 9}, {"receiverId": 2},
                    {"returnedChange": False}, {"callbackOutputs": {"newDamage": True}},
                    {"inputAmount": True}, {"dealerId": 2}, {"scene": "effect"}):
            with self.subTest(bad=bad):
                self.assertFalse(observed(dict(self.trial, **bad), experimental=True))

    def test_addition_needs_exact_inputs(self):
        inputs = dict(self.trial["callbackInputs"], cardDealingDamage=dict(cardId=2), isDefenderDamage=False)
        other = dict(self.trial, event="OnOtherCardDealDamageAddDamage", dealerId=2, callbackInputs=inputs,
                     callbackOutputs=dict(damageToAdd=3, reRunAtEnd=False), outputAssignments=["set damageToAdd = 3"])
        self.assertTrue(action_trials.returned_effect(other))
        other["callbackOutputs"]["reRunAtEnd"] = True
        self.assertFalse(action_trials.returned_effect(other))
        other["callbackOutputs"].update(reRunAtEnd=False, damageToAdd=-6)
        other.update(settledAmount=0, outputAssignments=["set damageToAdd = -6"])
        self.assertTrue(action_trials.returned_effect(other))

    def test_misses_cannot_be_promoted_or_cross_entries(self):
        candidate = dict(id="fixture", local_events={self.event: 0}, executable=False, static={}, grade="red")
        row = dict(self.trial, repeatable=True, baseline_equivalent=True, missing=["other"])
        with self.assertRaises(ValueError):
            action_trials.attach([deepcopy(candidate)], {self.event + "/normal": {"fixture": row}})
        with self.assertRaises(ValueError):
            action_trials.attach([deepcopy(candidate)], {self.event + "/opponent": {"fixture": row}})
        row.update(missing=[])
        totals = action_trials.attach([candidate], {self.event + "/normal": {"fixture": row}})
        self.assertEqual((totals["returned"], totals["added"], candidate["grade"]), (1, 1, "yellow"))

    def test_repeated_assignments_not_interchangeable(self):
        second = dict(self.trial, outputAssignments=["set newDamage = 0", "set newDamage = 6"])
        self.assertNotEqual(comparable(self.trial), comparable(second))


class PriorAction(unittest.TestCase):
    def setUp(self):
        self.row = dict(name="fixture", scene="after_play", event="OnEndOfTurn",
                        setupEntry="OnPlayedFromHand", setupBefore={"cost": 1}, setupAccepted=True,
                        setupSteps=[10], setupHandProgram=True, sceneBefore={"cost": 2},
                        before={"cost": 2}, after={"cost": 3}, dispatchCount=1,
                        entryReached=True, nestedDispatch=False, triggerTrace=["trace"], calls=["effect"],
                        experimental=True, eligible=False, extraChange=True, ok=True, stimulusAccepted=True)

    def test_cannot_count_setup(self):
        self.assertTrue(observed(self.row, experimental=True))
        for bad in (dict(after={"cost": 2}), dict(setupAccepted=False), dict(setupHandProgram=False),
                    dict(setupIssue="incomplete"), dict(setupMissingDependencies=["missing"]),
                    dict(setupWarnings=["warning"]), dict(setupUnimplemented={"fn": 1}), dict(setupFaults=1)):
            self.assertFalse(observed(dict(self.row, **bad), experimental=True))
        self.assertNotEqual(comparable(self.row), comparable(dict(self.row, setupSteps=[15])))

    def test_history_deduplicates_and_retains_failures(self):
        card = dict(id="fixture", entries={"OnEndOfTurn": 10}, compiled=True, program_sha256="hash",
                    triggers={"OnEndOfTurn": {"ok": False}}, executable=False)
        old = {"OnEndOfTurn": {"fixture": {"ok": False, "status": "effect_not_observed"}}}
        jobs = histories.plan([card], old, set())
        self.assertIn("history/OnEndOfTurn/in_hand", jobs)
        labels = {f"OnEndOfTurn/{s}": {"fixture": dict(self.row, scene=s, repeatable=True)}
                  for s in ("after_play", "after_entry")}
        result = histories.attach([card], labels)
        self.assertEqual((result["events"], result["added"], result["observed"]), (1, 1, 2))
        self.assertEqual(card["grade"], "yellow")
        self.assertFalse(card["triggers"]["OnEndOfTurn"]["ok"])
