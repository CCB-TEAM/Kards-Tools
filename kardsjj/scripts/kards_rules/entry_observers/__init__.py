"""Observe effects on paid entry, with separate comparisons for each independently dispatched event."""
from collections import Counter

from .. import alignment, inventory, kernel_bridge as bridge, more_helpers, pool, static_evidence
from ..bytecode import require
from ..storage import digest
from ..turn_contexts import _group
from ..veteran_contexts import _restores
from . import _driver, evidence, fixtures



MODES = ("native","native")
VARIANTS = ("spawn0","spawn1","spawn0")


def context_info(home=alignment.HOME):
    return dict(driver_sha256=_driver.signature(bridge._home(home)),modes=list(MODES),
                variants=list(VARIANTS),events=list(fixtures.EVENTS),functions=list(fixtures.EFFECTS))


def summary(result):
    groups=result["groups"]
    accepted=[g for g in groups.values() if g["accepted"]]
    scenes=[s for g in groups.values() for s in g["samples"]]
    positive=[s for s in scenes if s["accepted"]]
    return dict(tested=len(groups),cases=len(scenes),effect_cards=len(accepted),accepted=len(positive),
                mirrors=len(positive)//2,observed=sum(s["transition_observed"] for s in scenes),
                checked=sum(s["checked"] for s in scenes),negative=sum(s["negative_verified"] for s in scenes),
                denied=sum(s["negative_verified"] and not s["target"]["allowed"] for s in scenes),
                joint=sum(s["target"]["joint"] for s in positive),
                synthetic_grants=sum(s["target"]["synthetic_grant"] for s in positive),
                methods=dict(Counter(s["scene"]["event"] for s in positive)),
                families=dict(Counter(g["predicate"]["family"] for g in accepted)),
                promoted=sum(bool(s["settlement"]["upgraded"]) for s in positive),
                suppressed=sum(len(s["settlement"]["suppressed"]) for s in positive),
                drawn=sum(len(s["settlement"]["drawn"]) for s in positive),
                issues=dict(Counter(e for s in scenes for e in s["issues"])),
                incomplete={k:g["issues"] for k,g in groups.items() if g["issues"]},
                unavailable={k:g["status"] for k,g in groups.items() if not g["samples"]},
                effect_verified=False,output_verified=False)


def _execute(home,seed,data,cases,helpers):
    identity=_driver.signature(home)
    results,restored=[],None
    original=list(data["definitions"].values())
    # Replay with all historical registration labels attached to the actors and
    # without future labels on unused templates. No missing program is filled in.
    alternate=[dict(d,observers=[] if n in data["template_events"] else
                    d["observers"]+data["dormant"].get(n,[])) for n,d in data["definitions"].items()]

    def run(scenes,modes,profiles):
        rounds,version=_driver.invoke(home,seed,profiles,scenes,data["programs"],modes=modes)
        require(version==identity and len(rounds)==len(modes) and all(len(r["cases"])==len(scenes) for r in rounds),
                "incomplete_observer_batch")
        return rounds

    for offset in range(0,len(cases),32):
        batch=cases[offset:offset+32]
        arms=[]
        slices=[]
        for case in batch:
            start=len(arms)
            for mode in (("joint","split") if case["mode"]=="joint" else ("entry",)):
                arms.extend(dict(case,mode=mode,enabled=value) for value in (True,False))
            slices.append(range(start,len(arms)))
        main=run(arms,MODES,original)
        registration=run(arms,("native",),alternate)
        unknown=[idx for idx,r in enumerate(main[0]["cases"]) if r["missing"]]
        trials=run([arms[i] for i in unknown],VARIANTS,original) if unknown else []
        checksum=_restores(main+registration+trials,data["programs"])
        require(restored is None or restored==checksum,"different_return_restorations")
        restored=checksum
        for scene,indices in zip(batch,slices,strict=True):
            evidence_arms=[]
            for i in indices:
                probes=[r["cases"][unknown.index(i)] for r in trials] if i in unknown else []
                evidence_arms.append(([r["cases"][i] for r in main],probes,registration[0]["cases"][i]))
            results.append(evidence.assess(scene,evidence_arms,data,helpers,seed))
        del main,registration,trials
    return results,identity,restored or {}


def observe(cards,catalog,helpers,*,seed,manifest=inventory.STEAM,home=alignment.HOME,targets=None):
    manifest,home = pool._local(manifest),pool._local(home)
    rows = {r["id"]:r for r in cards}
    require(len(rows)==len(cards),"duplicate_card_records")
    db = pool.build_pool(cards,catalog,home=home)
    require(db["complete"] and db["build"]==inventory._build(manifest)==helpers["source"]["steam_build"],
            "unverified_entry_observer_source")
    requested = fixtures.candidates(rows) if targets is None else targets
    names = sorted(bridge._explicit_names(requested,seed))
    require(len(set(names))==len(names),"duplicate_entry_observer_name")
    available = set(fixtures.candidates(rows,True))
    keys = [n for n in names if n in available]
    groups = {n:_group(n,rows.get(n,{})) for n in names}
    data = fixtures.prepare(keys,rows,db,catalog,helpers,manifest,home)
    cases = fixtures.plan(keys,data)
    records,driver,restored = _execute(home,seed,data,cases,helpers)
    for n in keys:
        groups[n].update(status=data["failures"].get(n,"sampled"),current_cost=rows[n]["cost"],
                         predicate=data["predicates"].get(n), program_sha256=rows[n]["program_sha256"])
    for record in records:
        groups[record["scene"]["name"]]["samples"].append(record)
    for group in groups.values():
        evidence.pair(group)
    require(inventory._build(manifest)==db["build"] and static_evidence.load_reference(home)["pinned"]
            and alignment.load_index(home)[1]==more_helpers.IR_DIGEST and _driver.signature(home)==driver,
            "entry_observer_inputs_changed")
    result = dict(build=db["build"],seed=seed,source=helpers["source"],catalog_sha256=db["catalog_sha256"],
                  groups=groups,driver_sha256=driver,restored_returns=restored,mode_order=list(MODES),
                  perturbation_order=list(VARIANTS),programs_sha256=digest(data["programs"]),
                  definitions_sha256=digest(data["definitions"]),
                  registrations=data["tags"],dormant=data["dormant"],
                  roles=data["roles"],templates=data["template_events"],veterans=data["veterans"],
                  relation=data["relation"],unavailable=data["failures"],registration_inferred=True,
                  live_verified=False,eligible=False,effect_verified=False,output_verified=False)
    result["summary"]=summary(result)
    return result
