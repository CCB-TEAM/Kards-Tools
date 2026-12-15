"""Actual payment or attack, followed by a conditional three-way choice."""
from collections import Counter

from .. import alignment, inventory, more_helpers, pool, static_evidence
from ..bytecode import require
from ..storage import digest
from ..turn_contexts import _group
from ..veteran_contexts import _restores
from . import _driver, evidence, fixtures

MODES = ("native","native")
VARIANTS = ("picked","withheld","no_registration","no_autoplay","no_forecast_tag")


def context_info(home=alignment.HOME):
    return dict(driver_sha256=_driver.signature(pool._local(home)),
                modes=list(MODES),perturbation_order=list(VARIANTS))


def summary(result):
    groups = result["groups"]
    samples = [s for g in groups.values() for s in g["samples"]]
    yes = [s for s in samples if s["accepted"]]
    return dict(tested=len(groups), cases=len(samples), trials=len(samples)*len(VARIANTS)*len(MODES),
                effect_cards=sum(g["accepted"] for g in groups.values()),
                negative=sum(s["negative_verified"] for s in samples), accepted=len(yes), mirrors=len(yes)//2,
                isolated=sum(not(s["accepted"] or s["negative_verified"]) for s in samples),
                short=sum(s["negative_verified"] and s["scene"]["short"] for s in samples),
                foreign=sum(s["negative_verified"] and s["scene"]["foreign"] for s in samples),
                events=dict(Counter(s["scene"]["event"] for s in yes)),
                sensitivity=sum(s["settlement"]["slot_sensitive"] for s in yes),
                triggered=sum(bool(s["settlement"]["changes"]) for s in yes),
                instructions=len(result["offer"]["anchors"]), choices=dict(Counter(s["settlement"]["choice"] for s in yes)),
                issues=dict(Counter(v for s in samples for v in s["issues"])),
                autoplay_verified=False, effect_verified=False, output_verified=False)


def _execute(home, data, seed):
    steps = list(fixtures.scenes(data,seed))
    subjects = {k for t in steps for k in (t["id"], t["observer"]) if k}
    driver = _driver.signature(home)
    work = [a for t in steps for a in fixtures.arms(t)]
    require(len(work)==len(steps)*len(VARIANTS) and work, "weather_empty")
    runs = []
    for _ in MODES:
        result, identity = _driver.invoke(home,data["entries"],work,data["ir"])
        require(identity==driver and len(result["results"])==len(work),"weather_driver_changed")
        runs.append(result)
    restores = _restores(runs,{k:data["programs"][k] for k in subjects})
    n = len(VARIANTS)
    records = [evidence.assess(t,data,[r["results"][i*n:(i+1)*n] for r in runs])
               for i,t in enumerate(steps)]
    return records,driver,restores


def observe(cards, catalog, helpers, *, seed, manifest=inventory.STEAM, home=alignment.HOME, targets=None):
    manifest, home = pool._local(manifest),pool._local(home)
    rows = {r["id"]:r for r in cards if r.get("official_id")}
    db = pool.build_pool(list(rows.values()),catalog,home=home)
    require(len(rows)==sum(bool(r.get("official_id")) for r in cards)
            and type(seed) is int and 0<=seed<2**64
            and db["complete"] and db["build"]==inventory._build(manifest)==helpers["source"]["steam_build"],
            "weather_catalog_changed")
    possible = {k for k,r in rows.items() if r.get("compiled") and r.get("grade")=="red"
                and not r.get("executable") and fixtures.events(r)}
    names = sorted(possible if targets is None else targets)
    require(names and len(names)==len(set(names)) and set(names)<=possible,"weather_scope")
    index, reference = alignment.load_index(home)
    require(reference==more_helpers.IR_DIGEST,"weather_reference_digest")
    data = fixtures.prepare(rows,db,names,helpers,manifest,index,home)
    samples,driver,restores = _execute(home,data,seed)
    groups = {k:_group(k,rows[k]) for k in names}
    for sample in samples:
        groups[sample["scene"]["name"]]["samples"].append(sample)
    for k,g in groups.items():
        g.update(status="sampled",program_sha256=rows[k]["program_sha256"],
                 assumptions=data["issues"][k],source=data["meta"][k],
                 dependencies=sorted({s["scene"]["id"] for s in g["samples"]} |
                                     {data["unit"],*data["offer"]["order"]}))
        evidence.pair(g)
        for sample in g["samples"]:
            if sample["accepted"]:
                evidence.validate(sample,rows[k])
    require(static_evidence.load_reference(home)["pinned"] and driver==_driver.signature(home)
            and db["build"]==inventory._build(manifest),"weather_inputs_changed")
    result = dict(groups=groups, build=db["build"],seed=seed,source=helpers["source"],
                  driver_sha256=driver,catalog_sha256=db["catalog_sha256"],restored_returns=restores,
                  projection_sha256=data["projection_sha256"],programs_sha256=digest(data["programs"]),
                  guide=data["guide"],offer=data["offer"],mode_order=list(MODES),
                  perturbation_order=list(VARIANTS),registration_inferred=True,live_verified=False,
                  eligible=False,effect_verified=False,output_verified=False)
    result["summary"] = summary(result)
    return result
