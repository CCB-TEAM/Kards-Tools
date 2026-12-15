"""Provenance checks for inherited behavior and legacy variant lookups."""
from . import diagnostics, inherited_actions as parent, revision
from .bytecode import require
from .storage import digest

KEY = "parent-actions"


def plan(rows, jobs, build):
    if build != revision.BASE or "veteran-actions" not in jobs:
        return {}
    segments = {r["id"]: r.get("segments") for r in rows if r.get("official_id")}
    return {KEY: dict(jobs["veteran-actions"], segments=segments)}


def run(payload, items, catalog, manifest, home, seed, reference):
    roster, rows = diagnostics.roster_for_task(payload, items, catalog, manifest, home, reference)
    programs, segments = payload["programs"], payload["segments"]
    require(programs.keys() <= segments.keys() == {c["id"] for c in rows}, "继承声明身份不齐")
    for row in rows:
        key = row["id"]
        row.update(programs.get(key, {}), compiled=key in programs, segments=segments[key])
    report = parent.observe(rows, catalog, manifest=manifest, home=home, seed=seed)
    require(report["source"]["dispatch_sha256"] == parent._driver.signature(home)
            and report["source"]["catalog_sha256"] == roster["catalog_sha256"], "继承试验输入变化")
    return report


def attach(report, result):
    if not result:
        return
    source, groups, summary = result["source"], result["groups"], result["summary"]
    index = {x["id"]:x for x in report["cards"] if x.get("official_id")}
    expected = {key for key,x in index.items() if x["kind"] in parent.pool.UNIT
                and x["static"].get("has_local_functions") is False}
    require(digest({k:v for k,v in result.items() if k != "report_sha256"}) == result["report_sha256"]
            and groups.keys() == expected and result["build"] == report["build"] == revision.BASE
            and result["seed"] == report["seed"] and result["repeats"] == 2
            and source["catalog_sha256"] == report["catalog"]["sha256"]
            and source["classes"]["member_shifts_checked"] == len(index)
            and source["fallback"]["executed_recompiled_programs"] == 0
            and all(result[k] is False for k in parent.NO_RULE)
            and result["inheritance_verified"] is result["native_implementation_verified"] is False
            and all(summary[k] == v for k,v in parent.controls.totals(groups).items()),
            "继承试验不能代替完整规则")
    for key, group in groups.items():
        row, meta, lookup = index[key], group["declaration"], group["lookup"]
        require(group["id"] == key and row["sha256"] == group["sha256"] and meta["declared_native"]
                and meta["children"] == meta["function_entries"] == row["segments"] == 0
                and not group["inherited_program_verified"] and not group["native_implementation_verified"]
                and not lookup["execution_attempted"] and group["locally_matched"] ==
                (bool(group["paths"]) and all(t["matched"] for t in group["paths"])),
                "原生父类或空入口对照不一致")
        if base := lookup.get("base"):
            ref = index[base]
            require(ref["sha256"] == lookup["base_sha256"] and ref["compiled"] == lookup["base_recompiled"]
                    and ref.get("program_sha256") == lookup["program_sha256"], "基础卡回退目标变化")
    for key, group in groups.items():
        # The prior-action section is already carried by static_checks when available.
        index[key]["inherited_actions"] = {f: v for f,v in group.items() if f != "prior"}
    report["inherited_actions"] = {k:v for k,v in result.items() if k != "groups"}
