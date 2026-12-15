"""Paid catalog generation. Separate reservation sensitivity from physical evidence."""
from collections import Counter

from .. import alignment, inventory, more_helpers, pool, static_evidence
from ..bytecode import require
from ..storage import digest
from ..turn_contexts import _group
from . import _driver, evidence, fixtures
from .predict import EVENT

MODES = ("official", "official", "client", "client")
VARIANTS = ("enabled", "withheld")


def context_info(home=alignment.HOME):
    return dict(driver_sha256=_driver.signature(home), modes=list(MODES), variants=list(VARIANTS))


def summary(batch):
    groups = batch["groups"]
    cases = [s for g in groups.values() for s in g["samples"]]
    tested = [s["pool_test"] for s in cases if s.get("pool_test",{}).get("resolved")]
    active = [s for s in cases if s["accepted"]]
    objects = [v for s in active for v in s["settlement"]["generated"]]
    return dict(tested=len(groups), cases=len(cases), accepted=len(active), mirrors=len(active)//2,
                effect_cards=sum(g["accepted"] for g in groups.values()),
                negative=sum(s["negative_verified"] for s in cases), generated=len(objects),
                integer_results=sum(c["readback"] == "integer" for c in objects),
                absent_results=sum(c["readback"] == "absent" for c in objects),
                object_results=sum(c["readback"] == "object" for c in objects),
                official_client_differences=len(batch["differences"]), replayed=len(tested),
                paid=sum(q["positive"] for q in tested), draws=sum(q["draws"] for q in tested),
                different_lists=sum(q["list_changed"] for q in tested),
                changed_selections=sum(q["result_changed"] for q in tested),
                changed_gates=sum(q["gate_changed"] for q in tested),
                priority_enabled=False,
                isolated=sum(bool(s["issues"]) for s in cases),
                issues=dict(Counter(i for s in cases for i in s["issues"])),
                unavailable=sum(len(v) for v in batch["unavailable"].values()))


def _execute(data,home):
    work = [dict(t,enabled=v) for t,_,_,_ in data["cases"] for v in (True,False)]
    live, driver = [], _driver.signature(home)
    restores = None
    for source in ("entries","entries","alternate","alternate"):
        raw, check = _driver.invoke(home, data[source], work, data["ir"])
        require(driver == check and len(raw["results"]) == len(work), "generation_run_shape")
        if restores is None:
            restores = raw["restores"]
            for n, result in restores.items():
                graph = data["programs"][n]["steps"]
                expected = {EVENT:graph[0]["to"]} if graph[0]["op"] == "pushFlow" else {}
                require(result == expected, "dispatch_return")
        require(restores == raw["restores"] and set(restores) == {t["id"] for t in work},
                "dispatch_restore_changed")
        live.append(raw["results"])
    return live,driver,restores


def observe(cards, catalog, helpers, *, seed, manifest=inventory.STEAM, home=alignment.HOME, targets=None):
    manifest,home = pool._local(manifest),pool._local(home)
    rows = {r["id"]:r for r in cards}
    require(len(rows) == len(cards) and type(seed) is int and 0 <= seed < 2**64, "invalid_roster_or_seed")
    db = pool.build_pool(cards, catalog, home=home)
    require(db["complete"] and db["build"]==inventory._build(manifest)==helpers["source"]["steam_build"],
            "catalog_identity")
    index, old = alignment.load_index(home)
    require(old == more_helpers.IR_DIGEST, "alignment_changed")
    available = {n for n,r in rows.items() if r.get("compiled") and r.get("grade") == "red" and
                 not r.get("executable") and fixtures.matches(r)}
    names = sorted(available if targets is None else targets)
    require(names and set(names) <= available and len(names) == len(set(names)), "invalid_generation_scope")
    groups = {n:_group(n,rows[n]) for n in names}
    data = fixtures.prepare(names,rows,db,manifest,index,helpers,seed)
    live,driver,restores = _execute(data,home)
    for i,case in enumerate(data["cases"]):
        t = case[0]
        raw = [items[2*i:2*i+2] for items in live]
        sample = evidence.assess(case,raw,db,data)
        groups[t["id"]]["samples"].append(sample)
    for n,group in groups.items():
        group.update(status="sampled" if group["samples"] else "unavailable",
                     program_sha256=rows[n]["program_sha256"], program_digest=digest(data["programs"][n]))
        evidence.pair(group)
        for s in group["samples"]:
            if s["accepted"]:
                evidence.validate(s,rows[n])
    require(static_evidence.load_reference(home)["pinned"] and _driver.signature(home)==driver
            and inventory._build(manifest)==db["build"], "generation_inputs_changed")
    out = dict(groups=groups, build=db["build"], seed=seed, source=helpers["source"],
               driver_sha256=driver, catalog_sha256=db["catalog_sha256"], restored_returns=restores,
               projection_sha256=data["projection_sha256"], alternate_sha256=digest(data["alternate"]),
               programs_sha256=digest(data["programs"]), witnesses=data["witnesses"], differences=data["changes"],
               unavailable=data["unavailable"], mode_order=list(MODES), perturbation_order=list(VARIANTS),
               registration_inferred=True, live_verified=False, eligible=False, effect_verified=False,
               output_verified=False)
    out["summary"] = summary(out)
    return out
