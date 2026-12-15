"""Only generated mini programs. No installed game data, recorded reports or player information."""
from copy import deepcopy
import json
from pathlib import Path
import json
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, combat_contexts as probe
from kards_rules.combat_contexts import _driver, declarations as d, evidence
from kards_rules.combat_contexts.operations import Model
from kards_rules.storage import digest


def local(name):
    return dict(var=name, scope="local")


def field(name):
    return dict(var=name, scope="instance")


def step(i, op, **args):
    return dict(i=i, bo=i, op=op, **args)


LIB = field("cardFunction")
UID, SIDE = field("cardID"), field("side")
SELF = dict(self=True)


def call(i, fn, args, out, recv=LIB):
    x = step(i, "call", fn=fn, args=args+[local(out)], outs=[dict(slot=out, param=len(args))])
    if recv:
        x["recv"] = recv
    return x


def require_true(i, cond, to=99):
    return step(i, "jumpIfNot", cond=cond, to=to)


def calc(fn, *args):
    return dict(math=fn, args=list(args))


def make_card(data, name, *, cost=2, op=1, kind="infantry", code=None, tags=(), proofs=(), words=(), faction='Poland'):
    profile = dict(id=name, stats=dict(kind=kind, faction=faction, card_set="Basic", rarity="Common",
                   attack=2 if kind=="infantry" else 0, defense=4 if kind=="infantry" else 0,
                   operation_cost=op, range=int(kind=="infantry"), cost=cost),
                   keywords=list(words), observers=list(tags), suppression=[], heavy_armor=0, effect_type=0,
                   cipher=0, target_tax=0, innate_abilities={}, select_target=False, wait_for_hand_target=False,
                   choice_targets=[], custom_name_indices={})
    data["profiles"][name] = profile
    data["categories"][name] = "active"
    data["definitions"].append(profile)
    data["models"][name] = dict(profile=profile, code=code, tags=list(tags), exceptions=[], integers={}, literals=[],
                                proofs=list(proofs))
    if code:
        data["programs"][name] = code


def procedure(i, fn, args):
    return step(i, "call", fn=fn, recv=LIB, args=args, outs=[])


def anonymous():
    shared = ("normal", "weak", "sturdy", "smoke", "guard", "matched", "armored", "air")
    data = dict(tested={}, programs={}, models={}, profiles={}, definitions=[], categories={}, failed={},
                witnesses={k: "card_"+k for k in shared})

    def unit(key, attack, defense, *, kind="infantry", armor=0, **more):
        name = "card_"+key
        make_card(data, name, kind=kind, **more)
        data["profiles"][name].update(heavy_armor=armor)
        data["profiles"][name]["stats"].update(attack=attack, defense=defense, range=2 if kind=="bomber" else 1)

    unit("normal", 1, 4)
    unit("weak", 2, 2)
    unit("sturdy", 3, 6)
    unit("smoke", 2, 3, words=["Smokescreen"])
    unit("guard", 2, 5, words=["Guard"])
    unit("matched", 2, 2, words=["Guard"], faction="Japan")
    unit("armored", 2, 6, kind="tank", armor=1)
    unit("air", 4, 6, kind="fighter")
    f, t = dict(bool=False), dict(bool=True)
    defender = local("K2Node_Event_defenderCard")
    end = step(99, "return")

    def program(name, event, steps):
        return dict(asset="card_"+name, steps=steps, entrypoints={event: steps[0]["i"]})

    refresh = [call(1, "IsLocatedOnBoard", [], "alive", defender),
               require_true(2, calc("Not_PreBool", local("alive"))),
               call(3, d.RESET, [UID, UID], "out"), end]
    unit("repeat", 5, 7, op=2, code=program("repeat", d.AFTER, refresh))
    remove = [call(1, "IsPinned", [], "pin", defender), require_true(2, local("pin")),
              procedure(3, "DestroyCard", [defender, SELF]), end]
    unit("finish", 1, 4, kind="bomber", code=program("finish", d.AFTER, remove))
    match = step(3, "math", fn="EnumCompareFaction",
                 args=[dict(field("faction"), ctx=local("K2Node_Event_attackerCard")), dict(int=3), local("team")],
                 outs=[dict(slot="team", param=2)])
    team = [call(1, "IsLocatedOnBoard", [], "inplay", None), require_true(2, local("inplay")),
            match, require_true(4, calc("EqualEqual_ByteByte", local("team"), dict(int=0))),
            procedure(5, d.TEMP, [SELF, UID, dict(int=1)]), end]
    unit("observe", 1, 4, tags=[d.OTHER], code=program("observe", d.OTHER, team))

    def local_event(key, steps):
        return dict(asset="card_"+key, steps=[], entrypoints={}, locals={d.INTERRUPT: steps},
                    local_inputs={d.INTERRUPT: ["cardAttacking", "defenderCard"]},
                    local_outputs={d.INTERRUPT: ["stopAttack", "AttackedAndStopped"]})

    start = [step(1, "set", dst="stopAttack", dst_scope="local", src=f),
             step(2, "set", dst="AttackedAndStopped", dst_scope="local", src=f),
             require_true(3, calc("EqualEqual_IntInt", dict(UID, ctx=local("defenderCard")), UID))]
    reduce = [*start, call(4, "ChangeAttack", [SELF, UID, dict(int=-1), dict(int=1), f], "out"), end]
    unit("react", 4, 7, code=local_event("react", reduce), tags=[d.INTERRUPT],
         proofs=[dict(fn="ChangeAttack", index=4)])
    strike = [*start, call(4, "DamageCard", [local("cardAttacking"), dict(int=3), UID, f, f, f], "out"),
              call(5, "IsLocatedOnBoard", [], "living", local("cardAttacking")),
              require_true(6, calc("Not_PreBool", local("living"))),
              step(7, "set", dst="AttackedAndStopped", dst_scope="local", src=t), end]
    unit("reply", 1, 4, kind="bomber", tags=[d.INTERRUPT], code=local_event("reply", strike))

    make_card(data, "card_later", kind="order", code=program("later", "OnPlayedFromHand", [end]))
    spawn = procedure(1, d.SPAWN_FN, [SIDE, dict(name="card_later"), UID, t, f, f, dict(str=""),
                      local("Temp_text_Variable"), dict(int=0), local("CallFunc_SpawnCardinHandbySide_spawnedCardID")])
    unit("gain", 1, 4, kind="bomber", code=program("gain", d.BEFORE, [spawn, end]))

    child = dict(asset="card_arrival", entrypoints={}, steps=[])
    unit("arrival", 1, 2, words=["Guard"], code=child)
    enlist = procedure(1, d.BOARD, [SIDE, f, dict(name="card_arrival"), UID, local("Temp_text_Variable"),
                       f, dict(int=1), dict(int=0), f, f, local("CallFunc_SpawnCardonBattlefield_spawnedCardID"), t])
    survivor = local("K2Node_Event_survivor")
    steps = [enlist, step(2, "return"),
             require_true(3, calc("EqualEqual_ByteByte", dict(SIDE, ctx=survivor), SIDE)),
             step(4, "jump", to=1), end]
    unit("resupply", 2, 6, words=["Guard"], tags=[d.ALIVE],
         code=dict(asset="card_resupply", steps=steps, entrypoints={d.SURVIVE: 1, d.ALIVE: 3}))

    for key in data["programs"]:
        events = {e: bind(data, key, e) for e in d.EVENTS if e in d.entries(row(data, key))}
        if events:
            data["tested"][key] = dict(next(iter(events.values())), events=events)
    return data


def row(data, key):
    p = data["programs"][key]
    return dict(id=key, program_sha256=probe.digest(p), entries=p["entrypoints"],
                local_events={k: v[0]["i"] for k, v in p.get("locals", {}).items()})


def bind(data, key, event):
    lookup = data["models"].__getitem__
    return d._bind(event, key, lookup(key), lookup, data["witnesses"], row(data, key))


class Planning(unittest.TestCase):
    def test_event_inputs_are_exclusive(self):
        sample = dict(entries={d.INTERRUPT: 1, d.ALIVE: 4}, local_events={d.BEFORE: 3})
        self.assertEqual(d.entries(sample), {d.ALIVE})
        sample["local_events"][d.INTERRUPT] = 2
        self.assertEqual(d.entries(sample), {d.ALIVE, d.INTERRUPT})

    def test_registration_or_opaque_dependency_unavailable(self):
        data = anonymous()
        data["models"]["card_react"]["tags"] = []
        with self.assertRaisesRegex(ValueError, "missing_registration"):
            bind(data, "card_react", d.INTERRUPT)
        data["profiles"]["card_gain"]["target_tax"] = 1
        with self.assertRaisesRegex(ValueError, "unknown_combat_dependency"):
            bind(data, "card_gain", d.BEFORE)
        data["models"]["card_arrival"]["tags"] = ["OnEnterPlay"]
        with self.assertRaisesRegex(ValueError, "unmeasured_spawn"):
            bind(data, "card_resupply", d.SURVIVE)

    def test_unknown_interruption_or_consumed_output_is_refused(self):
        data = anonymous()
        data["programs"]["card_reply"]["local_outputs"][d.INTERRUPT].reverse()
        with self.assertRaisesRegex(ValueError, "unknown_interruption"):
            bind(data, "card_reply", d.INTERRUPT)
        p = data["programs"]["card_repeat"]["steps"]
        p.insert(-1, require_true(4, local("out")))
        with self.assertRaisesRegex(ValueError, "output_consumed"):
            bind(data, "card_repeat", d.AFTER)


@unittest.skipUnless(shutil.which("dotnet") and (alignment.HOME / "KLink.Bot").is_dir(),
                     "requires .NET and the independent offline build")
class Engine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = cls.data = anonymous()
        seed = 27198077
        cls.rows = {}
        cls.groups = {name: probe._group(name, {}, data) for name in data["tested"]}
        scenes = list(d.scenes(data))
        arms = [arm for case in scenes for arm in (case, dict(case, muted=True))]
        def run(mode, cases):
            return _driver.invoke(alignment.HOME, seed, data["programs"], data["definitions"], cases, mode=mode)[0]["cases"]
        native = [run(mode, arms) for mode in probe.MODES]
        variants = [run(mode, scenes) for mode in probe.VARIANTS]
        for i, s in enumerate(scenes):
            args = [data, s, [r[i*2] for r in native], [r[i*2+1] for r in native], [r[i] for r in variants], seed]
            cls.rows[s["name"], s["event"], s["case"], s["owner"]] = args
            cls.groups[s["name"]]["samples"].append(evidence.assess(*args))
        for g in cls.groups.values():
            evidence.pair(g)

    def sample(self, name, entry, case):
        return next(r for r in self.groups[name]["samples"] if
                    (r["scene"]["event"], r["scene"]["case"], r["scene"]["owner"]) == (entry, case, 1))


    def test_every_generated_callback_has_mirrored_controls(self):
        total = 0
        for name, g in self.groups.items():
            self.assertTrue(g["accepted"], (name, g["samples"][0]["issues"]))
            self.assertEqual(g["accepted_count"], g["checked_count"])
            for result in g["samples"]:
                self.assertFalse(result["issues"], (name, result["scene"]["case"], result["issues"]))
                self.assertTrue(result["experiment"]["matched"])
                self.assertFalse(result["live_verified"] or result["eligible"] or result["effect_verified"])
                if result["accepted"]:
                    total += 1
                    restored = json.loads(json.dumps(result))
                    evidence.validate(restored, row(self.data, name))
        self.assertEqual(total, 22)

    def test_illegal_move_has_no_charge_damage_or_broadcast(self):
        expected = dict(wrong_side="inactive", protected="protected", far="out_of_range",
                        smoke="obscured", not_deployed="not_enemy_on_board", exhausted="exhausted",
                        unfunded="insufficient", pinned="pinned", new="new_unit")
        for case, reason in expected.items():
            r = self.sample("card_repeat", d.AFTER, case)
            self.assertEqual(r["settlement"]["blocked"], reason)
            self.assertEqual(r["active"]["before_sha256"], r["active"]["after_sha256"])
            self.assertFalse(r["target"]["reached"])
            self.assertTrue(r["negative_verified"])
            for key in ("commands", "strikes", "moves", "paid"):
                self.assertFalse(r["settlement"][key])

    def test_interrupt_before_cost_and_different_counter_damage(self):
        result = self.sample("card_react", d.INTERRUPT, "normal")
        self.assertTrue(result["accepted"])
        self.assertEqual(result["target"]["deliveries"][0]["spent"], 0)
        s = result["settlement"]
        self.assertEqual([x[0][3]["amount"] for x in (s["control_strikes"], s["strikes"])], [4, 3])
        killed = self.sample("card_reply", d.INTERRUPT, "alternate")
        self.assertTrue(killed["target"]["outputs"]["AttackedAndStopped"])
        self.assertEqual(killed["settlement"]["deaths"], [51])
        self.assertEqual(killed["settlement"]["moves"][0]["spent"], 0)
        self.assertEqual(killed["settlement"]["paid"], 1)
        self.assertEqual(killed["settlement"]["strikes"], [])
        self.assertEqual(len(killed["settlement"]["control_strikes"]), 1)
        self.assertTrue(self.sample("card_reply", d.INTERRUPT, "elsewhere")["negative_verified"])

    def test_survivors_separated_by_instance_and_existing_guard(self):
        for case, actor in (("normal", 51), ("defending", 52)):
            r = self.sample("card_resupply", d.ALIVE, case)
            self.assertTrue(r["accepted"])
            events = r["settlement"]["control_events"]
            self.assertEqual([(x["actor"], x["muted"]) for x in events], [(i, i == actor) for i in (51, 52)])
            self.assertEqual(r["target"]["subject"], actor)
            self.assertEqual(r["settlement"]["created"], [9001])
            self.assertEqual(r["settlement"]["paid"], 1)
        boundary = self.sample("card_resupply", d.SURVIVE, "suppressed")
        self.assertTrue(boundary["suppression_only"] and boundary["transition_observed"])
        self.assertFalse(boundary["accepted"] or boundary["negative_verified"])
        self.assertTrue(self.sample("card_resupply", d.SURVIVE, "hq")["negative_verified"])

    def test_distinct_pre_and_post_effects(self):
        before = self.sample("card_gain", d.BEFORE, "normal")
        paid = before["target"]["deliveries"][0]
        self.assertTrue(paid["before_strike"])
        self.assertEqual(paid["spent"], before["settlement"]["paid"])
        overflow = self.sample("card_gain", d.BEFORE, "full_hand")
        self.assertTrue(overflow["overflow_only"] and not overflow["accepted"])
        victim = self.sample("card_finish", d.AFTER, "normal")
        self.assertEqual(victim["settlement"]["deaths"], [52])
        self.assertGreater(victim["settlement"]["strikes"][0][-1]["amount"], 0)
        repeat = self.sample("card_repeat", d.AFTER, "normal")
        self.assertEqual(repeat["settlement"]["remaining"], [1, 1])
        self.assertEqual(repeat["settlement"]["paid"], 2)
        self.assertTrue(self.sample("card_repeat", d.AFTER, "alternate")["negative_verified"])
        watched = self.sample("card_observe", d.OTHER, "normal")
        self.assertEqual(watched["settlement"]["expires"], {"0": [31]})

    def test_repeated_wrong_results_are_rejected(self):
        edits = [
            lambda r: r["strikes"][0][3].update(amount=11),
            lambda r: r["after"].update(spent=3),
            lambda r: r["commands"][0].update(attacker=31),
            lambda r: r["events"][1].update(actor=51),
            lambda r: r["targets"].remove(52),
            lambda r: r["before"].update(front=0),
            lambda r: r["after"]["combat"]["all"].append(31),
            lambda r: r["trace"][0].update(source=52),
            lambda r: r.update(faults=1),
        ]
        for i, change in enumerate(edits):
            args = deepcopy(self.rows["card_resupply", d.ALIVE, "normal", 1])
            for arm in args[2]:
                change(arm)
            r = evidence.assess(*args)
            self.assertTrue(r["issues"] and not r["checked"], i)
        args = deepcopy(self.rows["card_resupply", d.ALIVE, "defending", 1])
        for off in args[3]:
            off["events"][0]["muted"] = True
        self.assertFalse(evidence.assess(*args)["checked"])

    def test_repeat_and_alternate_output_must_agree(self):
        for run in (2, 3, 4):
            args = deepcopy(self.rows["card_repeat", d.AFTER, "normal", 1])
            args[run][0]["after"]["spent"] = 5
            self.assertIn("unstable_observation", evidence.assess(*args)["issues"])
        args = deepcopy(self.rows["card_repeat", d.AFTER, "normal", 1])
        args[4][1]["after"]["spent"] = 5
        self.assertTrue(evidence.assess(*args)["issues"])

    def test_missing_negative_in_one_mirror_disqualifies_the_effect(self):
        g = deepcopy(self.groups["card_resupply"])
        g["samples"] = [s for s in g["samples"] if not (
            s["scene"]["owner"] == 2 and s["scene"]["case"] == "exhausted" and s["scene"]["event"] == d.ALIVE)]
        evidence.pair(g)
        self.assertEqual(g["accepted_events"], [d.SURVIVE])
        self.assertEqual(g["accepted_count"], 4)

    def test_reject_altered_receipts_even_with_refreshed_digest(self):
        name = "card_react"
        source = row(self.data, name)
        r = self.sample(name, d.INTERRUPT, "normal")
        with self.assertRaises(ValueError):
            evidence.validate(r, dict(source, program_sha256="changed"))
        for change in (lambda x: x["target"]["outputs"].update(stopAttack=True),
                       lambda x: x["settlement"]["strikes"][0][0].update(amount=1),
                       lambda x: x["settlement"].update(paid=0),
                       lambda x: x["target"]["deliveries"][0].update(before_strike=False),
                       lambda x: x["settlement"]["control_events"][0].update(muted=False)):
            modified = deepcopy(r)
            change(modified)
            modified["experiment"]["contrast_sha256"] = evidence._contrast_digest(modified)
            with self.assertRaises(ValueError):
                evidence.validate(modified, source)


if __name__ == "__main__":
    unittest.main()
