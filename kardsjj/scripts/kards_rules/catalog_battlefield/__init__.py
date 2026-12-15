"""Compare paid and triggered battlefield emissions under both complete local roster interpretations."""
from collections import Counter

from .. import alignment,inventory,more_helpers,pool,static_evidence
from ..bytecode import require
from ..storage import digest
from ..turn_contexts import _group
from . import _driver,evidence,fixtures


MODES=("official","official","client","client")
VARIANTS=("active","withheld","registration","original_pin","tag_contrast")


def context_info(home=alignment.HOME):
    return dict(driver_sha256=_driver.signature(home),modes=list(MODES),variants=list(VARIANTS))


def summary(batch):
    groups=batch["groups"]
    cases=[s for g in groups.values() for s in g["samples"]]
    active=[s for s in cases if s["accepted"]]
    return dict(tested=len(groups),cases=len(cases),accepted=len(active),mirrors=len(active)//2,
                effect_cards=sum(g["accepted"] for g in groups.values()),
                negative=sum(s["negative_verified"] for s in cases),
                generated=sum(len(s["settlement"]["generated"]) for s in active),
                different_lists=sum(s["pool_test"]["list_changed"] for s in cases),
                changed_selections=sum(s["pool_test"]["result_changed"] for s in cases),
                official_client_differences=len(batch["differences"]),
                methods=dict(Counter(s["scene"]["event"] for s in active)),
                table_reads=sum(bool(s["settlement"]["combo"]) for s in active),
                source_tags=sum(bool(s["settlement"]["tags"]) for s in active),
                isolated=sum(bool(s["issues"]) for s in cases),
                issues=dict(Counter(i for s in cases for i in s["issues"])),unavailable=batch["unavailable"])


def _execute(data,home):
    driver=_driver.signature(home)
    restores={}
    scenes=[c[0] for c in data["cases"]]
    arms=[dict(t,enabled=v,mode="spawn") for t in scenes for v in (True,False)]
    def run(source,trials,programs="ir"):
        if not trials:
            return []
        batch,fingerprint=_driver.invoke(home,data[source],trials,data[programs])
        require(fingerprint==driver and len(batch["results"])==len(trials) and
                set(batch["restores"])=={t["id"] for t in trials},"different_catalog_batch")
        for key,result in batch["restores"].items():
            graph=data[programs][key]["steps"]
            require(restores.setdefault(key,result)==result and
                    (not result if graph[0]["op"]!="pushFlow" else
                     result[data["predicates"][key]["event"]]==graph[0]["to"]),"unstable_dispatch")
        return batch["results"]
    first=run("entries",arms)
    repeat=run("entries",arms)
    second=run("alternate",arms)
    again=run("alternate",arms)
    active=arms[::2]
    registration=run("registration",active)
    source=run("entries",active,"current_ir")
    altered=[idx for idx,t in enumerate(active) if t["event"]==fixtures.DEATH]
    tag=run("entries",[dict(active[i],mode="contrast") for i in altered])
    for i,case in enumerate(data["cases"]):
        pair=[r[2*i:2*i+2] for r in (first,repeat,second,again)]
        yield case,evidence.assess(case,pair,registration[i],source[i],
                                   tag[altered.index(i)] if i in altered else None,data),restores


def observe(cards,catalog,helpers,*,seed,manifest=inventory.STEAM,home=alignment.HOME,targets=None):
    manifest,home=pool._local(manifest),pool._local(home)
    db=pool.build_pool(cards,catalog,home=home)
    require(db["complete"] and db["build"]==helpers["source"]["steam_build"]==inventory._build(manifest)
            and type(seed) is int and 0<=seed<2**64,"invalid_catalog_inputs")
    rows={r["id"]:dict(r,steam_build=db["build"]) for r in cards if r["id"] in db["definitions"]}
    require(rows.keys()==db["definitions"].keys(),"incomplete_pool")
    available=fixtures.candidates(rows)
    names=sorted(available if targets is None else targets)
    require(set(names)<=set(available) and len(names)==len(set(names)),"unknown_or_duplicate_candidate")
    index,old=alignment.load_index(home)
    require(old==more_helpers.IR_DIGEST,"changed_legacy_alignment")
    driver=_driver.signature(home)
    groups={n:_group(n,rows[n]) for n in names}
    data=fixtures.prepare(names,rows,db,manifest,home,index,helpers,seed)
    data["db"]=db
    restores={}
    for case,sample,restores in _execute(data,home):
        groups[case[0]["id"]]["samples"].append(sample)
    for name,group in groups.items():
        group.update(status=data["unavailable"].get(name,"sampled"),program_sha256=rows[name]["program_sha256"],
                     predicate=data["predicates"].get(name))
        evidence.pair(group)
        for s in group["samples"]:
            if s["accepted"]:
                evidence.validate(s,rows[name])
    require(static_evidence.load_reference(home)["pinned"] and driver==_driver.signature(home)
            and db["build"]==inventory._build(manifest),"catalog_inputs_changed")
    batch=dict(groups=groups,build=db["build"],seed=seed,source=helpers["source"],driver_sha256=driver,
               catalog_sha256=db["catalog_sha256"],restored_returns=restores,programs_sha256=digest(data["ir"]),
               projection_sha256=digest(data["entries"]),alternate_sha256=digest(data["alternate"]),
               witness=data["witness"],differences=data["changes"],priority=data["priority"],table=data["table"],
               unavailable=data["unavailable"],registrations=data["tags"],dormant=data["dormant"],
               mode_order=list(MODES),perturbation_order=list(VARIANTS),
               registration_inferred=True,live_verified=False,effect_verified=False,output_verified=False,eligible=False)
    batch["summary"]=summary(batch)
    return batch
