"""Offline KLink bridge regression tests. No gameplay, user profile or server."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from kards_rules.kernel_bridge import (TAKE, kernel_info, probe_candidates, probe_legacy,
                                       run_kernel)
from kards_rules.experimental import probe_events, probe_experimental
from kards_rules.experimental.events import STIMULI
from kards_rules.experimental.probe import SPAWN
from kards_rules.choices import probe_choices
from kards_rules.event_scenes import probe_event_scene, scenes_for
from kards_rules.selection_scenes import fixed_pool, probe_selection_tree


def unit(name, owner, slot=1, front=False):
    return dict(id=name, owner=owner, location=7 if front else owner + 4, slot=slot)


def transfers(sequence):
    return [dict(fn=TAKE, target=x) for x in sequence]


def scenario(name="swap", **changes):
    case = dict(id=name, actor=1, cost=8, kredits=10, seed=27198077, allowed=True,
                units=[unit("A", 1), unit("B", 2)], actions=transfers("AB"))
    return {**case, **changes}


def from_reference(index, row, mirror):
    units = []
    actor = 2 if mirror else 1
    for label, side, size in (("A", actor, row["left"]), ("B", 3 - actor, row["right"])):
        at_front = row["front"] == label
        if at_front:
            units.append(unit(label, side, 0, True))
            if row["extra"]:
                units.append(unit("F", side, 1, True))
        for slot in range(1, size + 1):
            name = label if slot == 1 and not at_front else f"{label}{slot}"
            units.append(unit(name, side, slot))
    return scenario(str(index), actor=actor, units=units, actions=transfers(row["order"]))


class KernelTests(unittest.TestCase):
    def assert_rejected(self, before, observed):
        self.assertFalse(observed["ok"])
        self.assertEqual(observed["units"], before["units"])
        self.assertEqual(observed["kredits"], before["kredits"])
        self.assertEqual(observed["zone"], "hand")
        self.assertEqual(observed["trace"], [])

    def test_single_double_and_replay(self):
        cases = [scenario("take", cost=6, actions=transfers("B")), scenario()]
        original = deepcopy(cases)
        results = run_kernel(cases)
        self.assertEqual(run_kernel(cases), results)
        self.assertEqual(cases, original)
        self.assertEqual([x["kredits"] for x in results], [4, 2])
        self.assertEqual([x["zone"] for x in results], ["discard", "discard"])
        self.assertEqual(results[0]["units"], [unit("A", 1), unit("B", 1, 2)])
        self.assertEqual(results[1]["units"], [unit("A", 2), unit("B", 1)])
        self.assertEqual([s["target"] for s in results[1]["trace"]], [None, "A", "B"])
        self.assertEqual(results[1]["trace"][1]["units"], [unit("A", 2, 2), unit("B", 2)])

    def test_isolation(self):
        cases = [
            scenario("unknown", actions=transfers("A") + [dict(fn="Unresolved", target="B")]),
            scenario("duplicate", actions=transfers("AA")),
            scenario("missing", actions=transfers("AZ")),
            scenario("empty", actions=[]),
            scenario("overlap", units=[unit("A", 1), unit("B", 1)]),
            scenario("rejected", allowed=False, actions=[]),
            scenario("insufficient", kredits=7),
            scenario("exact", kredits=8),
        ]
        observations = run_kernel(cases)
        self.assertIn("Unresolved", observations[0]["error"])
        self.assertEqual(len(observations), len(cases))
        for case, actual in zip(cases[:-1], observations[:-1], strict=True):
            self.assert_rejected(case, actual)
            self.assertEqual(case["id"], actual["id"])
            self.assertEqual(bool(actual["error"]), case["id"] not in ("insufficient", "rejected"))
        self.assertTrue(observations[-1]["ok"])
        self.assertEqual(observations[-1]["kredits"], 0)
        self.assertEqual(run_kernel([]), [])

    def test_both_orders_in_all_reference_scenes_from_each_side(self):
        path = ROOT / "evidence/code-talkers-20261212/klink/reference.json"
        rows = json.loads(path.read_bytes())["attempts"]
        self.assertEqual(len(rows), 192)
        for mirror in [False, True]:
            cases = [from_reference(i, row, mirror) for i, row in enumerate(rows)]
            observed = run_kernel(cases)
            for row, case, result in zip(rows, cases, observed, strict=True):
                with self.subTest(case=case["id"], mirror=mirror):
                    self.assertEqual(result["ok"], row["ok"], result["error"])
                    if not row["ok"]:
                        # One transfer can succeed internally before another
                        # fails. No partial state or payment may be returned.
                        self.assert_rejected(case, result)
                        self.assertIn("转移未完成", result["error"])
                        continue
                    self.assertEqual(result["kredits"], 2)
                    self.assertEqual(result["zone"], "discard")
                    self.assertEqual([step["target"] for step in result["trace"][1:]], list(row["order"]))
                    for key in "AB":
                        side, loc, slot = row[key.lower()]
                        actual = next(u for u in result["units"] if u["id"] == key)
                        self.assertEqual(actual, unit(key, 3 - side if mirror else side, slot, loc == 7))

    def test_metadata(self):
        info = kernel_info()
        self.assertEqual(len(info["dll_sha256"]), 64)
        self.assertEqual(len(info["cards_sha256"]), 64)


def dispatcher_fixture(destination=100):
    # The prelude's return is outside the ordinary fall-through path.
    return {"definition": {"type": "order", "kredits": 7},
            "entrypoints": {"OnPlayedFromHand": 10}, "steps": [
                {"i": 0, "op": "pushFlow", "to": destination},
                {"i": 10, "op": "call", "fn": TAKE, "args": [{"int": 42}, {"int": 31}]},
                {"i": 20, "op": "popFlow"}, {"i": 21, "op": "return"},
                {"i": 100, "op": "return"}]}


class ProbeTests(unittest.TestCase):
    def test_old_guard_and_output_diagnostics(self):
        rows = probe_legacy(["card_event_minority_recruits", "card_event_air_blitz",
                             "card_event_code_talkers"])
        self.assertTrue(rows[0]["ok"])
        self.assertEqual(rows[0]["target"], 42)
        self.assertEqual(rows[0]["before"]["kredits"], 12)
        self.assertEqual(rows[0]["after"]["kredits"], 2)
        self.assertEqual(rows[0]["calls"], ["TakeControlOfEnemyUnit(card_event_minority_recruits#31)"])
        self.assertEqual(rows[1]["localRuns"], {"GetPlayFromHandDamage": 1})
        self.assertIn("<local-ran:GetPlayFromHandDamage>", rows[1]["unimplemented"])
        self.assertEqual(rows[1]["unresolvedCalls"], {})
        slots = {o["fn"]: o for o in rows[1]["outputs"]}
        self.assertTrue(slots["GetPlayFromHandDamage"]["signatureMatched"])
        self.assertEqual(slots["GetPlayFromHandDamage"]["write"],
                         "CallFunc_GetPlayFromHandDamage_damage = 3")
        self.assertIsNone(slots["DamageCard"]["write"])
        self.assertIn("targetDestroyed", slots["DamageCard"]["expectedSlots"][0])
        self.assertFalse(rows[1]["ok"])
        self.assertEqual(rows[2]["status"], "missing_card")

    def test_dispatch_requires_an_actual_unique_return(self):
        rows = {name: dispatcher_fixture() for name in ["valid", "missing", "not_return",
                                                        "duplicate", "unknown", "no_effect"]}
        rows["missing"]["steps"][0]["to"] = 404
        rows["not_return"]["steps"][-1] = {"i": 100, "op": "jump", "to": 21}
        rows["duplicate"]["steps"].append({"i": 100, "op": "return"})
        rows["unknown"]["steps"][1]["fn"] = "UnknownEffect"
        rows["no_effect"]["steps"][1]["args"][0] = {"int": 999}
        old = probe_candidates(["valid"], rows)[0]
        self.assertFalse(old["ok"])
        self.assertEqual(old["unsupportedOps"], {"<pop-unresolved>": 1})
        fixed = probe_candidates(list(rows), rows, repair_dispatch=True)
        good, missing, nonterminal, duplicate, unknown, empty = fixed
        self.assertTrue(good["ok"])
        self.assertEqual(good["restoredReturns"], {"OnPlayedFromHand": 100})
        self.assertEqual(good["steps"], old["steps"] + [100])
        for key in ("before", "after", "calls", "events", "target", "canPlay", "played"):
            self.assertEqual(good[key], old[key])
        for invalid in (missing, nonterminal):
            self.assertIn("<pop-unresolved>", invalid["unsupportedOps"])
            self.assertFalse(invalid["ok"])
        self.assertFalse(duplicate["ok"])
        self.assertIn("UnknownEffect", unknown["unresolvedCalls"])
        self.assertFalse(unknown["ok"])
        self.assertEqual(empty["status"], "effect_not_observed")
        self.assertEqual(probe_candidates(["valid"], rows)[0], old)

    def test_legacy_dispatch_correction(self):
        names = ["card_event_anzac_spirit", "card_event_rule_britannia", "card_event_minority_recruits"]
        original = probe_legacy(names)
        corrected = probe_legacy(names, repair_dispatch=True)
        self.assertEqual(corrected, probe_legacy(names, repair_dispatch=True))
        self.assertEqual(corrected[0]["restoredReturns"], {"OnPlayedFromHand": 849})
        self.assertEqual(corrected[1]["restoredReturns"], {"OnPlayedFromHand": 935})
        self.assertEqual(corrected[2]["restoredReturns"], {})
        self.assertEqual(corrected[1]["status"], "effect_not_observed")
        for old, new in zip(original, corrected, strict=True):
            for key in ("before", "after", "calls", "events", "target", "canPlay", "played",
                        "unimplemented", "warnings"):
                self.assertEqual(new[key], old[key])
            self.assertNotIn("<pop-unresolved>", new["unsupportedOps"])

    def test_no_legacy_program_fallback(self):
        source = "card_event_minority_recruits"
        programs = {source: dispatcher_fixture()}
        programs[source]["definition"]["selectTargetOnPlayedFromHand"] = False
        programs[source]["steps"][1]["fn"] = "UnknownCandidate"
        original = deepcopy(programs)
        rows = probe_candidates(["card_event_confusion", source], programs, repair_dispatch=True)
        self.assertEqual(rows[0]["status"], "missing_ir")
        self.assertFalse(rows[0]["ok"])
        self.assertFalse(rows[1]["ok"])
        self.assertEqual(rows[1]["before"]["cost"], 7)
        self.assertEqual(rows[1]["unresolvedCalls"], {"UnknownCandidate": 1})
        self.assertEqual(programs, original)


def anonymous_order(fn, args, index, slot, *steps):
    call = dict(op="call", fn=fn, args=args, i=10, outs=[dict(param=index, slot=slot)])
    return {"definition": dict(type="order", kredits=4, usedTriggers=["OnPlayedFromHand"]),
            "entrypoints": {"OnPlayedFromHand": 10},
            "steps": [call, *steps, dict(op="return", i=50)]}


def local_trial():
    slot = "CallFunc_ProbeAmount_amount"
    card = anonymous_order("ProbeAmount", [dict(var=slot, scope="local")], 0, slot,
                           dict(op="call", fn=TAKE, args=[{"int": 42}, {"int": 31}], i=20))
    return {**card, "locals": {"ProbeAmount": [
                dict(op="set", i=100, dst="amount", dst_scope="local", src={"int": 3}),
                dict(op="return", i=120)]},
            "local_inputs": {"ProbeAmount": []}, "local_outputs": {"ProbeAmount": ["amount"]}}


def damage_trial(amount, target=42):
    slot = dict(var="destroyed", scope="local")
    args = [{"int": target}, {"int": amount}, {"int": 31}, *[{"bool": False} for _ in range(3)], slot]
    return anonymous_order("DamageCard", args, 6, "destroyed",
                           dict(op="jumpIfNot", i=20, cond=slot, to=50),
                           dict(op="call", i=30, fn=TAKE, args=[{"int": 2}, {"int": 31}]))


RECEIVER = "card_unit_entrant"


def spawn_trial(fn, flag):
    name, out = {"name": RECEIVER}, dict(var="spawned", scope="local")
    side, source, no = {"int": 1}, {"int": 31}, {"bool": False}
    zero, text, slot = {"int": 0}, {"str": ""}, {"int": -1}
    args = {
        "SpawnCardOnBattlefield": [side, no, name, source, text, no, slot, zero, no, no, out],
        "SpawnCardInFrontline": [name, side, source, text, no, out, zero, slot, no],
        "SpawnNextToCard": [name, {"int": 2}, side, out, no, no, zero, no],
        "SpawnMultipleCardsOnBattlefield": [
            side, no, {"array": [name, name]}, source, no, {**out, "element_type": "Int"}, no],
    }[fn]
    return anonymous_order(fn, [*args, {"bool": flag}], SPAWN[fn][1], "spawned")


class ExperimentalTests(unittest.TestCase):
    def test_local_marker_is_not_a_blanket_pass(self):
        samples = {name: local_trial() for name in
                   ("good", "no_write", "no_meta", "pending", "no_effect", "unknown", "entry")}
        samples["no_write"]["locals"]["ProbeAmount"].pop(0)
        samples["no_meta"]["local_inputs"] = {}
        samples["no_effect"]["steps"][1]["args"][0] = {"int": 999}
        for name, fn, args in (("pending", "SetStopFurtherActions", [{"bool": True}]),
                               ("entry", "CustomEntry", []), ("unknown", "UnknownMethod", [])):
            samples[name]["steps"].insert(2, dict(op="call", fn=fn, args=args, i=30))
        samples["entry"]["steps"].append(dict(op="return", i=70))
        samples["entry"]["entrypoints"]["CustomEntry"] = 70
        rows = probe_candidates(list(samples), samples)
        for row in rows:
            self.assertFalse(row["ok"])
            self.assertEqual(row["observedWithoutDiagnostic"], row["name"] == "good")
            self.assertEqual(row["choicePending"], row["name"] == "pending")
            self.assertIn("<local-ran:ProbeAmount>", row["unimplemented"])
        self.assertEqual(rows[3]["status"], "local_diagnostic")
        self.assertEqual(rows[-1]["entrypointRuns"], {"CustomEntry": 1})

    def test_damage_is_read_after_settlement(self):
        samples = {str(n): damage_trial(n) for n in (0, 3, 4, 5)}
        samples.update(offboard=damage_trial(9, 43), invalid=damage_trial(9, 999),
                       combat=damage_trial(4), short=damage_trial(4))
        samples["combat"]["steps"][0]["args"][4] = {"bool": True}
        samples["short"]["steps"][0]["args"].pop()
        baseline = probe_experimental(["4"], samples, mode="baseline")[0]
        self.assertEqual(baseline["status"], "vm_warning")
        self.assertNotIn(30, baseline["steps"])
        rows = probe_experimental(list(samples), samples, mode="damage")
        self.assertEqual([row["evidence"][0]["after"] for row in rows[:4]], [4, 1, 0, -1])
        for row in rows[:6]:
            destroyed = row["name"] in ("4", "5")
            self.assertEqual(row["evidence"][0]["destroyed"], destroyed)
            self.assertEqual(30 in row["steps"], destroyed)
            self.assertFalse(row["eligible"])
        for row in rows[4:6]:
            self.assertFalse(row["evidence"][0]["onBoard"])
            self.assertFalse(row["extraChange"])
        self.assertEqual([row["status"] for row in rows[6:]], ["unimplemented", "unbound_input"])

    def test_spawn_callbacks_execute_before_return_on_all_paths(self):
        samples = {fn + str(flag): spawn_trial(fn, flag) for fn in SPAWN for flag in (False, True)}
        receiver = dict(definition=dict(type="infantry", kredits=3, attack=1, defense=5,
                                        usedTriggers=["OnEnterPlay"]), entrypoints={"OnEnterPlay": 700},
                        steps=[dict(op="set", i=700, dst="probeMethod", dst_scope="local",
                                    src=dict(var="K2Node_Event_method", scope="local")),
                               dict(op="return", i=710)])
        programs = {**samples, RECEIVER: receiver}
        original = deepcopy(programs)
        options = dict(names=list(samples), programs=programs, dependencies=[RECEIVER])
        old = probe_experimental(**options, mode="baseline")
        trial = probe_experimental(**options, mode="spawn")
        self.assertEqual(programs, original)
        for before, row in zip(old, trial, strict=True):
            self.assertNotIn(700, before["steps"])
            self.assertFalse(row["eligible"])
            self.assertEqual(row["after"], before["after"])
            count = 2 if row["name"].startswith("SpawnMultiple") else 1
            method = 6 if row["name"].endswith("True") else 3
            self.assertEqual(row["steps"].count(700), count)
            self.assertEqual(row["steps"][-1], 50)
            self.assertEqual(row["requestedSpawns"], [RECEIVER] * count)
            callbacks = row["evidence"][:count]
            self.assertEqual(len(callbacks), count)
            if count > 1:
                summary, = row["evidence"][count:]
                self.assertTrue(summary["multiSummary"])
                self.assertEqual(summary["ids"], [c["spawned"] for c in callbacks])
                self.assertEqual(summary["names"], [RECEIVER] * count)
            else:
                self.assertEqual(len(row["evidence"]), count)
            for callback in callbacks:
                self.assertEqual(callback["method"], method)
                self.assertIn(f"set probeMethod = {method}", callback["trace"])
        missing = probe_experimental(list(samples), samples, mode="spawn")
        for row in missing:
            self.assertEqual(row["missingDependencies"], [RECEIVER])
            self.assertFalse(row["observedWithoutDiagnostic"])

    def test_perturbations_are_limited_to_six_argument_calls(self):
        functions = ("ChangeAttack", "ChangeDefense", "ChangeHeavyArmor", "ChangeKreditCost")
        args = [{"int": 2}, {"int": 31}, {"int": 1}, {"int": 1},
                {"bool": False}, dict(var="changed", scope="local")]
        samples = {fn: anonymous_order(fn, args, 5, "changed") for fn in functions}
        samples["short"] = anonymous_order("ChangeAttack", args[:-1], 5, "changed")
        samples["short"]["steps"][0]["outs"] = []
        original = deepcopy(samples)
        baseline = probe_experimental(list(samples), samples, mode="damage")
        for flag in (False, True):
            rows = probe_experimental(list(samples), samples, mode=f"bool{int(flag)}")
            for before, row in zip(baseline[:-1], rows[:-1], strict=True):
                self.assertEqual(row["evidence"], [dict(fn=row["name"], forced=flag, originalNull=True,
                                                       source=31, duringPlay=True)])
                self.assertEqual(row["outputs"][0]["write"], f"changed = {flag}")
                self.assertEqual(row["after"], before["after"])
                self.assertFalse(row["eligible"])
            self.assertEqual(rows[-1]["evidence"], [])
        self.assertEqual(samples, original)

    def test_static_dependencies_are_explicit_and_load_no_program(self):
        name = "card_unit_17th_infantry_brigade"
        sample = spawn_trial("SpawnCardOnBattlefield", False)
        sample["steps"][0]["args"][2] = {"name": name}
        # Loading this unrequested program would produce an unresolved call.
        programs = {"source": sample, name: event_trial("OnEnterPlay", "UnexpectedEffect")}
        args = dict(names=["source"], programs=programs, mode="spawn")
        missing = probe_experimental(**args)[0]
        self.assertEqual(missing["missingDependencies"], [name])
        static = probe_experimental(**args, static_dependencies=[name])[0]
        self.assertEqual(static["staticDependencies"], [name])
        self.assertEqual(static["status"], "observed_effect")
        self.assertEqual(static["evidence"][0]["trace"], [])
        self.assertEqual(static["unresolvedCalls"], {})
        self.assertNotIn("missingDependencies", static)
        for invalid in ("source", "card_no_such_definition"):
            with self.assertRaises(ValueError):
                probe_experimental(**args, static_dependencies=[invalid])
        with self.assertRaises(ValueError):
            probe_experimental(**args, dependencies=[name], static_dependencies=[name])


def event_trial(event, fn="DrawCardFromDeck"):
    return {"definition": dict(type="infantry", attack=1, defense=5, kredits=3, usedTriggers=[event]),
            "entrypoints": {event: 10},
            "steps": [dict(i=10, op="call", fn=fn, args=[{"int": 1}, {"int": 1}]),
                      dict(i=20, op="return")]}


class EventTests(unittest.TestCase):
    def test_other_stimuli_and_departure_windows(self):
        for event, action in STIMULI.items():
            if action in ("end", "start", "enter") or event in ("OnOtherCardPlayedFromHand", "OnOtherCardEnterPlay"):
                continue
            sample = event_trial(event)
            if event == "OnDestroyed":
                # Exercise the real self-source gate without assigning a
                # historical card's identity or changing its keywords.
                sample["definition"]["innateAbilities"] = {"destruction": [31]}
            blocked = event_trial(event)
            actual, control = probe_events(["sample", "control"], {"sample": sample, "control": blocked},
                                            event=event)
            self.assertEqual(actual["status"], "observed_effect", event)
            self.assertEqual(actual["dispatchCount"], 1)
            self.assertTrue(actual["changedCards"])
            self.assertEqual(actual["eventSubject"], 32 if action == "play" else
                             2 if action.endswith("Other") else 31)
            if event == "OnDestroyed":
                self.assertEqual(control["status"], "event_not_dispatched")
                self.assertFalse(control["observedWithoutDiagnostic"])
                self.assertEqual(actual["before"]["zone"], "discard")
                self.assertEqual(actual["sceneBefore"]["zone"], "support")
            if event == "OnLeaveBoardOrOwner":
                self.assertEqual(actual["before"]["zone"], "support")
                self.assertEqual(actual["after"]["zone"], "support")
                self.assertEqual(actual["sceneAfter"]["zone"], "discard")

    def test_opt_in_mode_preserves_event_observation_scope(self):
        event = "OnEndOfTurn"
        sample = event_trial(event)
        sample["steps"][0] = damage_trial(3)["steps"][0]
        args = dict(names=["sample"], programs={"sample": sample}, event=event)
        original = probe_events(**args)[0]
        self.assertEqual(original["status"], "vm_warning")
        self.assertFalse(original["observedWithoutDiagnostic"])
        for mode in ("damage", "bool0", "bool1"):
            row = probe_events(**args, mode=mode)[0]
            self.assertTrue(row["observedWithoutDiagnostic"])
            self.assertEqual(row["after"], original["after"])
            self.assertEqual(row["evidence"][0]["after"], 1)
            self.assertFalse(row["evidence"][0]["destroyed"])
            self.assertFalse(row["eligible"])
        self.assertEqual(original, probe_events(**args)[0])

    def test_real_engine_dispatch_and_isolated_mutations(self):
        for event, subject in (("OnEndOfTurn", None), ("OnStartOfTurn", None), ("OnEnterPlay", 31),
                               ("OnOtherCardPlayedFromHand", 32), ("OnOtherCardEnterPlay", 32)):
            programs = {"active": event_trial(event), "no_change": event_trial(event, TAKE)}
            programs["no_change"]["steps"][0]["args"] = [{"int": 999}, {"int": 31}]
            original = deepcopy(programs)
            rows = probe_events(list(programs), programs, event=event)
            self.assertEqual(rows, probe_events(list(programs), programs, event=event))
            self.assertEqual(programs, original)
            active, inactive = rows
            for row in rows:
                self.assertTrue(row["stimulusAccepted"])
                self.assertEqual(row["dispatchCount"], 1)
                self.assertTrue(row["entryReached"])
                self.assertEqual(row["eventSubject"], subject)
                self.assertIn(event + " → ", row["triggerTrace"][0])
                self.assertFalse(row["eligible"])
                self.assertEqual(row["played"], subject == 32)
            self.assertTrue(active["observedWithoutDiagnostic"])
            self.assertTrue(active["changedCards"])
            self.assertEqual(active["status"], "observed_effect")
            self.assertEqual(len(active["before"]["decks"][0]) - len(active["after"]["decks"][0]), 1)
            self.assertEqual(inactive["status"], "effect_not_observed")
            self.assertEqual(inactive["before"], inactive["after"])
            if subject == 32:
                self.assertEqual(inactive["sceneBefore"]["kredits"], 12)
                self.assertEqual(inactive["sceneAfter"]["kredits"], 10)
                self.assertEqual(inactive["before"]["kredits"], 10)

    def test_rejects_misses_faults_and_ambiguous_windows(self):
        event = "OnEndOfTurn"
        programs = {"absent": event_trial("OnEnterPlay"), "unregistered": event_trial(event),
                    "unknown": event_trial(event, "UnknownMethod"), "pending": event_trial(event)}
        programs["unregistered"]["definition"]["usedTriggers"] = []
        programs["pending"]["steps"].insert(1, dict(i=15, op="call", fn="SetStopFurtherActions",
                                                  args=[{"bool": True}]))
        rows = probe_events(list(programs), programs, event=event)
        self.assertEqual([r["status"] for r in rows],
                         ["missing_event", "not_registered", "unimplemented", "choice_pending"])
        self.assertTrue(all(not r["observedWithoutDiagnostic"] for r in rows))
        self.assertTrue(rows[-1]["choicePending"])
        with self.assertRaises(ValueError):
            probe_events(list(programs), programs, event="UnprovenEvent")


def binary_choice(flags=(False, False)):
    slot = dict(var="selected", scope="local")
    sample = anonymous_order("WhichChooseOne", [slot], 0, "selected",
                             dict(op="jumpIfNot", i=20, cond=slot, to=40),
                             dict(op="call", i=30, fn="DrawCardFromDeck", args=[{"int": 1}, {"int": 1}]),
                             dict(op="return", i=35),
                             dict(op="call", i=40, fn=TAKE, args=[{"int": 42}, {"int": 31}]))
    sample["definition"].update(chooseOneOptionCount=len(flags), chooseOneSelectTargets=list(flags))
    return sample


def selection(deck=False):
    args = [{"int": 31}]
    if deck:
        args.extend([{"bool": True}, {"bool": False}])
    args.append(dict(var="reply", scope="local"))
    fn = "selectCardToDraw" if deck else "selectTargetFromHand"
    sample = anonymous_order(fn, args, len(args) - 1, "reply")
    sample["definition"]["waitForHandTarget"] = True
    if not deck:
        sample["entrypoints"]["OnHandTargetSelected"] = 80
        sample["steps"].extend([dict(i=80, op="call", fn="DrawCardFromDeck", args=[{"int": 1}, {"int": 1}]),
                                dict(i=90, op="return")])
    return sample


class ChoiceTests(unittest.TestCase):
    def test_binary_options_and_guarded_targets(self):
        programs = {"two": binary_choice(), "guard": binary_choice([False, True]),
                    "unsupported": binary_choice([False, False, False])}
        original = deepcopy(programs)
        rows = probe_choices(list(programs), programs)
        self.assertEqual(programs, original)
        self.assertEqual(rows, probe_choices(list(programs), programs))
        first, second = rows[0]["paths"]
        self.assertEqual([first["choiceIndex"], second["choiceIndex"]], [0, 1])
        self.assertEqual(first["before"], second["before"])
        self.assertNotEqual(first["after"], second["after"])
        self.assertTrue(first["choiceVerified"] and second["choiceVerified"])
        self.assertEqual(first["calls"][-1], "TakeControlOfEnemyUnit(two#31)")
        self.assertEqual(second["calls"][-1], "DrawCardFromDeck(two#31)")
        blocked = rows[1]["paths"][1]
        self.assertTrue(blocked["targetRequired"])
        self.assertEqual(blocked["status"], "target_guard_missing")
        self.assertEqual(blocked["before"], blocked["after"])
        self.assertEqual(rows[2]["status"], "unknown_choice_shape")
        self.assertEqual(rows[2]["paths"], [])

    def test_deferred_reply_is_distinct_from_immediate_output(self):
        programs = {"hand": selection(), "deck": selection(deck=True)}
        baseline = probe_choices(list(programs), programs)
        sample = probe_choices(list(programs), programs, mode="selection")
        self.assertEqual(sample, probe_choices(list(programs), programs, mode="selection"))
        self.assertEqual([p["lastHandTarget"] for p in sample[0]["paths"]], [3, 8])
        for old, row in zip(baseline[0]["paths"], sample[0]["paths"], strict=True):
            for key in ("before", "after", "calls", "steps", "offers", "selected", "selectionEvents"):
                self.assertEqual(old[key], row[key])
            self.assertEqual(old["status"], "vm_warning")
            self.assertEqual(row["status"], "observed_effect")
            self.assertFalse(row["continuationPending"])
            self.assertTrue(row["choiceVerified"])
            self.assertFalse(row["eligible"])
            self.assertEqual(row["outputs"][0]["write"], "reply = 0")
            self.assertEqual(row["evidence"][0], dict(fn="selectTargetFromHand", instigator=31,
                             target=row["selected"]["id"], queueBefore=0, queueAfter=1,
                             originalNull=True, value=0))
            self.assertEqual(row["selectionEvents"][0]["chosenId"], row["selected"]["id"])
            self.assertTrue(row["selectionEvents"][0]["entryReached"])
            self.assertTrue(row["selectionEvents"][0]["changed"])
        self.assertEqual(len(sample[1]["paths"]), 3)
        for row in sample[1]["paths"]:
            self.assertEqual(row["selectionKind"], "direct_draw")
            self.assertTrue(row["choiceVerified"])
            self.assertEqual(row["selectionEvents"], [])
            card = row["selected"]["id"]
            self.assertIn(card, row["before"]["decks"][0])
            self.assertIn(card, row["after"]["hands"][0])
            self.assertNotIn(card, row["after"]["decks"][0])

    def test_invalid_reply_and_pending_paths_never_pass(self):
        programs = {k: selection() for k in ("empty", "pending", "wrong", "twice", "malformed")}
        programs["empty"].update(
            locals={"IsValidHandTarget": [dict(op="set", i=100, dst="isIt", dst_scope="local",
                                               src={"bool": False}), dict(op="return", i=120)]},
            local_inputs={"IsValidHandTarget": ["targetedCard"]},
            local_outputs={"IsValidHandTarget": ["isIt", "reason"]})
        programs["pending"]["steps"][0] = dict(op="call", fn="DrawCardFromDeck", i=10,
                                                args=[{"int": 1}, {"int": 1}])
        programs["wrong"]["steps"][0]["args"][0] = {"int": 42}
        programs["twice"]["steps"].insert(1, {**programs["twice"]["steps"][0], "i": 15})
        programs["malformed"]["steps"][0]["outs"] = []
        groups = probe_choices(list(programs), programs, mode="selection")
        paths = [group["paths"][0] for group in groups]
        self.assertTrue(all(not (row["ok"] or row["observedWithoutDiagnostic"]) for row in paths))
        self.assertEqual(paths[0]["choiceIssue"], "empty_or_invalid_offer")
        self.assertEqual(paths[0]["lastHandTarget"], 0)
        self.assertTrue(paths[1]["continuationPending"])
        self.assertEqual(paths[1]["status"], "choice_pending")
        self.assertEqual(paths[2]["status"], "unimplemented")
        self.assertEqual(paths[2]["evidence"], [])
        self.assertEqual(paths[3]["choiceIssue"], "additional_prompts")
        self.assertEqual(paths[4]["status"], "error")


def entry_then_end():
    sample = event_trial("OnEndOfTurn")
    sample["entrypoints"]["OnEnterPlay"] = 100
    sample["definition"]["usedTriggers"].append("OnEnterPlay")
    field = [{"int": 31}, {"str": "armed"}]
    value = dict(var="amount", scope="local")
    sample["steps"] = [
        dict(op="call", i=10, fn="JSON_GetInt", args=[*field, value, dict(var="found", scope="local")],
             outs=[dict(param=2, slot="amount"), dict(param=3, slot="found")]),
        dict(op="jumpIfNot", i=20, cond=value, to=40),
        {**sample["steps"][0], "i": 30},
        dict(op="return", i=40),
        dict(op="call", i=100, fn="JSON_SetInt",
             args=[*field, {"int": 1}, dict(var="didSet", scope="local")],
             outs=[dict(param=3, slot="didSet")]),
        dict(op="return", i=120)]
    return sample


class EventSceneTests(unittest.TestCase):
    def test_setup_diagnostics_and_unknown_spawns_are_retained(self):
        samples = {name: event_trial("OnEndOfTurn") for name in ("ok", "absent", "unknown")}
        for name, sample in samples.items():
            sample["entrypoints"]["OnPlayedFromHand"] = 130
            action = (spawn_trial("SpawnCardOnBattlefield", False)["steps"][0]
                      if name == "absent" else sample["steps"][0])
            sample["steps"].extend([{**action, "i": 130}, dict(op="return", i=150)])
        samples["unknown"]["steps"][-2]["fn"] = "UnknownMethod"
        clean, absent, unknown = probe_event_scene(list(samples), samples, scene="after_play")
        self.assertTrue(clean["setupHandProgram"])
        self.assertEqual(clean["status"], "observed_effect")
        self.assertIn(130, clean["setupSteps"])
        self.assertNotIn(130, clean["steps"])
        self.assertEqual(absent["setupMissingDependencies"], [RECEIVER])
        self.assertEqual(absent["setupRequested"], [RECEIVER])
        self.assertTrue(absent["setupWarnings"])
        self.assertEqual(unknown["setupUnimplemented"], {"UnknownMethod": 1})
        self.assertTrue(unknown["setupWarnings"])
        for row in (absent, unknown):
            self.assertFalse(row["ok"] or row["observedWithoutDiagnostic"])

    def test_entry_prepares_real_counter_for_later_turn_event(self):
        programs = {"armed": entry_then_end()}
        regular = probe_events(["armed"], programs, event="OnEndOfTurn")[0]
        reference = probe_event_scene(["armed"], programs, scene="reference")[0]
        self.assertEqual(regular, {key: reference[key] for key in regular})
        self.assertFalse(reference["extraChange"])
        self.assertNotIn(30, reference["steps"])
        for scene in ("after_entry", "after_play"):
            prior = probe_event_scene(["armed"], programs, scene=scene)[0]
            trial = probe_event_scene(["armed"], programs, scene=scene, mode="counters")[0]
            self.assertEqual(prior["status"], "vm_warning")
            self.assertTrue(any("JSON_SetInt" in w for w in prior["setupWarnings"]))
            self.assertEqual(trial["setupWarnings"], [])
            self.assertEqual(trial["status"], "observed_effect")
            self.assertTrue(trial["setupAccepted"])
            self.assertEqual(trial["setupEntry"], "OnEnterPlay")
            self.assertEqual(trial["setupCounters"], [
                dict(id=31, key="armed", before=None, after=dict(type="Number", value="1"))])
            self.assertEqual(trial["changedCounters"], [])
            self.assertIn(100, trial["setupSteps"])
            self.assertNotIn(100, trial["steps"])
            self.assertIn(30, trial["steps"])
            self.assertEqual(trial["before"], trial["sceneBefore"])
            self.assertEqual(len(trial["after"]["decks"][0]), len(trial["before"]["decks"][0]) - 1)
            for key in ("setupSteps", "setupCounters", "before", "after", "steps", "calls", "changedCards"):
                self.assertEqual(prior[key], trial[key])

    def test_counter_write_and_setup_payment_do_not_prove_a_turn_effect(self):
        sample = entry_then_end()
        sample["steps"][2] = dict(i=30, op="call", fn=TAKE, args=[{"int": 999}, {"int": 31}])
        rows = probe_event_scene(["noop"], {"noop": sample}, scene="after_play", mode="counters")
        row = rows[0]
        self.assertEqual(row["status"], "effect_not_observed")
        self.assertFalse(row["extraChange"])
        self.assertEqual(row["setupBefore"]["zone"], "hand")
        self.assertEqual(row["sceneBefore"]["zone"], "support")
        self.assertEqual(row["before"], row["after"])
        self.assertNotEqual(row["before"]["kredits"], row["setupBefore"]["kredits"])
        sample["definition"]["waitForHandTarget"] = True
        rejected = probe_event_scene(["noop"], {"noop": sample}, scene="after_play")[0]
        self.assertEqual(rejected["status"], "setup_incompatible")
        self.assertFalse(rejected["setupAccepted"])

    def test_hand_and_turn_observers_use_actual_active_side(self):
        event = "OnOtherCardPlayedFromHand"
        program = event_trial(event)
        args = dict(names=["observer"], programs={"observer": program}, event=event)
        for scene in ("in_hand", "opponent", "order", "opponent_order", "fighter", "previous_turn",
                      "frontline", "injured"):
            self.assertIn(scene, scenes_for(event, program))
            row = probe_event_scene(**args, scene=scene)[0]
            self.assertEqual(row["status"], "observed_effect", scene)
            self.assertEqual(row["activeSide"], 2 if scene.startswith("opponent") else 1)
            self.assertEqual(row["eventSubject"], 32)
            self.assertEqual(row["dispatchCount"], 1)
            if scene == "in_hand":
                self.assertEqual(row["before"]["zone"], "hand")
            if scene == "frontline":
                self.assertEqual(row["before"]["zone"], "front")
            self.assertFalse(row["eligible"])


def pool_selection():
    source = selection(deck=True)
    source["definition"]["waitForHandTarget"] = False
    source["steps"][0]["args"][1] = {"bool": False}
    names = ("card_unit_example_a", "card_unit_example_b", "card_unit_example_c")
    values = [dict(var=f"v{i}", scope="local") for i in range(len(names))]
    steps = [dict(op="set", i=10 + i * 10, dst=f"v{i}", dst_scope="local",
                  src=dict(math="GetStaticCard", args=[dict(name=name)])) for i, name in enumerate(names)]
    steps.extend([dict(op="setArray", i=40, dst="cards", dst_scope="local", values=values),
                  dict(op="set", i=50, dst="markAsSeen", dst_scope="local", src={"bool": False}),
                  dict(op="set", i=60, dst="keepOrder", dst_scope="local", src={"bool": True}),
                  dict(op="return", i=70)])
    source.update(locals={"GetChooseSpawnCards": steps}, local_inputs={"GetChooseSpawnCards": []},
                  local_outputs={"GetChooseSpawnCards": ["cards", "markAsSeen", "keepOrder"]})
    return names, {"source": source, **{n: event_trial("OnEndOfTurn") for n in names}}


class SelectionTreeTests(unittest.TestCase):
    def test_implicit_ordered_offers_and_incomplete_pool(self):
        names, programs = pool_selection()
        self.assertEqual(fixed_pool(programs["source"]), names)
        args = dict(names=["source"], programs=programs)
        group, = probe_selection_tree(**args, dependencies=names)
        self.assertEqual([group], probe_selection_tree(**args, dependencies=names))
        self.assertTrue(group["treeComplete"])
        self.assertEqual(group["observedChoices"], 3)
        for index, path in enumerate(group["paths"]):
            self.assertEqual(path["answerPath"], [index])
            self.assertFalse(path["waitForHandTarget"])
            reply = path["replies"][0]
            self.assertEqual(tuple(r["name"] for r in reply["offers"]), names)
            self.assertEqual(reply["selected"]["name"], names[index])
            self.assertEqual(path["created"][0]["name"], names[index])
            self.assertIn(reply["createdId"], path["after"]["hands"][0])
        short, = probe_selection_tree(**args, dependencies=names[1:])
        self.assertFalse(short["treeComplete"])
        self.assertEqual(short["observedChoices"], 0)
        self.assertEqual(short["paths"][0]["missingDependencies"], [names[0]])
        programs["source"]["locals"]["GetChooseSpawnCards"][-2]["src"] = {"bool": False}
        self.assertIsNone(fixed_pool(programs["source"]))
        shuffled, = probe_selection_tree(**args, dependencies=names)
        self.assertFalse(shuffled["treeComplete"])
        self.assertEqual(shuffled["observedChoices"], 0)

    def test_two_real_prompts_and_exploration_caps(self):
        sample = selection()
        sample["steps"].insert(1, {**sample["steps"][0], "i": 15})
        args = dict(names=["multi"], programs={"multi": sample}, mode="selection")
        group, = probe_selection_tree(**args)
        self.assertTrue(group["treeComplete"])
        self.assertEqual(group["observedChoices"], 4)
        self.assertEqual({tuple(row["answerPath"]) for row in group["paths"]},
                         {(0, 0), (1, 0), (0, 1), (1, 1)})
        for row in group["paths"]:
            targets = [reply["selected"]["id"] for reply in row["replies"]]
            self.assertEqual(targets, [e["target"] for e in row["evidence"]])
            self.assertEqual(targets, [e["chosenId"] for e in row["selectionEvents"]])
        for limit in ({"max_depth": 1}, {"max_paths": 2}):
            blocked, = probe_selection_tree(**args, **limit)
            self.assertFalse(blocked["treeComplete"])
            self.assertTrue(blocked["treeLimited"])
            self.assertEqual(blocked["observedChoices"], 0)
        with self.assertRaises(ValueError):
            probe_selection_tree(**args, hand=["undeclared_card"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
