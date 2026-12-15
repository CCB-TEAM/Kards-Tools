"""Complete-catalog offers, replayed through the offline engine in isolated jobs."""
from collections import Counter
from . import diagnostics, pool_choices, pool_trials
from .analysis import recompile
from .bytecode import require
from .storage import digest


def plan(rows, reads, roster, seed):
    if not reads.get("matrix_matched") or not roster.get("complete"):
        return {}
    subjects = {name: row["program_sha256"] for name, row in reads["results"].items()
                if row.get("choice_matched")}
    if not subjects:
        return {}
    available = {r["id"]: r["program_sha256"] for r in rows if r.get("official_id") and r.get("compiled")}
    require(all(available.get(k) == v for k, v in subjects.items()), "动态卡池程序版本不一致")
    # Each seed must obtain its own fresh list through the real filter. The
    # original probe seed is the first, the rest are independent controls.
    seeds = list(dict.fromkeys([seed, 0, 1, 2, 3, 4]))[:5]
    return {f"offers/{i}": dict(subjects=subjects, available=available, seed=value,
                                static_sha256=digest(roster)) for i, value in enumerate(seeds)}


def run(payload, items, catalog, manifest, index, home, helpers, reference):
    roster, rows = diagnostics.roster_for_task(payload, items, catalog, manifest, home, reference)
    seed, available = payload["seed"], payload["available"]
    programs = {}
    def load(name):
        if name not in programs and name in available:
            programs[name] = recompile(items[name], manifest, index, available[name], helpers=helpers)
    for name, signature in payload["subjects"].items():
        require(available.get(name) == signature, "选牌试验的程序指纹变化")
        load(name)
    observations = pool_trials.observe(roster, programs, home=home, seed=seed)
    require(observations["matrix_matched"] and observations["seed"] == seed, "新种子的卡池读取核对失败")
    needed = pool_choices.required(observations, programs, seed)
    for name in needed:
        load(name)
    for row in rows:
        if row["id"] in available:
            row.update(compiled=True, program_sha256=available[row["id"]])
    result = pool_choices.run(roster, programs, observations, rows=rows, home=home, seed=seed)
    require(not result["issues"] and result["build"] == roster["build"]
            and result["eligible"] is False and result["card_verified"] is False,
            "无法核对完整卡池选择结果")
    result.update(filter_sha256=digest(observations), candidates=needed,
                  repeats=2, filter_verified=observations["choice_matches"])
    from .creation_checks import collect
    collect(roster, rows, programs, result, home, "offers", helpers, observations)
    return result


def _accepted(path):
    return (all(path.get(k) is True for k in ("pick_matched", "created_matched", "delta_matched", "repeatable",
                                               "can", "played", "settled"))
            and path.get("waiting") is False and path.get("eligible") is False
            and path.get("before") and path.get("after") and path["before"] != path["after"]
            and path.get("issues") == [] and path.get("diagnostics") == {} and path.get("dependencies") == {}
            and type(path.get("index")) is int and 0 <= path["index"] < 3
            and len(path.get("offered", ())) == 3 and path.get("selected") == path["offered"][path["index"]])


def attach(rows, batches):
    by_name = {row["id"]: row for row in rows}
    total = Counter()
    reasons, errors, seeds, new, confirmed = Counter(), Counter(), [], [], set()
    for key, batch in sorted(batches.items()):
        require(batch["seed"] not in seeds and batch["eligible"] is False and batch["card_verified"] is False,
                "重复种子或动态选牌证据范围不符")
        seeds.append(batch["seed"])
        counts = Counter()
        for name, record in batch["results"].items():
            row = by_name[name]
            require(row["compiled"] and row.get("official_id"), "动态选牌对象缺少当前版本身份")
            target = row.setdefault("offers", {"paths": [], "issues": [], "accepted": 0})
            target["issues"].extend(record["issues"])
            errors.update(record["issues"])
            seen = set()
            for path in record["paths"]:
                require(path["index"] not in seen, "同一选择位置重复计数")
                seen.add(path["index"])
                accepted = bool(_accepted(path))
                require(accepted == path["settled"], "选牌结果与结算证据不符")
                target["paths"].append(dict(path, seed=batch["seed"], accepted=accepted))
                counts["paths"] += 1
                reasons.update(path["issues"])
                for field, outcome in (("picks", "pick_matched"), ("creations", "created_matched"),
                                       ("deltas", "delta_matched"), ("settled", "settled")):
                    counts[field] += int(path[outcome])
                if accepted:
                    target["accepted"] += 1
                    confirmed.add(name)
                    if not row["executable"]:
                        row.update(executable=True, grade="yellow",
                                   reason="在空牌库且费用刚好足够时，完整卡池选择及结算可重复，其他局面待核对")
                        new.append(name)
            if seen:
                require(seen in ({0}, {0, 1, 2}), "选牌位置不完整")
        require(all(batch[k] == counts[k] for k in ("paths", "picks", "creations", "deltas", "settled")),
                "动态卡池计数不守恒")
        total.update(counts)
    return dict(total, seeds=seeds, confirmed=sorted(confirmed), added=sorted(new),
                path_issues=dict(reasons), issues=dict(errors))
