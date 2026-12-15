"""Pure transitions, two independent engine runs, identity locks and synthetic view."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import position_trials as study, alignment, viewer
from kards_rules.position_trials import model, scenes, audit, _driver, display
from kards_rules.storage import digest
from kards_rules.position_trials.model import step, default_start, add


def face(name,kind="infantry",words=None):
    card = "card_unit_position_test_"+name
    return dict(id=card,stats=dict(kind=kind,cost=2,operation_cost=1,attack=2,defense=3,
        faction="Japan",card_set="Basic",rarity="Common",range=1 if kind in ("tank","infantry") else 2),
        keywords=sorted(words or []),innate_abilities={},cipher=0,effect_type=0,heavy_armor=0,target_tax=0)


def pool():
    rows = [face("body"),face("front","tank"),face("ranged","artillery"),face("guard",words=["Guard"]),
            face("intercept","fighter"),face("air","bomber"),face("fast","tank",["Blitz","Shock","Fury"]),
            face("wait",words=["Ambush"])]
    return {r["id"]:r for r in rows}


class PositionCases(unittest.TestCase):
    def setUp(self):
        self.profiles = pool()
        self.keys = list(self.profiles)
        self.start = default_start()
        self.one = add(self.start,self.keys[1],1,3)
        self.two = add(self.start,self.keys[0],2,6)

    def test_same_input_and_different_prefixes_are_independent(self):
        previous = deepcopy(self.start)
        trace = model.simulate(self.start,self.profiles,[step("play",self.one),step("move",self.one)])
        accepted, refused = trace["logs"]
        self.assertEqual((accepted["after"]["credits"],refused["reason"]),([8,10],"summoning"))
        self.assertEqual(accepted["after"],refused["after"])
        refused["after"]["units"].clear()
        self.assertEqual(len(accepted["after"]["units"]),2)
        self.assertEqual(previous,self.start)
        self.assertEqual(model.simulate(self.start,self.profiles,[])["before"],trace["before"])
        self.assertEqual(digest(list(scenes.branches(self.profiles,77))),
                         digest(list(scenes.branches(self.profiles,77))))

    def test_movement_attacks_and_legal_targets(self):
        s = default_start()
        source = add(s,self.keys[6],1,3)
        target = add(s,self.keys[3],2,6)
        steps=[step("play",source),step("move",source),step("attack",source,41),
               step("attack",source,target),step("attack",source,target)]
        logs = model.simulate(s,self.profiles,steps)["logs"]
        self.assertEqual([t["reason"] for t in logs],["","","guarded","",""])
        self.assertEqual([t["after"]["credits"][0] for t in logs],[8,7,7,6,5])
        self.assertEqual([t["strikes"][0]["damageAttacker"] for t in logs[-2:]],[0,2])
        self.assertEqual(logs[-1]["after"]["units"][1]["zone"],8)
        self.assertEqual(logs[-1]["options"],[step("end")])

    def test_overdraw_and_both_fatigue_and_terminal_state(self):
        edge = dict(scenes.boundaries(self.profiles,1))
        def resolve(p):
            return model.simulate(p["start"],self.profiles,p["steps"])["logs"]
        full = resolve(edge["edge/burn"])[0]["after"]
        self.assertEqual((len(full["hands"][1]),len(full["decks"][1])),(9,1))
        self.assertEqual(full["units"][-2]["zone"],8)
        exhausted = resolve(edge["edge/empty"])
        self.assertEqual([t["after"]["ended"] for t in exhausted],[False,False,True,True,True,True])
        self.assertEqual(exhausted[2]["after"],exhausted[-1]["after"])
        self.assertEqual(exhausted[-1]["after"]["winner"],1)
        self.assertFalse(exhausted[-1]["options"])

    def test_excluded_features_and_ambiguous_instances_are_not_vanilla(self):
        for field,value in (("keywords",["Extra"]),("heavy_armor",1),
                            ("effect_type",1),("innate_abilities",{"test":[0]})):
            bad = deepcopy(self.profiles)
            bad[self.keys[0]][field]=value
            with self.assertRaisesRegex(ValueError,"unconfirmed_profile"):
                model.simulate(self.start,bad,[])
        for item in (dict(self.start["units"][0]),dict(self.start["units"][0],key="unknown",id=5)):
            s = dict(self.start,units=self.start["units"]+[item])
            with self.assertRaises(ValueError):
                model.simulate(s,self.profiles,[])
        for action in ({"op":"end"},dict(op="attack",actor=True,target=41),
                       dict(op="move",actor=2,target=0,slot=3),dict(op="unknown",actor=1,target=0)):
            with self.assertRaises(ValueError):
                model.simulate(self.start,self.profiles,[action])
        s=default_start()
        add(s,self.keys[0],1,7)
        add(s,self.keys[1],2,7)
        with self.assertRaisesRegex(ValueError,"opposing_frontlines"):
            model.simulate(s,self.profiles,[])

    def test_denial_diagnostics_cannot_hide_unknown_methods_or_step_changes(self):
        pred = model.simulate(self.start,self.profiles,[step("play",self.one),step("move",self.one)])
        flow = [{k:l[k] for k in ("accepted","actions","strikes","after","options")} for l in pred["logs"]]
        raw = dict(before=pred["before"],initial_choices=pred["initial_choices"],
            logs=[dict(l,dispatched=True) for l in flow],missing={},faults=0,unsupported={},
            pending=False,spawned=False,programs_executed=0,counters=0,final=None,last_choices=None,
            diagnostics={"<card:"+self.keys[1]+">":1})
        self.assertEqual(audit.verify(pred,raw,raw)["engine_refused"],1)
        for d in ({},{"<card:unknown>":1}, dict(raw["diagnostics"],unknown=1)):
            bad = dict(raw,diagnostics=d)
            with self.assertRaisesRegex(ValueError,"unknown_diagnostic"):
                audit.verify(pred,bad,bad)
        for prop,value in (("spawned",True),("missing",{"X":1}),("programs_executed",1),("pending",0)):
            bad = dict(raw,**{prop:value})
            with self.assertRaisesRegex(ValueError,"unsupported"):
                audit.verify(pred,bad,bad)
        bad = deepcopy(raw)
        bad["logs"][1]["after"]["credits"][0]=0
        with self.assertRaisesRegex(ValueError,r"step_2:.*after.credits\[0\]"):
            audit.verify(pred,bad,bad)
        with self.assertRaisesRegex(ValueError,"position_repeat"):
            audit.verify(pred,raw,bad)

    def test_view_recreates_public_example_checks_fork_and_rejects_private_replacement(self):
        sorted_pool = dict(sorted(self.profiles.items()))
        subjects = {k:dict(profile=v,title="account=never-embed") for k,v in sorted_pool.items()}
        sample = study._branches(sorted_pool,dict(scenes.branches(sorted_pool,15)))
        p = dict(status="matched",subjects=subjects,scope=study.SCOPE,
                 source=dict(build="27198077",seed=15,subjects_sha256=digest(subjects)),
                 summary=dict(cases=11),comparison=sample)
        p["sha256"]=digest(p)
        report = dict(positions=p,build="27198077",seed=15)
        result = display.project(report,viewer._text,viewer._counts)
        a,b=result["paths"]
        self.assertEqual(a[:3],b[:3])
        self.assertNotEqual(a[3]["values"],b[3]["values"])
        self.assertNotIn("never-embed",str(result))
        p["comparison"]["paths"]["unit"]["before"]["hq"][1]=10
        del p["sha256"]
        p["sha256"]=digest(p)
        with self.assertRaisesRegex(ValueError,"position_example_modified"):
            display.project(report,viewer._text,viewer._counts)

    def test_incomplete_batch_cannot_be_displayed_or_change_grade(self):
        report = dict(cards=[dict(grade="red")])
        study.attach(report, {"a":{}, "b":{}}, {"a":{}}, None)
        self.assertEqual(report["positions"]["missing"],["b"])
        self.assertFalse(report["positions"]["executable"])
        self.assertIsNone(display.project(report,None,None))
        self.assertEqual(report["cards"],[dict(grade="red")])

    @unittest.skipUnless(shutil.which("dotnet") and (alignment.HOME/"KLink.Bot").is_dir(),
                         "isolated KLink checkout and .NET required")
    def test_mirror_sequence_matrix_against_isolated_engine(self):
        items = dict(scenes.boundaries(self.profiles,0))
        items.update(scenes.branches(self.profiles,9))
        items.update(scenes.pairs(self.profiles,12))
        for i in range(8):
            items[str(i)] = scenes.varied(self.profiles,i,negatives=i%2==1)
        for at in range(0,len(items),study.SIZE):
            paths=list(items.items())[at:at+study.SIZE]
            proof=study.run(dict(source=dict(build="27198077",programs=0,repeats=2,scope=study.SCOPE,
                driver_sha256=_driver.signature(alignment.HOME)),profiles=self.profiles,paths=paths),alignment.HOME)
            self.assertEqual([k for k,p in paths],[r["label"] for r in proof["results"]])
            for item in proof["results"]:
                if item["label"].startswith("deny/"):
                    self.assertFalse(item["accepted"])
