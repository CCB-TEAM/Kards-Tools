"""Fresh synthetic IR and temporary database. No named card fixtures or account activity."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_catalog_contexts import _random, _local, fixture, SOURCE, OFFLINE
from kards_rules import catalog_contexts, pool_trials
from kards_rules.pool_spawns import _driver, evidence, fixtures
from kards_rules.pool_spawns.predict import BATTLE, EVENT, Generation
from kards_rules.storage import digest


def _graph():
    pg = _random()
    pg["definition"].update(selectTargetOnPlayedFromHand=False)
    for s in pg["steps"]:
        if s["op"] == "call":
            s.setdefault("outs", [])
    spawn = next(s for s in pg["steps"] if s.get("fn") == "SpawnCardInHandBySide")
    side,name,source = spawn["args"][:3]
    spawn.update(fn=BATTLE, args=[side, {"bool":False}, name, source, _local("campaign"),
                                  {"bool":True}, {"int":-1}, {"int":0}, {"bool":False}, {"bool":False},
                                  _local("spawned"), {"bool":True}],
                 outs=[dict(param=10,slot="spawned")])
    return pg


class GenerationTest(unittest.TestCase):
    def setUp(self):
        fixture.DynamicChoices.setUp(self)
        self.scene = dict(id=SOURCE,owner=1,seed=1,front=False,enemy=False,target=None,short=False)
        self.pg = _graph()
        self.rows[SOURCE]["program_sha256"] = digest(self.pg)
        self.scopes = pool_trials._scopes(self.p)

    def predict(self,scene=None,priority=()):
        return fixtures.predict(self.pg,self.p,self.scopes,scene or self.scene,{},priority)

    def test_positive_and_short(self):
        base = self.predict()[1]
        self.assertEqual(base["draws"][0]["input"], [f"card_unit_example_{i}" for i in range(5)])
        self.assertEqual(base["draws"][0]["selected"], "card_unit_example_1")
        self.assertEqual(self.predict(dict(self.scene, short=True)), (None, None))
        self.assertEqual(self.predict(dict(self.scene, owner=2))[1]["actions"][0]["location"], 6)
        self.assertTrue(base["actions"][0]["blitz"])

    def test_conditional_priority_is_opt_in(self):
        first = self.predict()[1]["draws"][0]
        special = first["input"][-1]
        self.assertEqual(self.predict(priority=[special])[1]["draws"][0],first)
        pick = next(s for s in self.pg["steps"] if s.get("fn")=="GetRandomCard")
        pick["args"][1] = {"bool":False}
        self.assertEqual(self.predict(priority=[special])[1]["draws"][0]["actual"], [special])
        self.assertEqual(self.predict()[1]["draws"][0]["actual"], first["input"])

    def test_same_seed_different_order_is_a_real_input_change(self):
        before = self.predict()
        self.scopes[False,False].reverse()
        after = self.predict()
        delta = fixtures.compare(before,after)
        self.assertTrue(delta["list_changed"] and delta["result_changed"])
        self.assertEqual(before[1]["ranges"],after[1]["ranges"])

    def test_wrong_pin_pc_output_or_argument_isolation(self):
        for item, edit in (("SpawnCardOnBattlefield", lambda x:x["outs"][0].update(param=11)),
                           ("SpawnCardOnBattlefield", lambda x:x["args"][8].update(bool=True)),
                           ("GetRandomCard", lambda x:x.update(fn="UnknownCall")),
                           ("GetRandomCard", lambda x:x["args"][1].update(bool=1)),
                           ("Array_Get", lambda x:x.update(bo=-2))):
            with self.subTest(name=item):
                self.pg = _graph()
                edit(next(s for s in self.pg["steps"] if s.get("fn")==item))
                with self.assertRaises((ValueError, KeyError)):
                    self.predict()

    def test_map_and_integer_array_keep_types(self):
        from kards_rules.pool_spawns.predict import ARRAY, MAP
        walker=Generation(self.pg,self.p,self.scopes,self.scene,alpines={})
        ref=dict(scope="instance",var="memo")
        elem={"call":"Map_Find","ctx":MAP,"args":[ref,{"int":7},_local("value")]}
        self.assertFalse(walker.expr(elem))
        walker._execute(dict(op="call",fn="Map_Add",recv=MAP,args=[ref,{"int":7},{"bool":False}],outs=[]))
        self.assertTrue(walker.expr(elem))
        self.assertIs(walker.expr(_local("value")),False)
        seq=dict(_local("m"),element_type="Int")
        def action(fn):return walker.expr(dict(ctx=ARRAY,call=fn,args=[seq,{"int":5}]))
        self.assertEqual((action("Array_Add"),action("Array_Add")), (0,1))
        self.assertTrue(action("Array_RemoveItem"))
        self.assertEqual(walker.expr(seq),[])
        with self.assertRaises(ValueError):
            walker.expr(dict(math="IsValid",args=[{"int":1}]))

    def test_case_matching_requires_actual_entry(self):
        r=dict(kind="order",entries={EVENT:32},dependencies=["GetAllActiveStaticCards",BATTLE,"GetRandomCard"])
        self.assertTrue(fixtures.matches(r))
        self.assertFalse(fixtures.matches(dict(r,entries=dict(OnDestroyed=32))))
        self.assertFalse(fixtures.matches(dict(r,kind="infantry")))

    @unittest.skipUnless(OFFLINE, "needs the local independent KLink kernel")
    def test_native_replay_and_corrupted_observations(self):
        items,_,ir,issues = catalog_contexts._projection(self.p,self.rows,{SOURCE:self.pg},self.rows)
        cases = [dict(self.scene, owner=owner,short=short) for short in (False,True) for owner in (1,2)]
        trials = [dict(c,enabled=val) for c in cases for val in (True,False)]
        raw,_ = _driver.invoke(catalog_contexts.HOME,items,trials,ir)
        again,_ = _driver.invoke(catalog_contexts.HOME,items,trials,ir)
        frames = raw["results"]
        group = dict(samples=[])
        row = dict(cost=1,entries=self.pg["entrypoints"])
        for i,t in enumerate(cases):
            p = self.predict(t)
            case = (t,p,fixtures.compare(p,p),p)
            records = [r["results"][2*i:2*i+2] for r in (raw,again)]*2
            result = evidence.assess(case,records,self.p,dict(programs={SOURCE:self.pg},issues=issues))
            self.assertFalse(result["issues"])
            group["samples"].append(result)
        evidence.pair(group)
        self.assertEqual(group["accepted_count"],2)
        positive = group["samples"][0]
        evidence.validate(positive,row)
        self.assertEqual(positive["settlement"]["generated"][0]["readback"],"object")
        self.assertTrue(group["samples"][-1]["negative_verified"])
        for alter in (lambda m:m["action"]["evidence"]["reads"][0]["ids"].reverse(),
                      lambda m:m["action"]["writes"][0].update(written=False),
                      lambda m:m["action"]["ranges"][0].update(cursor=1000),
                      lambda m:m["action"]["draws"][0].update(index=True),
                      lambda m:m["action"].update(trace="forged"),
                      lambda m:m["action"]["spawns"][0].update(actual=5),
                      lambda m:m["after"]["cards"][-1].update(slot=2),
                      lambda m:m["after"]["cards"][-1].update(keywords=[]),
                      lambda m:m["after"].update(left=2)):
            bad = deepcopy(frames[:2])
            alter(bad[0])
            with self.assertRaises(ValueError):
                evidence.verify(self.scene,self.predict(),bad,self.p,True)
        negative = deepcopy(frames[4:6])
        negative[0]["after"]["left"]+=1
        with self.assertRaises(ValueError):
            evidence.verify(cases[2],self.predict(cases[2]),negative,self.p,True)
        broken = deepcopy(positive)
        broken["settlement"]["generated"][0]["key"]="wrong"
        with self.assertRaises(ValueError):
            evidence.validate(broken,row)
        group["samples"] = group["samples"][:2]
        evidence.pair(group)
        self.assertFalse(group["accepted"])
