"""Supplementary event experiments. A match establishes only this observed path."""
from copy import deepcopy

from .. import validation as audit
from ..bytecode import require
from ..outputs import MUTATORS
from .. import display_evidence as display
from ..storage import digest
from .probe import EVENTS, context_info, contexts_for, probe_contexts


VISIBLE = ("kredits", "cost", "zone", "location", "hq", "resources", "units", "hands", "decks", "discards")
IDENTITY = ("name", "seed", "context", "event", "stimulus", "fixture", "setupBefore", "sceneBefore",
            "entry", "activeSide", "turn", "registered", "guardCalls", "eventSubject", "eventArguments",
            "before", "windowCards", "seedAtWindow", "cursorAtWindow")
UNCHECKED = {"WhichChooseOne", "Forecast", "GetAllForecastCards", "GetAllStaticCards",
             "GetAllActiveStaticCards", "GetChooseSpawnCards", "ConvertCard", "MakeVeteran",
             "CheckHasUnitToSpawn", "GetRandomBritishAir", "getHasVeteranUpgrade", "IsExile"}
DAMAGE = ("damage", "damage")
OPPOSITE = ("bool0", "bool1", "bool0")


def _unsupported(row):
    calls = {s.partition("(")[0] for s in row["calls"] + row["guardCalls"] + row["setupCalls"]}
    rejected = [s for s in calls if s in UNCHECKED or
                s.lower().startswith(("getrandom", "random", "selecttarget", "selectcard", "chooseone"))]
    return sorted(set(rejected) | set(audit.unresolved_dependencies(row)))


def _expected_event(row):
    event = row["event"]
    subject = row["eventSubject"]
    args = row["eventArguments"]
    if event == "OnEnterPlay":
        method = {"method6": 6, "from_hand_mixed": 1}.get(row["context"], 3)
        return subject == 31 and args == [method] and type(args[0]) is int and (
            row["context"] != "from_hand_mixed" or row["played"] is True)
    if event == "OnEndOfTurn":
        return subject is None and args == [row["turn"]]
    if event == "OnStartOfTurn":
        return subject is None and not args
    if not args or not isinstance(args[0], dict) or args[0].get("cardId") != subject:
        return False
    if event == "OnOtherCardDestroyed":
        expected = 2 if row["activeSide"] == 1 else 42
        return (subject == expected and len(args) == 6 and isinstance(args[1], dict)
                and args[1].get("cardId") == 44 - expected and args[3] == 4 + row["activeSide"])
    peers = [c for c in row["fixture"] if c["cardId"] == 32]
    return bool(event in EVENTS and subject == 32 and row["canPlay"] is True and row["played"] is True
                and len(peers) == 1 and peers[0]["owner"] == row["activeSide"]
                and args[0].get("name") == peers[0]["name"]
                and args[1:] == ([1] if event == "OnOtherCardEnterPlay" else [])
                and (len(args) == 1 or type(args[1]) is int))


def _paired(row):
    control = row.get("control")
    if not control or row.get("controlOnly") is not False or control.get("controlOnly") is not True:
        return False
    if not row["entryReached"] or not row["extraChange"] or row["counterOnly"] or not row["windowCards"]:
        return False
    if not any(s.endswith(f'({row["name"]}#31)') for s in row["calls"]):
        return False
    for sample in (row, control):
        if (sample["dispatchCount"] != 1 or not sample["stimulusAccepted"] or sample["nestedDispatch"]
                or not sample["setupAccepted"] or not sample["before"] or not sample["after"]
                or sample["setupIssue"] or sample["error"] or sample["truncated"] or sample["choicePending"]
                or sample["faults"] or sample["setupFaults"] or sample["setupWarnings"]
                or sample["setupUnimplemented"] or sample["setupUnsupportedOps"] or not _expected_event(sample)
                or sample["cursorAtWindow"] is None or sample["seedAtWindow"] is None):
            return False
    if any(row[k] != control[k] for k in IDENTITY):
        return False
    # The control went through precisely the same event. Nothing else may have
    # run or changed inside the empty callback window.
    return bool(control["status"] == "entry_not_reached" and not control["entryReached"]
                and not control["steps"] and not control["calls"] and not control["extraChange"]
                and not control["changedCards"] and not control["changedCounters"]
                and control["before"] == control["after"] and not control["warnings"]
                and not control["unimplemented"] and not audit.unknowns(control) and not _unsupported(control))


def _settlement(row):
    """Require visible mutation inside the VM and a surviving difference after settlement."""
    control = row["control"]
    if not row["settledCards"] or not control["settledCards"]:
        return {}
    inside = [key for key in VISIBLE if row["before"][key] != row["after"][key]]
    settled = [key for key in VISIBLE if row["sceneAfter"][key] != control["sceneAfter"][key]]
    if not inside and not row["changedCards"]:
        return {}
    if not settled and row["settledCards"] == control["settledCards"]:
        return {}
    return dict(window_fields=inside, changed_ids=[c["id"] for c in row["changedCards"]],
                settled_fields=settled, cards_differ=row["settledCards"] != control["settledCards"])


def _modes(row, sites, helpers):
    if row["status"] != "vm_warning" or not helpers:
        return ()
    missing = set(audit.unknowns(row))
    if not missing or not missing <= MUTATORS | audit.COUNTERS | {"DamageCard", display.NAME}:
        return ()
    if missing & audit.COUNTERS and not helpers.get("counter_outputs"):
        return ()
    if missing & audit.ARRAY_OUTPUTS.keys() and not helpers.get("array_outputs"):
        return ()
    if "JSON_SetString" in missing and not helpers.get("string_output"):
        return ()
    if "DamageCard" in missing and helpers.get("damage", {}).get("output_slot") != 6:
        return ()
    if display.NAME in missing:
        return display.MODES if sites and helpers.get("display_output", {}).get("body_sha256") == display.BODY else ()
    if missing & MUTATORS:
        return OPPOSITE if sites else ()
    return DAMAGE


def _review(row, *, repeated):
    paired = repeated and _paired(row)
    missing = sorted(set(audit.unknowns(row)) | set(_unsupported(row)))
    settlement = _settlement(row) if paired else {}
    valid = bool(settlement and not missing and audit.observed(row, experimental=True))
    if not repeated:
        basis = "同局面或同入口未复现"
    elif not row["extraChange"]:
        basis = "回调内没有额外可读变化"
    elif not paired:
        basis = "回调与独立空窗口对照未闭合"
    elif not settlement:
        basis = "未核实结算后的可见差异"
    elif valid:
        basis = "实际入口、空窗口对照和重复结算一致"
    else:
        basis = "仍有未核实的依赖、调用或输出"
    return dict(row, sha256=digest(row), missing=missing, paired=paired, repeatable=repeated,
                settlement=settlement, accepted=valid, grade="yellow" if valid else "red",
                basis=basis, experiment=None, eligible=False)


def _recheck(item, baseline, variants, sites, modes):
    if not item["paired"] or not item["settlement"] or _unsupported(baseline):
        return
    if not modes or len(variants) != len(modes) or tuple(s.get("mode") for s in variants) != modes:
        item["experiment"] = dict(matched=False, issue="试验模式或局面缺失")
        return
    for variant in variants:
        if (not _paired(variant) or _unsupported(variant)
                or any(variant[k] != baseline[k] for k in (*IDENTITY, "settledCards", "created"))
                or _settlement(variant) != item["settlement"]):
            item["experiment"] = dict(matched=False, issue="试验与原局面、事件入口或结算结果不符")
            return
    trial = dict(deepcopy(baseline), missing=item["missing"], repeatable=item["repeatable"],
                 baseline_equivalent=True)
    audit.reconsider(trial, variants, sites)
    item["experiment"] = trial.get("experiment")
    if (item["experiment"] or {}).get("matched"):
        # Preserve all original raw statuses, warnings and missing slots.
        item.update(accepted=True, grade="yellow", basis="对照结算可重复，额外输出已逐次核实或证实未读取")


def observe_contexts(programs, proofs, home, seed, helpers, *, event=EVENTS[0]):
    """Reproduce each actual event, then re-evaluate only recoverable scalar warnings."""
    require(event in EVENTS, "未审核的事件")
    names = sorted(programs)
    if not names:
        return {}
    signature = context_info(home)
    runs = [probe_contexts(names, programs, home, seed, event=event) for _ in range(2)]
    result, batches = {}, {DAMAGE: {}, OPPOSITE: {}, display.MODES: {}}
    for key, first, second in zip(names, *runs, strict=True):
        require(first["name"] == second["name"] == key, "事件来源不符")
        expected = list(contexts_for(event, programs[key], home)) if first["samples"] else []
        repeated = bool(digest(first) == digest(second) and first["status"] == "contexts_recorded"
                        and [r["context"] for r in first["samples"]] == expected
                        and all(r["name"] == key and r["seed"] == seed and r["mode"] == "baseline"
                                and r["event"] == event for r in first["samples"]))
        samples = []
        for row in first["samples"]:
            item = _review(row, repeated=repeated)
            samples.append(item)
            if not item["paired"] or not item["settlement"] or _unsupported(row):
                continue
            if modes := _modes(row, proofs.get(key), helpers):
                batches[modes].setdefault(key, []).append((item, row))
        result[key] = dict(name=key, event=event, seed=seed, samples=samples, reference=None,
                           status=first["status"], error=first.get("error"), repeatable=repeated,
                           sha256=digest(first), replay_sha256=digest(second), mode_order=["baseline", "baseline"],
                           eligible=False, ok=False)
    for modes, jobs in batches.items():
        if not jobs:
            continue
        try:
            variants = [probe_contexts(list(jobs), programs, home, seed, event=event, mode=mode) for mode in modes]
            for key, *groups in zip(jobs, *variants, strict=True):
                require(all(group["name"] == key for group in groups), "输出试验来源不符")
                result[key]["mode_order"].extend(modes)
                for item, row in jobs[key]:
                    found = [s for group in groups for s in group["samples"] if s["context"] == row["context"]]
                    _recheck(item, row, found, proofs.get(key, []), modes)
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            for key in jobs:
                for item, _ in jobs[key]:
                    item.update(experiment=dict(matched=False, issue=str(error)), grade="red",
                                accepted=False, basis="额外输出未能完成验证")
    if context_info(home) != signature:
        raise ValueError("事件复现期间内核或驱动发生变化")
    for group in result.values():
        count = sum(row["accepted"] for row in group["samples"])
        if group["samples"]:
            ref = group["samples"][0]
            group["reference"] = {k: ref[k] for k in ("context", "status", "sha256", "extraChange", "accepted")}
        group.update(accepted=bool(count), accepted_count=count,
                     added_context=bool(count and not group["reference"]["accepted"]))
    return result
