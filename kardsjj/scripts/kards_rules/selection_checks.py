"""A separate queue job for chooser → hand payment → picks → callbacks, with no grade promotion."""
from . import analysis, diagnostics, revision, selection_contexts as contexts
from .bytecode import require
from .storage import digest


KEY = "confirmation/selection-replies"


def plan(rows, jobs, evidence):
    if not evidence or "choice-sources" not in jobs or evidence.get("build") != revision.BASE:
        return {}
    programs = {r["id"]: r["program_sha256"] for r in rows if r.get("official_id") and r.get("compiled")}
    offers = {r["id"]:r["offers"] for r in rows if r["id"] in evidence["groups"] and r.get("offers")}
    return {KEY:dict(jobs["choice-sources"], programs=programs, offers=offers, evidence=evidence)}


def run(payload, items, catalog, manifest, index, home, seed, helpers, reference):
    pool, current = diagnostics.roster_for_task(payload, items, catalog, manifest, home, reference)
    evidence, hashes = payload["evidence"], payload["programs"]
    require(payload["build"] == pool["build"] == evidence["build"] == revision.BASE
            and payload["subjects"].keys() == evidence["groups"].keys()
            and all(hashes.get(k)==v for k,v in payload["subjects"].items()), "候选列表指纹变化")
    rows = {}
    for row in current:
        key = row["id"]
        rows[key] = dict(row, compiled=key in hashes, program_sha256=hashes.get(key), offers=payload["offers"].get(key))

    def load(key):
        return analysis.recompile(items[key], manifest, index, hashes[key], helpers=helpers)

    programs = {key:load(key) for key in sorted(evidence["groups"])}
    for key in contexts.required(pool, programs, evidence=evidence, home=home, seed=seed):
        if key not in programs and key in hashes:
            programs[key] = load(key)
    return contexts.run(pool, programs, rows=rows, evidence=evidence, home=home, seed=seed)


def attach(report, result, evidence, seed, catalog):
    if not result:
        return
    groups, summary = result["groups"], result["summary"]
    source = result["source"]
    rows = {r["id"]:r for r in report["cards"] if r.get("official_id")}
    require(result["scope"]=="isolated_play_and_reply" and result["build"]==revision.BASE
            and result["seed"]==seed and result["repeats"]==2 and source["catalog_sha256"]==catalog["sha256"]
            and source["isolated_sha256"]==digest(evidence)
            and source["definitions"]==len(rows) and groups.keys()==evidence["groups"].keys()
            and result["eligible"] is result["execution_verified"] is result["live_verified"]
                is result["label_verified"] is False, "选牌支付对照来源不符")
    contexts.audit.check_control(groups)
    require(summary == contexts.audit.totals(groups) and not summary["activated"]
            and summary["matched"] == summary["cases"] > 0 and summary["handoffs"]==summary["picks"]>0,
            "选牌对照计数不同")
    for name,g in groups.items():
        row = rows[name]
        require(row["sha256"]==g["sha256"] and g["program_sha256"]==row["program_sha256"]
                and g["eligible"] is g["execution_verified"] is g["label_verified"] is False,
                "选牌主体程序或证据范围不同")
        for trial in g["paths"]:
            cost, scene, selections = trial["payment"],trial["scene"],trial["records"]
            require(scene["id"]==name and trial["matched"] and trial["repeatable"]
                    and trial["payment_matched"] and trial["delta_matched"] and trial["lists_matched"]
                    and trial["eligible"] is trial["execution_verified"] is trial["label_verified"] is False
                    and cost["available"]-cost["paid"]==cost["remaining"]
                    and cost["paid"]==(cost["cost"] if trial["played"] else 0), "选牌支付或重放不同")
            if selections:
                require(trial["played"] and trial["created_matched"] and trial["pick_matched"]
                        and trial["callback_matched"] and all(p["name"] in rows for p in selections)
                        and len({p["created_id"] for p in selections})==len(selections), "选中对象或回复不同")
    for name, group in groups.items():
        rows[name]["selection_contexts"] = group
    report["selection_checks"] = {k:v for k,v in result.items() if k!="groups"}
