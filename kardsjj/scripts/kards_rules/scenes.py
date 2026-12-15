"""Small, reusable in-memory positions for target and state dependent effects."""
from .analysis import recompile
from .bytecode import require
from .experimental import probe_experimental
from .storage import digest
from .validation import observed, test_updates, unknowns, unresolved_dependencies


def targets(scene):
    ids = [2+i for i in range(len(scene["left"]))] + [42+i for i in range(len(scene["right"]))]
    return ids + [1, 41]


def validate(scene, static):
    for key, limit in (("left", 3), ("right", 4), ("hand", 6), ("deck", 8)):
        names = scene[key]
        require(isinstance(names, list) and len(names) <= limit and set(names) <= set(static),
                "构造局面含未知单位或数量超限")
    require(type(scene["sourceSlot"]) is int and 0 <= scene["sourceSlot"] <= len(scene["hand"]),
            "待测卡牌的手牌位置不合法")
    require(type(scene["front"]) is int and scene["front"] in (0, 1, 2)
            and (not scene["front"] or scene["left" if scene["front"] == 1 else "right"]),
            "前线控制方与场上单位不符")
    require(type(scene["injured"]) is bool and type(scene["hqLoss"]) is int
            and 0 <= scene["hqLoss"] < 20, "受损条件无效")
    require(sorted(scene["targets"]) == sorted(targets(scene)), "目标枚举不能跳过或重复单位")


def build(profiles):
    """Profiles are pre-checked card records, never client/deck ownership data."""
    pool = [p for p in profiles.values() if p.get("eligible_for_probe") and not p.get("unknowns")
            and p.get("reference_match") and not p.get("has_local_functions")]
    def pick(kind, high=False, keyword=None):
        subset = [p for p in pool if p["stats"]["kind"] == kind
                  and (not keyword or keyword in p["keywords"])]
        require(subset, f"没有已核对的静态测试单位 {kind}")
        direction = -1 if high else 1
        return min(subset, key=lambda p: (len(p["keywords"]), direction * p["stats"]["cost"],
                                           direction * p["stats"]["attack"], p["id"]))["id"]
    low = [pick(k) for k in ("tank", "fighter", "infantry", "artillery", "bomber")]
    high = [pick(k, high=True) for k in ("tank", "fighter", "infantry", "artillery", "bomber")]
    guard = pick("infantry", keyword="Guard")
    layouts = {
        "allied_front": dict(left=low[:3], right=[low[4], low[0], high[2]], hand=[low[4], low[3]],
                             deck=low, front=1, hqLoss=4, injured=True, sourceSlot=0),
        "enemy_front": dict(left=[high[4], high[0], guard], right=[low[2], high[1], high[3]],
                            hand=[high[2], high[4], high[1]], deck=high, front=2, hqLoss=0,
                            injured=True, sourceSlot=3),
        "support_only": dict(left=[low[3], high[2]], right=[high[0], low[1], guard, low[4]],
                             hand=[], deck=high[::-1], front=0, hqLoss=8, injured=False, sourceSlot=0),
        "empty": dict(left=[], right=[], hand=[guard], deck=low[:2], front=0,
                      hqLoss=0, injured=False, sourceSlot=1),
    }
    for i, (label, scene) in enumerate(layouts.items()):
        scene["targets"] = targets(scene)
        if i % 2 == 1:
            scene["targets"].reverse()
        validate(scene, profiles)
    return layouts


def plan(cards, trials, deployments, helpers):
    """Add trials only when the original context may not exercise the intended branch."""
    subjects = {}
    profiles = {}
    for row in cards:
        k = row["id"]
        if deployments.get(k, {}).get("ok"):
            profiles[k] = row["static"]
        if k not in trials or trials[k]["ok"] or not row["has_hand_entry"] or row.get("abi_changes"):
            continue
        trial = trials[k]
        if trial.get("derived") or trial.get("truncated") or trial.get("faults"):
            continue
        status = trial.get("status")
        if status in ("no_legal_target", "effect_not_observed", "no_effect_calls", "play_rejected") or (
                status in ("vm_warning", "local_diagnostic") and not trial.get("extraChange")):
            subjects[k] = row["program_sha256"]
    if not subjects or not profiles or not helpers.get("source"):
        return {}
    try:
        fixtures = build(profiles)
    except ValueError as exc:
        return {"scenes/blocked": {"error": str(exc)}}
    return {"scenes/" + name: dict(scene=scene, subjects=subjects) for name, scene in fixtures.items()}


def run(payload, items, manifest, index, home, seed, helpers):
    if payload.get("error"):
        raise ValueError(payload["error"])
    fixture = payload["scene"]
    static = sorted({name for role in ("left", "right", "hand", "deck") for name in fixture[role]})
    validate(fixture, static)
    programs, proofs, results = {}, {}, {}
    for key, program_sha in payload["subjects"].items():
        try:
            programs[key] = recompile(items[key], manifest, index, program_sha, helpers=helpers, proofs=proofs)
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            results[key] = dict(name=key, ok=False, status="compile_changed", error=str(exc))
    keys = sorted(programs)
    if not keys:
        return results
    series = [probe_experimental(keys, programs, home=home, seed=seed, mode="baseline",
                                 static_dependencies=static, scene=fixture) for _ in range(2)]
    for key, base, check in zip(keys, *series, strict=True):
        require(key == base["name"] == check["name"], "局面试验卡牌身份不一致")
        same = digest(base) == digest(check)
        missing = set(unknowns(base)) | set(unresolved_dependencies(base, static))
        reached = base.get("entry") == programs[key]["entrypoints"]["OnPlayedFromHand"]
        valid = same and reached and not missing and observed(base, experimental=True, dependencies=static)
        result = dict(base, ok=bool(valid), repeatable=same, missing=sorted(missing),
                      observed_sha256=digest(base), baseline_equivalent=reached)
        if base.get("status") in ("no_legal_target", "play_rejected"):
            result["rejection_unchanged"] = bool(base.get("before") and base["before"] == base.get("after")
                                                  and not base.get("played") and not base.get("events"))
            if not result["rejection_unchanged"]:
                result.update(status="rejection_needs_review", error="拒绝行动的局面未能对齐")
        if not same:
            result.update(status="repeat_mismatch", error="构造局面重复执行不一致")
        elif base.get("ok") and not valid:
            result.update(status="trace_incomplete", error="无法核对全部局面依赖")
        results[key] = result
    test_updates(results, programs, proofs, home, seed, helpers, scene=fixture, static=static)
    from .validation import check_receivers
    check_receivers(programs, results)
    return results


def attach(cards, batches):
    by_id = {r["id"]: r for r in cards}
    stats = {}
    for label, (fixture, results) in batches.items():
        stats[label] = dict(scene=fixture, tested=len(results), observed=0, targeted=0,
                            rejected_unchanged=0, rejected_unverified=0)
        for key, result in results.items():
            row = by_id[key]
            require(row.get("trial"), "缺少基础试算，不能单独接受追加局面")
            if row["trial"].get("status") == "unresolved_declaration":
                result.update(ok=False, status="unresolved_declaration")
            result["grade"] = "yellow" if result.get("ok") else "red"
            row.setdefault("scenes", {})[label] = result
            if result.get("target") is not None:
                stats[label]["targeted"] += 1
            if "rejection_unchanged" in result:
                stats[label]["rejected_unchanged" if result["rejection_unchanged"] else "rejected_unverified"] += 1
            if result["ok"]:
                stats[label]["observed"] += 1
                row.setdefault("observed_scenes", []).append(label)
                if not row["executable"]:
                    row.update(executable=True, grade="yellow",
                               reason="在追加的目标与阵线局面中复现额外效果，依赖推断的符号")
    return stats
