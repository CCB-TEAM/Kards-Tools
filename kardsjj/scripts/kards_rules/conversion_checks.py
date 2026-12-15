"""Link mirrored conversion experiments to the original candidate, including dependencies."""
from copy import deepcopy

from . import conversion_contexts as contexts, diagnostics, revision
from .bytecode import require
from .storage import digest


SECTIONS = ("trial", "histories", "contexts", "triggers", "scenes", "actions")


def plan(rows, jobs):
    if "veteran-actions" not in jobs:
        return {}
    previous = {r["id"]: {k: r[k] for k in SECTIONS if r.get(k)}
                for r in rows if r.get("official_id") and r["grade"] == "red" and r["compiled"]
                and contexts.CONVERT in r.get("dependencies", ())}
    if not previous:
        return {}
    refs = {r["id"]: r["literal_cards"] for r in rows if r.get("official_id") and r["compiled"]}
    return {"confirmation/conversions": dict(jobs["veteran-actions"], previous=previous, literals=refs)}


def rebuild(payload, items, catalog, manifest, home, reference):
    roster, rows = diagnostics.roster_for_task(payload, items, catalog, manifest, home, reference)
    programs, previous = payload["programs"], payload["previous"]
    require(previous.keys() <= programs.keys() == payload["literals"].keys()
            and all(s.keys() <= set(SECTIONS) for s in previous.values()), "结算前的程序清单不完整")
    for row in rows:
        key = row["id"]
        row.update(programs.get(key, {}), compiled=key in programs, literal_cards=payload["literals"].get(key, []))
        if key in previous:
            row.update(previous[key], executable=False, grade="red")
    return roster, rows


def run(payload, items, catalog, manifest, home, seed, helpers, reference):
    _, rows = rebuild(payload, items, catalog, manifest, home, reference)
    previous = payload["previous"]
    out = contexts.observe(rows, catalog, helpers, manifest=manifest, home=home, seed=seed, targets=sorted(previous))
    require(out["seed"] == seed and out["build"] == catalog["steam_build"] == revision.BASE
            and out["groups"].keys() == previous.keys() and out["driver_sha256"] == contexts.context_info(home)["driver_sha256"]
            and all(g["baseline"]["sha256"] == digest(previous[n]) for n, g in out["groups"].items()),
            "变换局面来源变化")
    return out


def validate_sample(s, row, rows, witnesses):
    name = row["id"]
    scene, exp, outcome = s["scene"], s["experiment"], s["settlement"]
    target = outcome["template"]
    require(s["checked"] and s["transition_observed"] and not s["issues"] and s["grade"] == "yellow"
            and s["eligible"] is s["effect_verified"] is s["output_verified"] is False and s["mirror_sha256"]
            and scene["name"] == name and scene["witness"] == target and target in rows
            and (target in row["literal_cards"] or (scene["mode"] == "observe" and target in witnesses))
            and scene["enabled"] and not scene["muted"] and exp["matched"] and exp["muted_equivalent"]
            and all(len(exp[k]) == 2 and exp[k][0] == exp[k][1] for k in ("active", "withheld", "muted")),
            "变换缺少独立模板或对照")
    made, prior = outcome["created"], outcome["selected"]
    require(made and len(set(made)) == len(made) == len(prior) and not set(made).intersection(prior)
            and made == [unit["id"] for unit in outcome["receipts"]]
            and all(unit["name"] == target for unit in outcome["receipts"]), "变换的实例或回读值不同")
    if "scalar" in exp:
        require(len(exp["perturb"]) == 3 and exp["perturb"][0] == exp["perturb"][-1], "额外返回值未复验")


def attach(report, batch):
    if not batch:
        return
    rows = {r["id"]: r for r in report["cards"] if r.get("official_id")}
    require(batch["build"] == revision.BASE and batch["eligible"] is batch["effect_verified"] is
            batch["output_verified"] is batch["live_verified"] is False and batch["summary"] == contexts.summary(batch)
            and tuple(batch["mode_order"]) == contexts.MODES
            and tuple(batch["perturbation_order"]) == contexts.TAG_MODES, "变换证据核对范围变化")
    for name, group in batch["groups"].items():
        row = rows[name]
        require(row["grade"] == "red" and not row["executable"] and group["name"] == name
                and group["baseline"] == contexts._group(name, rows)["baseline"]
                and group["eligible"] is group["effect_verified"] is group["output_verified"] is False,
                "原始变换结论变化")
        check = deepcopy(group)
        contexts._pair(check)
        require(check["accepted"] == group["accepted"] and check["accepted_count"] == group["accepted_count"]
                and all((a["accepted"], a.get("mirror_sha256")) == (b["accepted"], b.get("mirror_sha256"))
                        for a, b in zip(check["samples"], group["samples"], strict=True)), "变换左右结算不一致")
        for s in group["samples"]:
            if s["accepted"]:
                validate_sample(s, row, rows, batch["witnesses"])
        row["conversions"] = group
        if group["accepted"]:
            row.update(grade="yellow", executable=True, counter_only=False,
                       reason="变换前后的实例、位置和结算经双方换位复验，仍依赖符号与触发推断")
            row["assumptions"].append("仅确认变换动作和本次结算。新实例之后的能力需单独核对")
    report["conversion_checks"] = {k: v for k, v in batch.items() if k != "groups"}
