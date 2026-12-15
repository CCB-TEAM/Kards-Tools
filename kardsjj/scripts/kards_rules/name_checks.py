"""Attach cross-class name evidence without selecting or executing a guessed label."""
from collections import Counter

from . import diagnostics, name_evidence, revision, static_checks
from .bytecode import require
from .storage import digest

KEY = "confirmation/names"


def plan(jobs, build):
    if build != revision.BASE or "veteran-actions" not in jobs:
        return {}
    return {KEY:dict(jobs["veteran-actions"])}


def run(payload, items, catalog, manifest, index, home, helpers, reference, seed):
    _, rows = diagnostics.roster_for_task(payload,items,catalog,manifest,home,reference)
    for row in rows:
        name = row["id"]
        row.update(payload["programs"].get(name,{}), compiled=name in payload["programs"])
    proof = name_evidence.observe(rows,catalog,helpers,manifest=manifest,home=home,index=index)
    static_checks.restore_empty(rows,manifest,reference)
    report = dict(cards=rows, catalog=catalog, seed=seed)
    proof["contrast"] = name_evidence.contrast(report,proof,manifest=manifest,home=home)
    require(proof["contrast"]["driver_sha256"] == name_evidence.driver_sha256(home), "名称对照驱动变化")
    return proof


def compare(group, sites, candidate):
    """Only ask whether the candidate was offered under a non-skipping call."""
    result = Counter()
    pins = {(s["local"], s["pc"], s["skip_custom_always"]) for s in sites if s["receiver"] == "cardFunction"}
    for trial in group.get("samples", ()):
        test = trial.get("pool_test") or {}
        if test.get("resolved"):
            for arm in ("official", "client"):
                for pick in test[arm]:
                    require((pick["local"], pick["pc"], pick["skip"]) in pins and type(pick["skip"]) is bool and
                            pick["selected"] in pick["candidates"], "随机筛选所用的调用位置不一致")
                    if pick["skip"]:
                        result[arm+"_skipped"] += 1
                        continue
                    result[arm+"_consulted"] += 1
                    if candidate in pick["candidates"]:
                        result[arm+"_offered"] += 1
                        if len(set(pick["candidates"])) > 1:
                            result[arm+"_sensitive"] += 1
    return dict(sorted(result.items()))


def attach(report, data, catalog, helpers, seed):
    rows = {r["id"]:r for r in report["cards"] if r.get("official_id")}
    source,groups,summary = data["source"],data["groups"],data["summary"]
    sites, guesses = data["random_sites"],data["tentative_sites"]
    candidate = data["candidate"]
    require(source["catalog_sha256"] == catalog["sha256"] and source["steam_build"] == revision.BASE
            and source["helper_sha256"] == helpers["source"]["sha256"]
            and source["identities_sha256"] == digest(sorted((k,v["sha256"]) for k,v in rows.items()))
            and len(rows) == summary["cards"] and set(groups) <= rows.keys(), "名称来源与当前版本不一致")
    require(not sites.keys() & guesses.keys() and sites.keys() | guesses.keys() <= groups.keys()
            and summary["chooser"] == name_evidence._summary(sites)
            and summary["tentative"] == name_evidence._summary(guesses)
            and data["site_sha256"] == digest(sorted((n,rows[n]["sha256"],rows[n]["program_sha256"],v)
                                                    for n,v in sites.items())), "名称调用不完整")
    require(data["eligible"] is data["default_enabled"] is data["label_verified"] is False
            and data["execution_verified"] is data["branch"]["execution_verified"] is False
            and candidate["id"] in groups and candidate["held_out_card"] and
            candidate["sha256"] == rows[candidate["id"]]["sha256"] and
            candidate["label_verified"] is candidate["eligible"] is candidate["default_enabled"] is False,
            "未经核实的名称不能启用")
    proof = data["contrast"]
    require(all(proof[k] == v for k,v in proof["summary"].items())
            and proof["sha256"] == candidate["sha256"] and proof["id"] == candidate["id"]
            and proof["seed"] == seed and proof["driver_sha256"] and proof["sample_sha256"]
            and proof["scope"] == "legacy_only" and proof["eligible"] is proof["label_verified"] is False
            and proof["execution_verified"] is proof["default_enabled"] is False
            and proof["runs"] == 4*proof["pairs"] == 32*proof["draws"] > 0 and not proof["bypass_changed"]
            and 0 < proof["changed"] <= proof["pairs"]//2, "优先标记对照缺项")
    counters = Counter()
    for key, group in groups.items():
        row = rows[key]
        require(group["sha256"] == row["sha256"] and group["eligible"] is False
                and group["label_verified"] is False and group["compiled"] is row["compiled"]
                and (not row["compiled"] or row["program_sha256"] == group["program_sha256"])
                and (key not in sites or row["compiled"]) and (key not in guesses or not row["compiled"]),
                "名称证据与当前程序不一致")
        actual, inferred = sites.get(key,[]), guesses.get(key,[])
        counts = compare(row.get("pool_spawn_contexts", {}), actual, candidate["id"])
        counters.update(counts)
        row["name_evidence"] = dict(group, random_sites=actual, tentative_sites=inferred,
                                     priority_candidate=key == candidate["id"], comparisons=counts)
    report["name_checks"] = dict({k:v for k,v in data.items() if k not in
                                 ("groups","random_sites","tentative_sites")}, comparisons=dict(counters))
