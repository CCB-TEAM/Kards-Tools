"""Only generated mini programs. No installed game data, recorded reports or player information."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, exit_contexts as probe
from kards_rules.exit_contexts import _driver, declarations as d, evidence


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


def make_card(data, name, *, cost=2, op=1, kind="infantry", code=None, tags=(), proofs=(), words=()):
    profile = dict(id=name, stats=dict(kind=kind, faction="Poland", card_set="Basic", rarity="Common",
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
    data = dict(tested={}, models={}, programs={}, profiles={}, definitions=[], categories={}, failed={},
                witnesses={"basic": "card_basic"})
    make_card(data, "card_basic", words=["Blitz"])
    f, t = dict(bool=False), dict(bool=True)
    draw = call(4, d.DRAW_FN, [UID, SIDE, dict(int=1), f, f], "drawn")
    draw["args"].append(dict(float=0.4000000059604645))
    steps = [call(1, "IsUnrevealedCovertCard", [], "hidden", None),
             require_true(2, local("hidden"), 4), step(3, "return"), draw, step(5, "return")]
    make_card(data, "card_draw", words=["Covert", "Destruction"],
              code=dict(asset="card_draw", steps=steps, entrypoints={d.DEATH: 1}))

    steps = [require_true(1, calc("EqualEqual_ObjectObject", local("K2Node_Event_killer"), SELF)),
             step(2, "call", fn="GetLocationCardBySide", recv=LIB, args=[local("hq"), local("hqID"), SIDE],
                  outs=[dict(slot="hq", param=0), dict(slot="hqID", param=1)]),
             call(3, "ChangeDefense", [local("hq"), UID, dict(int=2), dict(int=1), f], "added"),
             step(99, "return")]
    make_card(data, "card_killer", tags=[d.OTHER], proofs=[dict(fn="ChangeDefense", index=3)],
              code=dict(asset="card_killer", steps=steps, entrypoints={d.OTHER: 1}))

    key = dict(str="fixtureFlag")
    steps = [call(1, "JSON_SetBool", [SELF, key, t], "updated"), step(2, "return"),
             call(10, "JSON_Clear", [SELF, key], "cleared"),
             procedure(11, "PersistCustomFields", [UID, f]), step(12, "return")]
    make_card(data, "card_field", code=dict(asset="card_field", steps=steps,
              entrypoints={"OnEndOfTurn": 1, d.RESET: 10}))

    limit = "ChangeFrontlineLimiter"
    steps = [call(1, limit, [UID, f], "set"), step(2, "return"),
             call(10, limit, [UID, t], "left"), step(11, "return"),
             call(20, limit, [UID, t], "blocked"), step(21, "return")]
    make_card(data, "card_limiter", code=dict(asset="card_limiter", steps=steps,
              entrypoints={d.ENTER: 1, d.AFTER: 10, d.SUPPRESS: 20}))

    steps = [procedure(1, "AddGameplayRestriction", [SIDE, dict(int=5), UID, dict(int=9999)]), step(2, "return"),
             call(10, "RemoveGameplayRestriction", [SIDE, dict(int=5), UID, f], "lifted"), step(11, "return")]
    make_card(data, "card_restrict", code=dict(asset="card_restrict", steps=steps,
              entrypoints={d.ENTER: 1, d.LEAVE: 10}))

    key = dict(str="priorUnits")
    steps = [call(1, "JSON_SetIntArray", [SELF, key, local("earlier")], "written"),
             call(2, "ChangeAttack", [local("other"), UID, dict(int=2), dict(int=0), f], "granted"),
             step(3, "return"),
             step(10, "call", fn="JSON_GetIntArray", recv=LIB, args=[SELF, key, local("ids"), local("found")],
                  outs=[dict(slot="ids", param=2), dict(slot="found", param=3)]),
             require_true(11, local("found")), call(12, "Array_Get", [local("ids"), dict(int=0)], "uid", ARRAY),
             call(13, "GetCardFromID", [local("uid")], "target"),
             call(14, "ChangeAttack", [local("target"), UID, dict(int=0), dict(int=4), f], "removed"),
             call(15, "JSON_Clear", [SELF, key], "cleared"),
             procedure(16, "PersistCustomFields", [UID, f]), step(99, "return")]
    make_card(data, "card_neighbor", code=dict(asset="card_neighbor", steps=steps,
              entrypoints={"OnEndOfTurn": 1, d.SUPPRESS: 10}))

    make_card(data, "card_order", kind="order", op=0)
    target = local("K2Node_Event_cardReset")
    steps = [call(1, "IsLocatedOnBoard", [], "board", None), require_true(2, local("board")),
             require_true(3, calc("EqualEqual_ByteByte", dict(SIDE, ctx=target), SIDE)),
             call(4, d.COST, [target, UID, dict(int=-1), dict(int=1), f], "price"),
             step(99, "return"), step(101, "jump", to=1)]
    make_card(data, "card_reapply", tags=[d.REAPPLY, d.incoming.DRAW], proofs=[dict(fn=d.COST, index=4)],
              code=dict(asset="card_reapply", steps=steps, entrypoints={d.REAPPLY: 1, d.incoming.DRAW: 101}))

    for name, code in data["programs"].items():
        events = {e: bind(data, name, e) for e in code["entrypoints"] if e in d.EVENTS}
        data["tested"][name] = dict(next(iter(events.values())), events=events)
    return data


def bind(data, name, event):
    lookup = data["models"].__getitem__
    return d._bind(event, name, lookup(name), lookup, data["witnesses"], {},
                   {"unit": "card_basic", "order": "card_order"})


class Planning(unittest.TestCase):
    def test_only_relevant_declared_events(self):
        row = dict(entries={d.DEATH: 1, d.REAPPLY: 10, d.LEAVE: 15}, dependencies=[d.COST, "IsTank"])
        self.assertEqual(d.entries(row), {d.DEATH})
        row["entries"][d.incoming.DRAW] = 99
        self.assertEqual(d.entries(row), {d.DEATH, d.REAPPLY})
        row.pop("dependencies")
        self.assertEqual(d.entries(row), {d.DEATH, d.REAPPLY, d.LEAVE})

    def test_no_orphan_writer_or_unproven_subscription(self):
        data = anonymous()
        desc = data["tested"]["card_field"]
        self.assertEqual(desc["field"]["entries"], ["OnEndOfTurn"])
        self.assertTrue(desc["field"]["prepared"])
        data["programs"]["card_field"]["entrypoints"].pop("OnEndOfTurn")
        with self.assertRaisesRegex(ValueError, "no_matching_writer"):
            bind(data, "card_field", d.RESET)
        data["models"]["card_killer"]["tags"].clear()
        with self.assertRaisesRegex(ValueError, "unconfirmed_subscription"):
            bind(data, "card_killer", d.OTHER)
        data["profiles"]["card_draw"]["keywords"].remove("Destruction")
        with self.assertRaisesRegex(ValueError, "no_destruction_keyword"):
            bind(data, "card_draw", d.DEATH)

    def test_dynamic_pool_and_consumed_result_are_not_accepted(self):
        data = anonymous()
        data["programs"]["card_draw"]["steps"][0]["fn"] = "GetAllActiveStaticCards"
        with self.assertRaisesRegex(ValueError, "unknown_dynamic_pool"):
            bind(data, "card_draw", d.DEATH)
        data["programs"]["card_limiter"]["steps"][2]["args"][0] = local("set")
        with self.assertRaisesRegex(ValueError, "output_consumed"):
            bind(data, "card_limiter", d.AFTER)


@unittest.skipUnless(shutil.which("dotnet") and (alignment.HOME / "KLink.Bot").is_dir(),
                     "requires .NET and the independent offline build")
class Engine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = anonymous()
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

    def test_all_cases_independently_evaluated(self):
        for name, group in self.groups.items():
            for s in group["samples"]:
                self.assertFalse(s["issues"], (name, s["scene"]["case"], s["issues"]))
                self.assertTrue(s["experiment"]["matched"])
                self.assertFalse(any(s[k] for k in ("eligible", "effect_verified", "live_verified", "ok")))
            self.assertTrue(group["accepted"], name)

    def test_destroy_reveal_move_and_full_hand_exclusion(self):
        hit = self.sample("card_draw", d.DEATH, "revealed")
        self.assertTrue(hit["accepted"])
        self.assertEqual(hit["target"]["args"], [{"id": 42}, False])
        self.assertEqual(hit["settlement"]["moves"][0]["to"], 8)
        self.assertEqual(hit["settlement"]["changes"][0]["values"]["zone"], [1, 3])
        full = self.sample("card_draw", d.DEATH, "revealed_full")
        self.assertEqual(full["settlement"]["changes"][0]["values"]["zone"], [1, 8])
        self.assertTrue(full["overflow_only"])
        self.assertFalse(full["accepted"] or full["negative_verified"])
        concealed = self.sample("card_draw", d.DEATH, "concealed")
        self.assertTrue(concealed["target"]["reached"] and concealed["negative_verified"])
        self.assertFalse(self.sample("card_draw", d.DEATH, "revealed_suppressed")["target"]["reached"])

    def test_other_card_destroyed_needs_exact_victim_and_killer(self):
        hit = self.sample("card_killer", d.OTHER, "kill")
        self.assertEqual(hit["target"]["args"][:2], [{"id": 51}, {"id": 31}])
        self.assertEqual(hit["settlement"]["hq"], [[20, 20], [22, 20]])
        other = self.sample("card_killer", d.OTHER, "unrelated")
        self.assertTrue(other["target"]["reached"] and other["negative_verified"])
        self.assertNotEqual(other["target"]["args"][1], {"id": 31})

    def test_paid_restriction_lifted_before_moving_source(self):
        hit = self.sample("card_restrict", d.LEAVE, "paid")
        self.assertEqual(hit["target"]["args"], [8, 1])
        self.assertEqual(hit["target"]["deliveries"][0]["changes"][0]["zone"], 5)
        self.assertEqual(hit["settlement"]["changes"][0]["zone"], 8)
        self.assertEqual(hit["settlement"]["initial"]["restricted"], [True, False])
        self.assertEqual(hit["settlement"]["muted"]["restricted"], [True, False])
        self.assertEqual(hit["settlement"]["resolved"]["restricted"], [False, False])
        self.assertEqual(hit["settlement"]["paid"], 2)
        self.assertTrue(self.sample("card_restrict", d.LEAVE, "unprimed")["negative_verified"])

    def test_paid_limiter_suppressed_or_removed_but_controls_keep_capacity(self):
        for event, zone in ((d.AFTER, 8), (d.SUPPRESS, 5)):
            hit = self.sample("card_limiter", event, "paid")
            self.assertTrue(hit["accepted"])
            result = hit["settlement"]
            self.assertEqual(result["changes"][0]["zone"], zone)
            self.assertEqual(result["paid"], 2)
            self.assertEqual(result["played"], [31])
            self.assertEqual(result["initial"]["limiters"], [31])
            self.assertEqual(result["muted"]["capacity"], 2)
            self.assertEqual(result["resolved"]["capacity"], 5)
            self.assertTrue(self.sample("card_limiter", event, "bystander")["negative_verified"])

    def test_only_matched_typed_clear_evidences_a_persistent_field(self):
        hit = self.sample("card_field", d.RESET, "primed")
        self.assertTrue(hit["accepted"] and hit["counterOnly"])
        self.assertIn("explicit_prior_field_not_writer_activation", hit["experiment"]["assumptions"])
        self.assertEqual(hit["settlement"]["changes"][0]["values"],
                         {"fields": [{"fixtureFlag": {"type": 4, "value": "1"}}, {}]})
        for case in ("unprimed", "bystander", "unrelated"):
            self.assertTrue(self.sample("card_field", d.RESET, case)["negative_verified"])

    def test_suppression_alone_clears_source_fields_but_only_trigger_unbuffs(self):
        hit = self.sample("card_neighbor", d.SUPPRESS, "primed")
        self.assertTrue(hit["accepted"] and not hit["counterOnly"])
        self.assertEqual([c["id"] for c in hit["target"]["deliveries"][0]["changes"]], [2, 31])
        change, = hit["settlement"]["changes"]
        self.assertEqual(change["id"], 2)
        self.assertEqual(change["values"]["attack"], [4, 2])
        self.assertTrue(self.sample("card_neighbor", d.SUPPRESS, "unrelated")["negative_verified"])

    def test_reset_hand_card_tracks_same_instance_and_board_observer(self):
        hit = self.sample("card_reapply", d.REAPPLY, "friendly")
        self.assertEqual(hit["target"]["args"], [{"id": 51}, 51])
        change, = hit["settlement"]["changes"]
        self.assertEqual(change["id"], 51)
        self.assertEqual(change["values"]["cost"], [2, 1])
        for case in ("enemy", "off_board", "suppressed", "enemy_off_board", "enemy_suppressed"):
            self.assertTrue(self.sample("card_reapply", d.REAPPLY, case)["negative_verified"])

    def test_repeated_mutations_fail_closed_after_both_copies_changed(self):
        for mutate in (
            lambda r: r["calls"][0].update(receiver=42),
            lambda r: r["events"][0]["args"][0].update(id=42),
            lambda r: r["moves"][0].update(reason="ToTopOfDeck"),
            lambda r: r["after"]["hq"].__setitem__(0, 21),
            lambda r: r["ready"]["exits"].update(capacity=0),
            lambda r: r["trace"].pop(),
            lambda r: r["stores"].pop(),
        ):
            args = deepcopy(self.rows["card_killer", d.OTHER, "kill", 1])
            for row in args[2]:
                mutate(row)
            hit = evidence.assess(*args)
            self.assertFalse(hit["checked"] or hit["negative_verified"])
            self.assertTrue(hit["issues"])
            self.assertNotIn("unstable_observation", hit["issues"])

    def test_replay_divergence_or_control_corruption(self):
        for at, expected in ((2, "unstable_observation"), (3, "entry_not_isolated"), (4, "unstable_observation")):
            args = deepcopy(self.rows["card_draw", d.DEATH, "revealed", 1])
            for r in (args[at] if at == 3 else args[at][:1]):
                r["events"][0].update(muted=(at != 3))
            self.assertIn(expected, evidence.assess(*args)["issues"])

    def test_mirrors_and_controls_are_per_entry_and_cannot_be_substituted(self):
        group = deepcopy(self.groups["card_limiter"])
        group["samples"] = [s for s in group["samples"] if not (
            s["scene"]["event"] == d.SUPPRESS and s["scene"]["case"] == "unprimed" and s["scene"]["owner"] == 1)]
        evidence.pair(group)
        self.assertEqual(group["accepted_events"], [d.AFTER])
        for key, value in (("owner", 1), ("event", d.AFTER)):
            group = deepcopy(self.groups["card_draw"])
            sample = next(s for s in group["samples"] if s["scene"]["owner"] == 2 and s["checked"])
            (sample["scene"] if key == "owner" else sample["target"])[key] = value
            evidence.pair(group)
            self.assertFalse(group["accepted"])
        group = deepcopy(self.groups["card_draw"])
        for s in group["samples"]:
            if s["scene"]["case"] == "concealed":
                s.update(overflow_only=True, negative_verified=False, transition_observed=True)
        evidence.pair(group)
        self.assertFalse(group["accepted"])


if __name__ == "__main__":
    unittest.main()
