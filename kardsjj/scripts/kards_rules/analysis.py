"""Per-card reconstruction and defensively scoped trial observations."""
from collections import Counter, defaultdict

from .bytecode import decode, calls, require, walk
from .compiler import compile_current, literal_cards, detect_call_change
from .flow import hand_scope
from .static_evidence import compare_record, parse_record
from . import inventory, asset_registry, revision
from .bytecode import class_names
from .field_evidence import call_sites
from .kernel_bridge import probe_candidates
from .outputs import unobserved_returns
from .validation import comparable as _comparable, unknowns as _unknowns, observed, test_updates
from .validation import unresolved_dependencies, check_receivers, explicit_opposite
from .storage import digest


def _trace_plan(fns, names=None):
    """Retain addresses and checksums, not raw expressions or client assets."""
    plans = []
    for f in fns.values():
        if f.wrapper:
            continue
        role = "graph" if f.graph else names.functions.get(f.index) if names else None
        checkpoints = []
        for pc, node in f.steps.items():
            methods = [(names.name(t) if names else None) or f"{t[1]:02x}/{t[2]}"
                       for t in walk(node) if t[0] == "call"]
            if methods or node[0] in ("unless", "jump", "push", "pop_unless"):
                step = dict(pc=pc, op=node[0])
                if methods:
                    step["calls"] = methods
                if node[0] in ("unless", "jump", "push"):
                    step["destination"] = node[1]
                checkpoints.append(step)
        plans.append(dict(index=f.index, role=role, statements=len(f.steps), address=f.offset, flow=checkpoints))
    return plans


def _base(item):
    fields = ("id", "asset", "status", "category", "official_id", "official_status", "title_zh", "title",
              "import_id", "edition", "kind", "cost", "attack", "defense", "operation_cost", "faction",
              "range", "sha256", "offset", "size", "identity_kind", "title_digest", "record_source",
              "is_data_only", "native_parent_class", "parent_verified", "base_fields_status", "uncertain_fields",
              "layout_evidence", "catalog_exile")
    return {k: item[k] for k in fields if k in item}


def read_record(item, manifest):
    if item.get("record_source") == "registry":
        return asset_registry.read_record(item, manifest)
    return inventory.read_record(item, manifest)


def blocked(item, reason):
    return {**_base(item), "grade": "red", "reason": reason, "dependencies": [], "parsed": False,
            "extracted": False, "compiled": False, "executable": False, "has_hand_entry": False}


def _profile(item, body, reference=None):
    try:
        profile = compare_record(item, body, reference) if reference else parse_record(item, body)
        return {k: v for k, v in profile.items() if k not in ("numeric_slots", "compared_fields")}
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        return {"status": "unreadable", "reason": str(exc), "eligible_for_probe": False}


def _apply_profile(program, profile):
    if profile.get("status") == "unreadable":
        return
    d = program["definition"]
    stats = profile["stats"]
    d.update(type="gotcha" if stats["kind"] == "countermeasure" else stats["kind"],
             operationcost=stats["operation_cost"], attack=stats["attack"], defense=stats["defense"],
             range=stats["range"], faction=stats["faction"], hasGuard="Guard" in profile["keywords"],
             heavyArmor=profile["heavy_armor"], targetTax=profile["target_tax"], cipher=profile["cipher"],
             waitForHandTarget=profile["wait_for_hand_target"],
             chooseOneOptionCount=len(profile["choice_targets"]), chooseOneSelectTargets=profile["choice_targets"])
    # Never turn off an ambiguous targeting guard with a default value.
    if profile["select_target"] or not program.get("locals", {}).get("CanPlayFromHand"):
        d["selectTargetOnPlayedFromHand"] = profile["select_target"]
    if all(profile["innate_abilities"]):
        d["innateAbilities"] = profile["innate_abilities"]


def inspect_card(item, manifest, index, *, helpers=None, static_reference=None):
    result = blocked(item, item.get("reason", "记录身份无法核对"))
    if item["status"] != "matched" or item.get("official_status") == "conflict":
        return result
    record = read_record(item, manifest)
    result["extracted"] = True
    result["static"] = profile = _profile(item, record, static_reference)
    routines = decode(record)
    result["segments"] = len(routines)
    result["statements"] = sum(len(f.steps) for f in routines.values())
    if not routines:
        result["reason"] = "没有识别出本地指令段，尚未核对继承效果或静态效果"
        return result
    issues = [f"段 {f.index} {f.issue}" for f in routines.values() if f.issue]
    if issues:
        result["reason"] = "；".join(issues)
        return result
    result.update(parsed=True, wrappers=[list(f.wrapper) for f in routines.values() if f.wrapper],
                  calls=sum(1 for f in routines.values() for _ in calls(f)))
    mapping = class_names(routines)
    if not mapping:
        result.update(reason="本地函数表与声明未能逐一对应", flow=_trace_plan(routines))
        return result
    result.update(class_bindings=len(mapping),
                  local_links=[[caller, pc, target] for caller, pc, _, _, target in call_sites(routines, mapping)
                               if target is not None])
    if not revision.can_evaluate(item, profile, helpers):
        result.update(reason="当前构建的声明或共享库缺少可核对的版本依据", flow=_trace_plan(routines))
        return result
    reference = index.get(item["id"])
    if item.get("record_source") == "registry" and (item.get("uncertain_fields") or
                                                    not profile.get("reference_match")):
        result.update(reason="注册表已核实身份及指令，补充记录的静态定义尚未独立核实", flow=_trace_plan(routines))
        return result
    try:
        program, names, changes = compile_current(item, routines, reference, helpers)
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        result.update(reason=str(exc), flow=_trace_plan(routines))
        if reference:
            drift = detect_call_change(routines, reference)
            if drift:
                result.update(drift)
        return result
    hand = "OnPlayedFromHand" in program["entrypoints"]
    if sites := list(explicit_opposite(program)):
        result["explicit_receivers"] = sites
    _apply_profile(program, profile)
    result.update(compiled=True, program_sha256=digest(program), entries=program["entrypoints"],
                  local_events={k: v[0]["bo"] for k, v in program.get("locals", {}).items()
                                if k.startswith("On") and v},
                  scene_definition={k: program["definition"].get(k)
                                    for k in ("type", "waitForHandTarget", "chooseOneOptionCount")},
                  flow=_trace_plan(routines, names), dependencies=names.dependency_list(),
                  abi_changes=changes, literal_cards=literal_cards(program), detached=names.detached,
                  scalar_changes=names.scalar_changes, guard_changes=names.guard_changes,
                  receiver_changes=names.receiver_changes, equivalent_bodies=names.equivalent_bodies,
                  current_recovery=names.current_recovery,
                  output_changes=names.output_changes,
                  hand_scope=hand_scope(program),
                  assumptions=sorted(set(names.reasons)), inferred_defaults=bool(program.get("instance_defaults")),
                  definition_fields=sorted(program["definition"]), has_hand_entry=hand,
                  reason="等待普通出牌试算" if hand else "已生成局部或触发规则，缺少该事件的测试局面")
    return result


def recompile(item, manifest, index, expected, *, proofs=None, helpers=None):
    record = read_record(item, manifest)
    fns = decode(record)
    hint = index[item["id"]]
    program, names, _ = compile_current(item, fns, hint, helpers)
    _apply_profile(program, _profile(item, record))
    require(digest(program) == expected, f"{item['id']} 重读时程序指纹已变化")
    if proofs is not None and helpers:
        proofs[item["id"]] = unobserved_returns(fns, names, program, helpers)
    return program


def probe_group(group, items, manifest, index, home, seed, *, helpers=None):
    """Compile afresh and compare baseline, restored dispatch and deterministic replay."""
    programs, outcomes, proofs = {}, {}, {}
    for key, expected in group.items():
        try:
            programs[key] = recompile(items[key], manifest, index, expected, proofs=proofs, helpers=helpers)
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            outcomes[key] = {"ok": False, "status": "compile_changed", "error": str(exc)}
    if not programs:
        return outcomes
    keys = sorted(programs)
    base = probe_candidates(keys, programs, home=home, seed=seed)
    fixed = probe_candidates(keys, programs, home=home, seed=seed, repair_dispatch=True)
    repeated = probe_candidates(keys, programs, home=home, seed=seed, repair_dispatch=True)
    for key, old, new, again in zip(keys, base, fixed, repeated, strict=True):
        require(all(r.get("name") == key for r in (old, new, again)), f"批量输出顺序异常 {key}")
        repeatable = digest(new) == digest(again)
        stable = _comparable(old) == _comparable(new)
        if missing := unresolved_dependencies(new):
            new = dict(new, unverifiedDependencies=missing)
        valid = observed(new)
        observation = dict(new)
        observation.update(old_status=old.get("status"), old_ok=observed(old),
                           old_missing=_unknowns(old), missing=_unknowns(new), repeatable=repeatable,
                           baseline_equivalent=stable, ok=bool(valid and repeatable and stable),
                           observed_sha256=digest(new), dispatch_ok=bool(valid and repeatable and stable))
        if not repeatable:
            observation.update(status="repeat_mismatch", error="同一种子和相同局面重复运行不一致")
        elif not stable:
            observation.update(status="dispatch_changed", error="修复前后可观察操作出现差异")
        elif missing and new.get("ok"):
            observation.update(status="missing_dependency", error="额外依赖未核对 " + "、".join(missing))
        elif not valid and new.get("ok"):
            observation.update(status="trace_incomplete", error="出牌或额外状态变化证据不完整")
        outcomes[key] = observation
    test_updates(outcomes, programs, proofs, home, seed, helpers)
    check_receivers(programs, outcomes)
    return outcomes


def attach_trials(cards, outcomes, control=None):
    for row in cards:
        key = row["id"]
        if row.get("has_hand_entry") and key in outcomes:
            trial = outcomes[key]
            declaration = row.get("static", {})
            drift = set(declaration.get("differing_fields", [])) & {
                "keywords", "trigger_count", "suppression_trigger_count"}
            if "innate_abilities" in declaration.get("differing_fields", []) and not all(
                    declaration.get("innate_abilities", {})):
                drift.add("innate_abilities")
            if drift:
                trial.update(ok=False, status="unresolved_declaration", error="关键静态定义与参照有差异",
                             missing=sorted(set(trial.get("missing", [])) | {"静态/" + v for v in drift}))
            row.update(trial=trial, reason=trial.get("error") or trial["status"])
            if trial.get("ok"):
                row.update(executable=True, grade="yellow", reason="普通出牌出现可观察效果，符号与部分静态定义为推断")
                experiment = trial.get("experiment", {})
                if experiment.get("observer_assumed_false"):
                    row["assumptions"].append("数值标签仅在不通知外部对象的路径核对。单独的显示变化不计作效果")
                if trial.get("derived"):
                    row["reason"] = "显式装入衍生目标，重复结算一致，仍依赖推断的符号与静态定义"
                    row["assumptions"].append("只验证该次产生的实体与可观察后效，衍生卡其他效果尚未全面核对")
                    if experiment.get("verified_creation"):
                        row["assumptions"].append("保留原始空返回告警。核对输出无读取点，两个替代值下生成对象、动作和结算一致")
                elif experiment.get("matched"):
                    row["reason"] = "隔离内核复现实验效果，保留原始输出告警，函数绑定仍为推断"
                    if experiment.get("damage"):
                        row["assumptions"].append("按共用函数推断结算后防御不大于 0 的布尔输出")
                    if experiment.get("counter_writes"):
                        row["assumptions"].append("写入内部计数或标记后，逐次核对保存值与类型")
                    if experiment.get("unread"):
                        row["assumptions"].append("输出无读取点。原始返回值缺失，按类型替换两种值后结果一致")
        if control and control.get("passed") and key in control["cards"]:
            result = control["cards"][key]
            require(row["sha256"] == result["sha256"] and row["parsed"], "控制权对照与当前安装不一致")
            row.update(executable=True, grade="yellow", control=result, reason="普通控制权转移已交叉复验，部分调用含义为推断",
                       dependencies=sorted(set(row["dependencies"]) | set(result["dependencies"])))
        row["generated"] = bool(row["compiled"] or row.get("control"))
        if row.get("deployment", {}).get("ok"):
            row["reason"] = "已核验基础部署，部署后的继承效果仍缺依据"


def observed_paths(row):
    yield from (s for s in row.get("current_entries", {}).get("samples", []) if s["accepted"])
    yield from (case for case in row.get("receiver_scenarios", {}).get("cases", []) if case["result"] == "effect")
    if row.get("control"):
        yield row["control"]
    yield from (trial for trial in row.get("creation_checks", []) if trial["accepted"])
    for group in row.get("catalog_tests", {}).values():
        if group["accepted"]:
            yield from (trial for trial in group["paths"] if trial["accepted"])
    for sample in row.get("offers", {}).get("paths", []):
        if sample.get("accepted"):
            yield sample
    for group in row.get("contexts", {}).values():
        for sample in group.get("samples", ()):
            if sample.get("accepted"):
                yield sample
    for key in ("reaction", "response", "predicate_tests", "upgrades", "hand_replies", "conversions",
                "damage_contexts", "reveal_contexts", "counter_contexts", "turn_contexts", "draw_contexts", "paid_contexts", "self_draw_contexts", "deck_contexts",
                "hand_target_contexts", "movement_contexts", "hand_catalog_contexts", "combat_contexts", "targeted_contexts", "progress_contexts", "forecast_contexts", "entry_contexts", "conditional_contexts", "weather_contexts", "battlefield_contexts", "catalog_delivery_contexts", "catalog_battle_contexts", "exit_contexts", "summon_contexts", "pool_spawn_contexts"):
        for sample in row.get(key, {}).get("samples", []):
            if sample.get("accepted"):
                yield sample
    for trial in (row.get("trial", {}), *row.get("triggers", {}).values(),
                  *row.get("scenes", {}).values(), *row.get("choices", {}).get("paths", []),
                  *row.get("histories", {}).values(), *row.get("actions", {}).values(),
                  *row.get("picker", {}).get("paths", [])):
        if trial.get("ok"):
            yield trial


def field_only(row):
    paths = list(observed_paths(row))
    return bool(paths) and all(t.get("counterOnly") for t in paths)


def totals(cards):
    grades = Counter(c["grade"] for c in cards)
    stats = {k: sum(bool(r.get(k)) for r in cards)
             for k in ("extracted", "parsed", "compiled", "generated", "has_hand_entry", "executable")}
    stats.update(total=len(cards), **{k: sum(r["status"] == k for r in cards)
                                    for k in ("matched", "missing", "conflict")},
                 **{level: grades[level] for level in ("green", "blue", "yellow", "red")})
    stats["static_parsed"] = sum("stats" in r.get("static", {}) for r in cards)
    stats["registry_only"] = sum(r.get("record_source") == "registry" for r in cards)
    stats["class_bindings"] = sum(r.get("class_bindings", 0) for r in cards)
    stats["linked_bodies"] = sum(bool(r.get("class_bindings")) for r in cards)
    stats["local_links"] = sum(len(r.get("local_links", [])) for r in cards)
    stats["data_only"] = sum(r.get("is_data_only") is True and r.get("parent_verified") is True and
                             r.get("segments") == 0 for r in cards)
    stats["deployment_only"] = sum(r.get("deployment", {}).get("ok", False) for r in cards)
    stats["trigger_observed"] = sum(bool(r.get("observed_events")) for r in cards)
    stats["trigger_only"] = sum(bool(r.get("observed_events")) and not r.get("trial", {}).get("ok")
                                and not r.get("control") for r in cards)
    stats["scenario_observed"] = sum(bool(r.get("observed_scenes")) for r in cards)
    stats["scenario_only"] = sum(bool(r.get("observed_scenes")) and not r.get("trial", {}).get("ok")
                                 and not r.get("observed_events") and not r.get("control") for r in cards)
    stats["choice_observed"] = sum(bool(r.get("choices", {}).get("observed") or
                                        r.get("picker", {}).get("observed")) for r in cards)
    stats["history_observed"] = sum(bool(r.get("observed_histories")) for r in cards)
    stats["action_observed"] = sum(bool(r.get("observed_actions")) for r in cards)
    stats["returned_change"] = sum(any(p.get("ok") and p.get("returnedChange")
                                      for p in r.get("actions", {}).values()) for r in cards)
    stats["counter_only"] = sum(bool(r.get("executable")) and field_only(r) for r in cards)
    stats["other_effect"] = stats["executable"] - stats["counter_only"]
    require(stats["matched"] + stats["missing"] + stats["conflict"] == stats["total"],
            "清单记录存在遗漏或重复")
    require(sum(grades[level] for level in ("green", "blue", "yellow", "red")) == len(cards),
            "证据分级计数不守恒")
    require(stats["executable"] <= stats["parsed"] <= stats["extracted"] <= stats["matched"],
            "指令覆盖口径异常")
    return stats


def summarize(cards, *, strict=True):
    stats = totals(cards)
    if strict:
        require(stats["parsed"] and stats["executable"], "没有实际可执行结果，不能通过")
    by_kind = {group: totals([c for c in cards if c["category"] == group])
               for group in sorted({c["category"] for c in cards})}
    trials = [c["trial"] for c in cards if c.get("trial")]
    consumers, blockers = defaultdict(set), defaultdict(set)
    for c in cards:
        for dependency in c.get("dependencies", []):
            consumers[dependency].add(c["id"])
        for item in c.get("literal_cards", []):
            consumers[item].add(c["id"])
        for item in c.get("declared_cards", []):
            consumers[item].add(c["id"])
        for issue in c.get("current_entries", {}).get("result", {}).get("reasons", {}):
            blockers["新卡/" + issue].add(c["id"])
        for change in c.get("changes", []):
            blockers["新参数/" + change["name"]].add(c["id"])
        for name in c.get("trial", {}).get("missing", []):
            blockers["执行/" + name].add(c["id"])
        contexts = (t for group in c.get("contexts", {}).values() for t in group["samples"])
        for result in (*contexts, *c.get("triggers", {}).values(), *c.get("scenes", {}).values(), *c.get("histories", {}).values(),
                       *c.get("actions", {}).values(), *c.get("choices", {}).get("paths", []),
                       *c.get("picker", {}).get("paths", []), *c.get("reaction", {}).get("samples", []),
                       *c.get("response", {}).get("samples", []), *c.get("predicate_tests", {}).get("samples", [])):
            for name in result.get("missing", []):
                blockers["执行/" + name].add(c["id"])
    def ordered(groups):
        return {k: sorted(values) for k, values in sorted(groups.items(), key=lambda x: (-len(x[1]), x[0]))}
    official = [c for c in cards if c.get("official_id")]
    ids = {c["id"] for c in official}
    output_changes = [x for c in cards for x in c.get("output_changes", [])]
    return dict(summary=stats, groups=by_kind, official=totals(official),
                output_bindings=dict(sites=len(output_changes), cards=sum(bool(c.get("output_changes")) for c in cards),
                                     official=sum(bool(c.get("output_changes")) for c in official),
                                     methods=dict(Counter(x["method"] for x in output_changes)),
                                     strategies=dict(Counter(x["handling"] for x in output_changes))),
                official_blockers=ordered({k: v & ids for k, v in blockers.items() if v & ids}),
                dependencies=ordered(consumers), blockers=ordered(blockers),
                observations=dict(attempted=len(trials), before=sum(t.get("old_ok", False) for t in trials),
                                  dispatch=sum(t.get("dispatch_ok", False) for t in trials),
                                  result_trials=sum(t.get("experiment", {}).get("matched", False) for t in trials),
                                  derived=sum(t.get("ok", False) and bool(t.get("derived")) for t in trials),
                                  after=sum(t.get("ok", False) for t in trials),
                                  restored=sum(bool(t.get("restoredReturns")) for t in trials),
                                  added=[t["name"] for t in trials if t.get("ok") and not t.get("old_ok")],
                                  lost=[t["name"] for t in trials if t.get("old_ok") and not t["ok"]],
                                  differences=[t["name"] for t in trials if not t.get("baseline_equivalent", True)],
                                  statuses=dict(Counter(t["status"] for t in trials))))
