"""Anonymous programs exercise the real host's query contracts, without a client."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import passive_events as passive
from kards_rules.passive_events import PLAY, HAND, DAMAGE, FORMALS, _driver, shape, predict
from kards_rules.passive_events.predict import LIB
from kards_rules.storage import digest


NAME = "card_event_test_condition"
ASSET = "kards/Content/fixture/" + NAME + ".uasset"


def _var(name):
    return dict(scope="local", var=name)


def _step(i, op, **args):
    return dict(i=i, bo=i, op=op, **args)


def _call(i, fn, recv, args, slots):
    positions = [dict(param=j, slot=name) for j, name in enumerate(slots, len(args))]
    return _step(i, "call", fn=fn, recv=recv, args=args + list(map(_var, slots)), outs=positions)


def _set(i, key, value):
    return _step(i, "set", dst=key, dst_scope="local", src=value)


def _program():
    candidate = "CallFunc_GetTargetedCard_card"
    target = _var(candidate)
    play = [
        _call(0, "GetTargetedCard", LIB, [{"self": True}], ["found", candidate]),
        _step(1, "jumpIfNot", cond=_var("found"), to=7),
        _call(2, "IsUnit", target, [], ["unit"]),
        _step(3, "jumpIfNot", cond=_var("unit"), to=7),
        dict(_set(4, "targetOverride", target), dst_scope="instance"),
        _set(5, "canIt", {"bool": True}), _step(6, "jump", to=8),
        _set(7, "canIt", {"bool": False}),
        _set(8, "reason", {"str": ""}), _set(9, "reasonParam1", {"str": ""}),
        _set(10, "reasonParam2", {"str": ""}), _set(11, "targetedCard", target), _step(12, "return"),
    ]
    hand = [
        _call(0, "getTotalKreditCost", _var("targetedCard"), [], ["value"]),
        _set(1, "isIt", {"math": "LessEqual_IntInt", "args": [_var("value"), {"int": 3}]}),
        _set(2, "reason", {"str": ""}), _step(3, "return"),
    ]
    damage = [_set(0, "damage", {"int": 4}), _step(1, "return")]
    return dict(asset=ASSET, definition=dict(type="order", faction="Britain"),
                locals={PLAY: play, HAND: hand, DAMAGE: damage},
                local_inputs={q: list(ins) for q, (ins, _) in FORMALS.items()},
                local_outputs={q: list(outs) for q, (_, outs) in FORMALS.items()})


def _row(program):
    static = dict(id=NAME, sha256=digest(NAME), status="matched", steam_build="27198077",
                  has_local_functions=True, select_target=True, reference_pinned=True,
                  stats=dict(kind="order", faction="Britain", cost=2, attack=0, defense=0, rarity="Common"))
    return dict(id=NAME, asset=ASSET, grade="red", static=static, parent_verified=True,
                category="active", official_status="matched", sha256=digest(NAME), compiled=True,
                program_sha256=digest(program), inferred_defaults=False)


def _samples(p, query):
    face = passive.source(_row(p), p)
    steps = shape(p, query)
    profiles, controls, receipts = {}, [], []
    for n, (variant, scene) in enumerate(passive.generate(face, query, steps, profiles)):
        expected = predict(scene, profiles, steps)
        controls.append((n, variant, expected))
        receipts.append(dict(deepcopy(expected), seed=12, consumed_count=0, pending=False, actions=0,
                             faults=0, diagnostics={}, unimplemented_calls={}, unsupported_ops={},
                             variant_fallbacks={}, programs_executed=1, handled=True, scripted=False, unchanged=True))
    return steps, controls, receipts


@unittest.skipUnless(shutil.which("dotnet") and (passive.HOME / "KLink.Bot").is_dir(), "offline kernel required")
class RealHostTests(unittest.TestCase):
    def test_real_queries_and_raw_vs_total_cost(self):
        p = _program()
        baseline = passive.run({NAME: p}, [_row(p)], seed=12)
        self.assertEqual(baseline["summary"]["by_status"], {"conditional": 2, "explicit_constant": 1}, baseline)
        self.assertEqual(baseline["summary"]["whole_cards_verified"], 0)
        seen = baseline["results"][NAME]
        self.assertTrue(seen[PLAY]["host_restored_override"])
        self.assertEqual(seen[PLAY]["outputs"], [False, True])
        self.assertEqual(seen[HAND]["costs"]["getTotalKreditCost"]["actual"], 99)
        self.assertTrue(all(not r["effect_verified"] and not r["live_verified"] for r in seen.values()))
        p["locals"][HAND][0]["fn"] = "getAndDecryptKredit"
        p["locals"][DAMAGE] = [
            _call(0, "JSON_GetInt", LIB, [{"self": True}, {"str": "fixture_count"}], ["n", "found"]),
            _set(1, "damage", _var("n")), _step(2, "return")]
        seen = passive.run({NAME: p}, [_row(p)], seed=12)["results"][NAME]
        self.assertEqual(seen[HAND]["costs"]["getAndDecryptKredit"]["actual"], 103)
        self.assertEqual(seen[DAMAGE]["outputs"], [0, 1, 4])
        self.assertEqual(seen[DAMAGE]["status"], "conditional")

    def test_missing_method_host_fallback_is_never_verification(self):
        p = _program()
        face = passive.source(_row(p), p)
        profiles, cases, predictions = {}, [], []
        for q in FORMALS:
            steps = shape(p, q)
            _, scene = next(passive.generate(face, q, steps, profiles))
            cases.append(scene)
            predictions.append(predict(scene, profiles, steps))
        runs, _ = _driver.invoke(passive.HOME, 12, {NAME: {"locals": {}}}, list(profiles.values()), cases)
        self.assertIs(runs[0][0]["result"]["can"], True)
        self.assertIs(runs[0][1]["result"], True)
        self.assertEqual(runs[0][2]["result"], 0)
        for a, b, expected in zip(*runs, predictions, strict=True):
            self.assertEqual(a["programs_executed"], 0)
            with self.assertRaises(ValueError):
                passive._check(a, b, expected, 12)


class EvidenceTests(unittest.TestCase):
    def test_plan_provenance_and_identity(self):
        p = _program()
        row = _row(p)
        self.assertEqual(passive.plan([row], {NAME: p}), {NAME: [PLAY, HAND, DAMAGE]})
        for bad in (dict(grade="blue"), dict(category="unknown"), dict(official_status="unknown"),
                    dict(compiled=False), dict(parent_verified=False)):
            self.assertEqual(passive.plan([dict(row, **bad)], {NAME: p}), {})
        with self.assertRaises(ValueError):
            passive.plan([row, row], {NAME: p})
        with patch.object(_driver, "invoke", side_effect=AssertionError):
            for bad in (dict(program_sha256=digest("changed")), dict(asset="x"),
                        dict(static=dict(row["static"], steam_build="old")),
                        dict(static=dict(row["static"], reference_pinned=False))):
                out = passive.run({NAME: p}, [dict(row, **bad)])
                self.assertEqual(out["summary"]["by_status"], {"blocked": 3})

    def test_unchecked_calls_cycles_instance_writes_and_implicit_outputs(self):
        for op in (_call(2, "IsExile", _var("x"), [], ["out"]), _call(2, "WhichChooseOne", LIB, [], ["choice"]),
                   dict(_set(2, "count", {"int": 1}), dst_scope="instance"), _step(2, "jump", to=1),
                   _step(2, "unknown")):
            p = _program()
            p["locals"][PLAY][2] = op
            with self.assertRaises(ValueError):
                shape(p, PLAY)
        p = _program()
        p["locals"][HAND][0]["outs"][0]["param"] = 1
        with self.assertRaisesRegex(ValueError, "bad_output_slots"):
            shape(p, HAND)
        p = _program()
        p["locals"][DAMAGE] = [_step(0, "return")]
        with self.assertRaisesRegex(ValueError, "implicit_output"):
            _samples(p, DAMAGE)

    def test_no_signal_and_unused_cost(self):
        p = _program()
        p["locals"][DAMAGE][0]["src"] = {"int": 0}
        steps, checks, receipts = _samples(p, DAMAGE)
        out = passive._evidence(steps, DAMAGE, checks, [receipts, receipts], 12)
        self.assertFalse(out["query_verified"])
        self.assertEqual(out["status"], "no_signal")
        p["locals"][HAND][1]["src"] = {"bool": True}
        steps, checks, receipts = _samples(p, HAND)
        with self.assertRaisesRegex(ValueError, "cost_did_not_control_result"):
            passive._evidence(steps, HAND, checks, [receipts, receipts], 12)

    def test_same_totals_cannot_hide_wrong_trace_values_or_side_effects(self):
        steps, checks, receipts = _samples(_program(), HAND)
        _, _, expected = checks[0]
        first = receipts[0]
        self.assertIs(first["result"], True)
        for bad in (dict(result=1), dict(trace=first["trace"][1:]), dict(returns=[]), dict(writes=[]),
                    dict(unchanged=False), dict(unsupported_ops={"unverified": 1}), dict(handled=False),
                    dict(seed=7), dict(programs_executed=2), dict(scripted=True), dict(before={})):
            row = dict(first, **bad)
            with self.assertRaises(ValueError, msg=bad):
                passive._check(row, row, expected, 12)
        copy = deepcopy(receipts)
        copy[-1]["writes"][0]["value"] = 103
        with self.assertRaisesRegex(ValueError, "replay_changed"):
            passive._evidence(steps, HAND, checks, [receipts, copy], 12)
        mismatch = passive._evidence(steps, HAND, checks, [copy, copy], 12)
        self.assertFalse(mismatch["query_verified"])
        self.assertEqual(mismatch["reason"], "mismatch:writes")
        self.assertEqual(mismatch["counterexample"]["inputs"]["cost"], 103)


if __name__ == "__main__":
    unittest.main()
