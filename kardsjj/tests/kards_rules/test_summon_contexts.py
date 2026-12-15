"""Exercise the VM's real integer slot, the control arm and falsified creation receipts."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/"scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_veteran_profiles import _profile
from kards_rules import alignment, inventory, summon_contexts as summon
from kards_rules.summon_contexts import _driver, evidence, fixtures as fx, receipts, selection
from kards_rules.storage import digest


KERNEL = bool(shutil.which("dotnet") and (alignment.HOME/"KLink.Bot").is_dir())
REPORT = ROOT/"data/kards-rules/27198077/27198077-45a8e6ee867a6475fecc/report.json"


def synthetic():
    n, child = "card_unit_spawn_sample", "card_unit_spawn_child"
    args = [dict(var="side", scope="instance"), dict(name=child), dict(var="cardID", scope="instance"),
            dict(bool=True), dict(bool=False), dict(bool=False), dict(str=""),
            dict(var="description", scope="local"), dict(int=0), dict(var="created", scope="local")]
    pg = dict(steps=[dict(i=10, bo=10, op="call", fn=fx.HAND, args=args, outs=[],
                          recv=dict(var="cardFunction", scope="instance")),
                     dict(i=20, bo=20, op="return")], entrypoints={fx.PLAY:10})
    pred = fx.classify(pg, dict(spawn=dict(hand_routine=283,hand_arity=10)))
    data = dict(programs={n:pg}, staged={n:pg}, definitions={n:_profile(n), child:_profile(child)}, roles={},
                dormant={n:[]}, opaque={}, predicates={n:pred})
    return data, dict(fx._case(n,data,"normal"),owner=1)


class IndependentSelection(unittest.TestCase):
    def test_only_reachable_play_spawns_are_scheduled(self):
        row = dict(entries={fx.PLAY:10}, dependencies=[fx.HAND], hand_scope=dict(functions=[fx.HAND]))
        self.assertTrue(fx.matches(row))
        for methods in (["selectTargetFromHand"], [fx.HAND,"DrawSpecificCardFromDeckBySide"]):
            self.assertFalse(fx.matches(dict(row,hand_scope=dict(functions=methods))))
        self.assertFalse(fx.matches(dict(row,entries={"OnEnterPlay":15})))

    def test_wrong_shape_does_not_bind_an_id(self):
        data, scene = synthetic()
        pg = data["staged"][scene["name"]]
        for index, bad in ((2,dict(int=12)), (9,dict(bool=False)), (9,dict(var="x",scope="instance"))):
            changed = deepcopy(pg)
            changed["steps"][0]["args"][index] = bad
            with self.assertRaises(ValueError):
                fx.classify(changed,dict(spawn=dict(hand_routine=283,hand_arity=10)))
        with self.assertRaises(ValueError):
            fx.classify(pg, dict(spawn=dict(hand_routine=282,hand_arity=10)))

    def test_identity_does_not_collapse_by_name_or_include_an_enemy_duplicate(self):
        state = dict(active=1, deck=[71,63,46], battle=[46,63,55,71], enemy_deck=[55,52],
                     units=[dict(id=k,name="order" if k==52 else "unit",owner=2 if k in (52,55) else 1,
                                 zone=2 if k in (52,55) else 1,words=["Destruction"]) for k in (46,63,55,71,52)])
        data = dict(definitions={"unit":dict(stats=dict(kind="infantry",faction="Soviet")),
                                 "order":dict(stats=dict(kind="order",faction="Soviet"))})
        self.assertEqual([46,63,71], selection.choices(state,data,"infantry"))
        self.assertEqual([71,63,46], selection.choices(state,data,"destruction"))
        self.assertEqual([52], selection.choices(state,data,"enemy_order"))
        data["definitions"]["unit"]["stats"]["faction"]="USA"
        self.assertEqual([], selection.choices(state,data,"infantry"))
        self.assertEqual([], selection.choices(state,data,"destruction"))


@unittest.skipUnless(KERNEL, "requires independent local kernel")
class IsolatedEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, scene = synthetic()
        cls.scenes = [scene,dict(scene,enabled=False),dict(scene,owner=2),dict(scene,pack="short",slots=1)]
        cls.runs, cls.signature = _driver.invoke(alignment.HOME, 101, list(cls.data["definitions"].values()),
                                                 cls.scenes, cls.data["staged"], modes=summon.MODES)
        cls.rows = cls.runs[0]["cases"]

    def test_native_hand_dispatch_returns_a_reference_and_the_vm_stores_the_id(self):
        self.assertEqual(self.signature, summon.context_info()["driver_sha256"])
        self.assertEqual(digest(self.runs[0]), digest(self.runs[1]))
        for i in (0,2):
            row = self.rows[i]
            receipts.inspect(row,self.scenes[i],self.data)
            self.assertTrue(row["checks"][0]["is_object"])
            self.assertTrue(row["outputs"][0]["is_integer"])
            self.assertFalse(row["outputs"][0]["is_object"])
            self.assertEqual(7001,row["outputs"][0]["value"])
            self.assertEqual(2,row["before"]["credits"])
            self.assertEqual(0,row["after"]["credits"])
            unit = row["checks"][0]["added"][0]
            self.assertTrue(unit["same"] and unit["returned"])
            self.assertEqual(self.scenes[i]["owner"]+2,unit["unit"]["zone"])

    def test_deny_missing_credits_and_withhold_only_the_effect(self):
        control, denied = self.rows[1],self.rows[3]
        for i in (1,3):
            receipts.inspect(self.rows[i],self.scenes[i],self.data)
            self.assertFalse(self.rows[i]["created"])
        self.assertEqual(0, control["after"]["credits"])
        self.assertTrue(control["acted"])
        self.assertEqual(denied["initial"],denied["after"])
        self.assertFalse(denied["acted"])

    def test_incorrect_slot_type_and_incomplete_dispatch_cannot_pass(self):
        for edit in (lambda r:r["outputs"][0].update(is_object=True,is_integer=False),
                     lambda r:r["outputs"][0].update(value=7002),
                     lambda r:r["receipts"][0].update(source=42),
                     lambda r:r["target_queries"].append({"direct":True}),
                     lambda r:r.update(stop_further_actions=True),
                     lambda r:r["state_issues"].update(unknown=1)):
            row = deepcopy(self.rows[0])
            edit(row)
            with self.assertRaises(ValueError):
                receipts.inspect(row,self.scenes[0],self.data)

    def test_anonymous_creation_without_its_expected_child_callback_cannot_earn_credit(self):
        row = self.rows[0]
        self.assertTrue(row["created"])
        self.assertFalse(row["state_issues"])
        # This tiny synthetic program has no child discount. An observed object is insufficient.
        from kards_rules.summon_contexts import states
        data = dict(self.data,profiles={k:dict(differing_fields=[],suppression_trigger_count=0)
                                         for k in self.data["definitions"]},static_only={self.scenes[0]["witness"]:"hash"})
        with self.assertRaisesRegex(ValueError,"unknown_entry_discount"):
            states.settle(row,row["windows"][0],data,101)


@unittest.skipUnless(KERNEL and REPORT.is_file() and inventory.STEAM.exists(), "requires matching local snapshot")
class CurrentSnapshot(unittest.TestCase):
    def test_full_play_copy_lifecycle_and_adversarial_receipts(self):
        old = json.loads(REPORT.read_bytes())
        if inventory._build(inventory.STEAM)!=old["build"]:
            raise unittest.SkipTest("client changed since archived batch")
        checksum = digest(old["cards"])
        report = summon.observe(old["cards"], old["catalog"], old["helpers"], seed=27198077)
        self.assertEqual(checksum,digest(old["cards"]))
        self.assertEqual(summon.context_info()["driver_sha256"],report["driver_sha256"])
        self.assertEqual(summon.summary(report),report["summary"])
        for k, v in dict(tested=23, cases=136, effect_cards=11, accepted=62, mirrors=31, generated=80, hand=58,
                         support=20, front=2, negative=56, discarded=38, suppressed=22, rng=12, issues={},
                         incomplete={}, isolated=dict(over_capacity=10,front_argument_unassigned=2,occupied_slot=6)).items():
            self.assertEqual(v,report["summary"][k],k)
        self.assertEqual("cb7d911baea0066adc41d5cee322dde1e20a88d224213ad2a280ef5610eb7a66",digest(report["groups"]))
        for group in report["groups"].values():
            cloned = deepcopy(group)
            evidence.pair(cloned)
            self.assertEqual(digest(group),digest(cloned))
            for row in cloned["samples"]:
                self.assertFalse(row["effect_verified"] or row["output_verified"] or row["eligible"])
                if row["isolated"]:
                    self.assertFalse(row["accepted"])
        group = report["groups"]["card_event_hammer_home"]
        self.assertEqual(["normal","normal"],[r["scene"]["pack"] for r in group["samples"] if r["accepted"]])
        for edit in (lambda r:r["settlement"]["generated"][0].update(integer_readback=False),
                     lambda r:r["settlement"]["generated"][0].update(id=22),
                     lambda r:r["settlement"]["generated"][0].update(zone=5),
                     lambda r:r["settlement"].update(cost=0),
                     lambda r:r["experiment"].update(repeats=[]),
                     lambda r:r.update(transition_observed=False)):
            clone = deepcopy(group)
            edit(next(r for r in clone["samples"] if r["accepted"]))
            evidence.pair(clone)
            self.assertFalse(clone["accepted"])
        missing = deepcopy(group)
        missing["samples"].pop()
        evidence.pair(missing)
        self.assertFalse(missing["accepted"])
        memory = report["groups"]["card_event_mother_russia"]
        event = next(r for r in memory["samples"] if r["accepted"])
        self.assertEqual([22],event["settlement"]["selected"])
        self.assertEqual("OnOtherCardDestroyed",event["settlement"]["signals"][0]["name"])
        self.assertEqual("JSON_AddToIntArray",event["experiment"]["returns"][0]["fn"])
        self.assertEqual(["card_unit_t_34"],list(report["static_only"]))


if __name__=="__main__":
    unittest.main()
