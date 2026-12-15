"""Scope paired countermeasure evidence to one observed offline settlement.

The installed KLink handler returns null after applying GotchaTriggered.
Preserve that original observation. A caller may still have a reproducible
effect if both the client program and opposite-value experiments rule out
any use of the missing scalar.
"""
from collections import Counter

from .bytecode import require
from .outputs import MUTATORS, SCALARS, _uses, check_unknown_returns
from .reactions import probe_reactions, scenes_for
from .storage import digest
from .validation import _damage_evidence, unknowns, unresolved_dependencies


MODES = ("baseline", "baseline", "bool0", "bool1", "bool0")
TRIGGER = "GotchaTriggered"
SOURCE = 31
UNVERIFIED = {"GetAllActiveStaticCards", "GetAllStaticCards", "Forecast", "GetAllForecastCards",
              "GetChooseSpawnCards", "GetRandomBritishAir", "selectCardToDraw", "selectTargetFromHand",
              "selectTargetFromDeck", "WhichChooseOne", "ConvertCard"}


def _visible(board):
    """Actual compared fields. A hash change or source consumption alone is insufficient."""
    units = sorted(board["units"], key=lambda piece: piece["id"])
    require(all(piece["id"] != SOURCE for piece in units), "反制源卡进入了普通单位列表")
    zones = {key: [[card for card in side if card != SOURCE] for side in board[key]]
             for key in ("hands", "decks", "discards")}
    return dict(kredits=board["kredits"], resources=board["resources"], hq=board["hq"], units=units, **zones)


def _settlement(row):
    control = row["control"]
    require(row["beforeDigest"] and row["beforeDigest"] == control["beforeDigest"]
            and row["seedAtAction"] == control["seedAtAction"] and row["cursorAtAction"] == control["cursorAtAction"]
            and digest(_visible(row["before"])) == digest(_visible(control["before"])), "对照初始局面或随机流不同")
    require(row["otherStateDiffers"] and row["afterDigest"] != control["afterDigest"], "未看到反制本身以外的状态变化")
    active, idle = _visible(row["after"]), _visible(control["after"])
    changes = {key: {"armed": value, "control": idle[key]}
               for key, value in active.items() if digest(value) != digest(idle[key])}
    require(changes, "没有可回读的单位、资源、总部或牌区差异")
    return changes


def _clean(row):
    require(row["setupReady"] and not row["setupIssues"] and row["stimulusAccepted"]
            and not row["choicePending"] and not row["truncated"] and not row["error"]
            and not row["unsupportedOps"] and not row["faults"] and not row["unimplemented"]
            and not row["unresolvedCalls"] and not row["localRuns"] and not row["entrypointRuns"],
            "预热、事件入口、选择状态或执行诊断未核实")
    setup = row["setup"]
    require(not any(setup[k] for k in ("triggerCount", "unimplemented", "faults", "unsupportedOps",
                                         "warnings", "dependencies", "requestedSpawns"))
            and not setup["atAction"]["stop"] and not setup["atAction"]["pending"], "预热已触发或存在未核实输入")
    methods = {s.partition("(")[0] for s in row["calls"] + setup["calls"]}
    require(not row["externalQueries"] and not methods.intersection(UNVERIFIED)
            and not any("Random" in fn or "Shuffle" in fn for fn in methods), "候选池、派生目标或选择未核实")
    require(not row["missingDependencies"] and not row["requestedSpawns"] and not unresolved_dependencies(row),
            "依赖未核实")


def _check_action(row, program):
    control = row["control"]
    require(row["triggerObserved"] and row["pairedTrigger"] and row["matchedControl"]
            and row["triggerCount"] == 1 and row["spent"] and not row["triggerOutputVerified"]
            and row["played"] and row["canPlay"] and row["entryReached"]
            and row["scene"] in scenes_for(program) and row["status"] == "vm_warning", "没有单次合法的反制对照")
    require(control["scene"] == row["scene"] and control["name"] == row["name"] and control["seed"] == row["seed"]
            and not control["triggerCount"] and not control["spent"] and not control["statusFlags"]
            and not unknowns(control) and not control["stopFurtherActions"]
            and control["after"]["zone"] == "hand" and SOURCE in control["after"]["hands"][0],
            "未激活对照缺失、异场景或发生响应")
    for side, armed in ((row, True), (control, False)):
        _clean(side)
        activation = side["activation"]
        marker = activation["marker"]
        cost = program["definition"]["kredits"]
        require(side["armed"] is armed and side["activationVerified"] and activation["listed"] is armed
                and activation["initial"] - activation["remaining"] == activation["cost"] == cost
                and activation["paid"] == (cost if armed else 0) and not activation["ownGate"]
                and marker["activeSide"] == marker["owner"] == 1 and marker["location"] == 3
                and marker["activated"] == int(armed) and not marker["stop"] and not marker["pending"]
                and side["before"]["zone"] == "hand" and side["before"]["hands"][0].count(SOURCE) == 1,
                "激活、手牌实例或支付不匹配")
    require(set(row["statusFlags"]) == {"warnings", "triggerOutputUnverified"}, "仍有未核实的状态标记")
    require(row["after"]["zone"] == "discard" and row["after"]["discards"][0].count(SOURCE) == 1
            and SOURCE not in row["after"]["hands"][0], "反制没有按同一实例移到弃牌区")
    require(len(row["windows"]) == 1, "事件重复或出现嵌套回调")
    window, = row["windows"]
    event = window["event"]
    entry = (program["locals"][event][0]["i"] if window["local"] else program["entrypoints"][event])
    require(window["registered"] and window["entryReached"] and window["resolved"]
            and row["triggerEvents"] == [event] and window["entry"] == entry and entry in row["steps"]
            and len(window["log"]) == 2, "无法核实触发入口或调用次数")
    guard, response = window["log"]
    before, after = response["before"], response["after"]
    require(guard["fn"] == "ShouldGotchaTrigger" and guard["signature"] and guard["value"] is True
            and response["fn"] == TRIGGER and response["signature"] and response["originalNull"] is True
            and response["value"] is None and before["owner"] == after["owner"] == 1
            and before["activeSide"] == after["activeSide"] == 2 and before["activated"] == 1
            and before["location"] == 3 and after["activated"] == 0 and after["location"] == 8
            and not before["pending"] and not after["pending"] and not before["stop"]
            and after["stop"] is response["stopRequested"] is row["stopObserved"] is row["stopRequested"]
            and row["stopFurtherActions"] is response["stopRequested"], "门槛、消费、停止动作或原始返回不明")
    for fn in (guard["fn"], TRIGGER):
        require(row["calls"].count(f'{fn}({row["name"]}#{SOURCE})') == 1, "调用实例不唯一")


def _behavior(row):
    # Check every non-output field, including the complete unarmed control.
    # Only the explicit experiment labels and audited writes may differ.
    return {**{k: v for k, v in row.items() if k not in (
        "mode", "status", "statusFlags", "onlyMissingTriggerOutput", "outputs", "warnings", "evidence", "control")},
        "control": {k: v for k, v in row["control"].items() if k != "mode"}}


def _certificate(name, slot, index, sites, helpers, program, uses):
    pins = SCALARS[name].split()
    sig = helpers["helpers"][name]
    param = next(k for k, p in enumerate(pins) if p.startswith("out:"))
    kind = pins[param].split(":")[1]
    matches = [s for s in sites if (s["fn"], s["index"], s["slot"]) == (name, index, slot)]
    require(len(matches) == 1 and sig["signature"] == pins and sig["output_slot"] == param
            and sig["output_type"] == kind, "静态签名或输出点不唯一")
    site, = matches
    require(site["type"] == kind and site["arity"] == len(pins) and site["param"] == param
            and site["callee"] == sig["routine"] and uses[slot] == 1, "静态证据不符或存在后续读取")
    bodies = [program.get("steps", []), *program.get("locals", {}).values()]
    bound = [s for body in bodies for s in body if s.get("op") == "call" and s.get("fn") == name
             and s.get("i") == index and s.get("bo") == index and len(s["args"]) == len(pins)
             and s["args"][param] == {"scope": "local", "var": slot}
             and s.get("outs") == [{"param": param, "slot": slot}]]
    require(len(bound) == 1, "无法回绑当前程序输出")
    return site


def _check_writes(original, low, high, sites, helpers, program):
    require(check_unknown_returns(original, low, high, sites), "未通过双值扰动或静态不读取判据")
    uses = Counter(_uses(program))
    for key in ("local_inputs", "local_outputs"):
        for values in program.get(key, {}).values():
            uses.update(values)
    uses.update(program.get("instance_defaults", {}).keys())
    warnings = [item for item in original["outputs"] if item["warning"]]
    required = Counter(item["fn"] for item in warnings)
    require(required[TRIGGER] == 1 and set(required) <= MUTATORS | {"DamageCard"}
            and sorted(required) == unknowns(original) and set(original["warnings"]) == {w["warning"] for w in warnings}
            and not original["evidence"], "原始输出警告与写入点不一致")
    proofs = []
    for item in warnings:
        fn = item["fn"]
        require(item["warning"] == f"[!] {fn} 返回 null，输出槽未写入" and item["write"] is None
                and item["index"] in original["steps"] and len(item["expectedSlots"]) == 1
                and item["expectedSlots"][0], "原始输出槽不明")
        if fn in MUTATORS:
            proofs.append(_certificate(fn, item["expectedSlots"][0], item["index"], sites, helpers, program, uses))
    for row in (low, high):
        require(row["status"] == "trigger_output_unverified" and not row["warnings"] and not unknowns(row)
                and set(row["statusFlags"]) == {"triggerOutputUnverified"}
                and Counter(e["fn"] for e in row["evidence"]) == required, "实验仍有警告、未处理调用或辅助替换")
        if required["DamageCard"]:
            damage = helpers["damage"]
            require(damage["output_slot"] == 6 and damage["invalid_target"] is False
                    and damage["interpretation"] == "post-effect total defense <= 0"
                    and _damage_evidence(row, required["DamageCard"])
                    and all(e.get("onBoard") is True and type(e.get("target")) is int
                            for e in row["evidence"] if e["fn"] == "DamageCard"),
                    "伤害结算未逐次验证")
        evidence = iter(row["evidence"])
        for before, after in zip(original["outputs"], row["outputs"], strict=True):
            if not before["warning"]:
                require(before == after, "无关输出发生变化")
                continue
            ev = next(evidence)
            value = ev["destroyed"] if ev["fn"] == "DamageCard" else ev["forced"]
            require(ev["fn"] == before["fn"] and after == {
                **before, "warning": None, "write": f'{before["expectedSlots"][0]} = {value}'},
                "干预后的实际写入、执行次序或值不符")
    damage_rows = [[v for v in row["evidence"] if v["fn"] == "DamageCard"] for row in (low, high)]
    require(damage_rows[0] == damage_rows[1], "两种输出下伤害结果不同")
    return dict(unread=proofs, damage=damage_rows[0], outputs=dict(required), single_output=set(required) == {TRIGGER})


def assess(samples, program, sites, helpers, *, toggled):
    """Return only the supplemental evidence. Raw VM status and warnings stay untouched."""
    experiment = dict(modes=list(MODES), hashes=[digest(r) for r in samples], matched=False)
    evidence = dict(accepted=False, grade="red", settlement={}, experiment=experiment,
                    output_verified=False, ok=False, eligible=False)
    try:
        require(tuple(r["mode"] for r in samples) == MODES, "试验模式或顺序错误")
        require(toggled and program["definition"]["type"] == "gotcha", "激活或退费未验证，或缺少匹配的反制对照")
        original, replay, low, high, repeated = samples
        require(digest(original) == digest(replay) and digest(low) == digest(repeated), "重复执行不一致")
        _check_action(original, program)
        require(digest(_behavior(original)) == digest(_behavior(low)) == digest(_behavior(high)),
                "扰动前后局面、调用路径、对照或事件不同")
        settlement = _settlement(original)
        writes = _check_writes(original, low, high, sites, helpers, program)
        experiment.update(writes, matched=True, opposite_results_equal=True)
        evidence.update(accepted=True, grade="yellow", settlement=settlement,
                        basis="激活与未激活对照出现可回读差异，缺失标量无读取且双值试验结算一致")
    except (ValueError, TypeError, IndexError, KeyError, AttributeError, StopIteration) as exc:
        evidence["basis"] = str(exc) or "反制样本或证据不完整"
    return evidence


def observe(programs, proofs, home, seed, helpers):
    """Run the original twice, then opposite scalar experiments and a repeated low run."""
    from .reaction_trials import summarize_group

    names = sorted(programs)
    if not names:
        return {}
    runs = [probe_reactions(names, programs, home, seed, mode=mode) for mode in MODES]
    result = {}
    for key, *groups in zip(names, *runs, strict=True):
        require(all(g["name"] == key for g in groups), "反制来源与预期不符")
        summary = summarize_group(*groups[:2])
        expected = list(scenes_for(programs[key]))
        matched = bool(expected) and all(
            g["mode"] == mode and g["status"] == "sampled" and g["toggle"] == groups[0]["toggle"]
            and g["seed"] == seed and [r["scene"] for r in g["samples"]] == expected
            and all(r["name"] == key and r["seed"] == seed for r in g["samples"])
            for g, mode in zip(groups, MODES, strict=True))
        for i, item in enumerate(summary["samples"]):
            samples = [g["samples"][i] for g in groups] if matched else []
            decision = assess(samples, programs[key], proofs.get(key, []), helpers,
                              toggled=matched and summary["toggled"] and item["paired"])
            item.update(decision)
        count = sum(item["accepted"] for item in summary["samples"])
        summary.update(mode_order=list(MODES), accepted=bool(count), accepted_count=count)
        result[key] = summary
    return result
