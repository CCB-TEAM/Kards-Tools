"""Only generated mini programs. No installed game data, recorded reports or player information."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, progress_contexts as probe
from kards_rules.progress_contexts import _driver, declarations as d, evidence
from kards_rules.progress_contexts.operations import Model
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
    data = dict(tested={}, programs={}, models={}, profiles={}, definitions=[], categories={}, failed={},
                witnesses=dict(basic="card_basic", base="card_student"), audit=dict(results={}))
    t, f = dict(bool=True), dict(bool=False)
    done = step(99, "return")

    def unit(name, program=None, tags=(), proofs=(), **kwargs):
        key = "card_"+name
        make_card(data, key, code=program, tags=tags, proofs=proofs, **kwargs)
        data["profiles"][key]["sha256"] = probe.digest(data["profiles"][key])

    def entry(name, event, steps):
        return dict(asset="card_"+name, steps=steps + [done], entrypoints={event: steps[0]["i"]})

    def observed(name, event, steps, **kwargs):
        unit(name, entry(name, event, steps), [event], **kwargs)

    def local_event(name, event, steps):
        inputs, outputs = d.LOCAL[event]
        unit(name, dict(asset="card_"+name, entrypoints={}, steps=[], locals={event: steps+[done]},
                        local_inputs={event: list(inputs)}, local_outputs={event: list(outputs)}), [event])

    def assign(i, key, value):
        return step(i, "set", dst=key, dst_scope="local", src=value)

    def ev(name):
        return local("K2Node_Event_"+name)

    def buff(i, fn, amount, target=SELF):
        return call(i, fn, [target, UID, amount, dict(int=1), f], "slot"+str(i))

    unit("basic")
    unit("student", entry("student", "OnMoveToFrontline", [done]))
    unit("student_vet", words=["Ambush"])
    team = ev("sideGaining")
    lost = ev("isNegativeGain")
    debit = [require_true(1, calc("EqualEqual_ByteByte", team, SIDE)), require_true(2, lost),
             call(3, "IsLocatedOnBoard", [], "board", None), require_true(4, local("board"), 10),
             buff(5, "ChangeAttack", dict(int=2)), buff(6, "ChangeDefense", dict(int=1)), step(7, "return"),
             call(10, "IsLocatedInHand", [], "hand", None), require_true(11, local("hand")),
             buff(12, "ChangeKreditCost", dict(int=-2))]
    unit("debit", entry("debit", d.SLOT, debit), cost=4,
         proofs=[dict(fn=fn, index=i) for i, fn in ((5, "ChangeAttack"), (6, "ChangeDefense"), (12, "ChangeKreditCost"))])
    under = [require_true(1, calc("EqualEqual_ByteByte", team, SIDE)),
             call(2, "IsLocatedOnBoard", [], "board", None), require_true(3, local("board")),
             call(4, "GetMaxKreditsBySide", [SIDE], "cap"),
             require_true(5, calc("Less_IntInt", local("cap"), dict(int=5))),
             call(6, "MakeVeteran", [SELF], "unread")]
    unit("promote", entry("promote", d.SLOT, under))
    unit("promote_vet", words=["Shock"])

    target = ev("cardBecomingVeteran")
    steps = [call(1, "IsLocatedOnBoard", [], "board", None), require_true(2, local("board")),
             require_true(3, calc("EqualEqual_ByteByte", dict(SIDE, ctx=target), SIDE)),
             buff(4, "ChangeAttack", dict(int=2), target), buff(5, "ChangeDefense", dict(int=1), target)]
    observed("assist", d.VETERAN, steps, proofs=[dict(fn="ChangeAttack", index=4), dict(fn="ChangeDefense", index=5)])
    draw = call(3, d.DRAW_FN, [UID, SIDE, dict(int=1), f, f], "drawn")
    draw["args"].append(dict(float=0.4000000059604645))
    observed("draw", d.VETERAN, [*steps[:2], draw])
    direct = local("cardGainingDefense")
    intercept = [assign(1, "newDefenseToAdd", local("defenseToAdd")), assign(2, "stopAction", f),
                 call(3, "IsLocatedOnBoard", [], "board", None), require_true(4, local("board")),
                 call(5, "IsLocation", [], "hq", direct), require_true(6, local("hq")),
                 assign(7, "newDefenseToAdd", dict(int=0)), assign(8, "stopAction", t)]
    local_event("deny", d.BEFORE, intercept)
    reverse = [assign(1, "stopAction", f), *intercept[2:6],
               call(7, "DamageCard", [direct, local("defenseGaining"), UID, f, f, f], "out"),
               assign(8, "stopAction", t)]
    local_event("reverse", d.PREVENT, reverse)
    gained = ev("cardGainingDefense")
    reward = [call(1, "IsLocatedOnBoard", [], "board", None), require_true(2, local("board")),
              call(3, "GetOppositeSide", [], "team", None),
              require_true(4, calc("EqualEqual_ByteByte", dict(SIDE, ctx=gained), local("team"))),
              call(5, "IsLocation", [], "hq", gained), require_true(6, local("hq")),
              buff(7, "ChangeAttack", ev("defenseGained"))]
    observed("reward", d.DEFENSE, reward, proofs=[dict(fn="ChangeAttack", index=7)])
    temporary = [require_true(1, calc("Greater_IntInt", ev("changedAmount"), dict(int=0))),
                 require_true(2, calc("NotEqual_IntInt", ev("instigatorID"), UID)),
                 procedure(3, d.TEMP, [SELF, UID, dict(int=1)])]
    unit("extra", entry("extra", d.ATTACK, temporary))
    remove = call(6, "RemoveBlitz", [UID], "out")
    remove["args"].extend([UID, f])
    steps = [call(1, "getTotalAttack", [], "value", None),
             require_true(2, calc("Greater_IntInt", local("value"), dict(int=2)), 6),
             procedure(3, "GiveBlitz", [UID, UID]), step(4, "return"), remove]
    unit("blitz", entry("blitz", d.ATTACK, steps))

    library = dict(obj="/Script/Engine.Default__KismetArrayLibrary")
    members = dict(field("candidates"), element_type="Object")
    pick = local("entry")
    loop = [call(1, "IsLocatedOnBoard", [], "board", None), require_true(2, local("board")),
            call(3, "IsLocation", [], "hq", gained), require_true(4, local("hq")),
            require_true(5, calc("EqualEqual_ByteByte", dict(SIDE, ctx=gained), SIDE)),
            step(6, "call", fn="Array_Clear", recv=library, args=[members], outs=[]),
            call(7, "GetAllCards", [], "all"), assign(8, "i", dict(int=0)),
            require_true(9, calc("Less_IntInt", local("i"), dict(call="Array_Length", ctx=library,
                                                                args=[local("all")])), 19),
            call(10, "Array_Get", [dict(local("all"), element_type="Object"), local("i")], "entry", library),
            call(11, "IsLocatedOnBoard", [], "alive", pick),
            require_true(12, local("alive"), 16),
            require_true(13, calc("NotEqual_ByteByte", dict(SIDE, ctx=pick), SIDE), 16),
            assign(14, "item", dict(call="Array_Add", ctx=library, args=[members, pick])),
            assign(16, "i", calc("Add_IntInt", local("i"), dict(int=1))),
            step(17, "jump", to=9), require_true(19, dict(call="Array_IsNotEmpty", ctx=library, args=[members])),
            call(20, "GetRandomCard", [members, f], "choice"),
            call(21, "DamageCard", [local("choice"), dict(int=1), UID, f, f, f], "out")]
    observed("random", d.DEFENSE, loop)
    spawn = call(6, d.SPAWN, [SIDE, f, dict(name="card_copy"), UID, local("Temp_text_Variable"),
                              f, dict(int=-1), dict(int=0), f, f], "spawned")
    spawn["args"].append(t)
    replica = [*debit[:3], require_true(4, local("board")), spawn,
               step(10, "set", dst="count", dst_scope="instance", src=dict(int=2)), done]
    unit("copy", dict(asset="card_copy", steps=replica, entrypoints={d.SLOT: 1, "OnEnterPlay": 10}))


    for name in ("card_student", "card_promote"):
        variant = name+"_vet"
        data["profiles"][variant]["stats"].update(attack=4, defense=5)
        data["profiles"][variant]["sha256"] = probe.digest(data["profiles"][variant]["stats"])
        data["audit"]["results"][name] = dict(identity=True, legacy_fields_match=True, self_event=False,
            variant=variant, records_sha256=[data["profiles"][k]["sha256"] for k in (name, variant)])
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
    return d._bind(event, key, lookup(key), lookup, data["witnesses"], row(data, key), data["audit"])


class Planning(unittest.TestCase):
    def test_entry_kind_matches_actual_dispatch(self):
        data = dict(entries={d.BEFORE: 1, d.SLOT: 3}, local_events={d.ATTACK: 1, d.PREVENT: 5})
        self.assertEqual(d.entries(data), {d.SLOT, d.PREVENT})

    def test_unbound_identity_or_variant_behavior_isolated(self):
        for field, value in (("identity", False), ("variant", "other"), ("legacy_fields_match", False),
                             ("records_sha256", ["different"]), ("self_event", True)):
            data = anonymous()
            data["audit"]["results"]["card_student"][field] = value
            with self.assertRaises(ValueError):
                bind(data, "card_assist", d.VETERAN)
        data = anonymous()
        data["models"]["card_student_vet"]["tags"].append(d.VETERAN)
        with self.assertRaisesRegex(ValueError, "incomplete_upgrade"):
            bind(data, "card_assist", d.VETERAN)

    def test_missing_registration_or_local_parameters(self):
        data = anonymous()
        data["models"]["card_reward"]["tags"].clear()
        with self.assertRaisesRegex(ValueError, "missing_registration"):
            bind(data, "card_reward", d.DEFENSE)
        data["programs"]["card_deny"]["local_inputs"][d.BEFORE].reverse()
        with self.assertRaisesRegex(ValueError, "unbound_defense"):
            bind(data, "card_deny", d.BEFORE)

    def test_consumed_output_is_not_perturbed(self):
        data = anonymous()
        data["programs"]["card_promote"]["steps"].insert(-1, require_true(10, local("unread")))
        with self.assertRaisesRegex(ValueError, "output_consumed"):
            bind(data, "card_promote", d.SLOT)

    def test_missing_prior_upgrade_or_prior_flags_refused(self):
        for fn, reason in (("IsVeteran", "prior_veteran"), ("JSON_GetBool", "prior_trigger")):
            with self.assertRaisesRegex(ValueError, reason):
                d._classify(d.VETERAN, "fixture", {d.DRAW_FN, fn}, [])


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


    def test_saved_evidence_and_mirrors(self):
        accepted = 0
        for name, group in self.groups.items():
            self.assertEqual(group["accepted"], name != "card_copy")
            self.assertEqual(group["accepted_count"], group["checked_count"])
            for s in group["samples"]:
                self.assertTrue(s["experiment"]["matched"], (name, s["scene"]["case"], s["issues"]))
                self.assertFalse(s["issues"] or s["effect_verified"] or s["live_verified"] or s["eligible"])
                if s["accepted"]:
                    accepted += 1
                    evidence.validate(json.loads(json.dumps(s)), row(self.data, name))
        self.assertEqual(accepted, 44)

    def test_random_selection_requires_exact_order_and_cursor(self):
        s = self.sample("card_random", d.DEFENSE, "pool")
        p, = s["settlement"]["random"]
        self.assertEqual(p["pool"], [dict(id=52), dict(id=53)])
        self.assertEqual(p["selected"]["id"], s["settlement"]["changes"][0]["id"])
        self.assertEqual(p["count"], s["settlement"]["cursor"][1])
        self.assertTrue(self.sample("card_random", d.DEFENSE, "ally")["negative_verified"])
        modified = deepcopy(s)
        modified["settlement"]["random"][0]["pool"].reverse()
        modified["experiment"]["contrast_sha256"] = evidence._contrast_digest(modified)
        with self.assertRaises(ValueError):
            evidence.validate(modified, row(self.data, "card_random"))
        args = deepcopy(self.rows["card_random", d.DEFENSE, "pool", 1])
        for native in args[2]:
            native["after"]["cursor"] += 1
        self.assertFalse(evidence.assess(*args)["checked"])

    def test_additional_creation_callback_stays_separate(self):
        sample = self.sample("card_copy", d.SLOT, "lose")
        self.assertTrue(sample["transition_observed"])
        self.assertFalse(sample["accepted"] or sample["checked"] or sample["issues"])
        self.assertEqual(sample["settlement"]["created"], [9001])
        diff = sample["experiment"]["different_child_entry"]
        self.assertEqual((diff["source"], diff["event"]), (9001, "OnEnterPlay"))
        self.assertNotEqual(diff["original"], diff["altered"])
        args = deepcopy(self.rows["card_copy", d.SLOT, "lose", 1])
        args[4][1]["after"]["cards"][-1]["cost"] += 1
        self.assertTrue(evidence.assess(*args)["issues"])


    def test_rebuild_real_grant_before_removing_it(self):
        s = self.sample("card_blitz", d.ATTACK, "revoke")
        self.assertTrue(s["accepted"])
        result = s["settlement"]
        self.assertEqual([result[k] for k in ("prior", "requested_before", "nominal", "actual")], [2, 3, 2, 2])
        self.assertEqual(result["changes"][0]["values"]["blitz"], [True, False])
        self.assertEqual([e["muted"] for e in result["control_events"]], [False, True])
        self.assertNotEqual(result["prepared_sha256"], s["active"]["before_sha256"])

    def test_temporary_attack_reentry_has_distinct_issuer(self):
        s = self.sample("card_extra", d.ATTACK, "gain")
        self.assertEqual(s["settlement"]["expires"], {"0": [31]})
        self.assertEqual(s["settlement"]["actual"], s["settlement"]["nominal"]+1)
        self.assertEqual(len(s["settlement"]["events"]), 2)
        self.assertEqual(len(s["settlement"]["control_events"]), 1)
        self.assertTrue(self.sample("card_extra", d.ATTACK, "own")["negative_verified"])
        suppressed = self.sample("card_extra", d.ATTACK, "suppressed")
        self.assertTrue(suppressed["transition_observed"] and not suppressed["accepted"])

    def test_unchanged_limit_notification_is_never_positive(self):
        for case in ("floor", "low_zero"):
            sample = self.sample("card_promote", d.SLOT, case)
            self.assertTrue(sample["transition_observed"] and not sample["accepted"])
            self.assertEqual(sample["settlement"]["result"], "unchanged_slot")
            self.assertEqual(sample["settlement"]["requested_before"], sample["settlement"]["nominal"])
        for case in ("cap", "threshold", "enemy", "gain"):
            self.assertTrue(self.sample("card_promote", d.SLOT, case)["negative_verified"])
        for case in ("lose", "low_gain"):
            result = self.sample("card_promote", d.SLOT, case)
            self.assertTrue(result["accepted"])
            self.assertEqual(result["settlement"]["nominal"], 4)
            self.assertEqual(result["target"]["deliveries"][0]["value"], 4)
        hand = self.sample("card_debit", d.SLOT, "off_board")
        self.assertTrue(hand["accepted"])
        self.assertEqual(hand["settlement"]["changes"][0]["values"]["cost"], [4, 2])

    def test_actor_is_actually_upgraded_before_other_card_fires(self):
        s = self.sample("card_assist", d.VETERAN, "ally")
        self.assertTrue(s["accepted"])
        self.assertIs(s["target"]["deliveries"][0]["value"], True)
        self.assertEqual(s["target"]["subject"], 51)
        self.assertEqual(s["settlement"]["changes"][0]["id"], 51)
        self.assertEqual(s["settlement"]["changes"][0]["values"]["attack"], [4, 6])
        for case in ("enemy", "absent", "off_target", "off_board", "quiet_target", "suppressed"):
            self.assertTrue(self.sample("card_assist", d.VETERAN, case)["negative_verified"])
        overflow = self.sample("card_draw", d.VETERAN, "full_hand")
        self.assertTrue(overflow["overflow_only"] and not overflow["accepted"])

    def test_denial_and_damage_are_not_equivalent(self):
        denied = self.sample("card_deny", d.BEFORE, "twice")
        reversed_ = self.sample("card_reverse", d.PREVENT, "twice")
        for s in (denied, reversed_):
            self.assertTrue(s["accepted"] and s["target"]["outputs"]["stopAction"])
            self.assertEqual(s["settlement"]["nominal"], 22)
            self.assertEqual(s["target"]["deliveries"][0]["value"], 20)
        self.assertEqual(denied["settlement"]["actual"], 20)
        self.assertEqual(denied["target"]["deliveries"][0]["changes"], [])
        self.assertEqual(reversed_["settlement"]["actual"], 18)
        self.assertEqual(reversed_["target"]["deliveries"][0]["changes"][0]["values"]["defense"], [20, 18])
        self.assertTrue(self.sample("card_reward", d.DEFENSE, "ally")["negative_verified"])
        hostile = self.sample("card_reward", d.DEFENSE, "twice")
        self.assertEqual(hostile["target"]["deliveries"][0]["value"], 22)
        self.assertEqual(hostile["settlement"]["changes"][0]["values"]["attack"], [2, 4])

    def test_repeated_but_wrong_raw_receipts(self):
        edits = [
            lambda r: r["events"][0]["named"].update(instigatorID=61),
            lambda r: r["events"][0]["before"].update(expires={"0": [31]}),
            lambda r: r["events"][0].update(actor=41),
            lambda r: r["after"].update(spent=3),
            lambda r: r["before"].update(front=1),
            lambda r: r["trace"][0].update(source=52),
            lambda r: r.update(variant_fallbacks=1),
            lambda r: r.update(faults=1),
        ]
        for i, change in enumerate(edits):
            args = deepcopy(self.rows["card_extra", d.ATTACK, "gain", 1])
            for arm in args[2]:
                change(arm)
            s = evidence.assess(*args)
            self.assertTrue(s["issues"] and not s["checked"], i)
        args = deepcopy(self.rows["card_blitz", d.ATTACK, "revoke", 1])
        for off in args[3]:
            off["events"][0]["muted"] = True
        self.assertFalse(evidence.assess(*args)["checked"])

    def test_unstable_repetition_or_dependency_on_return_value(self):
        for arm in (2, 3, 4):
            args = deepcopy(self.rows["card_assist", d.VETERAN, "ally", 1])
            args[arm][0]["after"]["cursor"] = 1
            self.assertIn("unstable_observation", evidence.assess(*args)["issues"])
        args = deepcopy(self.rows["card_assist", d.VETERAN, "ally", 1])
        args[4][1]["after"]["cursor"] = 1
        self.assertTrue(evidence.assess(*args)["issues"])

    def test_missing_side_or_changed_overflow_disqualifies_observation(self):
        for case in ("absent", "off_target", "full_hand"):
            g = deepcopy(self.groups["card_draw"])
            g["samples"] = [s for s in g["samples"] if not (
                s["scene"]["case"] == case and s["scene"]["owner"] == 2)]
            evidence.pair(g)
            self.assertFalse(g["accepted"])

    def test_reject_corrupt_summary_with_renewed_digest(self):
        for name, event, case, change in (
                ("card_draw", d.VETERAN, "ally", lambda x: x["settlement"].update(nominal=False)),
                ("card_promote", d.SLOT, "low_gain", lambda x: x["settlement"].update(amount=0)),
                ("card_reward", d.DEFENSE, "twice", lambda x: x["target"]["deliveries"][0].update(value=20)),
                ("card_deny", d.BEFORE, "ally", lambda x: x["target"]["outputs"].update(stopAction=False)),
                ("card_blitz", d.ATTACK, "revoke", lambda x: x["settlement"]["control_events"][0].update(muted=True))):
            s = deepcopy(self.sample(name, event, case))
            source = row(self.data, name)
            with self.assertRaises(ValueError):
                evidence.validate(s, dict(source, program_sha256="changed"))
            change(s)
            s["experiment"]["contrast_sha256"] = evidence._contrast_digest(s)
            with self.assertRaises(ValueError):
                evidence.validate(s, source)


if __name__ == "__main__":
    unittest.main()
