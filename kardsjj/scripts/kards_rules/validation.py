"""Scope the result of a KLink experiment to what was actually observed."""
from collections import Counter
import re
from .kernel_bridge import INERT
from .outputs import MUTATORS, SCALARS, check_unknown_returns
from . import display_evidence as display
from .storage import digest

from .array_evidence import KINDS as ARRAY_OUTPUTS, verify_write, verify_outputs

FIELD_TYPES = {"JSON_SetInt": int, "JSON_SetBool": bool, "JSON_SetString": str,
               **dict.fromkeys(ARRAY_OUTPUTS, list)}
COUNTERS = frozenset(FIELD_TYPES)


def explicit_opposite(program):
    # On the pinned host the parameterless query uses the running card.
    # An explicit receiver may instead be the target or the destroyed card.
    for body, steps in (("", program.get("steps", ())), *program.get("locals", {}).items()):
        for s in steps:
            if s.get("fn") == "GetOppositeSide" and s.get("recv"):
                yield dict(body=body, pc=s["i"], fn=s["fn"])


def receiver_hits(program, trial):
    sites = tuple(explicit_opposite(program))
    if not sites:
        return []
    outputs = {(t.get("index"), t.get("fn")) for t in trial.get("outputs", ())}
    calls = {fn.partition("(")[0] for key in ("calls", "setupCalls", "guardCalls")
             for fn in trial.get(key, ()) if isinstance(fn, str)}
    steps = set(trial.get("steps", ())) | set(trial.get("setupSteps", ()))
    return [site for site in sites
            if (site["pc"], site["fn"]) in outputs or (site["pc"] in steps and site["fn"] in calls)]


def check_receivers(programs, outcomes):
    """Quarantine the path that actually consumed an ambiguous receiver, preserving other entries."""
    for name, program in programs.items():
        t = outcomes[name]
        hits = receiver_hits(program, t)
        if not hits:
            continue
        t.update(receiver_conflicts=hits, receiver_status=t.get("status"), status="ambiguous_receiver",
                 missing=sorted(set(t.get("missing", ())) | {"GetOppositeSide<调用对象未核对>"}),
                 error="指定对象与运行这段指令的卡可能处在不同阵营", ok=False, grade="red")
        if "accepted" in t:
            t["accepted"] = False


def comparable(row, *, include_steps=False):
    keys = ("name", "seed", "before", "after", "canPlay", "played", "target", "entry",
            "entryReached", "calls", "guardCalls", "events", "extraChange", "counterOnly", "dependencies")
    if include_steps:
        keys += ("steps", "localRuns", "entrypointRuns")
    if row.get("event"):
        keys += ("event", "stimulus", "stimulusAccepted", "dispatchCount", "eventSubject", "eventArguments",
                 "triggerTrace", "changedCards", "sceneBefore", "sceneAfter", "registered", "nestedDispatch")
    if "setupAccepted" in row:
        keys += ("scene", "setupBefore", "setupAccepted", "setupEntry", "setupAction", "setupCalls", "setupSteps",
                 "setupTarget", "setupHandProgram", "setupTriggers", "setupDependencies", "setupCounters",
                 "setupRequested", "changedCounters", "activeSide", "turn")
    if "isCalculation" in row:
        keys += ("scene", "fixture", "upgrade", "localEntry", "isCalculation", "inputAmount", "settledAmount",
                 "dealerId", "receiverId", "activeSide", "callbackInputs", "callbackOutputs",
                 "outputAssignments", "returnedChange", "callbackChange")
    if "choiceVerified" in row:
        keys += ("choiceIndex", "finalChoiceIndex", "targetRequired", "offers", "selected", "selectionEvents",
                 "continuationPending", "choiceVerified", "choiceIssue")
    return {key: row.get(key) for key in keys}


def unknowns(row):
    result = set(row.get("unresolvedCalls", {}))
    for missing in row.get("unimplemented", {}):
        if not missing.startswith("<local-ran:") or not missing.endswith(">"):
            result.add(missing)
        elif missing[11:-1] not in row.get("localRuns", {}):
            result.add(missing)
    result.update(row.get("unsupportedOps", {}))
    result.update(row.get("missingDependencies", []))
    result.update(row.get("unverifiedDependencies", []))
    result.update(row.get("setupMissingDependencies", []))
    result.update(row.get("setupUnverifiedDependencies", []))
    for issue in row.get("warnings", []):
        if match := re.search(r"\[!\]\s*(\S+)", issue):
            result.add(match.group(1))
    return sorted(result)


def unresolved_dependencies(row, dependencies=()):
    known = set(INERT) | {row["name"]} | set(dependencies)
    missing = set(row.get("dependencies", [])) - known
    calls = [s.partition("(")[0] for s in row.get("calls", [])]
    if "Forecast" in calls or "GetAllForecastCards" in calls:
        # A partly populated fixture database silently shortens this pool.
        missing.add("Forecast<完整衍生池>")
    for name in ("GetAllActiveStaticCards", "GetAllStaticCards", "GetRandomBritishAir", "CheckHasUnitToSpawn"):
        if name in calls:
            missing.add(name + "<完整静态卡池>")
    if "ConvertCard" in calls and not row.get("dependencies"):
        missing.add("ConvertCard<未确认变换目标>")
    if "MakeVeteran" in calls or "getHasVeteranUpgrade" in calls:
        # The small engine fixture may omit a same-build upgrade even when a
        # different effect succeeded. A matching source definition is insufficient.
        missing.add("MakeVeteran<未核对目标形态>")
    if any(s.startswith("SpawnCard") for s in calls) and not row.get("dependencies"):
        missing.add("SpawnCard<未确认衍生卡>")
    return sorted(missing)


def _confirmed_local(row):
    runs = row.get("localRuns", {})
    if not runs:
        return not row.get("unimplemented")
    if not row.get("observedWithoutDiagnostic") or row.get("entrypointRuns"):
        return False
    emitted = Counter()
    for out in row.get("outputs", []):
        if not out.get("isLocal"):
            continue
        if not out["signatureMatched"] or out.get("warning"):
            return False
        if out["expectedSlots"]:
            if not out.get("write") or re.search(r"\bnull\b", out["write"], re.I):
                return False
        emitted[out["fn"]] += 1
    return emitted == runs and {f"<local-ran:{k}>": v for k, v in runs.items()} == row["unimplemented"]


def observed(row, *, experimental=False, dependencies=()):
    # The sole test fixture is explicit. Another source in the same batch is
    # not evidence that a dependency was available to the original client.
    absent = unresolved_dependencies(row, dependencies)
    returned = False
    if row.get("isCalculation"):
        from .action_trials import returned_effect
        returned = returned_effect(row)
        if not returned:
            return False
    if row.get("event"):
        action_ok = (row.get("stimulusAccepted") is True and row.get("dispatchCount") == 1
                     and row.get("nestedDispatch") is False and bool(row.get("triggerTrace"))
                     and (returned or row.get("before") != row.get("after") or bool(row.get("changedCards"))))
    else:
        action_ok = row.get("played") is True and row.get("canPlay") is True
    if "choiceVerified" in row:
        action_ok = action_ok and row["choiceVerified"] is True and not row.get("continuationPending")
    if "setupAccepted" in row:
        action_ok = (action_ok and row["setupAccepted"] is True and not row.get("setupIssue")
                     and bool(row.get("setupBefore")) and bool(row.get("sceneBefore"))
                     and not row.get("setupFaults") and not row.get("setupUnsupportedOps")
                     and not row.get("setupWarnings") and not row.get("setupUnimplemented")
                     and (row.get("setupEntry") != "OnPlayedFromHand" or row.get("setupHandProgram") is True))
    return bool((row.get("ok") is True or (row.get("observedWithoutDiagnostic") is True
                                           and row.get("status") == "local_diagnostic"))
                and _confirmed_local(row) and not absent
                and (row.get("programSource") == "candidate" if not experimental
                     else row.get("experimental") is True and row.get("eligible") is False)
                and row.get("entryReached") is True and action_ok
                and row.get("extraChange") is True and (row.get("calls") or returned)
                and not row.get("choicePending") and not row.get("error") and not row.get("warnings") and not unknowns(row)
                and not row.get("faults") and not row.get("truncated") and row.get("before") and row.get("after"))


def _damage_evidence(row, expected):
    emitted = [e for e in row.get("evidence", []) if e.get("fn") == "DamageCard"]
    if not emitted or len(emitted) != expected:
        return False
    for item in emitted:
        if item.get("onBoard") is True:
            if type(item.get("before")) is not int or type(item.get("after")) is not int:
                return False
            if item.get("destroyed") is not (item["after"] <= 0):
                return False
        elif item.get("onBoard") is not False or item.get("destroyed") is not False:
            return False
    return True


def counter_evidence(row, expected):
    writes = [x for x in row.get("evidence", []) if x.get("fn") in COUNTERS]
    if not writes or Counter(x["fn"] for x in writes) != expected or not verify_outputs(row, writes):
        return False
    return all(w.get("typed") is True and w.get("written") is True
               and type(w.get("target")) is int and w["target"] > 0
               and type(w.get("value")) is FIELD_TYPES[w["fn"]]
               and (w["fn"] not in ARRAY_OUTPUTS or verify_write(w)) for w in writes)


def reconsider(trial, variants, sites, *, dependencies=()):
    """Require the full replay, structure and observable states to agree.

    Preserve both raw null warnings and inferred write evidence. Never
    substitute a guessed scalar into the stored rule program.
    """
    missing = set(trial["missing"])
    if (not trial["repeatable"] or not trial["baseline_equivalent"] or not missing
            or not missing <= MUTATORS | COUNTERS | {"DamageCard", display.NAME} or not trial.get("extraChange")):
        return
    variant, replay = variants[0], variants[-1]
    trial["experiment"] = evidence = {
        "modes": [x.get("mode") for x in variants],
        "statuses": [x.get("status") for x in variants],
        "matched": False, "hashes": [digest(x) for x in variants],
    }
    if len(variants) < 2 or digest(variant) != digest(replay):
        evidence["issue"] = "实验重复结果不一致"
        return
    if not all(observed(x, experimental=True, dependencies=dependencies) for x in variants):
        evidence["issue"] = "实验仍有缺项、依赖未核对或没有额外效果"
        return
    if not all(comparable(x, include_steps=True) == comparable(trial, include_steps=True) for x in variants):
        evidence["issue"] = "执行路径、调用顺序或结算状态有差异"
        return
    if "DamageCard" in missing:
        expected = sum(out.get("fn") == "DamageCard" and bool(out.get("warning"))
                       for out in trial.get("outputs", []))
        if not all(_damage_evidence(row, expected) for row in variants):
            evidence["issue"] = "未能逐次核对伤害判定"
            return
        evidence["damage"] = [e for e in variant["evidence"] if e["fn"] == "DamageCard"]
    if missing & COUNTERS:
        expected = Counter(out["fn"] for out in trial.get("outputs", [])
                           if out.get("fn") in COUNTERS and out.get("warning"))
        if not all(counter_evidence(row, expected) for row in variants):
            evidence["issue"] = "未逐次核对内部字段类型及回读值"
            return
        evidence["counter_writes"] = [e for e in variant["evidence"] if e["fn"] in COUNTERS]
    if display.NAME in missing:
        count = sum(out.get("fn") == display.NAME and bool(out.get("warning"))
                    for out in trial.get("outputs", []))
        signatures = {**SCALARS, display.NAME: display.SIGNATURE}
        if (tuple(evidence["modes"]) != display.MODES
                or not check_unknown_returns(trial, variant, variants[1], sites, signatures=signatures)
                or not all(display.verify(item, count, flag)
                           for item, flag in zip(variants, (False, True, False), strict=True))):
            evidence["issue"] = "数值标签、实例或输出差异未能逐次确认"
            return
        evidence.update(unread=sites, opposite_results_equal=True, observer_assumed_false=True,
                        numeric_labels=[e for e in variant["evidence"] if e["fn"] == display.NAME])
    elif missing & MUTATORS:
        if (evidence["modes"] != ["bool0", "bool1", "bool0"]
                or not check_unknown_returns(trial, variant, variants[1], sites)):
            evidence["issue"] = "未证实输出不会被读取"
            return
        evidence["unread"] = sites
        evidence["opposite_results_equal"] = True
    elif evidence["modes"] != ["damage", "damage"]:
        evidence["issue"] = "实验模式与目标不一致"
        return
    evidence["matched"] = True
    evidence["initial_warnings"] = trial["warnings"]
    evidence["initial_missing"] = trial["missing"]
    evidence["initial_status"] = trial["status"]
    # Retain the baseline trial with the actual missing writes. The
    # experimental status never changes any previous trace or its hash.
    trial.update(status="experimental_observation", missing=[], ok=True, experimental=True,
                 eligible=False, error=None)


def required_modes(row, sites, helpers):
    """A missing return is eligible for an experiment only with the pinned local evidence."""
    if (not helpers or row.get("status") != "vm_warning" or not row.get("extraChange")
            or not row.get("entryReached")):
        return ()
    missing = set(row.get("missing", []))
    if not missing or not missing <= MUTATORS | COUNTERS | {"DamageCard", display.NAME}:
        return ()
    if missing & COUNTERS and not helpers.get("counter_outputs"):
        return ()
    if "JSON_SetString" in missing and not helpers.get("string_output"):
        return ()
    if missing & ARRAY_OUTPUTS.keys() and not helpers.get("array_outputs"):
        return ()
    if "DamageCard" in missing and helpers.get("damage", {}).get("output_slot") != 6:
        return ()
    if display.NAME in missing:
        return display.MODES if sites and helpers.get("display_output", {}).get("body_sha256") == display.BODY else ()
    if missing & MUTATORS:
        return ("bool0", "bool1", "bool0") if sites else ()
    return ("damage", "damage")


def test_updates(outcomes, programs, proofs, home, seed, helpers, *, event=None, scene=None, static=(),
                 history=None, action=None):
    if not helpers:
        return
    from .experimental import probe_experimental
    if action:
        from .actions import probe_action
        def probe_experimental(keys, programs, **options):
            extra = [key + "_vet" for key in keys] if action.get("upgrades") else ()
            return probe_action(keys, programs, event=action["event"], variant=action["variant"],
                                fixture=action["fixture"], upgrades=extra, **options)
    elif history:
        from functools import partial
        from .event_scenes import probe_event_scene
        probe_experimental = partial(probe_event_scene, event=event, scene=history)
    elif event:
        from functools import partial
        from .experimental.events import probe_events
        probe_experimental = partial(probe_events, event=event)
    if scene:
        from functools import partial
        probe_experimental = partial(probe_experimental, scene=scene, static_dependencies=static)
    groups = {("damage", "damage"): [], ("bool0", "bool1", "bool0"): [], display.MODES: []}
    for key, row in outcomes.items():
        modes = required_modes(row, proofs.get(key), helpers)
        if modes:
            groups[modes].append(key)
    for modes, keys in groups.items():
        if not keys:
            continue
        try:
            batches = [probe_experimental(keys, programs, home=home, seed=seed, mode=mode) for mode in modes]
            if any([r.get("name") for r in rows] != keys for rows in batches):
                raise ValueError("实验返回顺序异常")
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            for key in keys:
                outcomes[key]["experiment"] = dict(matched=False, issue=str(exc))
            continue
        for key, rows in zip(keys, zip(*batches, strict=True), strict=True):
            reconsider(outcomes[key], rows, proofs.get(key, []), dependencies=static)
