"""Fresh anonymous programs and states. Does not read a client installation or report."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, draw_contexts as probe
from kards_rules.draw_contexts import _driver, declarations as d, evidence
from kards_rules.draw_contexts.operations import Model


def local(name):
    return dict(var=name, scope="local")


def field(name):
    return dict(var=name, scope="instance")


def step(i, op, **args):
    return dict(i=i, bo=i, op=op, **args)


def call(i, fn, args, at, receiver=None):
    x = step(i, "call", fn=fn, args=args, outs=[dict(slot=args[at]["var"], param=at)])
    if receiver:
        x["recv"] = receiver
    return x


def register(data, key, p, tags=(), *, kind="infantry", exile=None, proofs=()):
    profile = dict(id=key, stats=dict(kind=kind, faction="Poland", card_set="Basic", rarity="Common",
                   attack=2 if kind == "infantry" else 0, defense=4 if kind == "infantry" else 0,
                   operation_cost=int(kind=="infantry"), range=int(kind=="infantry"), cost=3),
                   keywords=[], observers=list(tags), suppression=[], heavy_armor=0, effect_type=0,
                   cipher=0, target_tax=0, innate_abilities={}, select_target=False, wait_for_hand_target=False,
                   choice_targets=[], custom_name_indices={})
    if exile:
        profile.update(exile_code=2, exile_faction=exile)
    data["profiles"][key] = profile
    data["categories"][key] = "active"
    data["definitions"].append(profile)
    data["models"][key] = dict(profile=profile, code=p, tags=list(tags), exceptions=[], integers={}, literals=[],
                               proofs=list(proofs))
    if p:
        data["programs"][key] = p


def anonymous():
    data = dict(tested={}, models={}, programs={}, profiles={}, definitions=[], parents={}, categories={}, failed={},
                exile=dict(status="matched", hosts={"card_incoming": "Britain"}))
    register(data, "card_incoming", None, kind="order", exile="Britain")
    register(data, "card_alternative", None, kind="order")
    register(data, "card_ordinary", None)
    lib, uid, side = field("cardFunction"), field("cardID"), field("side")
    child = local("target")
    for name, predicate in (("observer", False), ("exile_reader", True)):
        labels, steps, proofs = {}, [], []
        for i, (event, var) in enumerate(((d.DRAW, "drawnCardID"), (d.SPAWN, "spawnedCardID"))):
            start = 10+100*i
            labels[event] = start
            steps.extend([call(start, "IsLocatedOnBoard", [local("board")], 0),
                          step(start+1, "jumpIfNot", cond=local("board"), to=start+9),
                          call(start+2, "GetCardFromID", [local("K2Node_Event_" + var), child], 1, lib),
                          step(start+3, "set", dst="same", dst_scope="local",
                               src=dict(math="EqualEqual_ByteByte", args=[dict(side, ctx=child), side])),
                          step(start+4, "jumpIfNot", cond=local("same"), to=start+9)])
            if predicate:
                steps.extend([call(start+5, "IsExile", [local("foreign")], 0, child),
                              step(start+6, "jumpIfNot", cond=local("foreign"), to=start+9)])
            steps += [call(start+7, d.COST, [child, uid, dict(int=-1), dict(int=0), dict(bool=False), local("unused")],
                           5, lib), step(start+9, "return")]
            proofs.append(dict(fn=d.COST, index=start+7))
        register(data, name, dict(asset=name, steps=steps, entrypoints=labels), labels, proofs=proofs)
    body = [call(0, "IsLocatedInHand", [local("hand")], 0),
            step(1, "jumpIfNot", cond=local("hand"), to=9),
            call(2, "GetCardFromID", [local("discarderID"), child], 1, lib),
            step(3, "set", dst="hostile", dst_scope="local",
                 src=dict(math="NotEqual_ByteByte", args=[side, dict(side, ctx=child)])),
            step(4, "jumpIfNot", cond=local("hostile"), to=9),
            call(5, "PlayCardDirectlyFromHand", [dict(self=True), dict(bool=False), local("discarderID"),
                                                local("done"), dict(int=-1)], 3, lib),
            step(6, "set", dst="cancelDiscard", dst_scope="local", src=dict(bool=True)),
            step(7, "return"), step(9, "set", dst="cancelDiscard", dst_scope="local", src=dict(bool=False)),
            step(10, "return")]
    register(data, "escape", dict(asset="escape", entrypoints={}, steps=[], locals={d.ATTEMPT: body},
                                  local_inputs={d.ATTEMPT: ["discarderID"]},
                                  local_outputs={d.ATTEMPT: ["cancelDiscard"]}))
    children = ["card_ordinary", "card_alternative"]
    statements = [call(i, d.SPAWN_FN, [side, dict(name=n), uid, dict(bool=True), dict(bool=False),
                  dict(bool=False), dict(str=""), local("Temp_text_Variable"), dict(int=0), local("made"+str(i))],
                  9, lib) for i, n in enumerate(children, 10)]
    register(data, "carrier", dict(asset="carrier", entrypoints={d.PLAY: 10}, steps=statements+[step(12, "return")]),
             kind="order")
    data["parents"][d.SPAWN] = dict(name="carrier", children=children)
    chosen = dict(unit="card_ordinary", order="card_alternative", exile=("card_incoming", "card_alternative"))
    for name in ("observer", "exile_reader", "escape"):
        entries = {}
        for k in ([d.ATTEMPT] if name == "escape" else [d.DRAW, d.SPAWN]):
            entries[k] = d._bind(k, data["models"][name], dict(id=name, local_events={k: 0}),
                                 data["models"].__getitem__, chosen, data["parents"])
        data["tested"][name] = dict(next(iter(entries.values())), events=entries)
    return data


class LocalTests(unittest.TestCase):
    def test_unconfirmed_exile_does_not_enable_by_faction(self):
        data = anonymous()
        row = data["models"]["exile_reader"]
        with self.assertRaisesRegex(ValueError, "legacy_exile_stub"):
            d._bind(d.DRAW, row, {}, data["models"].__getitem__, {"exile": None}, data["parents"])

    def test_unknown_implicit_or_library_receivers_fail(self):
        data = anonymous()
        scene = next(s for s in d.scenes(data) if s["name"] == "observer" and s["event"] == d.DRAW)
        data["programs"]["observer"]["steps"][2]["recv"] = local("unknown")
        with self.assertRaisesRegex(ValueError, "wrong_library"):
            Model(data, scene, 0, "native").parent_action()

    def test_assumptions_do_not_enable_missing_subscriptions(self):
        data = anonymous()
        data["models"]["observer"]["tags"] = []
        with self.assertRaisesRegex(ValueError, "unconfirmed_subscription"):
            d._bind(d.DRAW, data["models"]["observer"], {}, data["models"].__getitem__, {}, {})


@unittest.skipUnless(shutil.which("dotnet") and (alignment.HOME / "KLink.Bot").is_dir(),
                     "requires .NET and the independent offline build")
class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = anonymous()
        cls.seed = 27198077
        cls.rows = {}
        cls.groups = {name: probe._group(name, {}, cls.data) for name in cls.data["tested"]}
        all_scenes = list(d.scenes(cls.data))
        for exile in (False, True):
            subset = [s for s in all_scenes if cls.data["tested"][s["name"]]["exile"] == exile]
            arms = [s for case in subset for s in (case, dict(case, muted=True))]

            def run(mode, block):
                out, _ = _driver.invoke(alignment.HOME, cls.seed, cls.data["programs"], cls.data["definitions"],
                                        block, mode=mode)
                return out["cases"]

            native = [run(mode, arms) for mode in probe.MODES]
            current = [run("current", arms) for _ in probe.MODES] if exile else native
            variants = [run(mode, subset) for mode in probe.VARIANTS]
            for i, s in enumerate(subset):
                legacy = ([b[2*i] for b in native], [b[2*i+1] for b in native]) if exile else None
                args = [cls.data, s, [b[2*i] for b in current], [b[2*i+1] for b in current],
                        [b[i] for b in variants], cls.seed, legacy]
                cls.rows[s["name"], s["event"], s["case"], s["owner"]] = args
                cls.groups[s["name"]]["samples"].append(evidence.assess(*args))
        for group in cls.groups.values():
            evidence.pair(group)

    def sample(self, name, entry, case):
        return next(r for r in self.groups[name]["samples"] if
                    (r["scene"]["event"], r["scene"]["case"], r["scene"]["owner"]) == (entry, case, 1))

    def test_no_effect_without_an_independently_repeated_receipt(self):
        for g in self.groups.values():
            for r in g["samples"]:
                self.assertEqual(r["issues"], [], r["scene"])
                self.assertTrue(r["experiment"]["matched"])
                self.assertFalse(r["eligible"] or r["effect_verified"] or r["live_verified"])
                self.assertNotEqual(r["accepted"], r["negative_verified"])
                if r["accepted"]:
                    self.assertEqual(r["grade"], "yellow")
                    self.assertNotEqual(r["active"]["after_sha256"], r["control"]["after_sha256"])
        self.assertEqual(set(self.groups["observer"]["accepted_events"]), {d.DRAW, d.SPAWN})

    def test_two_incoming_cards_processed_in_order_and_charged_once(self):
        r = self.sample("observer", d.SPAWN, "play")
        self.assertTrue(r["accepted"])
        self.assertEqual(r["settlement"]["paid"], 3)
        self.assertEqual(r["settlement"]["played"], [51])
        self.assertEqual([w["actor"] for w in r["target"]["deliveries"]], [9001, 9002])
        self.assertEqual([x["id"] for x in r["settlement"]["changes"]], [9001, 9002])
        self.assertEqual(r["settlement"]["changes"][0]["values"]["cost"], [3, 2])
        self.assertEqual(r["settlement"]["hands"][0], [3, 4, 5, 9001, 9002])
        full = self.sample("observer", d.DRAW, "full")
        self.assertFalse(full["target"]["reached"])
        self.assertTrue(full["negative_verified"])

    def test_exile_predicate_keeps_legacy_and_same_nation_control(self):
        for event in (d.DRAW, d.SPAWN):
            r = self.sample("exile_reader", event, "support")
            self.assertTrue(r["accepted"])
            self.assertTrue(r["experiment"]["legacy"]["checked"])
            self.assertFalse(r["experiment"]["legacy"]["reads"][0]["actual"])
            self.assertTrue(r["experiment"]["exile_reads"][0]["actual"])
            ordinary = self.sample("exile_reader", event, "different")
            self.assertTrue(ordinary["negative_verified"])
            self.assertFalse(ordinary["experiment"]["exile_reads"][0]["actual"])
            args = deepcopy(self.rows["exile_reader", event, "support", 1])
            args[-1] = None
            self.assertIn("missing_legacy_control", evidence.assess(*args)["issues"])

    def test_prevent_discard_cancels_only_enemy_discard(self):
        r = self.sample("escape", d.ATTEMPT, "hostile")
        self.assertTrue(r["accepted"])
        self.assertEqual(r["target"]["deliveries"][0]["outputs"], dict(cancelDiscard=True))
        self.assertFalse(r["active"]["result"])
        self.assertTrue(r["control"]["result"])
        self.assertEqual(r["settlement"]["changes"][0]["values"]["zone"], [8, 5])
        for label in ("hostile_suppressed", "hostile_force", "friendly", "other_zone"):
            self.assertTrue(self.sample("escape", d.ATTEMPT, label)["negative_verified"])

    def test_cross_event_negatives_and_missing_mirrors_never_substitute(self):
        for missing in ("support", "suppressed", "hostile", "full"):
            g = deepcopy(self.groups["observer"])
            g["samples"] = [r for r in g["samples"] if
                            (r["scene"]["event"], r["scene"]["case"], r["scene"]["owner"]) != (d.DRAW, missing, 2)]
            evidence.pair(g)
            self.assertFalse(any(r["accepted"] for r in g["samples"] if r["scene"]["event"] == d.DRAW
                                 and r["scene"]["case"] == "support"))
            self.assertIn(d.SPAWN, g["accepted_events"])

    def test_repeated_but_wrong_changes_do_not_pass(self):
        for mutate in (lambda r: r["events"][1].update(actor=9001),
                       lambda r: r["after"]["cards"][-1].update(cost=3),
                       lambda r: r["calls"][0].update(receiver=42),
                       lambda r: r["stores"][0].update(value=9002),
                       lambda r: r["custom"].append(dict(key="customName1", id=31)),
                       lambda r: r["trace"].pop()):
            args = deepcopy(self.rows["observer", d.SPAWN, "play", 1])
            for x in args[2]:
                mutate(x)
            result = evidence.assess(*args)
            self.assertTrue(result["issues"])
            self.assertFalse(result["checked"])
        args = deepcopy(self.rows["observer", d.DRAW, "support", 1])
        args[4][-1]["after"]["cards"][0]["cost"] = 8
        self.assertIn("unstable_observation", evidence.assess(*args)["issues"])


if __name__ == "__main__":
    unittest.main()
