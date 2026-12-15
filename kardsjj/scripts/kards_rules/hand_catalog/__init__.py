"""Paired catalog selection and paid follow-up probes for the offline simulator."""
from collections import Counter

from .. import alignment, inventory, kernel_bridge as bridge, more_helpers, pool, static_evidence
from ..bytecode import require
from ..storage import digest
from ..turn_contexts import _group
from . import _driver, evidence, fixtures


MODES=("official","official","client","client")
VARIANTS=("original","withheld","low","high")
HAND_CONTROL="withheld_low"


def context_info(home=alignment.HOME):
    return dict(driver_sha256=_driver.signature(bridge._home(home)),modes=list(MODES),
                variants=list(VARIANTS),additional_hand_control=HAND_CONTROL)


def summary(result):
    groups=result["groups"]
    rows=[s for g in groups.values() for s in g["samples"]]
    compared=[s["settlement"] for s in rows if s.get("settlement")]
    priced=[s for s in compared if s["cost"]]
    accepted=[s for s in rows if s["accepted"]]
    family=Counter(g["predicate"]["family"] for g in groups.values() if g["accepted"])
    return dict(tested=len(groups),cases=len(rows),effect_cards=sum(g["accepted"] for g in groups.values()),
                accepted=len(accepted),mirrors=len(accepted)//2,negative=sum(s["negative_verified"] for s in rows),
                paid=len(priced),replayed=len(compared),official_client_differences=len(result["differences"]),
                different_lists=sum(s["sensitivity"]["list_changed"] for s in priced),
                changed_selections=sum(s["sensitivity"]["result_changed"] for s in priced),
                confirmed_changed_selections=sum(r["settlement"]["sensitivity"]["result_changed"] for r in accepted),
                tag_sensitive=sum(any(q["stress"] and q["stress"]["changes_output"]
                                      for t in (s,s["client"]) for q in t["choices"]) for s in priced),
                replies=sum(len(s["selected"]) for s in priced),
                isolated=sum(bool(s["issues"]) for s in rows),families=dict(family),
                issues=dict(Counter(k for s in rows for k in s["issues"])),
                unavailable={k:g["status"] for k,g in groups.items() if not g["samples"]},
                incomplete={k:g["issues"] for k,g in groups.items() if g["issues"]},
                effect_verified=False,output_verified=False)


def _arms(scene):
    modes=[(True,"original"),(False,"original"),(True,"low"),(True,"high")]
    if scene["hand"]:
        modes.append((False,"low"))
    return [dict(scene,enabled=e,variant=m) for e,m in modes]


def _execute(groups,data,home,helpers,seed):
    driver=_driver.signature(home)
    restores={}
    for start in range(0,len(data["trials"]),18):
        trials=data["trials"][start:start+18]
        tests=[test for t in trials for test in _arms(t)]
        live=[]
        for j,source in enumerate(("entries","alternate")):
            tags=data["facets"][j]["labels"]["labels"] if data["facets"] else {}
            runs,version=_driver.invoke(home,seed,data[source],tests,data["ir"],tags)
            require(len(runs)==2 and version==driver, "unverified_hand_catalog_driver")
            for r in runs:
                require(r["tags"]=={k:sorted(v) for k,v in tags.items()} and len(r["results"])==len(tests)
                        and r["restores"].keys()=={s["id"] for s in trials},"unbound_catalog_batch")
                for n,current in r["restores"].items():
                    pg=data["programs"][n]
                    first=pg["steps"][0]
                    if current:
                        require(first["op"]=="pushFlow" and set(current)<=pg["entrypoints"].keys()
                                and all(v==first["to"] for v in current.values()),"unknown_dispatch_return")
                    require(restores.setdefault(n,current)==current,"unstable_dispatch_return")
                live.append(r["results"])
        offset=0
        for trial in trials:
            end=offset+len(_arms(trial))
            a,b,c,d=[run[offset:end] for run in live]
            item=evidence.assess(trial,(a,b),(c,d),data,helpers)
            groups[trial["id"]]["samples"].append(item)
            offset=end
        del live,runs
    return driver,restores


def observe(cards,catalog,helpers,*,seed,manifest=inventory.STEAM,home=alignment.HOME,targets=None):
    manifest,home=pool._local(manifest),pool._local(home)
    rows={r["id"]:r for r in cards}
    require(len(rows)==len(cards),"duplicate_hand_subject")
    db=pool.build_pool(cards,catalog,home=home)
    require(db["complete"] and db["build"]==inventory._build(manifest)==helpers["source"]["steam_build"],
            "unverified_hand_pool")
    available={k for k,r in rows.items() if r.get("official_id") and r.get("compiled") and r.get("grade")=="red"
               and not r.get("executable") and fixtures.matches(r)}
    names=sorted(bridge._explicit_names(sorted(available) if targets is None else targets,seed))
    require(set(names)<=available and len(set(names))==len(names),"invalid_hand_subject")
    groups={n:_group(n,rows[n]) for n in names}
    data=fixtures.prepare(names,rows,db,seed,helpers,home,manifest)
    driver,restored=_execute(groups,data,home,helpers,seed)
    for n,g in groups.items():
        g.update(current_cost=rows[n]["cost"],status=data["failures"].get(n,"sampled"),
                 predicate=data["predicates"].get(n),cases_sha256=digest([s["scene"] for s in g["samples"]]),
                 program_sha256=rows[n]["program_sha256"])
        evidence.pair(g)
        for sample in g["samples"]:
            if sample["accepted"]:
                evidence.validate(sample,rows[n])
    require(_driver.signature(home)==driver and static_evidence.load_reference(home)["pinned"]
            and inventory._build(manifest)==db["build"] and alignment.load_index(home)[1]==more_helpers.IR_DIGEST,
            "hand_catalog_inputs_changed")
    result=dict(build=db["build"],seed=seed,groups=groups,driver_sha256=driver,source=helpers["source"],
                mode_order=list(MODES),perturbation_order=list(VARIANTS),additional_hand_control=HAND_CONTROL,
                catalog_sha256=db["catalog_sha256"],restored_returns=restored,differences=data["differences"],
                isolated_inputs=[{k:f[k] for k in ("summary","tag_sha256","isolated_sha256","driver_sha256")}
                                 for f in data["facets"]],projection_sha256=digest(data["entries"]),
                alternate_sha256=digest(data["alternate"]),programs_sha256=digest(data["programs"]),
                unavailable=data["failures"],registration_inferred=True,
                eligible=False,live_verified=False,effect_verified=False,output_verified=False)
    result["summary"]=summary(result)
    return result
