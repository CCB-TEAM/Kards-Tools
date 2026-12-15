"""Grade one matched countermeasure path, leaving every baseline warning intact."""
from collections import Counter

from .. import reaction_evidence as prior
from ..bytecode import require
from ..outputs import MUTATORS, _uses, check_unknown_returns
from ..storage import digest
from ..validation import _damage_evidence, counter_evidence, unknowns
from . import evidence as ev


SOURCE = ev.SOURCE
MODES = prior.MODES
GUARD = "ShouldGotchaTrigger"
TRIGGER = prior.TRIGGER
ERRORS = (ValueError, TypeError, IndexError, KeyError, AttributeError, StopIteration)


def _locals(outputs, messages, calls, program, name):
    """A local-run counter must be exactly accounted for, including any returned value."""
    counts = Counter()
    for out in outputs:
        if not out["isLocal"]:
            continue
        fn, slots = out["fn"], out["expectedSlots"]
        sites = [s for b in ev.bodies(program) for s in b if s.get("fn") == fn and s.get("i") == out["index"]]
        require(len(sites) == 1 and program["locals"][fn] and out["signatureMatched"] and not out["warning"]
                and len(sites[0]["args"]) == len(program["local_inputs"][fn]) + len(slots)
                and len(slots) == len(program["local_outputs"][fn])
                and [x["slot"] for x in sites[0]["outs"]] == slots, "本地过程的签名或输出不一致")
        if slots:
            require(len(slots) == 1 and out["write"] in (slots[0] + " = True", slots[0] + " = False"),
                    "本地布尔返回未回读")
        else:
            require(out["write"] is None, "无输出的本地过程发生额外写入")
        counts[fn] += 1
    require({f"<local-ran:{k}>": v for k, v in counts.items()} == messages
            and all(calls.count(f"{fn}({name}#{SOURCE})") == n for fn, n in counts.items()),
            "存在未核对的本地调用、计数或未实现项")
    return dict(counts)


def _ready(row, program):
    setup = row["setup"]
    require(row["setupReady"] and row["stimulusAccepted"] and not any(row[k] for k in (
        "error", "faults", "unresolvedCalls", "unsupportedOps", "entrypointRuns", "truncated",
        "choicePending", "externalQueries", "missingDependencies", "triggerOutputVerified"))
        and not any(setup[k] for k in ("triggerCount", "warnings", "dependencies", "requestedSpawns",
                                      "faults", "unsupportedOps"))
        and not setup["atAction"]["stop"] and not setup["atAction"]["pending"],
        "预热、执行诊断或选择状态没有闭合")
    history = row["calls"] + setup["calls"]
    methods = [x.partition("(")[0] for x in history]
    own = {s["fn"] for b in ev.bodies(program) for s in b if s.get("op") == "call"}
    allowed = {f'{fn}({row["name"]}#{SOURCE})' for fn in own}
    actors = [c for c in row["initialContext"] if c["id"] in (71, 72, 73)]
    opponent = {f'{fn}({c["name"]}#{c["id"]})' for c in actors
                for fn in ("DrawCardsFromDeckBySide", "GetStopFurtherActions")}
    require(set(history) <= allowed | opponent
            and all(x["source"] == SOURCE or (x["fn"] == "DrawCardsFromDeckBySide"
                                               and x["source"] in {a["id"] for a in actors})
                    for x in row["nativeCalls"]), "出现未声明的程序调用或额外执行者")
    require(not set(methods).intersection(prior.UNVERIFIED - {ev.CONVERT})
            and not any(("Random" in x or "Shuffle" in x) and x not in ev.RANDOM for x in methods)
            and not any(x.startswith("Spawn") and x != ev.SPAWN for x in methods), "全池、选择或随机过程未核实")
    monitored = {ev.SPAWN, ev.CONVERT, *ev.RANDOM, "GetCardFromID", "GetAllCardsOnBoard"}
    require(Counter(x for x in methods if x in monitored)
            == Counter(c["fn"] for c in row["nativeCalls"] if c["fn"] in monitored),
            "存在未跟踪的生成、转换或随机调用")
    warm = _locals(row["setupLocals"], setup["unimplemented"], setup["calls"], program, row["name"])
    local = _locals(row["outputs"], row["unimplemented"], row["calls"], program, row["name"])
    require(row["setupIssues"] == (["local_diagnostic"] if warm else []) and row["localRuns"] == local,
            "本地提示和预热诊断不一致")
    expected = (["setupIssues"] if warm else []) + (["warnings"] if row["warnings"] else [])
    if local:
        expected.append("unimplemented")
    if row["armed"]:
        expected.append("triggerOutputUnverified")
    require(row["statusFlags"] == expected, "存在额外状态标记")
    return dict(setup=warm, action=local)


def _activation(row, program):
    idle = row["control"]
    require(row["triggerObserved"] and row["pairedTrigger"] and row["matchedControl"] and row["spent"]
            and row["played"] and row["canPlay"] and row["triggerCount"] == 1 and row["entryReached"]
            and row["scene"] in prior.scenes_for(program) and row["status"] == "vm_warning",
            "未观察到一次合法消费的反制")
    require(row["seed"] == idle["seed"] and row["scene"] == idle["scene"] and row["name"] == idle["name"]
            and row["beforeDigest"] and row["beforeDigest"] == idle["beforeDigest"]
            and row["seedAtAction"] == idle["seedAtAction"] and row["cursorAtAction"] == idle["cursorAtAction"]
            and digest(prior._visible(row["before"])) == digest(prior._visible(idle["before"]))
            and digest(row["initialContext"]) == digest(idle["initialContext"]),
            "激活和对照的局面、牌序、费用或随机流不同")
    for side, armed in ((row, True), (idle, False)):
        paid = side["activation"]
        marker = paid["marker"]
        cost = program["definition"]["kredits"]
        require(side["armed"] is armed and side["activationVerified"] and paid["listed"] is armed
                and paid["initial"] - paid["remaining"] == paid["cost"] == cost
                and paid["paid"] == (cost if armed else 0) and not paid["ownGate"]
                and marker["activeSide"] == marker["owner"] == 1 and marker["location"] == 3
                and marker["activated"] == int(armed) and not marker["stop"] and not marker["pending"]
                and side["before"]["zone"] == "hand" and side["before"]["hands"][0].count(SOURCE) == 1,
                "激活实例、扣费或自身回合条件不一致")
    require(row["after"]["zone"] == "discard" and row["after"]["discards"][0].count(SOURCE) == 1
            and SOURCE not in row["after"]["hands"][0] and not idle["triggerCount"] and not idle["spent"]
            and not idle["stopFurtherActions"] and not unknowns(idle) and not idle["directDispatch"]
            and not idle["statusFlags"] and not idle["created"] and not idle["dependencies"]
            and not idle["requestedSpawns"] and not idle["evidence"] and not idle["rolls"]
            and not idle["triggerObserved"] and not any(w["resolved"] for w in idle["windows"])
            and idle["status"] in ("entry_not_reached", "condition_not_met")
            and not any(c["source"] == SOURCE for c in idle["nativeCalls"])
            and not any(x["fn"] == TRIGGER or x["value"] is True for w in idle["windows"] for x in w["log"])
            and idle["after"]["zone"] == "hand" and idle["after"]["hands"][0].count(SOURCE) == 1
            and idle["seedAfterAction"] == idle["seedAtAction"]
            and idle["cursorAfterAction"] == idle["cursorAtAction"],
            "未激活对照触发、消费、调用额外依赖或丢失手牌")


def _followup(row, subject, calls):
    """A second, different event must demonstrate the whole persisted-value chain."""
    require(calls == ["JSON_GetInt", "DrawCardsFromDeckBySide", "JSON_Clear", "PersistCustomFields"],
            "后续动作含未核对的调用")
    write = ev._only(row, "JSON_SetInt")
    clear = ev._only(row, "JSON_Clear")
    draw = ev._only(row, "DrawCardsFromDeckBySide")
    require(write["inputs"] == [SOURCE, write["inputs"][1], subject, None] and write["inputs"][1]
            and write["before"] is None and write["after"] == clear["before"] == subject
            and clear["inputs"] == [SOURCE, write["inputs"][1], None] and clear["result"] is True
            and clear["after"] is None and draw["inputs"][:3] == [SOURCE, 1, 1] and len(draw["result"]) == 1,
            "持久字段、清除或抽牌实例不明")
    card, = draw["result"]
    reads = [x for x in row["outputs"] if x["fn"] == "JSON_GetInt"]
    require(len(reads) == 1 and len(reads[0]["expectedSlots"]) == 2, "后续动作缺少计数器读取")
    number, found = reads[0]["expectedSlots"]
    require(reads[0]["write"] == f"{number}={subject}, {found}=True"
            and card in row["before"]["decks"][0] and card in row["after"]["hands"][0]
            and card in row["control"]["after"]["decks"][0], "后续抽牌或计数器读值不一致")
    return dict(target=subject, key=write["inputs"][1], drawn=card)


def _windows(row, program, static):
    windows = row["windows"]
    frames = sorted(row["frames"], key=lambda f: f["frame"])
    require(windows and len(windows) == len(frames)
            and row["triggerEvents"] == [windows[0]["event"]], "反制触发窗口数量不符")
    direct = False
    passive = 0
    follow = {}
    for i, (w, f) in enumerate(zip(windows, frames, strict=True)):
        event = w["event"]
        entry = program["locals"][event][0]["i"] if w["local"] else program["entrypoints"][event]
        require(f["frame"] == i and f["name"] == event and w["entryReached"]
                and w["entry"] == entry and entry in row["steps"] and w["resolved"] is (i == 0)
                and 0 <= f["start"] < f["end"] <= len(row["calls"]) and f["first"] < f["last"]
                and not w["before"]["pending"] and not w["after"]["pending"],
                "入口、回调范围或结算次数不符")
        methods = [x.partition("(")[0] for x in row["calls"][f["start"]:f["end"]]]
        if not w["registered"]:
            require(i == 0 and event == "OnOtherCardPlayedFromHand" and w["subject"] == 71
                    and static["trigger_count"] == 0 and not static["trigger_indices"]
                    and row["directDispatch"] == [{"id": SOURCE, "subject": 71, "active": 1}]
                    and not row["control"]["windows"], "缺少普通订阅或实际激活列表派发")
            direct = True
        if i == 0:
            guard, take = w["log"]
            before, after = take["before"], take["after"]
            require(guard["fn"] == GUARD and guard["value"] is True and guard["signature"]
                    and take["fn"] == TRIGGER and take["signature"] and take["originalNull"] is True
                    and take["value"] is None and before["owner"] == after["owner"] == 1
                    and before["activeSide"] == after["activeSide"] == 2 and before["activated"] == 1
                    and before["location"] == 3 and after["activated"] == 0 and after["location"] == 8
                    and not before["pending"] and not after["pending"] and not before["stop"]
                    and after["stop"] is take["stopRequested"] is row["stopObserved"] is row["stopRequested"]
                    and row["stopFurtherActions"] is take["stopRequested"] and methods.count(TRIGGER) == 1
                    and methods.index(GUARD) < methods.index(TRIGGER), "门槛、停止动作、实际消费或原始返回有误")
        else:
            require(w["before"]["location"] == 8 and w["before"]["activated"] == 0
                    and w["before"] == w["after"], "后续事件重复激活或变更状态")
            if w["log"]:
                guard, = w["log"]
                require(guard["fn"] == GUARD and guard["signature"] and guard["value"] is False
                        and guard["before"] == guard["after"] == w["before"] and f["before"] == f["after"]
                        and methods.count(GUARD) == 1 and set(methods) <= {
                            GUARD, "IsLocatedOnBoard", "IsSideActive", "IsUnit", "IsLocation", "getTotalDefense"},
                        "再次进入存在有效触发、状态变化或未核对调用")
                passive += 1
            else:
                require(i == 1 and len(windows) == 2 and event == "OnOtherCardSurvivedCombat"
                        and windows[0]["event"] == "OnOtherCardAttacks" and frames[0]["end"] <= f["start"],
                        "存在未证明的后续事件")
                follow = _followup(row, w["subject"], methods)
    for fn, total in ((GUARD, 1 + passive), (TRIGGER, 1)):
        require(row["calls"].count(f'{fn}({row["name"]}#{SOURCE})') == total, "门槛或结算调用数不正确")
    return dict(direct=direct, passive=passive, followup=follow)


def _writes(original, low, high, program, sites, helpers):
    require(check_unknown_returns(original, low, high, sites), "缺少未读取证明或双值干预不完整")
    uses = Counter(_uses(program))
    for key in ("local_inputs", "local_outputs"):
        for slots in program.get(key, {}).values():
            uses.update(slots)
    uses.update(program.get("instance_defaults", {}).keys())
    warnings = [x for x in original["outputs"] if x["warning"]]
    required = Counter(x["fn"] for x in warnings)
    require(required[TRIGGER] == 1 and set(required) <= MUTATORS | {"DamageCard", "JSON_SetInt"}
            and sorted(required) == unknowns(original)
            and set(original["warnings"]) == {x["warning"] for x in warnings}, "原始输出提示未全部对齐")
    proof = []
    for item in warnings:
        fn = item["fn"]
        require(item["warning"] == f"[!] {fn} 返回 null，输出槽未写入" and item["write"] is None
                and item["index"] in original["steps"] and len(item["expectedSlots"]) == 1
                and item["expectedSlots"][0], "原始输出槽名称或未写入提示错误")
        if fn in MUTATORS:
            proof.append(prior._certificate(fn, item["expectedSlots"][0], item["index"], sites, helpers, program, uses))
    for row in (low, high):
        require(row["status"] == ("local_diagnostic" if row["localRuns"] else "trigger_output_unverified")
                and not row["warnings"] and not unknowns(row), "干预后仍有未知输出或额外故障")
        if required["DamageCard"]:
            sig = helpers["damage"]
            require(sig["output_slot"] == 6 and sig["invalid_target"] is False
                    and sig["interpretation"] == "post-effect total defense <= 0"
                    and _damage_evidence(row, required["DamageCard"])
                    and all(x["onBoard"] is True and type(x["target"]) is int for x in row["evidence"]
                            if x["fn"] == "DamageCard"), "伤害结算未确认")
        if required["JSON_SetInt"]:
            require(helpers["counter_outputs"] is True
                    and counter_evidence(row, Counter(JSON_SetInt=required["JSON_SetInt"])),
                    "持久值写入签名或回读不符")
        events = iter(row["evidence"])
        for before, after in zip(original["outputs"], row["outputs"], strict=True):
            fn = before["fn"]
            if fn == ev.SPAWN:
                require(next(events) == original["evidence"][0], "入场模式或输出顺序变化")
            if not before["warning"]:
                require(before == after, "无关输出发生变化")
                continue
            event = next(events)
            require(event["fn"] == fn, "干预次序与实际输出不一致")
            if fn in MUTATORS:
                require(event["source"] == SOURCE and event["duringPlay"] is True, "干预对象不属于反制窗口")
                value = event["forced"]
            elif fn == "DamageCard":
                value = event["destroyed"]
            else:
                require(event["target"] == SOURCE and event["value"] == ev._only(row, fn)["after"],
                        "计数器目标或值不匹配")
                value = True
            require(after == {**before, "warning": None, "write": f'{before["expectedSlots"][0]} = {value}'},
                    "干预后的实际写入与预期不同")
        require(next(events, None) is None, "存在额外干预")
    other = [[x for x in r["evidence"] if x["fn"] not in MUTATORS] for r in (low, high)]
    require(other[0] == other[1], "双值实验的非干预效果不同")
    return dict(unread=proof, outputs=dict(required), observed=other[0])


def _settlement(row):
    require(row["otherStateDiffers"] and row["afterDigest"] != row["control"]["afterDigest"],
            "只有反制消费，没有外部结算")
    active, idle = (prior._visible(r["after"]) for r in (row, row["control"]))
    changes = {k: {"armed": v, "control": idle[k]} for k, v in active.items() if digest(v) != digest(idle[k])}
    before = ev._map(row["initialContext"])
    outcome = ev._map(row["finalContext"])
    control = ev._map(row["control"]["finalContext"])
    if ev._native(row, "ChangeKreditCost"):
        change = ev._only(row, "ChangeKreditCost")
        uid, source, delta, op, temporary, _ = change["inputs"]
        require(uid != SOURCE and source == SOURCE and op == 1 and temporary is False and delta != 0
                and outcome[uid]["kind"] == "order" and before[uid]["location"] == outcome[uid]["location"]
                == control[uid]["location"] == 3 and before[uid]["cost"] == control[uid]["cost"]
                and outcome[uid]["cost"] == control[uid]["cost"] + delta
                and outcome[92]["cost"] == control[92]["cost"] == before[92]["cost"],
                "手牌费用变化对象、金额或异方对照不同")
        changes["hand_cost"] = dict(id=uid, armed=outcome[uid]["cost"], control=control[uid]["cost"])
    if row["scene"] in ("deployment", "order", "expensive_order", "second_order", "third_order") and (
            row["stopRequested"] or row["scene"] == "deployment"):
        run, idle_run = ([x for x in r["readbacks"] if x["source"] == 71 and x["fn"] == "DrawCardsFromDeckBySide"]
                         for r in (row, row["control"]))
        require(not run and len(idle_run) == 1 and len(idle_run[0]["value"]) == 1, "未确认对方效果被取消")
        drawn, = idle_run[0]["value"]
        require(drawn in row["before"]["decks"][1] and drawn in row["after"]["decks"][1]
                and drawn in row["control"]["after"]["hands"][1], "取消的抽牌未回读")
        changes["prevented_draw"] = dict(id=drawn, armed="deck", control="hand")
    require(changes, "缺乏可读回的外部效果")
    return changes


def assess(samples, program, sites, helpers, static, refs, *, toggled):
    """All five paired probes or a conservative rejection. Never change the original samples."""
    trial = dict(modes=list(MODES), matched=False, hashes=[digest(r) for r in samples])
    result = dict(accepted=False, grade="red", ok=False, eligible=False, output_verified=False,
                  settlement={}, experiment=trial)
    try:
        require(toggled and program["definition"]["type"] == "gotcha"
                and tuple(r["mode"] for r in samples) == MODES
                and all(r["control"]["mode"] == r["mode"] for r in samples), "激活、退款或试验顺序不符")
        original, replay, low, high, repeat = samples
        require(digest(original) == digest(replay) and digest(low) == digest(repeat), "重复执行不一致")
        require(digest(prior._behavior(original)) == digest(prior._behavior(low)) == digest(prior._behavior(high)),
                "干预前后的路径、比对局面、随机流或结算有差异")
        _activation(original, program)
        _ready(original["control"], program)
        trial["local"] = _ready(original, program)
        for row in (low, high):
            _ready(row, program)
        trial["windows"] = _windows(original, program, static)
        trial["reads"] = ev.readbacks(original, program)
        trial["creation"] = ev.creation(original, program, refs, helpers)
        trial["random"] = ev.randomness(original, program)
        trial.update(_writes(original, low, high, program, sites, helpers))
        changes = _settlement(original)
        trial.update(matched=True, opposite_results_equal=True)
        result.update(accepted=True, grade="yellow", settlement=changes,
                      basis="已付费反制与未激活对照的结算不同。缺失标量未读取且双值重跑一致")
    except ERRORS as exc:
        result["basis"] = str(exc) or "证据不足或调用数量不匹配"
    return result
