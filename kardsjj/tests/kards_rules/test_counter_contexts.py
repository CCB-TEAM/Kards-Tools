"""Anonymous current-shape programs on the pinned, isolated .NET KLink engine."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, counter_contexts as probe
from kards_rules.counter_contexts import declarations as d, _driver, evidence
from kards_rules.counter_contexts.replay import Model


def local(name):
    return dict(var=name, scope="local")


def instance(name):
    return dict(var=name, scope="instance")


def step(i, op, **values):
    return dict(op=op, i=i, bo=i, **values)


def call(i, fn, args, outs, receiver=None):
    operands = [dict(slot=args[j]["var"], param=j) for j in outs]
    c = step(i, "call", fn=fn, args=args, outs=operands)
    if receiver is not None:
        c["recv"] = receiver
    return c


def draw(i, count=1):
    return call(i, d.DRAW, [instance("cardID"), instance("side"), dict(int=count), dict(bool=False),
                            dict(bool=False), dict(local("cards"), element_type="Int"),
                            dict(float=0.4000000059604645)], [5], instance("cardFunction"))


def anonymous():
    data = dict(tested={}, models={}, programs={}, profiles={}, definitions=[], parents={}, failed={})

    def register(name, p, tags, kind="infantry", words=(), proofs=()):
        unit = kind == "infantry"
        profile = dict(id=name, stats=dict(kind=kind, faction="Britain", card_set="Basic", rarity="Common",
                       attack=2 if unit else 0, defense=4 if unit else 0, operation_cost=int(unit),
                       range=int(unit), cost=3), keywords=list(words), observers=tags, suppression=[],
                       heavy_armor=0, effect_type=0, cipher=0, target_tax=0, innate_abilities={},
                       select_target=False, wait_for_hand_target=False, choice_targets=[])
        data["definitions"].append(profile)
        data["profiles"][name] = profile
        data["programs"][name] = p
        data["models"][name] = dict(profile=profile, code=p, proofs=list(proofs), integers={}, tags=tags,
                                    exceptions=[], literals=[])

    for name, entry in (("reader", d.COUNTER), ("echo", d.DEATH), ("repeat", d.DEPLOY)):
        inputs, outputs = d.HEADERS[entry]
        steps = [call(0, "IsLocatedOnBoard", [local("board")], [0]),
                 step(1, "jumpIfNot", cond=local("board"), to=9)]
        if entry == d.COUNTER:
            steps += [call(2, "GetOppositeSide", [local("other")], [0]),
                      call(3, "IsSideActive", [local("other"), local("active")], [1]),
                      step(4, "jumpIfNot", cond=local("active"), to=9), draw(5),
                      step(9, "set", dst="qqq", dst_scope="local", src=dict(bool=False))]
        else:
            side = dict(instance("side"), ctx=local("cardTriggered"))
            steps += [step(2, "set", dst="same", dst_scope="local",
                           src=dict(math="EqualEqual_ByteByte", args=[side, instance("side")])),
                      step(3, "jumpIfNot", cond=local("same"), to=9),
                      step(4, "set", dst="TriggerMultiple", dst_scope="local", src=dict(int=1)),
                      step(5, "jump", to=10),
                      step(9, "set", dst="TriggerMultiple", dst_scope="local", src=dict(int=0))]
        steps.append(step(10, "return"))
        p = dict(asset=name, entrypoints={}, steps=[], locals={entry: steps}, local_inputs={entry: inputs},
                 local_outputs={entry: outputs})
        register(name, p, [entry])
        data["tested"][name] = d._bind(entry, data["models"][name], None, {}, {"local_events": {entry: 0}})
        if entry == d.COUNTER:
            data["tested"][name]["natural"] = True

    for ev, label, keyword in ((d.DEATH, "self_lost", "Destruction"), (d.DEPLOY, "self_play", "Deployment")):
        steps = [call(10, "GetLocationCardBySide", [local("hq"), local("id"), instance("side")],
                      [0, 1], instance("cardFunction")),
                 call(11, "DamageCard", [local("hq"), dict(int=1), instance("cardID"), *[dict(bool=False)]*3,
                                         local("destroyed")], [6], instance("cardFunction")),
                 step(12, "return")]
        register(label, dict(asset=label, entrypoints={d.ACTOR[ev]: 10}, steps=steps), [], words=[keyword])
        data["parents"][ev] = dict(name=label, amount=1)

    card = local("K2Node_Event_cardPlayed")
    steps = [call(10, "IsOrder", [local("order")], [0], card),
             call(11, "ShouldGotchaTrigger", [card, local("ready")], [1]),
             step(12, "jumpIfNot", cond=local("ready"), to=18),
             call(13, "GotchaTriggered", [dict(self=True), dict(instance("cardID"), ctx=card),
                                          dict(bool=True), dict(bool=False), local("done")],
                  [4], instance("cardFunction")),
             draw(14), step(18, "return")]
    register("interceptor", dict(asset="interceptor", entrypoints={d.ORDER_PLAY: 10}, steps=steps),
             [d.ORDER_PLAY], kind="countermeasure", proofs=[dict(fn="GotchaTriggered", index=13)])
    register("normal_draw", dict(asset="normal_draw", entrypoints={d.PLAY: 10},
                                  steps=[draw(10, 2), step(11, "return")]), [], kind="order")
    data["parents"][d.COUNTER] = dict(countermeasure=dict(name="interceptor", cost=3),
                                      order=dict(name="normal_draw", cost=3))
    return data


class LocalTests(unittest.TestCase):
    def test_declaration_refuses_missing_or_mismatched_inputs(self):
        for mutation in ("signature", "subscription", "address"):
            data = anonymous()
            m = data["models"]["reader"]
            row = dict(local_events={d.COUNTER: 0})
            if mutation == "signature":
                m["code"]["local_inputs"][d.COUNTER] = []
            elif mutation == "subscription":
                m["tags"] = []
            else:
                row["local_events"][d.COUNTER] = 2
            with self.assertRaises(ValueError):
                d._bind(d.COUNTER, m, None, {}, row)

    def test_unknown_receiver_or_multiplicity_is_not_guessed(self):
        data = anonymous()
        scene = next(s for s in d.scenes(data) if s["name"] == "echo")
        steps = data["programs"]["echo"]["locals"][d.DEATH]
        steps[4]["src"] = dict(int=2)
        with self.assertRaisesRegex(ValueError, "unknown_multiplicity"):
            Model(data, scene, 0, "native").parent_action()
        steps[0]["recv"] = local("cardTriggered")
        with self.assertRaisesRegex(ValueError, "unexpected_receiver"):
            Model(data, scene, 0, "native").parent_action()


@unittest.skipUnless(shutil.which("dotnet") and (alignment.HOME / "KLink.Bot").is_dir(),
                     "requires .NET and the independent offline build")
class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = anonymous()
        cls.seed = 27198077
        cls.scenes = list(d.scenes(cls.data))
        cls.rows = []
        for mode in (*probe.MODES, *probe.VARIANTS):
            scenes = cls.scenes if mode != "native" else [s for case in cls.scenes for s in (case, dict(case, muted=True))]
            out, _ = _driver.invoke(alignment.HOME, cls.seed, cls.data["programs"], cls.data["definitions"], scenes,
                                    mode=mode)
            cls.rows.append(out["cases"])
        cls.groups = {name: probe._group(name, {}, cls.data) for name in cls.data["tested"]}
        for s in cls.scenes:
            args = cls.inputs(s["name"], s["case"], s["owner"])
            cls.groups[s["name"]]["samples"].append(evidence.assess(*args))
        for group in cls.groups.values():
            evidence.pair(group)

    @classmethod
    def inputs(cls, name, case, side=1):
        i = next(i for i, s in enumerate(cls.scenes) if (s["name"], s["case"], s["owner"]) == (name, case, side))
        a, b, *variants = cls.rows
        return [cls.data, cls.scenes[i], [a[2*i], b[2*i]], [a[2*i+1], b[2*i+1]], [v[i] for v in variants], cls.seed]

    def sample(self, name, case):
        return next(r for r in self.groups[name]["samples"] if r["scene"]["case"] == case)

    def test_every_scene_and_local_delivery_reproduced(self):
        for group in self.groups.values():
            self.assertTrue(group["accepted"])
            for s in group["samples"]:
                self.assertEqual(s["issues"], [], s["scene"])
                self.assertTrue(s["experiment"]["matched"])
                self.assertNotEqual(s["accepted"], s["negative_verified"])
                self.assertFalse(s["eligible"] or s["effect_verified"] or s["live_verified"])
                if s["accepted"]:
                    self.assertTrue(s["target"]["reached"])
                    self.assertEqual(s["grade"], "yellow")
                    self.assertNotEqual(s["active"]["after_sha256"], s["control"]["after_sha256"])

    def test_multiplier_consumed_once_and_second_death_is_broadcast(self):
        for name, times in (("echo", 2), ("repeat", 1)):
            row = self.sample(name, "support")
            self.assertTrue(row["accepted"])
            self.assertEqual(row["settlement"]["resolutions"], 2)
            self.assertEqual(row["settlement"]["hq"][1], [18, 20])
            self.assertEqual(row["settlement"]["muted_hq"], [19, 20])
            self.assertEqual([w["outputs"]["TriggerMultiple"] for w in row["target"]["deliveries"]], [1]*times)
            self.assertEqual(self.sample(name, "hostile")["settlement"]["resolutions"], 1)
            self.assertTrue(self.sample(name, "hand")["negative_verified"])
            self.assertFalse(self.sample(name, "suppressed")["target"]["reached"])
        self.assertEqual(self.sample("repeat", "support")["settlement"]["paid"], 3)
        self.assertEqual(self.sample("echo", "support")["settlement"]["destroyed"], [51])

    def test_real_activation_cancel_refund_and_exact_draw_order(self):
        enabled = self.sample("reader", "play")
        disabled = self.sample("reader", "play_unarmed")
        self.assertTrue(enabled["accepted"])
        self.assertTrue(disabled["negative_verified"])
        active, inactive = (x["settlement"]["activation"] for x in (enabled, disabled))
        self.assertTrue(active["intercepted"])
        self.assertFalse(inactive["intercepted"])
        self.assertEqual(active["credits"], [12, 9])
        self.assertEqual(inactive["credits"], [12, 9, 12])
        self.assertEqual(active["draws"], [dict(source=31, ids=[6]), dict(source=1051, ids=[7])])
        self.assertEqual(active["control_draws"], [dict(source=1051, ids=[6])])
        self.assertEqual(inactive["draws"], [dict(source=51, ids=[46, 47])])
        self.assertEqual(enabled["settlement"]["changes"][0]["id"], 7)

    def test_both_copies_can_be_identically_wrong_and_still_rejected(self):
        for case, mutate in (
                ("echo", lambda r: r["events"][1]["outputs"].update(TriggerMultiple=0)),
                ("echo", lambda r: r["events"][1]["inputs"].update(SelfAlsoDestroyed=True)),
                ("echo", lambda r: r["events"][-1].update(controller=2)),
                ("echo", lambda r: r["events"].pop()),
                ("repeat", lambda r: r["after"]["kredits"].__setitem__(0, 6)),
                ("reader", lambda r: r["setup"][0].update(played=False)),
                ("reader", lambda r: r["calls"][0].update(receiver=31)),
                ("reader", lambda r: r["calls"][-1].update(result=[6])),
                ("reader", lambda r: r["after"].update(stop=False)),
                ("reader", lambda r: r["after"]["cards"][-1].update(gotcha=1))):
            args = deepcopy(self.inputs(case, "play" if case == "reader" else "support"))
            for r in args[2]:
                mutate(r)
            receipt = evidence.assess(*args)
            self.assertTrue(receipt["issues"])
            self.assertFalse(receipt["checked"] or receipt["accepted"])

    def test_mirrored_and_paired_negatives_are_mandatory(self):
        for missing in ("play", "play_unarmed", "play_suppressed", "play_hand"):
            group = deepcopy(self.groups["reader"])
            group["samples"] = [s for s in group["samples"] if
                                (s["scene"]["case"], s["scene"]["owner"]) != (missing, 2)]
            evidence.pair(group)
            self.assertFalse(any(s["accepted"] for s in group["samples"] if s["scene"]["case"] == "play"))

    def test_repeated_output_perturbation_must_be_stable(self):
        args = deepcopy(self.inputs("reader", "play"))
        args[4][-1]["after"].update(cursor=5)
        self.assertIn("unstable_observation", evidence.assess(*args)["issues"])


if __name__ == "__main__":
    unittest.main()
