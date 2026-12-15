"""Independent operand and iteration checks. Only a paired action can add a path."""
from collections import Counter
import json

from . import entry_collections, receiver_evidence, receiver_contexts, revision, static_evidence
from .analysis import observed_paths, read_record, recompile, _profile
from .bytecode import require
from .storage import digest


def collections(payload, inv, manifest, home, seed):
    out = entry_collections.inspect_collections(manifest, home, inventory_result=inv, seed=seed)
    require(payload["build"] == inv["source"]["steam_build"] == out["source"]["steam_build"] == revision.BASE
            and payload["helper"] == out["source"]["helper_sha256"] and out["seed"] == seed
            and out["source"]["kernel"] == entry_collections.probe.info(home), "数组遍历来源变化")
    return json.loads(json.dumps(out, allow_nan=False))


def attach_collections(report, result):
    if not result:
        return
    cards = {c["id"]: c for c in report["cards"] if c.get("status") == "matched"}
    held = result["validation"]
    require(result["bindings_reusable"] is result["execution_verified"] is result["normal_play_verified"] is False
            and result["active_cards"] == 0 and result["grade"] == "yellow" and held["selected"] > 0
            and not result["cards"].keys() & result["changed_cards"].keys(), "数组片段不能替代整卡程序")
    for field, key in (("cards", "summary"), ("changed_cards", "changed_summary")):
        stats = result[key]
        n = trials = draw_trials = 0
        for name, group in result[field].items():
            row = cards[name]
            require(row["sha256"] == group["sha256"] and group["whole_card"] is False
                    and bool(row.get("official_id")) == group["official"], "数组片段身份变化")
            for p in group["parts"]:
                require(not p["whole_card"] and not p["execution_verified"] and "operations" not in p
                        and p["component_support"] and all(held["families"][m].get("cards", 0) >= 2 and
                        not held["families"][m].get("wrong") for m in p["component_support"]), "数组遍历缺少同类对照")
                n += 1
                trial = p["trial"]
                cases = trial.get("cases", [])
                trials += len(cases)
                if trial["status"] == "observed":
                    require(trial["repeatable"] and cases and all(x["trace_sha256"] for x in cases),
                            "数组遍历轨迹未重放")
                if draw := p.get("draw"):
                    require("program" not in draw and draw["whole_card"] is draw["caller_trigger_verified"] is
                            draw["execution_verified"] is False, "抽牌片段被误当作触发验证")
                    completed = draw["trial"]
                    draw_trials += len(completed.get("cases", []))
                    if completed["status"] == "observed":
                        require(completed["repeatable"] and completed["cases"] and all(
                            c["items"] == c["visited"] and c["output"] == c["prior"] + c["items"]
                            and len(c["items"]) == draw["count"] and set(c["items"]) <= set(
                                c["zones"]["discard" if c["full_hand"] else "hand"]) for c in completed["cases"]),
                            "抽牌顺序、追加或区域不同")
            row["entry_collections"] = group
        require((len(result[field]), n, trials, draw_trials) ==
                (stats["cards"], stats["fragments"], stats["cases"], stats["draw_cases"]), "数组统计与明细不同")
    report["entry_collections"] = {k: v for k, v in result.items() if k not in ("cards", "changed_cards")}


def plan(rows, helpers, build):
    if build != revision.BASE or not helpers.get("source") or not helpers.get("result_slots"):
        return {}
    inputs = {}
    for row in rows:
        if row.get("official_id") and row["status"] == "matched":
            inputs[row["id"]] = dict(sha256=row["sha256"], parsed=row["parsed"], compiled=row["compiled"],
                                     grade=row["grade"], program_sha256=row.get("program_sha256"),
                                     dependencies=[] if row["compiled"] else row.get("dependencies", []))
    return {"confirmation/receivers": dict(rows=inputs, build=build)} if inputs else {}


def receivers(payload, items, manifest, index, home, seed, helpers):
    rows = []
    for name, data in payload["rows"].items():
        item = items[name]
        require(item["sha256"] == data["sha256"] and item["steam_build"] == payload["build"]
                and item.get("official_id"), "调用对象来源不一致")
        rows.append(dict(item, **data))
    out = receiver_evidence.run(rows, helpers=helpers, index=index, manifest=manifest, home=home, seed=seed)
    require(out["build"] == payload["build"] == revision.BASE and out["seed"] == seed
            and out["summary"]["official"] == len(rows) and not out["summary"]["whole_cards_verified"],
            "调用对象核对范围变化")
    out["input_sha256"] = digest(payload)
    if out["isolate"]:
        reference = static_evidence.load_reference(home)
        programs = {}
        for row in rows:
            key = row["id"]
            if key in out["isolate"]:
                row["static"] = _profile(row, read_record(row, manifest), reference)
                programs[key] = recompile(row, manifest, index, row["program_sha256"], helpers=helpers)
        out["comparisons"] = receiver_contexts.run(programs, rows, out, home=home, seed=seed)
    return out


def attach_receivers(report, out):
    if not out:
        return
    rows = {c["id"]: c for c in report["cards"] if c.get("official_id")}
    require(out["scope"] == "call_shape_only" and out["label_inferred"] and out["repeat_runs"] == 2
            and out["live_verified"] is out["effect_verified"] is False and not out["summary"]["whole_cards_verified"]
            and out["summary"]["isolated_cards"] == len(out["isolate"])
            and sum(out["summary"]["status"].values()) == out["summary"]["sites"], "调用对象证据范围不同")
    for name, methods in out["cards"].items():
        row = rows[name]
        isolated = out["isolate"].get(name, [])
        require(all(s["id"] == name and s["method"] in methods and s["program_sha256"] == row["program_sha256"]
                    for s in isolated), "隔离位置与当前指令不符")
        if isolated:
            require(not any(receiver_evidence.touches(out, row, t) for t in observed_paths(row)),
                    "仍有未经隔离的接收者冲突路径")
        row["receiver_checks"] = dict(methods=methods, isolate=isolated)
    report["receiver_checks"] = {k: v for k, v in out.items() if k not in ("cards", "comparisons")}
    if results := out.get("comparisons"):
        _attach_contexts(report, rows, out, results)


def _attach_contexts(report, rows, out, results):
    """Recheck context identity and both orientations before counting a changed outcome."""
    groups, totals = results["results"], results["summary"]
    require(results["build"] == out["build"] == revision.BASE and results["seed"] == out["seed"]
            and results["scope"] == "paired_synthetic_contexts" and results["live_verified"] is False
            and results["receiver_probe_sha256"] == out["probe_sha256"] and results["label_inferred"]
            and groups.keys() == out["isolate"].keys() and totals["isolated"] == len(groups)
            and totals["statuses"] == dict(Counter(g["status"] for g in groups.values()))
            and not totals["whole_cards_verified"], "阵营对照来源或范围变化")
    outcomes = Counter()
    gained = 0
    for name, group in groups.items():
        row = rows[name]
        receipts = group["cases"]
        require(group["complete"] is group["live_verified"] is False, "阵营对照仅作为黄级局面证据")
        if group["status"] == "unavailable":
            require(not receipts, "不可用的对照仍有结算")
            row["receiver_scenarios"] = group
            continue
        site = group["site"]
        counts = Counter(c["result"] for c in receipts)
        outcomes.update(counts)
        require(results["repeat_runs"] == 2 and results["probe_sha256"] and site in out["isolate"][name]
                and site["program_sha256"] == row["program_sha256"] and counts == group["counts"]
                and len(receipts) == len({(c["case"], c["owner"], c["active"]) for c in receipts})
                and group["status"] == ("offline_effect" if counts["effect"] else "branch_only"),
                "阵营对照指令、轨迹或计数变化")
        goal = "effect" if counts["effect"] else "branch"
        require({c["owner"] for c in receipts if c["result"] == goal} == {1, 2}, "缺失反向阵营对照")
        for pair in receipts:
            left, right = pair["original"], pair["candidate"]
            changed = left["sides"] != right["sides"]
            require(all(r["state_sha256"] and r["trace_sha256"] and len(r["sides"]) == len(r["receivers"])
                        for r in (left, right)) and changed == (pair["result"] in ("effect", "guard_only", "branch"))
                    and (changed or left == right), "未经过指令的路径发生改变")
            if pair["result"] != "effect":
                require(left["damage"] == right["damage"] and left["played"] == right["played"],
                        "非结算路径含有未解释的差异")
                continue
            require(right["played"] and right["damage"] and not pair["synthetic_marker"]
                    and left["damage"] != right["damage"] and left["state_sha256"] != right["state_sha256"]
                    and all(t["fn"] == "DamageCard" and t["before"] > t["after"] > 0 and not t["destroyed"]
                            for t in right["damage"]), "未能复核非致死伤害或出牌")
        row["receiver_scenarios"] = group
        if counts["effect"]:
            if not row["executable"]:
                require(row["grade"] == "red" and row["compiled"], "未生成当前程序")
                gained += 1
                row.update(grade="yellow", executable=True,
                           reason="以指令指定的单位判断对方后，在双方局面复现出牌与伤害。阵营解释依赖推断")
            row["counter_only"] = False
            row["assumptions"].append("保留原有调用差异，只将指定单位作为阵营来源的非致死结算计入黄级")
    require(outcomes == totals["outcomes"] and sum(outcomes.values()) == totals["pairs"], "双向局面数不同")
    report["receiver_scenarios"] = dict({k: v for k, v in results.items() if k != "results"}, gained=gained)
