"""Compare a paid targeted action to the same play with its primary callback withheld."""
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
                variants=list(VARIANTS),events=list(fixtures.EVENTS),functions=[fixtures.GET])


def summary(result):
    groups=result["groups"]
    accepted=[g for g in groups.values() if g["accepted"]]
    cases=[r for g in groups.values() for r in g["samples"]]
    positive=[r for r in cases if r["accepted"]]
    denied=[r["target"] for r in cases if r["negative_verified"] and not r["target"]["acted"]]
    return dict(tested=len(groups),cases=len(cases),effect_cards=len(accepted),accepted=len(positive),
                mirrors=len(positive)//2,observed=sum(r["transition_observed"] for r in cases),
                checked=sum(r["checked"] for r in cases),negative=sum(r["negative_verified"] for r in cases),
                denied=len(denied),other_target_available=sum(q["available"] for q in denied),
                short=sum(r["negative_verified"] and r["scene"]["pack"]=="short" for r in cases),
                triggered_history=sum(bool(r["scene"]["prior"] or r["scene"]["move"]) for r in positive),
                destroyed=sum(r["settlement"]["destroyed"] for r in positive),
                trials=sum(bool(r["experiment"]["trials"]) for r in positive),
                issues=dict(Counter(e for r in cases for e in r["issues"])),
                incomplete={k:g["issues"] for k,g in groups.items() if g["issues"]},
                unavailable={k:g["status"] for k,g in groups.items() if not g["samples"]},
                families=dict(Counter(g["predicate"]["family"] for g in accepted)),
                effects=dict(Counter(g["predicate"]["effect"] for g in accepted)),
                effect_verified=False,output_verified=False)


def _execute(home,seed,data,cases,helpers,*,driver=_driver,judge=None):
    """Run mirrored paid plays. Only unresolved outputs need the three additional trials."""
    identity = driver.signature(home)
    judge = judge or evidence.assess
    results, restored = [], None

    def run(scenes,modes,programs):
        rounds, version = driver.invoke(home,seed,list(data["definitions"].values()),scenes,programs,modes=modes)
        require(version==identity and len(rounds)==len(modes) and all(len(r["cases"])==len(scenes) for r in rounds),
                "incomplete_targeted_batch")
        return rounds

    for offset in range(0,len(cases),32):
        arms = [s for c in cases[offset:offset+32] for s in (c,dict(c,enabled=False))]
        main = run(arms,MODES,data["programs"])

        even = range(0,len(arms),2)
        missing = [i for i in even if any(r["missing"]
                                         for r in main[0]["cases"][i:i+2])]
        probes = run([s for i in missing for s in arms[i:i+2]],VARIANTS,data["programs"]) if missing else []
        checksum = _restores(main+probes,data["programs"])
        require((restored is None or restored==checksum),
                "different_return_restorations")
        restored = checksum
        for i in even:
            pair = [[run["cases"][i+j] for run in main] for j in range(2)]

            trials = [r["cases"][2*missing.index(i):2*missing.index(i)+2] for r in probes] if i in missing else []
            results.append(judge(arms[i],*pair,trials,data,helpers,seed))
        del main,probes
    return results,identity,restored or {}


def observe(cards,catalog,helpers,*,seed,manifest=inventory.STEAM,home=alignment.HOME,targets=None):
    manifest,home = pool._local(manifest),pool._local(home)
    rows = {r["id"]:r for r in cards}
    require(len(rows)==len(cards),"duplicate_card_records")
    db = pool.build_pool(cards,catalog,home=home)
    require(db["complete"] and db["build"]==inventory._build(manifest)==helpers["source"]["steam_build"],
            "unverified_targeted_source")
    requested = fixtures.candidates(rows) if targets is None else targets
    names = sorted(bridge._explicit_names(requested,seed))
    require(len(set(names))==len(names),"duplicate_targeted_name")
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
            "targeted_inputs_changed")
    result = dict(build=db["build"],seed=seed,source=helpers["source"],catalog_sha256=db["catalog_sha256"],
                  groups=groups,driver_sha256=driver,restored_returns=restored,mode_order=list(MODES),
                  perturbation_order=list(VARIANTS),programs_sha256=digest(data["programs"]),
                  definitions_sha256=digest(data["definitions"]),
                  registrations=data["tags"],dormant=data["dormant"],
                  roles=data["roles"],unavailable=data["failures"],registration_inferred=True,
                  live_verified=False,eligible=False,effect_verified=False,output_verified=False)
    result["summary"]=summary(result)
    return result
