"""Queue the complete card-pool scenarios separately from ordinary hand tests."""
from . import catalog_contexts as cc, diagnostics, pool_trials
from .analysis import recompile
from .bytecode import require
from .storage import digest


def plan(rows, roster, seed):
    if not roster.get("complete"):
        return {}
    available = {r["id"]: r["program_sha256"] for r in rows if r.get("compiled") and r.get("official_id")}
    seeds = list(dict.fromkeys((seed, 0, 1, 2, 3, 4)))[:5]
    tasks = {}
    for mode in ("draw", "followup"):
        labels = {pool_trials.ACTIVE, cc.HAND}
        if mode == "draw":
            labels.add(cc.RANDOM)
        subjects = sorted(r["id"] for r in rows if r["id"] in available and labels <= set(r["dependencies"]))
        if subjects:
            tasks[f"catalog/{mode}"] = dict(mode=mode, seeds=seeds, available=available, subjects=subjects,
                                           static_sha256=digest(roster))
    return tasks


def run(payload, items, catalog, manifest, index, home, helpers, reference):
    roster, rows = diagnostics.roster_for_task(payload, items, catalog, manifest, home, reference)
    programs, available = {}, payload["available"]
    for row in rows:
        if row["id"] in available:
            row.update(compiled=True, program_sha256=available[row["id"]])

    def load(keys):
        for name in sorted(set(keys) & available.keys() - programs.keys()):
            programs[name] = recompile(items[name], manifest, index, available[name], helpers=helpers)

    load(payload["subjects"])
    mode, seeds = payload["mode"], payload["seeds"]
    require(mode in ("draw", "followup") and sorted(programs) == payload["subjects"], "完整卡池待测对象变化")
    if mode == "draw":
        pre = cc.plan(roster, rows, programs, seeds=seeds)
        observe = cc.observe
    else:
        pre = cc.offer_plan(roster, programs, home, seeds=seeds)
        observe = cc.observe_offers
    load(pre["required"])
    result = observe(roster, rows, programs, home, seeds=seeds, helpers=helpers, subjects=pre["subjects"])
    require(result["catalog_sha256"] == roster["catalog_sha256"] and result["build"] == roster["build"]
            and result["seeds"] == seeds and result["eligible"] is result["card_verified"] is False
            and result["live_equivalent"] is False and result["results"].keys() <= pre["subjects"].keys(),
            "完整卡池试验对象或证据等级异常")
    result.update(mode=mode, required=pre["required"], planning_issues=pre["issues"],
                  subjects={k: available[k] for k in pre["subjects"]})
    from .creation_checks import collect
    collect(roster, rows, programs, result, home, mode, helpers)
    return result


def _confirmed(path, mode):
    common = (path.get("repeatable") is True and not path.get("diagnostics", True)
              and path.get("waiting") is False and path.get("eligible") is False and path.get("before")
              and path.get("after") and path["before"] != path["after"])
    if mode == "draw":
        return bool(common and not path.get("issues", True) and not path.get("missing", True)
                    and path.get("raw_sha256") == path.get("replay_sha256") and path.get("raw_sha256")
                    and all(path.get(k) is True for k in ("read_matched", "draw_matched", "settlement_matched")))
    return bool(common and path.get("issues") == ["extra_spawn_out_unverified"] and path.get("dependencies") == {}
                and all(path.get(k) is True for k in ("pick_matched", "created_matched", "delta_matched",
                                                      "can", "played", "spawn_readback")))


def attach(rows, batches):
    lookup = {row["id"]: row for row in rows}
    summary = {}
    for mode, batch in batches.items():
        require(batch["mode"] == mode and mode in ("draw", "followup")
                and batch["eligible"] is batch["card_verified"] is False, "试验分类不符")
        total, confirmed, added, supported = 0, 0, [], []
        for key, group in batch["results"].items():
            row = lookup[key]
            require(row["compiled"] and row.get("official_id")
                    and batch["subjects"][key] == row["program_sha256"]
                    and group["eligible"] is group["card_verified"] is False, "完整卡池试验对应卡牌变化")
            paths = group["paths"]
            seen, ok = set(), set()
            for path in paths:
                option = path["option" if mode == "draw" else "index"]
                pair = (path["seed"], option)
                require(pair not in seen and pair[0] in batch["seeds"]
                        and _confirmed(path, mode) is path["accepted"], "随机种子、分支或结算证据不一致")
                seen.add(pair)
                if path["accepted"]:
                    ok.add(pair)
            options = {o for _, o in seen}
            require(seen and seen == {(s, o) for s in batch["seeds"] for o in options}
                    and len(ok) == group["accepted_count"], "卡池分支有遗漏")
            if mode == "draw":
                require(batch["matrix_matched"] and group["program_sha256"] == row["program_sha256"]
                        and options in ({None}, {0, 1}) and group["accepted"] == (options == {o for _, o in ok}),
                        "完整卡池随机抽取缺失必经分支")
            else:
                require(options == {0, 1, 2} and group["accepted"] == bool(ok), "额外生成的选项不完整")
            row.setdefault("catalog_tests", {})[mode] = group
            total += len(paths)
            confirmed += len(ok)
            if group["accepted"]:
                supported.append(key)
                if not row["executable"]:
                    added.append(key)
                    row.update(executable=True, grade="yellow",
                               reason="已在完整卡池中核对筛选、抽取与手牌结果，其他条件仍须验证")
        require((total, confirmed) == (batch["paths"], batch["accepted_count"]), "完整卡池试验汇总不符")
        summary[mode] = {k: v for k, v in batch.items() if k not in ("results", "creation_audit")}
        summary[mode].update(confirmed=sorted(supported), added=sorted(added))
    return summary
