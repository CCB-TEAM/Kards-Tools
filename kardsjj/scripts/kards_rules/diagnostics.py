"""Cross-card name recovery and pool reads. Neither supplies execution evidence by itself."""
import json
from . import pool, pool_trials, symbol_evidence
from .analysis import _profile, read_record, recompile
from .bytecode import require
from .storage import digest


def unit_actions(profiles, home, seed):
    from .keyword_trials import keyword_info, probe_keywords
    source = keyword_info(home)
    units = probe_keywords(profiles, home=home, seed=seed)
    require(set(units) == set(profiles) and keyword_info(home) == source,
            "基础单位行动试验的来源或名单发生变化")
    for key, record in units.items():
        require(record["profile_sha256"] == profiles[key]["sha256"]
                and not any(record[k] for k in ("eligible", "executable", "effect_verified", "ok")),
                "基础单位的关键词核对不得升级整卡")
    return dict(source=source, units=units)


def attach_units(report, payload):
    if not payload:
        return
    # Keep the original observations in the task store, with aggregate and
    # per-skill digests in the portable report. Never mutate an existing grade.
    records = payload["units"]
    total = dict(attempted=len(records), official=0, basic=0, repeated=0,
                 with_keywords=0, cases=0, passed_cases=0, skills={}, source=payload["source"])
    seen = set()
    for row in report["cards"]:
        name = row["id"]
        if name not in records:
            continue
        record = records[name]
        require(name not in seen and record["name"] == name
                and row["static"]["sha256"] == record["profile_sha256"], "基础单位试验对象不一致")
        seen.add(name)
        total["official"] += int(bool(row.get("official_id")))
        total["basic"] += int(record["basic_verified"])
        total["repeated"] += int(record["repeated"])
        total["with_keywords"] += int(bool(record["verified_keywords"]))
        compact = dict(record, checks={})
        for skill, result in record["checks"].items():
            observations = result["samples"]
            require(observations and digest(observations) == result["sha256"], "关键词行动证据缺失或变化")
            n = len(observations)
            info = total["skills"].setdefault(skill, dict(attempted=0, verified=0, cases=0,
                                                         scope=result["scope"]))
            info["attempted"] += 1
            info["verified"] += int(result["verified"])
            info["cases"] += n
            total["cases"] += n
            total["passed_cases"] += n if result["verified"] else 0
            compact["checks"][skill] = dict(result, samples=n)
        row["unit_actions"] = compact
    require(seen == records.keys(), "基础单位试验对象丢失")
    report["unit_actions"] = total


def plan(rows, roster, inv, helpers):
    tasks = {}
    if helpers.get("source") and inv.get("registry", {}).get("source"):
        tasks["symbol-audit"] = dict(folds=5)
        tasks["field-audit"] = dict(build=inv["source"]["steam_build"])
        tasks["novel-audit"] = dict(build=inv["source"]["steam_build"],
                                    helper=helpers["source"]["sha256"])
        if helpers.get("result_slots"):
            tasks["extended-entries"] = dict(tasks["novel-audit"])
            tasks["conditional-entries"] = dict(tasks["novel-audit"])
    if roster.get("complete"):
        from .static_evidence import BUILD
        if roster.get("build") == BUILD and inv.get("registry", {}).get("source"):
            tasks["innate-actions"] = dict(static_sha256=digest(roster))
            from . import rarity
            if roster.get("catalog_sha256") == rarity.SNAPSHOT and helpers.get("source"):
                from . import child_checks
                tasks["static-children"] = child_checks.plan(rows, roster)
                programs = {r["id"]: {k: r[k] for k in ("program_sha256", "entries", "local_events", "dependencies")}
                            for r in rows if r.get("official_id") and r.get("compiled")}
                tasks["veteran-actions"] = dict(static_sha256=digest(roster), programs=programs)
        subjects = {r["id"]: r["program_sha256"] for r in rows if r.get("official_id") and r.get("compiled")
                    and {"GetAllActiveStaticCards", "GetAllStaticCards"} & set(r["dependencies"])}
        tasks["pool-audit"] = dict(subjects=subjects, static_sha256=digest(roster))
    return tasks


def names(payload, inv, manifest, home):
    result = symbol_evidence.inspect_symbols(manifest, home, inventory_result=inv, folds=payload["folds"])
    require(result["source"]["steam_build"] == inv["source"]["steam_build"]
            and result["bindings_reusable"] is False and result["execution_verified"] is False,
            "符号试验不得越过作用域或提升整卡等级")
    return result


def field_names(payload, inv, manifest, home):
    from . import class_fields
    result = class_fields.inspect_fields(manifest, home, inventory_result=inv)
    require(payload["build"] == result["source"]["steam_build"] == inv["source"]["steam_build"]
            and result["bindings_reusable"] is False and result["execution_verified"] is False,
            "字段证据仅限本版本的静态核对")
    return result


def novel_scan(payload, inv, manifest, home, seed):
    from . import novel_candidates, novel_trials
    result = novel_candidates.inspect_candidates(manifest, home, inventory_result=inv, include_programs=True)
    require(payload["build"] == result["source"]["steam_build"] == inv["source"]["steam_build"]
            and payload["helper"] == result["source"]["helper_sha256"]
            and result["bindings_reusable"] is False and result["execution_verified"] is False
            and result["active_cards"] == 0, "未对齐的入口仅作独立核对")
    trials = novel_trials.inspect_trials(manifest, home, inventory_result=inv, candidates=result, seed=seed)
    require(trials["active_cards"] == 0 and trials["whole_card"] is trials["execution_verified"] is False
            and trials["scope"] == "direct_entry", "直接调用不应升级为可用整卡")
    for group in ("cards", "changed_cards"):
        require(trials[group].keys() == {k for k, r in result[group].items() if r["entries"]},
                "直接调用的入口清单不一致")
        for key, entry in trials[group].items():
            row = result[group][key]
            require(entry["sha256"] == row["sha256"] and entry["whole_card"] is False
                    and entry["entries"].keys() == {x["name"] for x in row["entries"]}, "直接调用记录不符")
            for observation in row["entries"]:
                del observation["program"]
                observation["trial"] = entry["entries"][observation["name"]]
    result["trials"] = {k: v for k, v in trials.items() if k not in ("cards", "changed_cards")}
    # Some declaration histograms use an integer arity. Store a single wire
    # representation so a fresh result and a resumed JSON job hash identically.
    return json.loads(json.dumps(result, allow_nan=False))


def attach_novel(report, result):
    if not result:
        return
    require(not result["cards"].keys() & result["changed_cards"].keys(), "候选入口来源重复")
    records = {**result["cards"], **result["changed_cards"]}
    report["novel"] = {k: v for k, v in result.items() if k not in ("cards", "changed_cards")}
    seen = set()
    for row in report["cards"]:
        key = row["id"]
        if key not in records:
            continue
        record = records[key]
        require(key not in seen and row["sha256"] == record["sha256"] and record["whole_card"] is False
                and record["execution_verified"] is False and all("program" not in e for e in record["entries"]),
                "候选入口与真实卡牌记录不一致或误带程序体")
        seen.add(key)
        row["novel_entries"] = dict(record, source="changed" if key in result["changed_cards"] else "new")
    require(seen == records.keys(), "候选入口清单有遗漏")


def extend_entries(payload, inv, manifest, home, seed, *, conditional=False):
    if conditional:
        from .entry_conditions import inspect_conditions as inspect
    else:
        from .entry_extensions import inspect_extensions as inspect
    result = inspect(manifest, home, inventory_result=inv, seed=seed)
    require(payload["build"] == inv["source"]["steam_build"] == result["source"]["steam_build"]
            and payload["helper"] == result["source"]["helper_sha256"] and result["seed"] == seed
            and result["bindings_reusable"] is result["execution_verified"] is False
            and result["rank_diagnostics"]["rank_alone_accepted"] is False and result["active_cards"] == 0,
            "新增入口的来源、名称或运行范围不一致")
    return json.loads(json.dumps(result, allow_nan=False))


def attach_extensions(report, result, *, conditional=False):
    if not result:
        return
    rows = {r["id"]: r for r in report["cards"] if r["status"] == "matched"}
    field = "entry_conditions" if conditional else "entry_extensions"
    require(not result["cards"].keys() & result["changed_cards"].keys(), "新增入口身份重复")
    for key, entry in {**result["cards"], **result["changed_cards"]}.items():
        row = rows[key]
        require(row["sha256"] == entry["sha256"] and entry["whole_card"] is False,
                "追加入口来源不一致")
        for name, item in entry["entries"].items():
            trial = item["trial"]
            require(name == item["name"] and "program" not in item, "新增入口身份不同或误带原始程序")
            if conditional:
                group = result["validation"]["groups"].get(item["family"], {})
                n = group.get("selected", 0)
                support = "family" if n >= 2 else "single" if n else "no_whole_entry"
                require(result["direct_entry_only"] is True and not group.get("wrong") and
                        item["holdout_support"] == support and item["holdouts"] == n, "条件入口的独立留出依据不符")
                if trial["status"] == "observed":
                    require(trial["direct_entry_only"] is True and trial["play_legality_verified"] is False
                            and trial["tested_edges"] + len(trial["missing_edges"]) == 2 * len(item["branches"]),
                            "条件分支覆盖不完整或越过试验范围")
            else:
                require(item["holdouts"] >= 2, "新增入口缺少独立留出")
            if trial["status"] == "observed":
                require(trial["repeatable"] is True and trial["dependency_effects_verified"] is False
                        and trial["whole_card"] is False, "新增入口的观测不代表整卡")
        row[field] = entry["entries"]
    report[field] = {k: v for k, v in result.items() if k not in ("cards", "changed_cards")}


def attach_fields(report, result):
    if not result:
        return
    report["fields"] = {k: v for k, v in result.items() if k not in ("cards", "changed_cards")}
    require(not result["cards"].keys() & result["changed_cards"].keys(), "声明记录重复")
    records = {**result["cards"], **result["changed_cards"]}
    for row in report["cards"]:
        record = records.get(row["id"])
        if record:
            require(row["sha256"] == record["sha256"], "声明证据与本机构建不符")
            row["class_fields"] = record


def roster_for_task(payload, items, catalog, manifest, home, reference):
    # A resumed task can run before the report is assembled. Re-read current
    # metadata by identity, instead of persisting a second copy of the roster.
    rows = []
    for c in items.values():
        if c.get("official_id"):
            record = read_record(c, manifest)
            rows.append(dict(c, extracted=True, static=_profile(c, record, reference)))
    roster = pool.build_pool(rows, catalog, home=home)
    require(roster["complete"] and digest(pool.summary(roster)) == payload["static_sha256"],
            "卡池核对期间静态输入改变")
    return roster, rows


def read_pool(payload, items, catalog, manifest, index, home, seed, helpers, reference):
    roster, rows = roster_for_task(payload, items, catalog, manifest, home, reference)
    programs, failed = {}, {}
    for name, sha in payload["subjects"].items():
        try:
            programs[name] = recompile(items[name], manifest, index, sha, helpers=helpers)
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            failed[name] = str(exc)
    result = pool_trials.observe(roster, programs, home=home, seed=seed)
    require(result["build"] == roster["build"] and result["eligible"] is False
            and result["card_verified"] is False and result["selection_verified"] is False,
            "单独核对读取不能确认选择或使用")
    result.update(compile_failed=failed, subjects=len(payload["subjects"]))
    return result


def veteran_actions(payload, items, catalog, manifest, home, seed, helpers, reference):
    from . import veteran_trials
    _, rows = roster_for_task(payload, items, catalog, manifest, home, reference)
    programs = payload["programs"]
    for row in rows:
        row.update(programs.get(row["id"], {}), compiled=row["id"] in programs)
    result = veteran_trials.observe(rows, catalog, helpers, seed=seed, manifest=manifest, home=home)
    require(result["build"] == catalog["steam_build"] and result["relation"]["matched"]
            and result["eligible"] is result["effect_verified"] is result["live_verified"] is False,
            "老练试验与当前构建或证据范围不一致")
    return result


def attach_veterans(report, result):
    if not result:
        return
    from . import veteran_trials
    rows = {row["id"]: row for row in report["cards"] if row.get("official_id")}
    summary = veteran_trials.summary(result)
    require(len(result["identities"]) == len(set(result["identities"])), "老练配对重复")
    for name in result["identities"]:
        variant = name + "_vet"
        require(variant in rows[name].get("declared_cards", []) and variant in rows
                and rows[name].get("relations_corroborated"), "老练形态的关联对象未核对")
        rows[name]["veteran_variant"] = variant
        rows[variant]["veteran_source"] = name
    for case in result["cases"]:
        require(case["eligible"] is case["effect_verified"] is False
                and (not case["checked"] or (case["reproduced"] and case["repeatable"] and not case["issues"])),
                "老练的限定观测不能越过已验证的范围")
        rows[case["name"]].setdefault("veteran_tests", []).append(case)
    summary["evidence"] = {k: v for k, v in result.items() if k not in ("cases", "identities")}
    report["veterans"] = summary


def innate_actions(payload, items, catalog, manifest, home, seed, reference):
    from . import innate_profiles, innate_trials
    _, rows = roster_for_task(payload, items, catalog, manifest, home, reference)
    audit = innate_profiles.audit(rows, catalog, manifest=manifest, home=home)
    result = innate_trials.run(audit, home=home, seed=seed)
    require(result["input_sha256"] == audit["input_sha256"] and not result["inheritance_verified"]
            and not result["eligible"] and not result["effect_verified"], "基础行动试验超出核对范围")
    result["review"] = innate_profiles.summary(audit)
    result["registry_sha256"] = audit["registry_sha256"]
    result["profiles"] = {name: {k: v for k, v in entry.items() if k != "profile"}
                          for name, entry in audit["results"].items()}
    return result


def attach_innate(report, result):
    if not result:
        return
    seen = set()
    for row in report["cards"]:
        name = row["id"]
        if name not in result["profiles"]:
            continue
        info = result["profiles"][name]
        require(name not in seen and row.get("official_id") and not row.get("unit_actions")
                and row["static"].get("has_local_functions") is False, "基础单位试验分组重复或身份不符")
        seen.add(name)
        record = result["results"].get(name)
        if record:
            require(info["profile_sha256"] == record["profile_sha256"]
                    and (not record["basic_verified"] or record["scope"] == "corroborated"),
                    "基础行动不能超出已核实的字段范围")
        row["innate"] = dict(info, trial=record)
    require(seen == result["profiles"].keys() and result["results"].keys() <= seen, "基础单位声明核对不完整")
    report["innate"] = {k: v for k, v in result.items() if k not in ("results", "profiles")}


def attach(report, symbols, reads):
    if symbols:
        report["symbols"] = {k: v for k, v in symbols.items() if k != "cards"}
        for row in report["cards"]:
            if row["id"] in symbols["cards"]:
                row["symbol_candidates"] = symbols["cards"][row["id"]]
    if reads:
        report["pool_trials"] = {k: v for k, v in reads.items() if k != "results"}
        for row in report["cards"]:
            group = reads["results"].get(row["id"])
            if group:
                row["pool_trial"] = group
