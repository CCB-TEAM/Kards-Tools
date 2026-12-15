"""Only generated mini programs. No installed game data, recorded reports or player information."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, movement_contexts as probe
from kards_rules.movement_contexts import _driver, declarations as d, evidence
from kards_rules.movement_contexts.operations import Model
from kards_rules.storage import digest


def local(name):
    return dict(var=name, scope="local")


def field(name):
    return dict(var=name, scope="instance")


def step(i, op, **args):
    return dict(i=i, bo=i, op=op, **args)


LIB = field("cardFunction")
ARRAY = dict(obj="/Script/Engine.Default__KismetArrayLibrary")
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
                witnesses=dict(basic="card_basic", guard="card_guard", air="card_air"))
    make_card(data, "card_basic")
    make_card(data, "card_guard", words=["Guard"], faction="Japan")
    make_card(data, "card_air", kind="fighter")
    data["profiles"]["card_air"]["stats"].update(defense=3, attack=2)
    t, f = dict(bool=True), dict(bool=False)

    def buff(i, n, target=SELF):
        return call(i, "ChangeAttack", [target, UID, dict(int=n), dict(int=0), f], "buff")

    steps = [step(1, "math", fn="EnumCompareCardLocation",
                  args=[local("K2Node_Event_newLocation"), dict(int=7), local("pos")],
                  outs=[dict(slot="pos", param=2)]),
             require_true(2, calc("EqualEqual_ByteByte", local("pos"), dict(int=0))),
             buff(3, 1), step(99, "return")]
    make_card(data, "card_step", code=dict(asset="card_step", steps=steps, entrypoints={d.MOVE: 1}),
              proofs=[dict(fn="ChangeAttack", index=3)])
    spawn = call(1, d.SPAWN, [dict(name="card_step"), UID, SIDE], "newID")
    spawn["args"].extend([f, f, dict(int=0), f, t])
    make_card(data, "card_spawn", op=2, code=dict(asset="card_spawn", entrypoints={d.FRONT: 1},
              steps=[spawn, step(2, "return")]))

    near = local("neighbor")
    steps = [call(1, "GetAdjacentCards", [SELF, f], "adjacent"),
             call(2, "Array_Get", [local("adjacent"), dict(int=0)], "neighbor", ARRAY),
             require_true(3, dict(field("hasGuard"), ctx=near)),
             call(4, "isBuffedByCard", [UID], "buffed", None),
             require_true(5, calc("Not_PreBool", local("buffed"))),
             buff(6, 2), step(99, "return"), step(101, "jump", to=1)]
    make_card(data, "card_neighbor", tags=[d.WATCH], proofs=[dict(fn="ChangeAttack", index=6)],
              code=dict(asset="card_neighbor", steps=steps, entrypoints={d.MOVE: 1, d.WATCH: 101}))

    direct = call(5, d.DIRECT, [SELF, t, UID], "played")
    direct["args"].append(dict(int=-1))
    steps = [call(1, "IsSideActive", [SIDE], "mine", None), require_true(2, local("mine")),
             call(3, "DoesSideControlTheFrontline", [SIDE], "taken"), require_true(4, local("taken")),
             direct, step(99, "return")]
    make_card(data, "card_free", tags=[d.CONTROL], code=dict(asset="card_free", steps=steps,
              entrypoints={d.CONTROL: 1}))

    steps = [require_true(1, calc("NotEqual_ByteByte", field("location"), dict(int=7)), 10),
             procedure(2, "GiveAmbush", [UID, UID]), procedure(3, "GiveGuard", [UID, UID]),
             step(4, "return"), procedure(10, "RemoveAmbush", [UID, UID, f, f]),
             procedure(11, "RemoveGuard", [UID, UID, f, f]), step(12, "return")]
    make_card(data, "card_support", cost=4, code=dict(asset="card_support", steps=steps, entrypoints={d.MOVE: 1}))

    draw = call(4, d.DRAW_FN, [UID, SIDE, dict(int=1), f, f], "drawn")
    draw["args"].append(dict(float=0.4000000059604645))
    steps = [call(0, "IsLocatedOnBoard", [], "inPlay", None), require_true(1, local("inPlay")),
             call(2, "IsGroundUnit", [], "ground", local("cardRetreated")), require_true(3, local("ground")),
             draw, step(99, "set", dst="stopAction", dst_scope="local", src=f), step(100, "return")]
    make_card(data, "card_draw", tags=[d.BACK], code=dict(asset="card_draw", steps=[], entrypoints={},
              locals={d.BACK: steps}, local_inputs={d.BACK: ["cardRetreated"]}, local_outputs={d.BACK: ["stopAction"]}))

    steps = [call(1, "IsUnrevealedCovertCard", [], "hidden", None), require_true(2, local("hidden")),
             call(3, "GetTurnNumber", [], "turn"),
             call(4, "JSON_SetInt", [SELF, dict(str="turn"), local("turn")], "stored"),
             procedure(5, "PersistCustomFields", [UID, f]), step(99, "return")]
    make_card(data, "card_hidden", words=["Covert"], code=dict(asset="card_hidden", steps=steps,
              entrypoints={d.MOVE: 1}))

    arr = dict(field("currentIDs"), element_type="Int")
    key = dict(str="prior")
    steps = [step(1, "call", fn="JSON_GetIntArray", recv=LIB, args=[SELF, key, local("prior"), local("has")],
                  outs=[dict(slot="prior", param=2), dict(slot="has", param=3)]),
             call(2, "GetAdjacentCards", [SELF, t], "nearby"),
             step(3, "call", fn="Array_Clear", recv=ARRAY, outs=[], args=[arr]),
             require_true(4, calc("Greater_IntInt", dict(call="Array_Length", ctx=ARRAY, args=[local("nearby")]),
                                  dict(int=0)), 10),
             call(5, "Array_Get", [local("nearby"), dict(int=0)], "neighbor", ARRAY),
             step(6, "set", dst="index", dst_scope="local",
                  src=dict(call="Array_Add", ctx=ARRAY, args=[arr, dict(UID, ctx=near)])),
             call(7, "IsUnit", [], "unit", near), require_true(8, local("unit"), 10),
             buff(9, 2, near), call(10, "JSON_SetIntArray", [SELF, key, arr], "written"),
             procedure(11, "PersistCustomFields", [UID, f]), step(12, "return"), step(15, "jump", to=1)]
    make_card(data, "card_list", tags=[d.WATCH], proofs=[dict(fn="ChangeAttack", index=9)],
              code=dict(asset="card_list", steps=steps, entrypoints={d.MOVE: 1, d.WATCH: 15}))

    for key, program in data["programs"].items():
        events = {e: bind(data, key, e) for e in d.EVENTS if e in program["entrypoints"] or e == d.BACK
                  and e in program.get("locals", {})}
        data["tested"][key] = dict(next(iter(events.values())), events=events)
    return data


def bind(data, key, event):
    lookup = data["models"].__getitem__
    p = data["programs"][key]
    row = dict(entries=p["entrypoints"], local_events={k: v[0]["i"] for k, v in p.get("locals", {}).items()})
    return d._bind(event, key, lookup(key), lookup, data["witnesses"], row)


class Planning(unittest.TestCase):
    def test_local_retreat_and_graph_callbacks_remain_separate(self):
        row = dict(entries={d.MOVE: 1, d.BACK: 2, "OnCardReset": 9}, local_events={d.WATCH: 8})
        self.assertEqual(d.entries(row), {d.MOVE})
        row["local_events"][d.BACK] = 0
        self.assertEqual(d.entries(row), {d.MOVE, d.BACK})

    def test_unverified_instructions_and_unbound_generated_units_fail_closed(self):
        data = anonymous()
        data["profiles"]["card_step"]["custom_name_indices"] = {"119": 2}
        with self.assertRaises(ValueError):
            bind(data, "card_spawn", d.FRONT)
        data["models"]["card_neighbor"]["tags"].clear()
        with self.assertRaisesRegex(ValueError, "missing_registration"):
            bind(data, "card_neighbor", d.WATCH)
        data["programs"]["card_draw"]["local_outputs"][d.BACK] = []
        with self.assertRaisesRegex(ValueError, "retreat_signature_unconfirmed"):
            bind(data, "card_draw", d.BACK)
        data["programs"]["card_hidden"]["steps"][0]["fn"] = "GetAllActiveStaticCards"
        with self.assertRaisesRegex(ValueError, "unknown_pool"):
            bind(data, "card_hidden", d.MOVE)

    def test_fixture_rejects_noncontiguous_slots_and_mixed_fronts(self):
        data = anonymous()
        scene = next(s for s in d.scenes(data) if s["name"] == "card_neighbor" and s["case"] == "normal")
        other = deepcopy(scene)
        other["layout"][0]["slot"] = 3
        with self.assertRaisesRegex(ValueError, "noncontiguous_position"):
            Model(data, other, 1, "native")
        other = deepcopy(scene)
        other["layout"].append(dict(id=97, owner=3-scene["owner"], name="card_basic", slot=1, zone=7))
        with self.assertRaisesRegex(ValueError, "mixed_front"):
            Model(data, other, 1, "native")


@unittest.skipUnless(shutil.which("dotnet") and (alignment.HOME / "KLink.Bot").is_dir(),
                     "requires .NET and the independent offline build")
class Engine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = anonymous()
        seed = 27198077
        cls.rows = {}
        cls.sources = {key: dict(id=key, program_sha256=digest(p), entries=p["entrypoints"],
                                 local_events={k: v[0]["i"] for k, v in p.get("locals", {}).items()})
                       for key, p in data["programs"].items()}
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

    def test_causal_receipts_revalidate_after_serialization(self):
        for name, group in self.groups.items():
            for sample in group["samples"]:
                self.assertFalse(sample["issues"], (name, sample["scene"]["event"], sample["scene"]["case"], sample["issues"]))
                if sample["accepted"]:
                    evidence.validate(json.loads(json.dumps(sample)), self.sources[name])
                    self.assertFalse(any(sample[k] for k in ("eligible", "ok", "live_verified", "effect_verified")))
            self.assertTrue(group["accepted"], name)

    def test_advance_price_remaining_attacks_and_repeat_rejection(self):
        for case, slot in (("normal", 0), ("second", 1)):
            s = self.sample("card_step", d.MOVE, case)
            self.assertTrue(s["accepted"])
            result = s["settlement"]
            self.assertEqual(result["credits"], [12, 11])
            self.assertEqual(result["spent"], [0, 1])
            self.assertEqual(result["slots"], [1, slot])
            self.assertEqual(result["remaining"], [1, 0])
            self.assertIs(result["retry"], False)
            self.assertEqual(result["changes"][0]["values"]["attack"], [2, 3])
            self.assertEqual(s["target"]["args"], [5, 7, False, "Advance_playerMove"])

    def test_wrong_actor_age_budget_prior_move_and_frontline_capacity_leave_state_untouched(self):
        for case, reason in (("wrong_side", "other_side"), ("new", "new_unit"), ("moved", "already_moved"),
                             ("unfunded", "insufficient"), ("occupied", "opposing_front"), ("full_line", "full_front")):
            s = self.sample("card_step", d.MOVE, case)
            self.assertEqual(s["settlement"]["blocked"], reason)
            self.assertEqual(s["active"]["before_sha256"], s["active"]["after_sha256"])
            self.assertTrue(s["negative_verified"])
            self.assertFalse(s["accepted"] or s["settlement"]["moves"] or s["target"]["reached"])

    def test_adjacent_guard_requires_correct_instance_and_covers_watchers(self):
        for event, actor in ((d.MOVE, 31), (d.WATCH, 51)):
            s = self.sample("card_neighbor", event, "normal")
            self.assertEqual(s["target"]["subject"], actor)
            self.assertEqual(s["settlement"]["changes"][0]["id"], 31)
            self.assertEqual(s["settlement"]["changes"][0]["values"]["attack"], [2, 4])
            other = self.sample("card_neighbor", event, "different")
            self.assertTrue(other["target"]["reached"] and other["negative_verified"])
            self.assertFalse(other["accepted"])

    def test_membership_history_on_its_own_does_not_count_as_attack(self):
        for event, actor in ((d.MOVE, 52), (d.WATCH, 51)):
            s = self.sample("card_list", event, "normal")
            changed = {c["id"]: c["values"] for c in s["settlement"]["changes"]}
            self.assertEqual(changed[actor]["attack"], [2, 4])
            self.assertEqual(changed[31]["fields"][1]["prior"], dict(type=5, value=str(actor)))
        other = self.sample("card_list", d.MOVE, "different")
        self.assertEqual(other["settlement"]["result"], "history_only")
        self.assertFalse(other["negative_verified"] or other["accepted"])

    def test_creation_triggers_child_movement_before_parent_returns(self):
        s = self.sample("card_spawn", d.FRONT, "second")
        self.assertEqual(s["settlement"]["paid"], 2)
        nested, = s["target"]["nested"]
        self.assertEqual(nested["args"], [0, 7, False, "Uncategorized "])
        self.assertEqual(nested["source"], 9001)
        unit = s["settlement"]["changes"][0]["values"]["created"]
        self.assertEqual((unit["name"], unit["slot"], unit["attack"]), ("card_step", 2, 3))
        self.assertEqual(unit["buffs"][0]["id"], 9001)
        self.assertEqual(s["target"]["calls"][-1]["result"], 9001)

    def test_ownership_moves_hand_card_only_on_initial_capture(self):
        s = self.sample("card_free", d.CONTROL, "normal")
        self.assertEqual(s["target"]["args"], [51, 0, 1])
        self.assertEqual([x["id"] for x in s["settlement"]["moves"]], [31, 51])
        self.assertEqual([x["id"] for x in s["settlement"]["control_moves"]], [51])
        self.assertEqual(s["settlement"]["paid"], 1)
        self.assertEqual(s["settlement"]["played"], [])
        for case in ("other_side", "retained"):
            self.assertTrue(self.sample("card_free", d.CONTROL, case)["negative_verified"])

    def test_paid_and_retreat_produce_guard_without_confusing_zone_changes(self):
        for case, old, cost in (("play", 3, 4), ("retreat", 7, 0)):
            s = self.sample("card_support", d.MOVE, case)
            self.assertTrue(s["accepted"])
            self.assertEqual(s["settlement"]["zones"], [old, 5])
            self.assertEqual(s["settlement"]["paid"], cost)
            changes = {x["id"]: x["values"] for x in s["settlement"]["changes"]}
            self.assertEqual(changes[1]["guarded"], [False, True])
            self.assertEqual(changes[31]["words"], [[], ["Ambush", "Guard"]])

    def test_retreat_return_and_full_hand_exclusion(self):
        for case in ("normal", "enemy"):
            s = self.sample("card_draw", d.BACK, case)
            self.assertEqual(s["target"]["entry"], 0)
            self.assertTrue(s["target"]["local"])
            self.assertEqual(s["target"]["outputs"], {"stopAction": False})
            self.assertEqual(s["settlement"]["changes"][0]["values"]["zone"], [1, 3])
        full = self.sample("card_draw", d.BACK, "full_hand")
        self.assertTrue(full["overflow_only"])
        self.assertFalse(full["negative_verified"] or full["accepted"])
        self.assertTrue(self.sample("card_draw", d.BACK, "air")["negative_verified"])

    def test_counter_only_marker_and_revealed_control(self):
        s = self.sample("card_hidden", d.MOVE, "normal")
        self.assertTrue(s["accepted"] and s["counterOnly"])
        self.assertEqual(s["settlement"]["changes"][0]["values"]["fields"][1]["turn"], dict(type=3, value="9"))
        self.assertTrue(self.sample("card_hidden", d.MOVE, "revealed")["negative_verified"])

    def test_stale_program_and_altered_costs_movements_controls_rejected(self):
        s = self.sample("card_step", d.MOVE, "normal")
        row = self.sources["card_step"]
        for changed in (dict(row, program_sha256="0"*64), dict(row, entries={d.MOVE: 66})):
            with self.assertRaises(ValueError):
                evidence.validate(s, changed)
        for mutate in (
            lambda r: r["settlement"].update(paid=2),
            lambda r: r["settlement"]["moves"][0].update(to=6),
            lambda r: r["control"].update(after_sha256=r["active"]["after_sha256"]),
            lambda r: r["target"]["calls"][0].update(receiver=51),
            lambda r: r["target"].update(entry=0),
        ):
            trial = deepcopy(s)
            mutate(trial)
            with self.assertRaises(ValueError):
                evidence.validate(trial, row)

    def test_falsified_repeatable_raw_results_fail_independent_evaluation(self):
        for mutate in (
            lambda r: r["after"].update(spent=0),
            lambda r: r["events"][0].update(actor=51),
            lambda r: r["moves"][0].update(slot=3),
            lambda r: r["calls"][0].update(receiver=42),
            lambda r: r.update(retry=True),
            lambda r: r["stores"].pop(),
        ):
            args = deepcopy(self.rows["card_step", d.MOVE, "normal", 1])
            for record in args[2]:
                mutate(record)
            trial = evidence.assess(*args)
            self.assertTrue(trial["issues"])
            self.assertFalse(trial["checked"] or trial["accepted"] or trial["negative_verified"])

    def test_missing_controls_and_mirrors_block_only_the_affected_entry(self):
        for case in ("occupied", "normal"):
            group = deepcopy(self.groups["card_neighbor"])
            group["samples"] = [s for s in group["samples"] if not (s["scene"]["owner"] == 2
                                and s["scene"]["case"] == case and s["scene"]["event"] == d.MOVE)]
            evidence.pair(group)
            self.assertEqual(group["accepted_events"], [d.WATCH])


if __name__ == "__main__":
    unittest.main()
