"""Offline consistency lab for *base actions*, kept out of full card coverage."""
from collections import Counter

from .. import revision
from ..bytecode import require
from ..static_actions.audit import NO_RULE
from ..storage import digest
from . import audit, model, scenes, _driver

PREFIX = "confirmation/positions/"
SIZE = 80
SCOPE = "physical_actions_without_card_scripts"


def _sources(subjects, catalog, seed, driver):
    return dict(subjects_sha256=digest(subjects), catalog_sha256=catalog["sha256"], driver_sha256=driver,
                build=catalog["steam_build"], seed=seed, programs=0, repeats=2, scope=SCOPE)


def plan(rows, static, inherited, catalog, home, seed):
    if not static or not inherited or catalog.get("steam_build")!=revision.BASE:
        return {}
    # Use matches established in two separate queue tasks. Do not feed their
    # outcomes into either implementation of a position transition.
    ready = [dict(r,static_actions=static["groups"][r["id"]],inherited_actions=inherited["groups"][r["id"]])
             for r in rows if r["id"] in inherited["groups"] and r.get("official_id")]
    subjects = audit.roster(ready,revision.BASE)
    source = _sources(subjects,catalog,seed,_driver.signature(home))
    profiles = {k:v["profile"] for k,v in subjects.items()}
    paths = list(scenes.plan(profiles,seed))
    return {PREFIX+f"{i//SIZE:03}":dict(source=source, profiles=profiles, paths=paths[i:i+SIZE])
            for i in range(0,len(paths),SIZE)}


def run(payload, home):
    profiles, source = payload["profiles"], payload["source"]
    driver = _driver.signature(home)
    require(source["build"]==revision.BASE and source["driver_sha256"]==driver and
            source["scope"]==SCOPE and source["programs"]==0 and source["repeats"]==2 and
            0<len(payload["paths"])<=SIZE, "position_input")
    paths = [p for _,p in payload["paths"]]
    predicted = [model.simulate(p["start"], profiles, p["steps"]) for p in paths]
    first = _driver.invoke(home,profiles,paths)
    second = _driver.invoke(home,profiles,paths)
    results = []
    for (label,p),want,observed,again in zip(payload["paths"],predicted,first,second,strict=True):
        try:
            receipt = audit.verify(want,observed,again)
        except (KeyError,ValueError) as error:
            raise ValueError(f"{label}: {error}") from error
        results.append(dict(label=label,input_sha256=digest(p),**receipt))
    require(_driver.signature(home)==driver,"position_driver")
    proof = dict(source=source,results=results,input_sha256=digest(payload))
    proof["sha256"] = digest(proof)
    return proof


def _branches(profiles, branches):
    samples = {}
    for side in (1,2):
        a,b = [branches[f"branch/{side}/{k}"] for k in ("unit","hq")]
        traces = []
        for p in (a,b):
            trace = model.simulate(p["start"],profiles,p["steps"])
            require([entry["reason"] for entry in trace["logs"]] == ["","summoning","","","","","",""],
                    "position_branch_legal")
            traces.append(trace)
        require(a["start"]==b["start"] and traces[0]["logs"][:2]==traces[1]["logs"][:2]
                and traces[0]["logs"][2]["after"]!=traces[1]["logs"][2]["after"]
                and a["steps"][3:]==b["steps"][3:], "position_branches_not_distinct")
        # Both directions are checked. Store one explicit comparison for viewing.
        if side == 1:
            samples = dict(start=a["start"],fork=2,paths=dict(zip(("unit","hq"),traces)))
    return samples


def attach(report, jobs, batches, home):
    if not jobs:
        return
    if batches.keys()!=jobs.keys():
        report["positions"] = dict(scope=SCOPE, status="incomplete",missing=sorted(jobs.keys()-batches.keys()),
                                   **NO_RULE)
        return
    subjects = audit.roster(report["cards"],report["build"])
    profiles = {k:v["profile"] for k,v in subjects.items()}
    source = _sources(subjects,report["catalog"],report["seed"],_driver.signature(home))
    expected = iter(scenes.plan(profiles,report["seed"]))
    actions, refused, families, totals = (Counter() for _ in range(4))
    labels, branches, examples = set(), {}, {}
    for key in sorted(jobs):
        data, batch = jobs[key], batches[key]
        require(digest(data)==batch["input_sha256"] and source==batch["source"]==data["source"]
                and digest(data["profiles"])==digest(profiles)
                and batch["sha256"]==digest({k:v for k,v in batch.items() if k!="sha256"}),
                "position_batch_changed")
        for (label,p),receipt in zip(data["paths"],batch["results"],strict=True):
            require(label not in labels and (label,p)==next(expected,None)
                    and label==receipt["label"] and digest(p)==receipt["input_sha256"], "position_order")
            labels.add(label)
            trace = model.simulate(p["start"],profiles,p["steps"])
            steps = trace["logs"]
            accepted = Counter(e["command"]["op"] for e in steps if e["accepted"])
            reasons = Counter(e["reason"] for e in steps if not e["accepted"])
            denied = sum(not e["accepted"] and audit._dispatch(steps[i-1]["after"] if i else
                         trace["before"],e["command"]) for i,e in enumerate(steps))
            require(receipt["trace_sha256"]==digest(trace) and len(receipt["engine_sha256"])==64
                    and receipt["steps"]==len(steps)>0 and receipt["accepted"]==dict(accepted)
                    and receipt["refused"]==dict(reasons) and receipt["engine_refused"]==denied
                    and receipt["finished"] is steps[-1]["after"]["ended"]
                    and receipt["missing_scripts"]==accepted["play"], "position_receipt")
            family = label.partition("/")[0]
            if family=="branch":
                branches[label]=p
            if family=="deny":
                require(not accepted and sum(reasons.values())==1, "position_missing_denial")
            if family=="sequence":
                require(not reasons,"position_generated_illegal")
            if family in ("edge","deny") or family in ("sequence","mixed") and family not in examples:
                examples.setdefault(family,[]).append(dict(label=label, **p, receipt=receipt))
            actions.update(accepted)
            refused.update(reasons)
            families[family]+=1
            totals.update({n:receipt[n] for n in ("steps","missing_scripts","engine_refused","finished")})
    require(next(expected,None) is None and families["pair"]==2*len(profiles)**2
            and actions.keys()==model.RECORD.keys() and totals["steps"]==sum(actions.values())+sum(refused.values())
            and totals["finished"]>0 and totals["engine_refused"]>0, "position_missing_cases")
    summary = dict(subjects=len(subjects),cases=len(labels),families=dict(families),actions=dict(actions),
                   accepted=sum(actions.values()),denied=sum(refused.values()),refused=dict(refused),
                   unfinished=len(labels)-totals["finished"], failed=0, **totals)
    result = dict(status="matched",scope=SCOPE,source=source,subjects=subjects,
                  jobs={k:v["sha256"] for k,v in batches.items()},summary=summary,
                  comparison=_branches(profiles,branches),examples=examples,
                  inheritance_verified=False, **NO_RULE)
    result["sha256"] = digest(result)
    report["positions"] = result
