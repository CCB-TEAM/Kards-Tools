"""Offline controls use synthetic IR, no installed client, decks or archived programs."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, receiver_contexts as contexts
from kards_rules.receiver_contexts import plans
from kards_rules.receiver_evidence.sites import _plain
from kards_rules.storage import digest


def slot(name, scope="local"):
    return dict(var=name, scope=scope)


def call(pc, fn, args, outputs, recv=None):
    step = dict(op="call", i=pc, bo=pc, fn=fn, args=args, outs=[dict(param=i, slot=args[i]["var"]) for i in outputs])
    if recv:
        step["recv"] = recv
    return step


def assign(pc, name, expr):
    return dict(op="set", i=pc, bo=pc, dst=name, dst_scope="local", src=expr)


def instruction(pc, operation="return", **kwargs):
    return dict(op=operation, i=pc, bo=pc, **kwargs)


def example():
    name = "fixture_target_order"
    lib = slot("cardFunction", "instance")
    selected = slot("chosen")
    found = slot("exists")
    enemy = slot("opposite")
    guard = [
        call(0, plans.TARGET, [dict(self=True), found, selected], [1, 2], lib),
        instruction(1, "jumpIfNot", cond=found, to=9),
        call(2, plans.OPPOSITE, [enemy], [0], selected),
        assign(3, "canIt", dict(math=plans.COMPARE, args=[enemy, slot("side", "instance")])),
        assign(4, "targetedCard", selected), assign(5, "reasonParam1", dict(str="")),
        assign(6, "reasonParam2", dict(str="")), instruction(7, "jumpIfNot", cond=slot("canIt"), to=10),
        assign(8, "reason", dict(str="")), instruction(9), assign(10, "reason", dict(str="enemy")),
        instruction(11)]
    target, damage = slot("K2Node_Event_targetCard"), slot("amount")
    getter = "GetPlayFromHandDamage"
    block = [call(5, getter, [target, damage], [1]),
             call(6, "DamageCard", [target, damage, slot("cardID", "instance"), *[dict(bool=False)] * 3,
                                    slot("lost")], [6], lib), instruction(7)]
    p = dict(asset=name, entrypoints={plans.PLAY: 5}, steps=block,
             locals={plans.GUARD: guard, getter: [assign(0, "damage", dict(int=1)), instruction(1), instruction(2)]},
             local_inputs={plans.GUARD: [], getter: ["targetCard"]},
             local_outputs={plans.GUARD: ["canIt", "reason", "reasonParam1", "reasonParam2", "targetedCard"],
                            getter: ["damage"]},
             definition=dict(kredits=4, type="order", attack=0, defense=0, range=0, operationcost=0,
                             faction="Japan", hasGuard=False, heavyArmor=0, targetTax=0, cipher=0,
                             waitForHandTarget=False, chooseOneOptionCount=0, chooseOneSelectTargets=[],
                             innateAbilities={}, selectTargetOnPlayedFromHand=True))
    stat = dict(id=name, sha256="fixture", steam_build="fixture", reference_pinned=True, keyword_match=True,
                innate_abilities={}, target_tax=0, heavy_armor=0, effect_type=0, cipher=0, choice_targets=[],
                wait_for_hand_target=False, suppression_trigger_count=0, custom_name_indices={},
                select_target=True, trigger_count=0, keywords=[],
                stats=dict(cost=4, kind="order", attack=0, defense=0, range=0, operation_cost=0,
                           faction="Japan", rarity="Standard"))
    row = dict(id=name, compiled=True, official_status="matched", status="matched", static=stat, sha256="fixture",
               program_sha256=digest(p))
    site = dict(id=name, entry=plans.GUARD, entry_pc=0, function=plans.GUARD, method=plans.OPPOSITE, pc=2,
                program_sha256=digest(p), receiver="local", opcode=28, span=19, reference=-4, argument=None,
                consumer=plans.COMPARE, consumer_pc=3, origin="initial:GetTargetedCard#2", guard=plans.TARGET,
                shape=digest([_plain(s) for s in guard[:4]]), status="receiver_conflict",
                conflicts=[dict(owner=x, other=3-x, observed_side=3-x, receiver_side=x) for x in (1, 2)])
    ref = dict(live={name: dict(usedTriggers=[], suppressionExceptionTriggers=[])}, pinned=True)
    return row, p, [site], ref, "fixture"


def event_example():
    """Two-unit fixture, damage 3 and no slot change. No game assets."""
    row, p, sites, ref, build = example()
    name, site = row["id"], sites[0]
    row["static"].update(trigger_count=1, select_target=False)
    ref["live"][name]["usedTriggers"] = [plans.DESTROY]
    p["definition"]["selectTargetOnPlayedFromHand"] = False
    lib, giver = slot("cardFunction", "instance"), slot("cardID", "instance")
    units, picked = dict(slot("units"), element_type="Object"), slot("picked")
    marker, confirmed = dict(str="destruction"), slot("confirmed")
    who = slot("K2Node_Event_cardDestroyed")
    opposite, hq = slot("opposite"), slot("hq")
    steps = [
        instruction(0, "pushFlow", to=15),
        call(1, "GetAllUnitsOnBoard", [dict(bool=False), units], [1], lib),
        assign(2, "index", dict(math="Subtract_IntInt", args=[slot("side", "instance"), dict(int=1)])),
        call(3, "Array_Get", [units, slot("index"), picked], [2], dict(obj="/Script/Engine.Default__KismetArrayLibrary")),
        call(4, "CustomAbilityAdd", [marker, dict(giver, ctx=picked), giver, *[dict(bool=False)] * 3,
                                     slot("unused")], [6], lib),
        instruction(5),
        call(10, plans.ABILITY, [marker, giver, confirmed], [2], who),
        instruction(11, "popFlowIfNot", cond=confirmed),
        call(12, plans.OPPOSITE, [opposite], [0], who),
        call(13, plans.LOCATION, [hq, slot("hq_id"), opposite], [0, 1], lib),
        call(14, "DamageCard", [hq, dict(int=3), dict(giver, ctx=who), *[dict(bool=False)] * 3,
                                slot("lost")], [6], lib),
        instruction(15)]
    p.update(steps=steps, entrypoints={plans.PLAY: 1, plans.DESTROY: 10}, locals={}, local_inputs={}, local_outputs={})
    row["program_sha256"] = digest(p)
    site.update(entry=plans.DESTROY, entry_pc=10, function="graph", pc=12, program_sha256=digest(p),
                consumer=plans.LOCATION, consumer_pc=13, guard=plans.ABILITY, origin="event_0",
                shape=digest([_plain(s) for s in steps[6:10]]))
    return row, p, [site], ref, build


class ApprovalTests(unittest.TestCase):
    def test_unreviewed_location_or_version_never_admitted(self):
        row, p, sites, ref, build = example()
        plan = plans.plan(row, p, sites, ref, build)
        self.assertEqual((plan["damage"], plan["profile"]["cost"]), (1, 4))
        for bad in (dict(pc=1), dict(conflicts=[]), dict(receiver="self"), dict(span=0),
                    dict(entry=plans.PLAY), dict(shape=""), dict(consumer_pc=4), dict(origin="local")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plans.plan(row, p, [dict(sites[0], **bad)], ref, build)
        for args in ((row, p, sites, ref, "another"), (row, p, sites * 2, ref, build),
                     (row, p, sites, dict(ref, pinned=False), build),
                     (row, dict(p, asset="different"), sites, ref, build)):
            with self.assertRaises(ValueError):
                plans.plan(*args)
        row["static"]["stats"]["cost"] += 1
        with self.assertRaisesRegex(ValueError, "unmeasured_profile"):
            plans.plan(row, p, sites, ref, build)

    def test_scene_boundaries(self):
        template = plans.plan(*example())
        offer = list(plans.scenes(template))
        self.assertEqual(len(offer), 14)
        self.assertEqual({s["owner"] for s in offer if s["case"] == "insufficient"}, {1, 2})
        template["profile"]["select"] = False
        events = list(plans.scenes(template))
        self.assertEqual(len(events), 12)
        self.assertTrue(all(s["play"] and s["destroy"] and not s["grant"] for s in events if s["transfer"]))
        template["damage"] = None
        restricted = list(plans.scenes(template))
        self.assertEqual(len(restricted), 18)
        self.assertTrue(all(s["grant"] == s["full"] for s in restricted))
        self.assertEqual(sum(s["subject"] == 31 for s in restricted), 2)

    def test_unknowns_and_changed_replays(self):
        result = contexts.run({}, [], {"build": "mock", "isolate": {}})
        self.assertEqual(result["summary"]["pairs"], 0)
        self.assertEqual(result["repeat_runs"], 0)
        with self.assertRaisesRegex(ValueError, "replay_changed"):
            contexts._pair({}, {}, {"original": True}, {"original": 1}, 1)


@unittest.skipUnless(shutil.which("dotnet") and (alignment.HOME / "KLink.Bot").is_dir(),
                     "independent KLink and .NET required")
class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = plans.plan(*example())
        cls.cases = list(plans.scenes(cls.plan))
        profile = cls.plan["profile"]
        cls.runs, _ = contexts._driver.invoke(alignment.HOME, 125, {profile["name"]: cls.plan["program"]},
                                               [profile], cls.cases)

    def test_native_control_and_candidate_in_both_orientations(self):
        receipts = [contexts._pair(self.plan, scene, self.runs[0][i], self.runs[1][i], 125)
                    for i, scene in enumerate(self.cases)]
        result = contexts._checked(self.plan, receipts)
        self.assertEqual(result["counts"], {"effect": 4, "guard_only": 10})
        self.assertFalse(result["complete"])
        for case in receipts:
            original, candidate = case["original"], case["candidate"]
            self.assertFalse(original["played"])
            if case["result"] == "effect":
                self.assertEqual(candidate["damage"][0]["target"], case["subject"])
                self.assertEqual(candidate["kredits"][case["owner"] - 1], 8)
                damage = candidate["damage"][0]
                self.assertEqual(damage["before"] - damage["after"], 1)
            else:
                self.assertFalse(candidate["can_target"])
                self.assertFalse(candidate["played"])
                self.assertEqual(candidate["damage"], [])

    def test_same_observed_totals_do_not_mask_misdirected_receiver_or_output(self):
        first = self.runs[0][0]
        for key, change in [
            ("explicit_receiver", lambda r: r["calls"][1].update(receiver=2)),
            ("explicit_receiver", lambda r: r["stores"][2].update(value=True)),
            ("explicit_receiver", lambda r: r["calls"][-1].update(changed=True)),
            ("explicit_receiver", lambda r: r["trace"][3].update(pc=17)),
            ("explicit_receiver", lambda r: r["after"]["cards"][1].update(target=42)),
            ("explicit_receiver", lambda r: r["diagnostics"].update(unknown=1)),
            ("native_original", lambda r: r.update(played=True)),
            ("native_receiver", lambda r: r.update(faults=1)),
        ]:
            changed = deepcopy(first)
            change(changed[key])
            with self.assertRaises(ValueError):
                contexts._pair(self.plan, self.cases[0], changed, changed, 125)

    def test_play_unprepared_trigger_and_transfer_before_destroy(self):
        plan = plans.plan(*event_example())
        cases = list(plans.scenes(plan))
        profile = plan["profile"]
        runs, _ = contexts._driver.invoke(alignment.HOME, 13, {profile["name"]: plan["program"]}, [profile], cases)
        receipts = [contexts._pair(plan, scene, runs[0][i], runs[1][i], 13) for i, scene in enumerate(cases)]
        self.assertEqual(contexts._checked(plan, receipts)["counts"], {"effect": 4, "same_side": 2, "skipped": 6})
        for item in receipts:
            if item["case"] in ("no_prior_play", "unlinked", "play_only"):
                self.assertEqual(item["candidate"]["receivers"], [])
                self.assertEqual(item["candidate"]["damage"], [])
            elif item["transferred"]:
                self.assertEqual(item["candidate"]["hq"][item["owner"] - 1], 17)
                self.assertEqual(item["original"]["hq"][item["owner"] - 1], 20)
        idx = next(i for i, s in enumerate(cases) if s["transfer"])
        pair = deepcopy(runs[0][idx])
        pair["explicit_receiver"]["events"][0]["before"]["cards"][1]["owner"] = 1
        with self.assertRaisesRegex(ValueError, "wrong_before_event"):
            contexts._pair(plan, cases[idx], pair, pair, 13)


if __name__ == "__main__":
    unittest.main()
