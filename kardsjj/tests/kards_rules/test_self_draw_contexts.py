"""Only generated mini programs. No installed game data, recorded reports or player information."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, self_draw_contexts as probe
from kards_rules.self_draw_contexts import _driver, declarations as d, evidence
from kards_rules.self_draw_contexts.operations import Model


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


def array_items(items):
    return dict(call="Array_Length", ctx=ARRAY, args=[local(items)])


def make_card(data, name, *, cost=2, op=1, kind="infantry", code=None, tags=(), proofs=()):
    profile = dict(id=name, stats=dict(kind=kind, faction="Poland", card_set="Basic", rarity="Common",
                   attack=2 if kind=="infantry" else 0, defense=4 if kind=="infantry" else 0,
                   operation_cost=op, range=int(kind=="infantry"), cost=cost),
                   keywords=[], observers=list(tags), suppression=[], heavy_armor=0, effect_type=0,
                   cipher=0, target_tax=0, innate_abilities={}, select_target=False, wait_for_hand_target=False,
                   choice_targets=[], custom_name_indices={})
    data["profiles"][name] = profile
    data["categories"][name] = "active"
    data["definitions"].append(profile)
    data["models"][name] = dict(profile=profile, code=code, tags=list(tags), exceptions=[], integers={}, literals=[],
                                proofs=list(proofs))
    if code:
        data["programs"][name] = code


def anonymous():
    names = {str(n): "card_fixture_"+str(n) for n in (2, 3, 4)}
    data = dict(tested={}, models={}, programs={}, profiles={}, definitions=[], categories={}, failed={},
                witnesses=names, prior="card_prior")
    for n, name in names.items():
        make_card(data, name, op=int(n))
    paid = call(10, "DrawCardsFromDeckBySide", [UID, SIDE, dict(int=1), dict(bool=False), dict(bool=False)], "drawn")
    paid["args"].append(dict(float=0.4000000059604645))
    make_card(data, "card_prior", code=dict(asset="card_prior", entrypoints={"OnPlayedFromHand": 10},
              steps=[paid, step(11, "return")]))
    steps = [
        call(1, "IsLocatedInHand", [], "received", None), require_true(2, local("received")),
        call(3, "GetAllUnitsOnBoard", [dict(bool=False)], "units"),
        require_true(4, calc("Greater_IntInt", array_items("units"), dict(int=2))),
        call(5, "Array_Get", [local("units"), dict(int=2)], "other", ARRAY),
        require_true(6, calc("EqualEqual_ByteByte", dict(SIDE, ctx=local("other")), SIDE)),
        call(7, "getTotalOperationCost", [], "operation", local("other")),
        require_true(8, calc("GreaterEqual_IntInt", local("operation"), dict(int=3))),
        call(9, "isBuffedByCard", [UID], "buffed", SELF),
        require_true(10, calc("Not_PreBool", local("buffed"))),
        call(11, "ChangeKreditCost", [SELF, UID, dict(int=-3), dict(int=0), dict(bool=False)], "adjusted"),
        step(99, "return"), step(110, "jump", to=1)]
    make_card(data, "card_cost", cost=7, code=dict(asset="card_cost", steps=steps, entrypoints={d.DRAW:1, d.SPAWN:110}),
              proofs=[dict(fn="ChangeKreditCost", index=11)])
    steps = [call(1, "IsLocatedInHand", [], "hand", None), require_true(2, local("hand")),
             call(3, "GetCardsPlayedFromHandThisTurn", [], "history"),
             require_true(4, calc("Greater_IntInt", array_items("history"), dict(int=0))),
             call(5, "Array_Get", [local("history"), dict(int=0)], "previous", ARRAY),
             call(6, "GetCardFromID", [local("previous")], "unit"),
             call(7, "IsSameSideUnit", [SIDE], "friendly", local("unit")),
             step(8, "set", dst="otherUnitPlayed", dst_scope="instance", src=local("friendly")),
             step(99, "return"), step(110, "jump", to=1), step(120, "return")]
    decision = [require_true(0, field("otherUnitPlayed"), 10)]
    outputs = ["blocked", "reason", "reasonParam1", "reasonParam2"]
    for i, blocked in ((1, True), (10, False)):
        values = [dict(bool=blocked), dict(str="must_be_first_unit_deployed" if blocked else ""), dict(str=""), dict(str="")]
        decision.extend(step(j, "set", dst=k, dst_scope="local", src=value)
                        for j, (k, value) in enumerate(zip(outputs, values), i))
        decision.append(step(i+4, "return"))
    make_card(data, "card_guard", tags=[d.PLAYED], code=dict(asset="card_guard", steps=steps,
              entrypoints={d.DRAW:1, d.SPAWN:110, d.PLAYED:120}, locals={d.BLOCK:decision},
              local_inputs={d.BLOCK:[]}, local_outputs={d.BLOCK:outputs}))
    tag = dict(struct="/Script/GameplayTags.GameplayTag", array=[dict(name=d.TAG)])
    affected = field("affectedCardID")
    steps = [require_true(1, calc("EqualEqual_ByteByte", local("K2Node_Event_deckSide"), SIDE)),
             require_true(2, calc("Greater_IntInt", field("enterPlayOnTurn"), dict(int=6))),
             require_true(3, calc("Greater_IntInt", affected, dict(int=0)), 5),
             call(4, d.REMOVE, [tag, affected, UID, dict(bool=False)], "removed"),
             call(5, "GetDeckByside", [SIDE], "deck"),
             call(6, "Array_Get", [local("deck"), dict(int=0)], "top", ARRAY),
             step(7, "set", dst="affectedCardID", dst_scope="instance", src=local("top")),
             call(8, d.ADD, [tag, affected, UID], "added"), step(99, "return")]
    make_card(data, "card_tag", kind="order", op=0, tags=[d.DECK],
              code=dict(asset="card_tag", steps=steps, entrypoints={d.DECK:1}))
    marker = dict(str=d.COPY)
    read = call(5, "JSON_GetBool", [local("old"), marker], "marked")
    read["args"].append(local("found"))
    read["outs"].append(dict(slot="found", param=3))
    steps = [
        call(1, "GetAllCards", [], "all"),
        call(2, "Array_Get", [local("all"), dict(int=16)], "old", ARRAY),
        require_true(3, calc("NotEqual_IntInt", dict(UID, ctx=local("old")), UID)),
        require_true(4, calc("EqualEqual_ByteByte", dict(SIDE, ctx=local("old")), SIDE)),
        read, require_true(6, local("marked")),
        call(7, "JSON_SetBool", [SELF, marker, dict(bool=True)], "written"),
        step(8, "call", fn="PersistCustomFields", args=[UID, dict(bool=False)], outs=[], recv=LIB),
        step(99, "return"), step(110, "jump", to=1)]
    make_card(data, "card_copy", tags=[d.CREATE], code=dict(asset="card_copy", steps=steps,
              entrypoints={d.CREATE:1, d.SPAWN:110}))
    for name in ("card_cost", "card_guard", "card_tag", "card_copy"):
        events = {}
        for k in data["programs"][name]["entrypoints"]:
            if k in (*d.EVENTS, d.CREATE):
                events[k] = d._bind(k, data["models"][name], names, data["prior"])
        data["tested"][name] = dict(next(iter(events.values())), events=events)
    return data


class Conditions(unittest.TestCase):
    def test_unverified_target_and_used_return_rejected(self):
        data = anonymous()
        model = data["models"]["card_tag"]
        model["tags"] = []
        with self.assertRaisesRegex(ValueError, "unknown_deck_callback"):
            d._bind(d.DECK, model, data["witnesses"], data["prior"])
        model["tags"] = [d.DECK]
        model["code"]["steps"].insert(-1, require_true(9, local("added")))
        with self.assertRaisesRegex(ValueError, "output_consumed"):
            d._bind(d.DECK, model, data["witnesses"], data["prior"])

    def test_wrong_explicit_receiver_and_missing_cost_binding(self):
        for error in ("unknown_operation_cost", "unbound_cost_result"):
            data = anonymous()
            scene = next(s for s in d.scenes(data) if s["name"] == "card_cost")
            if error == "unknown_operation_cost":
                data["programs"]["card_cost"]["steps"][6]["recv"] = SELF
            else:
                data["models"]["card_cost"]["proofs"] = []
            with self.assertRaisesRegex(ValueError, error):
                Model(data, scene, 5, "native").parent_action()

    def test_private_field_write_alone_is_not_a_persisted_change(self):
        row = dict(legality=None)
        scene = dict(subject=9001, event=d.CREATE)
        delta = [dict(id=9001, values=dict(variables=[{}, {"dragonSlayerPlayed": False}]))]
        target = dict(deliveries=[dict(changes=delta)])
        self.assertFalse(evidence._contrast(scene, "copy", row, row, target, delta))
        delta[0]["values"]["variables"][1]["dragonSlayerPlayed"] = True
        with self.assertRaisesRegex(ValueError, "unknown_copy_scratch"):
            evidence._contrast(scene, "copy", row, row, target, delta)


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

    def test_cost_and_playability_are_both_changed(self):
        for event in (d.DRAW, d.SPAWN):
            row = self.sample("card_cost", event, "threshold")
            self.assertTrue(row["accepted"], row["issues"])
            self.assertTrue(row["settlement"]["legality"]["can_play"])
            self.assertFalse(row["settlement"]["control_legality"]["can_play"])
            self.assertFalse(any(row[k] for k in ("eligible", "live_verified", "effect_verified", "ok")))
            for case in ("below", "opponent", "empty", "full"):
                self.assertTrue(self.sample("card_cost", event, case)["negative_verified"])

    def test_paid_history_only_blocks_new_instance_and_no_full_hand_activation(self):
        for event, uid in ((d.DRAW, 7), (d.SPAWN, 9001)):
            row = self.sample("card_guard", event, "played")
            self.assertTrue(row["accepted"], row["issues"])
            self.assertEqual(row["target"]["source"], uid)
            self.assertEqual(row["settlement"]["played"], [51])
            self.assertEqual(row["settlement"]["paid"], 2)
            self.assertTrue(row["settlement"]["queries"][0]["outputs"]["blocked"])
            self.assertTrue(row["settlement"]["control_legality"]["can_play"])
            self.assertTrue(self.sample("card_guard", event, "empty")["negative_verified"])
            full = self.sample("card_guard", event, "full")
            self.assertTrue(full["negative_verified"])
            self.assertIsNone(full["settlement"]["legality"])

    def test_top_tag_moves_twice_in_order(self):
        r = self.sample("card_tag", d.DECK, "twice")
        self.assertTrue(r["accepted"], r["issues"])
        self.assertEqual(r["settlement"]["tag_reads"], [dict(top=7, tagged=[7]), dict(top=8, tagged=[8])])
        self.assertEqual(r["settlement"]["control_tag_reads"], [dict(top=7, tagged=[6]), dict(top=8, tagged=[6])])
        self.assertEqual(len(r["target"]["deliveries"]), 2)
        self.assertTrue(self.sample("card_tag", d.DECK, "expired")["negative_verified"])

    def test_no_exchange_of_controls_across_entries_or_owners(self):
        g = deepcopy(self.groups["card_guard"])
        g["samples"] = [s for s in g["samples"] if not (s["scene"]["owner"] == 2
                        and s["scene"]["event"] == d.DRAW and s["scene"]["case"] == "empty")]
        evidence.pair(g)
        self.assertEqual(g["accepted_events"], [d.SPAWN])

    def test_copy_from_prior_instance_fires_on_creation_not_again_on_arrival(self):
        r = self.sample("card_copy", d.CREATE, "marked")
        self.assertTrue(r["accepted"], r["issues"])
        self.assertTrue(r["counterOnly"])
        self.assertEqual(r["active"]["fn"], "SpawnCardInDeckBySide")
        self.assertEqual(r["settlement"]["decks"][0], [6, 7, 8, 9001])
        self.assertGreater(r["settlement"]["cursor"], 0)
        self.assertEqual([s["source"] for s in r["target"]["deliveries"]], [9001])
        self.assertTrue(self.sample("card_copy", d.SPAWN, "marked")["negative_verified"])
        self.assertTrue(self.sample("card_copy", d.CREATE, "opponent")["negative_verified"])
        args = deepcopy(self.rows["card_copy", d.CREATE, "marked", 1])
        for row in args[3]:
            row["events"][0]["muted"] = True
        self.assertTrue(evidence.assess(*args)["issues"])

    def test_repeated_tampering_is_not_independent_verification(self):
        for mutation in (lambda r: r["legality"].update(can_play=True),
                         lambda r: r["events"][-1]["outputs"].update(blocked=False),
                         lambda r: r["after"].update(played=[]),
                         lambda r: r["calls"][-1].update(receiver=9001),
                         lambda r: r["ready"]["kredits"].reverse(),
                         lambda r: r["trace"].pop()):
            args = deepcopy(self.rows["card_guard", d.SPAWN, "played", 1])
            for row in args[2]:
                mutation(row)
            self.assertTrue(evidence.assess(*args)["issues"])


if __name__ == "__main__":
    unittest.main()
