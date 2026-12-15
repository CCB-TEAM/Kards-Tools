"""Synthetic events, including real local KLink dispatch but no installed client."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, reveal_contexts
from kards_rules.reveal_contexts import declarations, evidence, _driver
from kards_rules.reveal_contexts.declarations import REVEAL, INTEL, SHUFFLE
from kards_rules.reveal_contexts.operations import Model
from kards_rules.reveal_contexts.state import State


def local(name):
    return dict(var=name, scope="local")


def instruction(i, op, **kw):
    return dict(i=i, bo=i, op=op, **kw)


def call(i, name, args, output=None, library=False):
    slots = []
    if output:
        slots.append(dict(param=len(args), slot=output))
        args = [*args, local(output)]
    row = instruction(i, "call", fn=name, args=args, outs=slots)
    if library:
        row["recv"] = dict(var="cardFunction", scope="instance")
    return row


def anonymous():
    data = dict(tested={}, models={}, programs={}, profiles={}, definitions=[], parents={}, failed={})
    for name, entry in (("reveal", REVEAL), ("intel", INTEL), ("shuffle", SHUFFLE), ("write", REVEAL)):
        uid = dict(var="cardID", scope="instance")
        side = dict(var="side", scope="instance")
        tags = [] if entry == REVEAL else [entry]
        if entry == REVEAL:
            steps = [call(10, "IsSideActive", [side], "ok")]
        else:
            subject = "intelCard" if entry == INTEL else "instigatorCard"
            source = dict(side, ctx=local("K2Node_Event_" + subject))
            steps = [call(10, "IsLocatedOnBoard", [], "onBoard"),
                     instruction(11, "jumpIfNot", cond=local("onBoard"), to=50),
                     instruction(12, "set", dst="ok", dst_scope="local",
                                 src=dict(math="EqualEqual_ByteByte", args=[source, side]))]
        steps.append(instruction(20, "jumpIfNot", cond=local("ok"), to=50))
        if name == "write":
            steps.extend([call(30, "JSON_SetBool", [dict(self=True), dict(str="flag"), dict(bool=True)], "done", True),
                          call(35, "PersistCustomFields", [uid, dict(bool=False)], library=True)])
        else:
            steps.append(call(30, "ChangeAttack", [dict(self=True), uid, dict(int=1), dict(int=1), dict(bool=False)],
                              "done", True))
        steps.append(instruction(50, "return"))
        code = dict(asset=name, entrypoints={entry: 10}, steps=steps)
        profile = dict(id=name, stats=dict(kind="infantry", faction="Japan", card_set="Basic", rarity="Common",
                       attack=2, defense=5, operation_cost=1, range=1, cost=3), keywords=["Covert"] if not tags else [],
                       observers=tags, suppression=[], heavy_armor=0, effect_type=0, cipher=0, target_tax=0,
                       innate_abilities={}, select_target=False, wait_for_hand_target=False, choice_targets=[])
        data["definitions"].append(profile)
        data["profiles"][name] = profile
        data["programs"][name] = code
        proofs = [] if name == "write" else [dict(fn="ChangeAttack", index=30)]
        data["models"][name] = dict(profile=profile, code=code, proofs=proofs, integers={}, tags=tags, literals=[])
        data["tested"][name] = dict(event=entry, entry=10, flags=[], required=[], scope=dict(functions=[]),
                                    unbound_subscriptions=[])
    return data


class LedgerTests(unittest.TestCase):
    def test_invisible_marker_or_persistence_alone_is_not_an_effect(self):
        self.assertEqual(evidence._classify([], {}, {}, [dict(fn="PersistCustomFields")]), (False, False))
        row = {"cards": [dict(id=31, fields={})]}
        after = deepcopy(row)
        after["cards"][0]["fields"]["f"] = dict(type=4, value="1")
        delta = [dict(id=31, values=dict(fields=[{}, after["cards"][0]["fields"]]))]
        write = dict(fn="JSON_SetBool", inputs=[dict(id=31), "f", True])
        persist = dict(fn="PersistCustomFields", inputs=[31, False])
        self.assertEqual(evidence._classify(delta, after, row, [write, persist]), (False, True))
        for later, muted, calls in ((row, row, [write, persist]), (after, after, [write, persist]),
                                   (after, row, [persist, write]), (after, row, [persist])):
            with self.assertRaises(ValueError):
                evidence._classify(delta, later, muted, calls)

    def test_raw_intel_counter_without_a_result_is_not_zero(self):
        data = anonymous()
        scene = next(s for s in declarations.scenes(data) if s["name"] == "intel")
        model = Model(data, scene, 59, "native")
        code = data["programs"]["intel"]
        code.update(locals={"count": [instruction(1, "set", dst="out", dst_scope="local", src=local("n")),
                                      instruction(2, "return")]}, local_outputs={"count": ["out"]})
        data["models"]["intel"]["integers"]["count"] = ["n"]
        with self.assertRaisesRegex(ValueError, "local_output_missing"):
            model.program(31, "count", {})

    def test_random_order_and_operating_side(self):
        data = anonymous()
        for s in declarations.scenes(data):
            if s["name"] != "shuffle" or s["case"] != "support":
                continue
            m = State(data["profiles"], s, 27198077)
            self.assertEqual(m.shuffle([6, 7, 8], "deck"), [7, 8, 6])
            self.assertEqual((m.data["cursor"], m.data["seed"]), (3, 1258735998))
            self.assertEqual(m.cards[2]["owner"], s["owner"])
            self.assertEqual(m.cards[42]["owner"], 3-s["owner"])

    def test_only_registered_unknowns_reached_by_an_outer_action_are_blocked(self):
        desc = dict(unbound_subscriptions=["OnBeforeOtherCardPlayedFromHand", "OnOtherCardRevealed"])
        self.assertEqual(evidence._missing(dict(parent=None, case="support"), desc), [])
        self.assertEqual(evidence._missing(dict(parent="issuer", case="play"), desc),
                         ["OnBeforeOtherCardPlayedFromHand"])
        self.assertEqual(evidence._missing(dict(parent=None, case="other"), desc), ["OnOtherCardRevealed"])


@unittest.skipUnless(shutil.which("dotnet") and (alignment.HOME / "KLink.Bot").is_dir(),
                     "requires .NET and the independent offline build")
class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = anonymous()
        cls.seed = 27198077
        cls.scenes = list(declarations.scenes(cls.data))
        cls.rows = []
        for mode in (*reveal_contexts.MODES, *reveal_contexts.VARIANTS):
            scenes = cls.scenes if mode != "native" else [s for case in cls.scenes for s in (case, dict(case, muted=True))]
            out, _ = _driver.invoke(alignment.HOME, cls.seed, cls.data["programs"], cls.data["definitions"], scenes,
                                    mode=mode)
            cls.rows.append(out["cases"])

    def inputs(self, i):
        a, b, *variants = self.rows
        return [self.data, self.scenes[i], [a[2*i], b[2*i]], [a[2*i+1], b[2*i+1]],
                [v[i] for v in variants], self.seed]

    def test_three_operations_are_actually_dispatched_and_can_be_disabled(self):
        for name in self.data["tested"]:
            group = reveal_contexts._group(name, {}, self.data)
            for i, s in enumerate(self.scenes):
                if s["name"] != name:
                    continue
                sample = evidence.assess(*self.inputs(i))
                self.assertEqual(sample["issues"], [], (s, sample["issues"]))
                group["samples"].append(sample)
            evidence.pair(group)
            self.assertTrue(group["accepted"], name)
            self.assertEqual(group["counterOnly"], name == "write")
            for r in group["samples"]:
                self.assertFalse(r["eligible"])
                if r["scene"]["case"] in ("hand", "hostile", "other", "empty", "suppressed"):
                    self.assertTrue(r["negative_verified"])
                    self.assertFalse(r["accepted"])
                if r["accepted"]:
                    self.assertTrue(r["target"]["reached"])
                    self.assertEqual(r["grade"], "yellow")
                    self.assertNotEqual(r["active"]["after_sha256"], r["control"]["after_sha256"])

    def test_stable_but_wrong_arguments_or_state_are_detected(self):
        idx = next(i for i, s in enumerate(self.scenes) if s["name"] == "intel" and s["case"] == "support")
        for mutate in (lambda r: r["calls"][-1].update(receiver=42),
                       lambda r: r["events"][0].update(actor=31),
                       lambda r: r["before"]["cards"][0].update(seen=True),
                       lambda r: r["after"].update(cursor=0),
                       lambda r: r["after"]["cards"][-1].update(cost=4),
                       lambda r: r["stores"][0].update(value=1),
                       lambda r: r["trace"][0].update(pc=999)):
            args = deepcopy(self.inputs(idx))
            for original in args[2]:
                mutate(original)
            sample = evidence.assess(*args)
            self.assertTrue(sample["issues"])
            self.assertFalse(sample["checked"])
        args = deepcopy(self.inputs(idx))
        args[4][2]["after"]["kredits"][0] = 2
        self.assertIn("unstable_observation", evidence.assess(*args)["issues"])

    def test_a_missing_mirror_or_failed_negative_cannot_pass(self):
        samples = [evidence.assess(*self.inputs(i)) for i, s in enumerate(self.scenes) if s["name"] == "reveal"]
        for missing, owner in (("support", 2), ("other", 1)):
            group = reveal_contexts._group("reveal", {}, self.data)
            group["samples"] = [deepcopy(s) for s in samples if (s["scene"]["case"], s["scene"]["owner"]) !=
                                (missing, owner)]
            evidence.pair(group)
            self.assertFalse(any(s["accepted"] for s in group["samples"] if s["scene"]["case"] == "support"))


if __name__ == "__main__":
    unittest.main()
