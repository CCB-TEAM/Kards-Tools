"""Link paired veteran settlements to the unresolved source effects that requested them."""
from copy import deepcopy

from . import diagnostics, revision, veteran_contexts as contexts, veteran_profiles as vp
from .bytecode import require
from .storage import digest


SECTIONS = ("actions", "trial", "triggers", "histories", "contexts")


def plan(rows, jobs):
    if "veteran-actions" not in jobs:
        return {}
    previous = {}
    for row in rows:
        if not (row.get("official_id") and row.get("compiled") and row["grade"] == "red"
                and vp.MAKE in row.get("dependencies", [])):
            continue
        blocked = {k: row[k] for k in SECTIONS if k in row and contexts._blocked(row[k])}
        if blocked:
            previous[row["id"]] = blocked
    return {"confirmation/upgrades": dict(jobs["veteran-actions"], previous=previous)} if previous else {}


def run(payload, items, catalog, manifest, home, seed, helpers, reference):
    _, rows = diagnostics.roster_for_task(payload, items, catalog, manifest, home, reference)
    programs, previous = payload["programs"], payload["previous"]
    require(previous.keys() <= programs.keys() and all(s and s.keys() <= set(SECTIONS) for s in previous.values()),
            "升级试验缺少对应的来源指令")
    for row in rows:
        name = row["id"]
        row.update(programs.get(name, {}), compiled=name in programs)
        if name in previous:
            row.update(previous[name], grade="red", executable=False)
    out = contexts.observe(rows, catalog, helpers, seed=seed, manifest=manifest, home=home, targets=sorted(previous))
    require(out["seed"] == seed and out["build"] == catalog["steam_build"] == revision.BASE
            and out["groups"].keys() == previous.keys() and out["driver_sha256"] == contexts.context_info(home)["driver_sha256"]
            and all(g["baseline"]["sha256"] == digest(previous[n]) for n, g in out["groups"].items()),
            "升级试验原始局面或输入版本变化")
    return out


def dependencies(row):
    for sample in row.get("upgrades", {}).get("samples", ()):
        target = sample.get("target", {})
        created = sample.get("settlement", {}).get("created") or {}
        for name in (sample["scene"].get("witness"), target.get("name"), target.get("variant"), created.get("name")):
            if name and name != row["id"]:
                yield name


def attach(report, batch):
    if not batch:
        return
    rows = {r["id"]: r for r in report["cards"] if r.get("official_id")}
    require(batch["build"] == revision.BASE and batch["relation"]["matched"] and
            batch["relation"]["fingerprint"] == vp.RELATION and batch["eligible"] is batch["effect_verified"] is
            batch["output_verified"] is batch["live_verified"] is False and batch["summary"] == contexts.summary(batch),
            "升级局面证据级别或配对统计变化")
    for name, group in batch["groups"].items():
        row = rows[name]
        require(row["grade"] == "red" and not row["executable"] and group["name"] == name
                and group["baseline"] == contexts._initial(name, rows)["baseline"]
                and group["eligible"] is group["effect_verified"] is group["output_verified"] is False,
                "原始升级结论不同")
        check = deepcopy(group)
        contexts._pair(check)
        require(check["accepted"] == group["accepted"] and check["accepted_count"] == group["accepted_count"]
                and all((a["accepted"], a.get("mirror_sha256")) == (b["accepted"], b.get("mirror_sha256"))
                        for a, b in zip(check["samples"], group["samples"], strict=True)), "左右交换后升级结果不一致")
        for s in group["samples"]:
            if not s["accepted"]:
                continue
            t, exp = s["target"], s["experiment"]
            require(s["checked"] and s["transition_observed"] and not s["issues"] and s["grade"] == "yellow"
                    and s["eligible"] is s["effect_verified"] is s["output_verified"] is False and s["mirror_sha256"]
                    and s["scene"]["name"] == name and t["variant"] == t["name"] + "_vet" and t["variant"] in rows
                    and t["variant"] in rows[t["name"]].get("declared_cards", []) and rows[t["name"]]["relations_corroborated"]
                    and exp["matched"] and all(len(exp[k]) == 5 and exp[k][0] == exp[k][1] and exp[k][2] == exp[k][4]
                                              for k in ("armed", "control")), "升级缺少同源重跑或形态依据")
        row["upgrades"] = group
        if group["accepted"]:
            row.update(grade="yellow", executable=True, counter_only=False,
                       reason="升级目标与结算差异经双方换位复验，事件登记和输出仍依赖推断")
            row["assumptions"].append("只确认所列形态和触发窗口。对照保留相同行动并移除目标升级模板")
    report["upgrade_checks"] = {k: v for k, v in batch.items() if k != "groups"}
