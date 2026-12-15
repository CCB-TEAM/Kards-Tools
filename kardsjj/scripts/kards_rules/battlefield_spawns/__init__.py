"""Audit physical battlefield creation, immediate effects and delayed returns in disposable KLink runs."""
from collections import Counter

from .. import alignment, inventory, kernel_bridge as bridge, more_helpers, pool, static_evidence
from ..bytecode import require
from ..storage import digest
from ..turn_contexts import _group
from ..veteran_contexts import _restores
from . import _driver, evidence, fixtures



MODES = ("spawn","spawn")
VARIANTS = ("spawn0","spawn1","spawn0")


def context_info(home=alignment.HOME):
    return dict(driver_sha256=_driver.signature(bridge._home(home)),modes=list(MODES),
                variants=list(VARIANTS),events=list(fixtures.EVENTS),functions=[fixtures.SPAWN,fixtures.CIPHER])


def summary(result):
    groups=result["groups"]
    accepted=[g for g in groups.values() if g["accepted"]]
    scenes=[s for g in groups.values() for s in g["samples"]]
    positive=[s for s in scenes if s["accepted"]]
    return dict(tested=len(groups),cases=len(scenes),effect_cards=len(accepted),accepted=len(positive),
                mirrors=len(positive)//2,observed=sum(s["transition_observed"] for s in scenes),
                checked=sum(s["checked"] for s in scenes),negative=sum(s["negative_verified"] for s in scenes),
                denied=sum(s["negative_verified"] and not s["target"]["allowed"] for s in scenes),
                created=sum(len(s["settlement"]["spawned"]) for s in positive),
                delayed=sum(s["target"]["event"] in fixtures.DELAY for s in positive),
                restored_pins=sum(len(s["experiment"]["active"]["original"]["changed"]) for s in positive),
                altered_grants=sum(bool(s["settlement"]["grants"]) for s in positive),
                typed_returns=dict(Counter(r["basis"] for s in positive for r in s["experiment"]["active"]["returns"])),
                methods=dict(Counter(str(u["method"]) for s in positive for u in s["settlement"]["spawned"])),
                families=dict(Counter(g["predicate"]["family"] for g in accepted)),
                issues=dict(Counter(e for s in scenes for e in s["issues"])),
                incomplete={k:g["issues"] for k,g in groups.items() if g["issues"]},
                unavailable={k:g["status"] for k,g in groups.items() if not g["samples"]},
                effect_verified=False,output_verified=False)


def _execute(home,seed,data,cases,helpers):
    identity=_driver.signature(home)
    results,restored=[],None
    original=list(data["definitions"].values())
    # A different observer registration on a template that never receives that
    # event during this slice must not change any field or dispatch.
    alternate=[dict(d,observers=data["exceptions"][n]["original_labels"] if n in data["exceptions"]
                    else d["observers"]+data["dormant"].get(n,[])) for n,d in data["definitions"].items()]

    def run(scenes,modes,profiles,programs):
        rounds,version=_driver.invoke(home,seed,profiles,scenes,programs,modes=modes)
        require(version==identity and len(rounds)==len(modes) and all(len(r["cases"])==len(scenes) for r in rounds),
                "incomplete_spawn_batch")
        return rounds

    for offset in range(0,len(cases),24):
        batch=cases[offset:offset+24]
        arms=[dict(scene,enabled=value) for scene in batch for value in (True,False)]
        main=run(arms,MODES,original,data["staged"])
        registration=run(arms,MODES[:1],alternate,data["staged"])
        prior=run(arms,MODES[:1],original,data["programs"])
        unknown=[idx for idx,r in enumerate(main[0]["cases"])
                 if r["missing"] or any(o["fn"]=="SetCountdown" for o in r["outputs"])]
        trials=run([arms[i] for i in unknown],VARIANTS,original,data["staged"]) if unknown else []
        checksum=_restores(main+registration+trials,data["staged"])
        require(_restores(prior,data["programs"])==checksum and (restored is None or restored==checksum),
                "different_return_restorations")
        restored=checksum
        for j,scene in enumerate(batch):
            evidence_arms=[]
            for i in (2*j,2*j+1):
                probes=[r["cases"][unknown.index(i)] for r in trials] if i in unknown else []
                evidence_arms.append(([r["cases"][i] for r in main],probes,registration[0]["cases"][i],
                                      prior[0]["cases"][i]))
            results.append(evidence.assess(scene,evidence_arms,data,helpers,seed))
        del main,registration,trials,prior
    return results,identity,restored or {}


def observe(cards,catalog,helpers,*,seed,manifest=inventory.STEAM,home=alignment.HOME,targets=None):
    manifest,home = pool._local(manifest),pool._local(home)
    rows = {r["id"]:r for r in cards}
    require(len(rows)==len(cards),"duplicate_card_records")
    db = pool.build_pool(cards,catalog,home=home)
    require(db["complete"] and db["build"]==inventory._build(manifest)==helpers["source"]["steam_build"],
            "unverified_battlefield_spawn_source")
    requested = fixtures.candidates(rows) if targets is None else targets
    names = sorted(bridge._explicit_names(requested,seed))
    require(len(set(names))==len(names),"duplicate_battlefield_spawn_name")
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
            "battlefield_spawn_inputs_changed")
    result = dict(build=db["build"],seed=seed,source=helpers["source"],catalog_sha256=db["catalog_sha256"],
                  groups=groups,driver_sha256=driver,restored_returns=restored,mode_order=list(MODES),
                  perturbation_order=list(VARIANTS),programs_sha256=digest(data["programs"]),
                  definitions_sha256=digest(data["definitions"]),
                  registrations=data["tags"],dormant=data["dormant"],
                  roles=data["roles"],exceptions=data["exceptions"],sites=data["sites"],
                  staged_sha256=digest(data["staged"]),declarations=data["shared"],unavailable=data["failures"],registration_inferred=True,
                  live_verified=False,eligible=False,effect_verified=False,output_verified=False)
    result["summary"]=summary(result)
    return result
