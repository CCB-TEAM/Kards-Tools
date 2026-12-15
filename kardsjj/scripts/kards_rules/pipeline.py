"""Durable queue for reconstructing, exercising and grading local rule candidates."""
from collections import Counter
from pathlib import Path
import re

from . import (inventory, derived, deployment, triggers, scenes, selection, updates, histories, action_trials,
               asset_registry, pickers, randomness, pool, reaction_trials, revision, diagnostics, offer_trials,
               context_trials, relationships, catalog_runs, creation_checks, child_checks, response_checks,
               library_delta, query_checks, upgrade_checks, predicate_trials, confirmation, hand_replies,
               conversion_checks, choice_sources, event_checks, exile_fields, selection_checks, static_checks, current_entries,
               inherited_checks, name_checks, position_trials, signature_checks)
from .alignment import HOME, load_index
from .collection_sources import attach as source_checks
from .operand_sources import attach as operand_checks
from .analysis import inspect_card, blocked, probe_group, attach_trials, summarize, field_only
from .bytecode import require
from .demo import run_demo, SEED
from .helper_evidence import inspect_helpers
from .more_helpers import inspect_more_helpers
from .extra_signatures import inspect_extra_signatures
from .jobs import JobQueue, _runner_lock, resource_check
from .sources import check_sources
from .storage import DATA, DRIVER_PACKAGES, digest, fingerprint, read, save
from .static_evidence import load_reference
from .versions import VersionStore, affected


MODULES = ("bytecode", "inventory", "catalog", "alignment", "linker", "runtime",
           "compiler", "analysis", "demo", "pipeline", "validation", "outputs",
           "helper_evidence", "kernel_bridge", "versions", "derived", "deployment",
           "static_evidence", "flow", "triggers", "scenes", "more_helpers", "selection",
           "relocation", "updates", "sources", "extra_signatures", "histories", "action_trials",
           "jobs", "storage", "checkpoints", "asset_registry", "pickers", "randomness", "pool", "reaction_trials",
           "reaction_evidence", "revision", "diagnostics", "symbol_evidence", "field_evidence", "evolution", "offer_trials",
           "class_fields", "array_evidence", "rarity", "innate_profiles", "context_trials", "relationships",
           "result_slots", "novel_candidates", "catalog_runs", "creation_returns", "veteran_profiles",
           "creation_checks", "display_evidence", "child_checks", "library_delta", "response_checks", "query_checks",
           "upgrade_checks", "confirmation", "conversion_checks", "event_checks", "exile_fields", "selection_checks", "static_checks", "inherited_checks", "name_checks", "signature_checks")
CHUNK = 96


def code_identity():
    base = Path(__file__).resolve().parent
    stamps = {name: fingerprint((base / (name + ".py")).read_bytes()) for name in MODULES}
    for sub in DRIVER_PACKAGES:
        for item in (base / sub).iterdir():
            if item.suffix in (".py", ".cs", ".csproj"):
                stamps[item.relative_to(base).as_posix()] = fingerprint(item.read_bytes())
    return stamps


# A live interpreter must not claim the identity of files edited after import.
LOADED_CODE = code_identity()


def helper_status(manifest):
    try:
        helpers = inspect_helpers(manifest)
    except (ValueError, OSError, KeyError, IndexError, TypeError) as exc:
        unavailable = {"status": "unavailable", "reason": str(exc)}
        try:
            if int(inventory._build(manifest)) > int(revision.BASE):
                return library_delta.inspect(manifest)
        except (*library_delta.CLOSED, OSError) as issue:
            unavailable["library_issue"] = str(issue)
        return unavailable
    try:
        more = inspect_more_helpers(manifest)
        require(all(more["source"][k] == helpers["source"][k] for k in ("steam_build", "sha256")),
                "共用函数的版本不一致")
        fields = more["helpers"]
        helpers["counter_outputs"] = all(fields[name]["literal_writes"] == [True] and
                                         fields[name]["output_type"] == "bool" and
                                         not fields[name]["structural_unassigned_return"]
                                         for name in ("JSON_SetInt", "JSON_SetBool"))
        action = fields["selectTargetFromHand"]
        helpers["selection_output"] = (action["literal_writes"] == [0] and action["output_type"] == "num"
                                       and not action["structural_unassigned_return"])
        helpers["helpers"].update(fields)
    except (ValueError, OSError, KeyError, IndexError, TypeError) as exc:
        helpers["additional_issue"] = str(exc)
    try:
        extra = inspect_extra_signatures(manifest)
        require(all(extra["source"][k] == helpers["source"][k] for k in ("steam_build", "sha256")),
                "额外共用函数的版本不一致")
        fields = extra["helpers"]
        require(not fields.keys() & helpers["helpers"].keys(), "共用函数重复绑定")
        helpers["helpers"].update(fields)
        writer = fields["JSON_SetString"]
        helpers["string_output"] = (writer["output_mode"] == "fixed_literal"
                                    and writer["output_type"] == "bool" and writer["fixed_value"] is True)
    except (ValueError, OSError, KeyError, IndexError, TypeError) as exc:
        helpers["signature_issue"] = str(exc)
    try:
        from . import array_evidence
        arrays = array_evidence.inspect(manifest)
        require(arrays["source"] == helpers["source"], "数组字段声明来源与共享库不一致")
        fields = arrays["helpers"]
        require(not fields.keys() & helpers["helpers"].keys(), "数组写入声明重复绑定")
        helpers["helpers"].update(fields)
        helpers["array_outputs"] = all(fields[k]["literal_writes"] == [v] and
                                       fields[k]["output_type"] == "bool" and
                                       not fields[k]["structural_unassigned_return"]
                                       for k, v in array_evidence.KINDS.items())
    except (ValueError, OSError, KeyError, IndexError, TypeError) as exc:
        helpers["array_issue"] = str(exc)
    try:
        from . import result_slots
        slots = result_slots.inspect(manifest)
        require(slots["source"] == helpers["source"], "输出声明来源与共享库不一致")
        helpers["result_slots"] = slots["methods"]
    except (ValueError, OSError, KeyError, IndexError, TypeError) as exc:
        helpers["slot_issue"] = str(exc)
    try:
        from . import display_evidence as display
        record = display.inspect(manifest)
        declaration = record["declaration"]
        old = helpers["helpers"][display.NAME]
        require(record["source"] == helpers["source"] and not old["write_pcs"] and not old["other_access_pcs"]
                and all(old[k] == declaration[k] for k in ("signature", "routine", "output_slot", "output_type")),
                "数值标签的返回声明或来源不同")
        helpers["display_output"] = declaration
    except (ValueError, OSError, KeyError, IndexError, TypeError) as exc:
        helpers["display_issue"] = str(exc)
    return helpers


def _local(root, relative):
    path = (root / relative).resolve()
    require(path.is_relative_to(root.resolve()), "路径超出本机数据目录")
    return path


def get_run(root, run_id=None):
    if not run_id:
        path = Path(root) / "latest.json"
        require(path.is_file(), "还没有完整报告，请先运行 run")
        run_id = read(path)["run_id"]
    require(re.fullmatch(r"[0-9]+-[0-9a-f]{20}", run_id), "批次编号格式无效")
    file = _local(Path(root), f"{run_id.split('-')[0]}/{run_id}/report.json")
    report = read(file)
    require(report["run_id"] == run_id, "批次身份不符")
    signature = report.pop("report_digest")
    require(digest(report) == signature, "已存报告内容校验不符")
    report["report_digest"] = signature
    return report


IMPACT_FIELDS = ("sha256", "category", "edition", "import_id", "official_id", "official_status", "catalog_exile")


def _prior_card(row):
    # A compact previous report must retain every field used by impact().
    return dict(id=row["id"], executable=row["executable"], dependencies=sorted(updates.dependencies(row)),
                **{k: row.get(k) for k in IMPACT_FIELDS})


def previous_report(root, log=None):
    """Read and verify once, then retain only the fields needed by the delta and impact graph."""
    for filename in ("latest.json", "latest-verified.json"):
        pointer = Path(root) / filename
        if not pointer.is_file():
            continue
        try:
            key = read(pointer)["run_id"]
            require(re.fullmatch(r"[0-9]+-[0-9a-f]{20}", key), "历史批次编号格式无效")
            file = _local(Path(root), f"{key.split('-')[0]}/{key}/report.json")
            size = file.stat().st_size // 1024**2 + 1
            if why := resource_check(root, memory_mb=max(512, 9 * size + 128)):
                raise RuntimeError(why)
            report = get_run(root, key)
            rows = [_prior_card(r) for r in report["cards"]]
            return dict(cards=rows, run_id=key, mechanisms=report.get("mechanisms", {}))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            if log:
                log(f"历史索引 {filename} 或报告未通过校验，保留原件并跳过。{exc}")
    return None


def queue_action(data, action):
    root = Path(data)
    require((root / "active.json").is_file(), "尚未启动批量任务")
    active = read(root / "active.json")
    with JobQueue(root / "tasks.sqlite3", active["run_id"]) as q:
        if action == "pause":
            q.pause()
        elif action == "resume":
            q.resume()
        elif action == "stop":
            q.stop()
        elif action == "retry":
            q.retry_failed()
            q.resume()
        elif action != "status":
            raise ValueError("未识别的队列操作")
        return {**q.status(), "phase": active.get("phase", "inspect")}


def _enqueue_and_run(queue, tasks, callback, allowance, workers=1):
    queue.enqueue(tasks)
    status = queue.run(callback, limit=allowance, workers=workers)
    attempts = status["attempts_this_run"]
    remaining = None if allowance is None else max(0, allowance - attempts)
    return status, remaining


def _assembly(cards, probes, control, faults, event_batches=None, scene_batches=None, choices=None,
              history_batches=None, action_batches=None, picker_batches=None, random_batches=None,
              reaction_batches=None, offers=None, contexts=None, catalog_batches=None, response_batch=None):
    for item in cards:
        if item.get("has_hand_entry") and item["id"] not in probes:
            item["reason"] = "该组内核试算未完成，见任务失败记录"
    attach_trials(cards, probes, control)
    event_stats = triggers.attach(cards, event_batches or {})
    scene_stats = scenes.attach(cards, scene_batches or {})
    answers = selection.attach(cards, choices or {})
    histories_stats = histories.attach(cards, history_batches or {})
    action_stats = action_trials.attach(cards, action_batches or {})
    picker_stats = pickers.attach(cards, picker_batches or {})
    random_stats = randomness.attach(cards, random_batches or {})
    reaction_stats = reaction_trials.attach(cards, reaction_batches or {})
    response_stats = response_checks.attach(cards, response_batch)
    offer_stats = offer_trials.attach(cards, offers or {})
    context_stats = context_trials.attach(cards, contexts or {})
    catalog_stats = catalog_runs.attach(cards, catalog_batches or {})
    creation_stats = creation_checks.attach(cards, offers or {}, catalog_batches or {})
    for row in cards:
        if row.get("executable"):
            row["counter_only"] = field_only(row)
            if row["counter_only"]:
                row["reason"] = "仅复现内部字段变化，未见其他效果，尚依赖推断"
    report = summarize(cards, strict=False)
    report.update(cards=cards, control=control, failed_tasks=faults, live_games=0,
                  events=event_stats, scenarios=scene_stats, selection=answers, histories=histories_stats,
                  actions=action_stats, pickers=picker_stats, randomness=random_stats, reactions=reaction_stats,
                  offers=offer_stats, contexts=context_stats, catalog_tests=catalog_stats, creation_checks=creation_stats,
                  responses=response_stats)
    return report


def _changes(report, previous):
    old = {c["id"]: c for c in previous["cards"]} if previous else {}
    new = {c["id"]: c for c in report["cards"]}
    old_ok = {k for k, c in old.items() if c["executable"]}
    new_ok = {k for k, c in new.items() if c["executable"]}
    return dict(previous=previous["run_id"] if previous else None,
                added=sorted(new_ok - old_ok), lost=sorted(old_ok - new_ok),
                modified=sorted(k for k in old.keys() & new.keys()
                                if new[k].get("sha256") != old[k].get("sha256")),
                new=sorted(new.keys() - old.keys()), removed=sorted(old.keys() - new.keys()))


def impact(cards, previous, changed_functions=()):
    """Include consumers of changed identities through both old and new edges."""
    if not previous:
        return {c["id"] for c in cards}
    old = {r["id"]: r for r in previous["cards"]}
    new = {r["id"]: r for r in cards}
    changed = set(old) ^ set(new)
    # A new or reclassified template can enter a filter that never selected
    # it in the previous build. Retest the pool readers and their callers.
    changed.update(k for k in old.keys() & new.keys() if any(new[k].get(f) != old[k].get(f) for f in IMPACT_FIELDS))
    seeds = changed | set(changed_functions)
    if any(old.get(k, {}).get("official_id") or new.get(k, {}).get("official_id") for k in changed):
        seeds.update(("GetAllActiveStaticCards", "GetAllStaticCards"))
    if any(old.get(k, {}).get("catalog_exile") != new.get(k, {}).get("catalog_exile") for k in changed):
        seeds.add("IsExile")
    return ((changed | updates.dependents(previous["cards"], seeds)
             | updates.dependents(cards, seeds)) & set(new))


def _control_release(queue_file, report):
    """Only the explicit primitive contract is eligible. No inferred card is promoted."""
    control = report.get("control")
    if not control:
        return None
    name = "primitive:ordinary-transfer"
    # Testable contract when the instruction and target are supplied explicitly.
    # This is separate from determining whether any card calls that instruction.
    rules = {name: dict(action=control["common_primitive"], ordinary_units_only=True,
                        support_capacity=4, preserve_lone_front=True, existing_cards_first=True)}
    checks = dict(boards=control["total_boards"] == 384, attempts=control["kernel_attempts"] == 576,
                  atomic=control["isolation"]["unchanged"] and not control["isolation"]["committed_steps"],
                  trace=control["first_changed_step"] == {"step": 2, "field": "units"},
                  parity=control["passed"] is True, source=report["local_verified"],
                  complete=not report["failed_tasks"] and report.get("has_results") is True)
    hashes = {name: digest(rules[name]), "primitive": report["code"]["runtime"],
              "contract": report["code"]["demo"], "engine": digest(control["kernel"]),
              "fixtures": control["trace_sha256"]}
    deps = {name: ["primitive", "contract", "fixtures"], "contract": ["engine"]}
    required = {name: list(checks)}
    if "deployment" in report:
        extra_checks, extra_hashes = deployment.contract(report)
        rules[deployment.SCOPE] = deployment.RULE
        checks.update(extra_checks)
        hashes.update(extra_hashes)
        required[deployment.SCOPE] = ["source", "complete", *extra_checks.keys()]
        deps[deployment.SCOPE] = ["engine", *sorted(extra_hashes.keys() - {deployment.SCOPE})]
    with VersionStore(queue_file) as versions:
        candidate = versions.publish(report["run_id"], report["build"], rules=rules,
                                     grades={k: "blue" for k in rules}, fingerprints=hashes, dependencies=deps,
                                     required=required, checks=checks, activate=False)
        return dict({key: candidate[key] for key in ("version_id", "accepted", "reasons", "invalidated")},
                    verified_primitives=sorted(rules) if candidate["accepted"] else [])


def _batch_id(root, build, inputs):
    # An aborted batch keeps its traces for diagnosis, never for resumption.
    # A later installation with the exact original contents gets a new ID.
    generation = 0
    while True:
        signature = dict(inputs, generation=generation)
        run_id = f"{build}-{digest(signature)[:20]}"
        if not (root / build / run_id / "quarantined.json").exists():
            return run_id, signature
        generation += 1


def _guard_inputs(directory, manifest, home, signature, helpers, *, deep=False):
    try:
        ok = (code_identity() == LOADED_CODE == signature["code"]
              and check_sources(manifest, home)["fingerprints"] == signature["source"])
        if deep and ok:
            ok = helper_status(manifest) == helpers
    except (OSError, ValueError, TypeError, KeyError):
        ok = False
    if not ok:
        save(directory / "quarantined.json", dict(run_id=directory.name, input_digest=digest(signature),
                                                  reason="source_changed"), immutable=True)
        raise ValueError("读取期间本机输入或解析器发生变化，已隔离本批，恢复后将使用新批次")


def _finish(root, report, manifest, home, helpers):
    """Publish only after both the stored report and its historical replay are readable."""
    run_id = report["run_id"]
    directory = root / report["build"] / run_id
    if (report.get("primitive_version") or {}).get("accepted"):
        from .checkpoints import create_checkpoint, replay_control
        snapshot = create_checkpoint(root, report)
        restored = replay_control(root, snapshot["checkpoint_id"])
        require(restored["ok"] and restored["matched"] == 2, "历史基础机制重放未通过")
        _guard_inputs(directory, manifest, home, report["inputs"], helpers, deep=True)
        with VersionStore(root / "tasks.sqlite3") as versions:
            if versions.activate(run_id):
                save(root / "latest-verified.json", {"run_id": run_id,
                                                      "checkpoint_id": snapshot["checkpoint_id"]})
    save(root / "latest.json", {"run_id": run_id})
    save(root / "active.json", dict(run_id=run_id, phase="complete"))
    return report


def run_batch(manifest=inventory.STEAM, home=HOME, data=DATA, *, seed=SEED,
              refresh=False, online=False, limit=None, log=None, force_tag="", workers=3):
    """A batch is identified by all inputs. Resume never blends two versions."""
    manifest, home, root = Path(manifest).resolve(), Path(home).resolve(), Path(data).resolve()
    require(not root.is_relative_to(home) and not root.is_relative_to(manifest.parent / "common/KARDS"),
            "报告目录不得位于客户端或独立内核内")
    require(type(seed) is int and 0 <= seed < 2**64, "需要无符号 64 位随机种子")
    require(limit is None or limit >= 0, "任务上限不可为负")
    require(type(workers) is int and 1 <= workers <= 8, "并发数应为 1 到 8")
    root.mkdir(parents=True, exist_ok=True)
    with _runner_lock(root / "batch.lock"):
        return _run_batch(manifest, home, root, seed=seed, refresh=refresh, online=online,
                          limit=limit, log=log, force_tag=force_tag, workers=workers)


def _run_batch(manifest, home, root, *, seed, refresh, online, limit, log, force_tag, workers):
    require(code_identity() == LOADED_CODE, "本机代码已变化，请重新启动离线执行器")
    queue_file = root / "tasks.sqlite3"
    active_file = root / "active.json"
    previous = previous_report(root, log)
    check_path = root / "sources.json"
    try:
        sources = read(check_path) if check_path.exists() else None
    except (OSError, ValueError):
        sources = None
    before = check_sources(manifest, home, previous=sources, online=online)
    save(check_path, before)
    # Client data may still be inspected with an unrecognized build. Running
    # a different or damaged engine binary is never silently authorized.
    require(before["klink"]["ok"], "独立内核核验失败，" + "，".join(before["errors"]))
    build = before["steam"].get("build")
    require(build and build.isdecimal(), "客户端版本不明")
    if log:
        log(f"读取本机 Steam {build}，核验卡牌记录及独立内核。")
    inv = inventory.scan(manifest, cache=root / "cache" / f"{build}.index.json", refresh=refresh)
    try:
        inv = asset_registry.augment(inv, manifest)
    except (OSError, ValueError, IndexError, KeyError, TypeError) as exc:
        inv["registry"] = dict(status="unavailable", issue=str(exc))
        if log:
            log(f"本轮无法核对客户端注册表，仅保留命名记录。{exc}")
    require(inv["source"]["steam_build"] == build, "客户端构建变化")
    index, index_sha = load_index(home)
    static_reference = load_reference(home)
    require(index_sha == before["fingerprints"]["klink.data.card-ir.json"], "参照数据变化")
    code = code_identity()
    require(code == LOADED_CODE, "扫描时本机代码发生变化，请重新启动离线执行器")
    helpers = helper_status(manifest)
    revision_status = revision.qualify(inv, helpers, reference_sha256=index_sha)
    signature = dict(source=before["fingerprints"], inventory=digest(inv), seed=seed,
                     code=code, helpers=digest(helpers), chunk=CHUNK, rerun=force_tag)
    base_signature = signature
    while True:
        run_id, signature = _batch_id(root, build, base_signature)
        directory = root / build / run_id
        _guard_inputs(directory, manifest, home, signature, helpers)
        if not (directory / "report.json").is_file():
            break
        try:
            report = get_run(root, run_id)
            require(report["inputs"] == signature, "批次输入指纹冲突")
        except (ValueError, KeyError, TypeError, AttributeError):
            save(directory / "quarantined.json", dict(run_id=run_id, reason="damaged_report"), immutable=True)
            if log:
                log(f"批次 {run_id} 的报告未通过核验。原件保留，另建批次。")
            continue
        return _finish(root, report, manifest, home, helpers)
    cards = inv["cards"]
    mechanisms = updates.mechanism_index(manifest, helpers)
    changed = updates.changed_functions(previous, mechanisms)
    priority = impact(cards, previous, changed)
    by_id = {item["id"]: item for item in cards if item["status"] == "matched"}
    tasks = {f"inspect/{i}": item for i, item in sorted(
        enumerate(cards), key=lambda pair: (pair[1]["id"] not in priority, pair[0]))}
    with JobQueue(queue_file, run_id) as queue:
        def phase(stage):
            save(active_file, dict(run_id=run_id, phase=stage))
        def execute(key, payload):
            # A restart can find any later stage already on disk.
            if key.startswith("inspect/"):
                return inspect_card(payload, manifest, index, helpers=helpers, static_reference=static_reference)
            if key == "control":
                if build != revision.BASE:
                    from .demo import SELECTION
                    require(all(by_id.get(key, {}).get("layout_evidence", {}).get("mode") == "exact"
                                and by_id[key]["layout_evidence"]["program_review"] for key in SELECTION),
                            "新版本跨卡演示的声明或共用函数变化，保留旧版本")
                return run_demo(manifest, home, inv=inv, seed=seed)
            if key == "deployment":
                return deployment.verify(payload, home, seed)
            if key == inherited_checks.KEY:
                return inherited_checks.run(payload, by_id, inv["catalog"], manifest, home, seed, static_reference)
            if key == static_checks.KEY:
                return static_checks.run(payload, by_id, inv["catalog"], manifest, home, seed, static_reference)
            if key == "unit-actions":
                return diagnostics.unit_actions(payload, home, seed)
            if key == "innate-actions":
                return diagnostics.innate_actions(payload, by_id, inv["catalog"], manifest, home, seed, static_reference)
            if key == "static-children":
                return child_checks.run(payload, by_id, inv["catalog"], manifest, home, seed, static_reference)
            if key == "veteran-actions":
                return diagnostics.veteran_actions(payload, by_id, inv["catalog"], manifest, home, seed, helpers,
                                                   static_reference)
            if key == "choices":
                return selection.run(payload, by_id, manifest, index, home, seed, helpers)
            if key == "pickers":
                return pickers.run(payload, by_id, manifest, index, home, seed, helpers)
            if key == "reactions":
                return reaction_trials.run(payload, by_id, manifest, index, home, seed, helpers)
            if key == "responses/paired":
                return response_checks.run(payload, by_id, inv["catalog"], manifest, index, home, seed, helpers,
                                           static_reference)
            if key == "symbol-audit":
                return diagnostics.names(payload, inv, manifest, home)
            if key == "field-audit":
                return diagnostics.field_names(payload, inv, manifest, home)
            if key == "novel-audit":
                return diagnostics.novel_scan(payload, inv, manifest, home, seed)
            if key == "extended-entries":
                return diagnostics.extend_entries(payload, inv, manifest, home, seed)
            if key == "conditional-entries":
                return diagnostics.extend_entries(payload, inv, manifest, home, seed, conditional=True)
            if key == "operand-sources":
                return operand_checks.run(payload, inv, manifest, home, seed)
            if key == "array-sources":
                return source_checks.run(payload, inv, manifest, home, seed)
            if key == "array-entries":
                return confirmation.collections(payload, inv, manifest, home, seed)
            if key == "queries/local":
                return query_checks.run(payload, by_id, manifest, index, home, seed, helpers, static_reference)
            if key == "confirmation/upgrades":
                return upgrade_checks.run(payload, by_id, inv["catalog"], manifest, home, seed, helpers,
                                          static_reference)
            if key == "confirmation/hand":
                return predicate_trials.run(payload, by_id, manifest, index, home, seed, helpers, static_reference)
            if key == "confirmation/replies":
                return hand_replies.run(payload, by_id, manifest, index, home, seed, helpers, static_reference)
            if key == "confirmation/receivers":
                return confirmation.receivers(payload, by_id, manifest, index, home, seed, helpers)
            if key in (signature_checks.BODIES, signature_checks.GUARDS):
                return signature_checks.run_entries(payload, by_id, inv["catalog"], manifest, index, home,
                                                    helpers, static_reference, seed, queries=key==signature_checks.GUARDS)
            if key in (signature_checks.KEY, signature_checks.NATIVE):
                return signature_checks.run(payload, by_id, inv["catalog"], manifest, index, home, helpers,
                                            static_reference, imports=key==signature_checks.NATIVE)
            if key.startswith(position_trials.PREFIX):
                return position_trials.run(payload, home)
            if key == name_checks.KEY:
                return name_checks.run(payload, by_id, inv["catalog"], manifest, index, home, helpers, static_reference, seed)
            if key == current_entries.KEY:
                return current_entries.run(payload, by_id, inv, manifest, index, home, seed, helpers, static_reference)
            if key == selection_checks.KEY:
                return selection_checks.run(payload, by_id, inv["catalog"], manifest, index, home, seed,
                                            helpers, static_reference)
            if key.startswith(event_checks.PREFIX):
                return event_checks.run(key.removeprefix(event_checks.PREFIX), payload, by_id, inv["catalog"],
                                        manifest, home, seed, helpers, static_reference)
            if key == "confirmation/conversions":
                return conversion_checks.run(payload, by_id, inv["catalog"], manifest, home, seed, helpers,
                                             static_reference)
            if key.startswith("catalog/"):
                return catalog_runs.run(payload, by_id, inv["catalog"], manifest, index, home, helpers, static_reference)
            if key == "choice-sources":
                return choice_sources.run(payload, by_id, inv["catalog"], manifest, index, home, seed,
                                          helpers, static_reference)
            if key == "pool-audit":
                return diagnostics.read_pool(payload, by_id, inv["catalog"], manifest, index, home, seed, helpers,
                                             static_reference)
            if key.startswith("offers/"):
                return offer_trials.run(payload, by_id, inv["catalog"], manifest, index, home, helpers, static_reference)
            if key.startswith("contexts/"):
                return context_trials.run(payload, by_id, manifest, index, home, seed, helpers)
            if key.startswith("random/"):
                return randomness.run(payload, by_id, manifest, index, home, seed, helpers)
            if key.startswith("event/"):
                return triggers.run(payload, by_id, manifest, index, home, seed, helpers)
            if key.startswith("history/"):
                result = triggers.run(payload, by_id, manifest, index, home, seed, helpers)
                return {key: histories.compact(t) for key, t in result.items()}
            if key.startswith("action/"):
                return action_trials.run(payload, by_id, manifest, index, home, seed, helpers)
            if key.startswith("scenes/entry-"):
                return derived.run(payload, by_id, manifest, index, home, seed, helpers)
            if key.startswith("scenes/"):
                return scenes.run(payload, by_id, manifest, index, home, seed, helpers)
            if key.startswith("derived/"):
                return derived.run(payload, by_id, manifest, index, home, seed, helpers)
            require(key.startswith("probe/"), "任务类型不明")
            return probe_group(payload, by_id, manifest, index, home, seed,
                               helpers=helpers if helpers["status"] in ("inferred", "limited") else None)
        later = queue.status()["total"] > len(cards)
        phase("evaluate" if later else "inspect")
        status, limit = _enqueue_and_run(queue, tasks, execute, limit, workers if later else 1)
        _guard_inputs(directory, manifest, home, signature, helpers)
        if status["state"] != "active" or not status["complete"]:
            return dict(progress=status)
        done = {row["key"]: row for row in queue.iter_rows(prefixes=("inspect/",), payload=False)}
        rows = []
        for i, item in enumerate(cards):
            row = done[f"inspect/{i}"]
            rows.append(row["result"] if row["status"] == "done" else blocked(item, row["error"]))
        faults = {key: row["error"] for key, row in done.items() if row["status"] == "failed"}
        del done
        relations = relationships.bind(rows, inv["catalog"])
        eligible = {r["id"]: r["program_sha256"] for r in rows if r["has_hand_entry"]}
        priority |= impact(rows, previous, changed)
        roster = pool.summary(pool.build_pool(rows, inv["catalog"], home=home))
        diagnostics_jobs = diagnostics.plan(rows, roster, inv, helpers)
        if "pool-audit" in diagnostics_jobs and helpers.get("source"):
            diagnostics_jobs.update(choice_sources.plan(rows, index, roster, build))
        if build == revision.BASE and "conditional-entries" in diagnostics_jobs:
            diagnostics_jobs["array-entries"] = dict(diagnostics_jobs["conditional-entries"])
            diagnostics_jobs["array-sources"] = dict(diagnostics_jobs["conditional-entries"])
            diagnostics_jobs["operand-sources"] = dict(diagnostics_jobs["conditional-entries"])
        child_audit = {}
        if "static-children" in diagnostics_jobs:
            status, limit = _enqueue_and_run(queue, {"static-children": diagnostics_jobs.pop("static-children")},
                                             execute, limit, workers)
            _guard_inputs(directory, manifest, home, signature, helpers)
            if status["state"] != "active" or not status["complete"]:
                return dict(progress=status)
            for task in queue.iter_rows(prefixes=("static-children",), payload=False):
                if task["key"] == "static-children" and task["status"] == "done":
                    child_audit = task["result"]
        producers, limited_children = child_checks.inputs(rows, child_audit)
        special, handled = derived.plan(producers, priority, board_only=limited_children)
        special.update(randomness.plan(rows))
        special.update(reaction_trials.plan(rows))
        special.update(diagnostics_jobs)
        special.update(static_checks.plan(diagnostics_jobs, build))
        special.update(inherited_checks.plan(rows, diagnostics_jobs, build))
        special.update(catalog_runs.plan(rows, roster, seed))
        profiles = {r["id"]: r["static"] for r in rows if r.get("static", {}).get("eligible_for_probe")}
        if profiles:
            special["deployment"] = profiles
            if verified_units := revision.unit_profiles(rows):
                special["unit-actions"] = verified_units
        if helpers.get("counter_outputs") and helpers.get("selection_output"):
            special.update(selection.plan(rows))
            special.update(pickers.plan(rows))
        # Priority changes scheduling, never which fixture definitions are in a batch.
        keys = sorted(eligible.keys() - handled)
        groups = {f"probe/{i // CHUNK}": {k: eligible[k] for k in keys[i:i + CHUNK]}
                  for i in range(0, len(keys), CHUNK)}
        groups = dict(sorted(groups.items(), key=lambda pair: -len(priority & pair[1].keys())))
        events = triggers.plan(producers, priority)
        if log:
            log(f"清单 {len(cards)} 项，已解析 {sum(r['parsed'] for r in rows)} 项，"
                f"出牌试验 {len(eligible)} 项，静态部署 {len(profiles)} 项，"
                f"触发事件 {len(events)} 类。")
        phase("evaluate")
        checks = {"control": {}} if build == revision.BASE or revision_status["status"] == "candidate" else {}
        status, limit = _enqueue_and_run(queue, {**checks, **special, **groups, **events},
                                         execute, limit, workers)
        _guard_inputs(directory, manifest, home, signature, helpers)
        if status["state"] != "active" or not status["complete"]:
            return dict(progress=status)
        phase("scenarios")
        probes, control, deployments, event_batches = {}, None, {}, {}
        choices, picker_batches, random_batches, reaction_batches = {}, {}, {}, {}
        symbols, pool_reads, units, fields, innate = {}, {}, {}, {}, {}
        novel, catalog_batches, veterans, extra_entries, conditional_entries = {}, {}, {}, {}, {}
        arrays, array_sources, chooser, operand_sources = {}, {}, {}, {}
        static_batch, inherited_batch = None, None
        last_phase = ("scenes/", "history/", "action/", "offers/", "contexts/", "responses/")
        for task in queue.iter_rows(exclude=("inspect/", "queries/", "confirmation/", *last_phase), payload=False):
            key = task["key"]
            if task["status"] == "failed":
                faults[key] = task["error"]
            elif key.startswith(("probe/", "derived/")):
                require(not probes.keys() & task["result"].keys(), "重复的出牌试验记录")
                probes.update(task["result"])
            elif key == "control":
                control = task["result"]
            elif key == "deployment":
                deployments = task["result"]
            elif key == inherited_checks.KEY:
                inherited_batch = task["result"]
            elif key == static_checks.KEY:
                static_batch = task["result"]
            elif key == "unit-actions":
                units = task["result"]
            elif key == "innate-actions":
                innate = task["result"]
            elif key == "veteran-actions":
                veterans = task["result"]
            elif key == "choices":
                choices = task["result"]
            elif key == "pickers":
                picker_batches = task["result"]
            elif key == "reactions":
                reaction_batches = task["result"]
            elif key == "symbol-audit":
                symbols = task["result"]
            elif key == "field-audit":
                fields = task["result"]
            elif key == "novel-audit":
                novel = task["result"]
            elif key == "extended-entries":
                extra_entries = task["result"]
            elif key == "conditional-entries":
                conditional_entries = task["result"]
            elif key == "array-entries":
                arrays = task["result"]
            elif key == "operand-sources":
                operand_sources = task["result"]
            elif key == "array-sources":
                array_sources = task["result"]
            elif key.startswith("catalog/"):
                catalog_batches[key.partition("/")[2]] = task["result"]
            elif key == "pool-audit":
                pool_reads = task["result"]
            elif key == "choice-sources":
                chooser = task["result"]
            elif key.startswith("random/"):
                require(not random_batches.keys() & task["result"].keys(), "随机取值记录重复")
                random_batches.update(task["result"])
            elif key.startswith("event/"):
                event_batches[key.partition("/")[2]] = task["result"]
        child_checks.restrict(probes, special, child_audit, by_id, manifest, index, helpers)
        scenario_jobs = scenes.plan(rows, probes, deployments, helpers)
        scenario_jobs.update(derived.scene_plans(scenario_jobs, special, probes, deployments))
        scenario_jobs.update(histories.plan(rows, event_batches, priority))
        scenario_jobs.update(action_trials.plan(rows, deployments, priority))
        scenario_jobs.update(offer_trials.plan(rows, pool_reads, roster, seed))
        scenario_jobs.update(context_trials.plan(rows, probes, event_batches, priority))
        scenario_jobs.update(response_checks.plan(rows, reaction_batches, roster, helpers))
        response_batch = {}
        scenario_batches, history_batches, action_batches, offers, contexts = {}, {}, {}, {}, {}
        if scenario_jobs:
            if log:
                log(f"追加 {len(scenario_jobs)} 组局面，共 {sum(len(x.get('subjects', [])) for x in scenario_jobs.values())} 项。")
            status, limit = _enqueue_and_run(queue, scenario_jobs, execute, limit, workers)
            _guard_inputs(directory, manifest, home, signature, helpers)
            if status["state"] != "active" or not status["complete"]:
                return dict(progress=status)
            if (report_state := queue.reserve_for_report())["state"] != "active":
                return dict(progress=report_state)
            for task in queue.iter_rows(prefixes=last_phase):
                key = task["key"]
                if key.startswith(last_phase):
                    if task["status"] == "failed":
                        faults[key] = task["error"]
                    elif key.startswith("history/"):
                        history_batches[key.partition("/")[2]] = task["result"]
                    elif key.startswith("action/"):
                        action_batches[key.partition("/")[2]] = task["result"]
                    elif key.startswith("offers/"):
                        offers[key] = task["result"]
                    elif key.startswith("contexts/"):
                        contexts[key] = task["result"]
                    elif key == "responses/paired":
                        response_batch = task["result"]
                    else:
                        scenario_batches[key.partition("/")[2]] = (task["payload"]["scene"], task["result"])
        phase("report")
        for r in rows:
            if r["id"] in deployments:
                r["deployment"] = deployments[r["id"]]
        report = _assembly(rows, probes, control, faults, event_batches, scenario_batches, choices,
                           history_batches, action_batches, picker_batches, random_batches, reaction_batches, offers,
                           contexts, catalog_batches, response_batch)
        # Local predicates are targeted at the actual remaining gaps in this
        # build. They cannot by themselves upgrade a card's effect evidence.
        query_jobs = query_checks.plan(rows, index, helpers, build)
        query_jobs.update(upgrade_checks.plan(rows, diagnostics_jobs))
        if query_jobs:
            phase("queries")
            status, limit = _enqueue_and_run(queue, query_jobs, execute, limit, workers)
            _guard_inputs(directory, manifest, home, signature, helpers)
            if status["state"] != "active" or not status["complete"]:
                return dict(progress=status)
            upgrades = None
            for task in queue.iter_rows(prefixes=tuple(query_jobs), payload=False):
                if task["status"] == "failed":
                    faults[task["key"]] = task["error"]
                elif task["key"] == "queries/local":
                    query_checks.attach(report, task["result"])
                elif task["key"] == "confirmation/upgrades":
                    upgrades = task["result"]
            upgrade_checks.attach(report, upgrades)
            phase("report")
        hand_jobs = predicate_trials.plan(rows, helpers, build)
        hand_jobs.update(hand_replies.plan(rows, helpers, build))
        if hand_jobs:
            phase("confirmation")
            status, limit = _enqueue_and_run(queue, hand_jobs, execute, limit, workers)
            _guard_inputs(directory, manifest, home, signature, helpers)
            if status["state"] != "active" or not status["complete"]:
                return dict(progress=status)
            for task in queue.iter_rows(prefixes=tuple(hand_jobs), payload=False):
                if task["status"] == "failed":
                    faults[task["key"]] = task["error"]
                elif task["key"] == "confirmation/hand":
                    predicate_trials.attach(report, task["result"])
                elif task["key"] == "confirmation/replies":
                    hand_replies.attach(report, task["result"])
            phase("report")
        checks = conversion_checks.plan(rows, diagnostics_jobs)
        checks.update(confirmation.plan(rows, helpers, build))
        if checks:
            phase("conversions")
            status, limit = _enqueue_and_run(queue, checks, execute, limit, workers)
            _guard_inputs(directory, manifest, home, signature, helpers)
            if status["state"] != "active" or not status["complete"]:
                return dict(progress=status)
            receiver_checks = None
            for task in queue.iter_rows(prefixes=tuple(checks), payload=False):
                if task["status"] == "failed":
                    faults[task["key"]] = task["error"]
                elif task["key"] == "confirmation/conversions":
                    conversion_checks.attach(report, task["result"])
                elif task["key"] == "confirmation/receivers":
                    receiver_checks = task["result"]
            confirmation.attach_receivers(report, receiver_checks)
            phase("report")
        diagnostics.attach_novel(report, novel)
        diagnostics.attach_extensions(report, extra_entries)
        diagnostics.attach_extensions(report, conditional_entries, conditional=True)
        events = event_checks.plan(rows, diagnostics_jobs, build)
        events.update(name_checks.plan(diagnostics_jobs, build))
        position_jobs = position_trials.plan(rows, static_batch, inherited_batch, inv["catalog"], home, seed)
        position_batches = {}
        events.update(position_jobs)
        events.update(current_entries.plan(rows, diagnostics_jobs, build))
        events.update(selection_checks.plan(rows, diagnostics_jobs, chooser))
        if events:
            phase("events")
            status, limit = _enqueue_and_run(queue, events, execute, limit, workers)
            _guard_inputs(directory, manifest, home, signature, helpers)
            if status["state"] != "active" or not status["complete"]:
                return dict(progress=status)
            batches, names_batch = {}, None
            for task in queue.iter_rows(prefixes=tuple(events), payload=False):
                if task["status"] == "failed":
                    faults[task["key"]] = task["error"]
                elif task["key"] in position_jobs:
                    position_batches[task["key"]] = task["result"]
                elif task["key"] == name_checks.KEY:
                    names_batch = task["result"]
                elif task["key"] == current_entries.KEY:
                    current_entries.attach(report, task["result"], seed=seed, catalog=inv["catalog"])
                elif task["key"] == selection_checks.KEY:
                    selection_checks.attach(report, task["result"], chooser, seed, inv["catalog"])
                else:
                    batches[task["key"].removeprefix(event_checks.PREFIX)] = task["result"]
            event_checks.attach(report, batches)
            if names_batch:
                name_checks.attach(report, names_batch, inv["catalog"], helpers, seed)
            phase("report")
        signature_jobs = signature_checks.plan(rows, diagnostics_jobs, inv["catalog"])
        if signature_jobs:
            phase("events")
            status, limit = _enqueue_and_run(queue, signature_jobs, execute, limit, workers)
            _guard_inputs(directory, manifest, home, signature, helpers)
            if status["state"] != "active" or not status["complete"]:
                return dict(progress=status)
            for task in queue.iter_rows(prefixes=tuple(signature_jobs), payload=False):
                if task["status"] == "failed":
                    faults[task["key"]] = task["error"]
                elif task["key"] == signature_checks.NATIVE:
                    signature_checks.attach_native(report, task["result"], inv["catalog"], helpers)
                else:
                    signature_checks.attach(report, task["result"], inv["catalog"], helpers)
            body_jobs = signature_checks.entry_jobs(report, diagnostics_jobs, inv["catalog"])
            if body_jobs:
                status, limit = _enqueue_and_run(queue, body_jobs, execute, limit, workers)
                _guard_inputs(directory, manifest, home, signature, helpers)
                if status["state"] != "active" or not status["complete"]:
                    return dict(progress=status)
                for task in queue.iter_rows(prefixes=tuple(body_jobs), payload=False):
                    if task["status"] == "failed":
                        faults[task["key"]] = task["error"]
                    elif task["key"] == signature_checks.GUARDS:
                        signature_checks.attach_guards(report, task["result"], inv["catalog"], home, seed)
                    else:
                        signature_checks.attach_entries(report, task["result"], inv["catalog"], home, seed)
            phase("report")
        if query_jobs or hand_jobs or checks or events:
            report.update(summarize(rows, strict=False))
        report["deployment"] = dict(attempted=len(profiles), passed=sum(v["ok"] for v in deployments.values()),
                                     cases=sum(v["scenarios"] for v in deployments.values()),
                                     verified_legal=sum(v["legal"] for v in deployments.values()),
                                     verified_illegal=sum(v["illegal"] for v in deployments.values()))
        _guard_inputs(directory, manifest, home, signature, helpers, deep=True)
        report.update(build=build, run_id=run_id, seed=seed, source=inv["source"], catalog=inv["catalog"],
                      registry=inv["registry"], revision=revision_status,
                      named_inventory=inv.get("inventory_summary", inv["summary"]),
                      local_verified=before["local_ok"], code=code, inputs=signature,
                      queue=status, priority_retest=sorted(priority), official_activated=False, helpers=helpers,
                      workers=workers, mechanisms=mechanisms, changed_mechanisms=changed)
        updates.official_counts(report)
        report["pool"] = roster
        report["exile_fields"] = exile_fields.audit(rows, inv["catalog"])
        report["relationships"] = relations
        diagnostics.attach(report, symbols, pool_reads)
        updates.add_review_routes(mechanisms, symbols, reference=index_sha,
                                  shared=helpers.get("source", {}).get("sha256"))
        diagnostics.attach_units(report, units)
        diagnostics.attach_innate(report, innate)
        diagnostics.attach_fields(report, fields)
        confirmation.attach_collections(report, arrays)
        source_checks.attach(report, array_sources)
        # Keep operand evidence separate from current graph execution.
        operand_checks.attach(report, operand_sources)
        choice_sources.attach(report, chooser)
        diagnostics.attach_veterans(report, veterans)
        child_checks.attach(report, child_audit)
        static_checks.attach(report, static_batch)
        inherited_checks.attach(report, inherited_batch)
        position_trials.attach(report, position_jobs, position_batches, home)
        report["has_results"] = bool(report["summary"]["parsed"] and report["summary"]["executable"])
        report["delta"] = _changes(report, previous)
        report["primitive_version"] = _control_release(queue_file, report)
        report["report_digest"] = digest(report)
        save(directory / "report.json", report, immutable=True, compact=True)
        verified = get_run(root, run_id)
        require(verified["report_digest"] == report["report_digest"], "无法重新打开报告")
        return _finish(root, verified, manifest, home, helpers)
