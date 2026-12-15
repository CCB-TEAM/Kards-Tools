"""Resolve target and transfer roles from call sites and parameter types.

No card identities, per-asset symbol numbers, text descriptions or precomputed
decision tables are inputs here. Ambiguous symbol matches are rejected.
"""
from dataclasses import dataclass

from .alignment import Symbols, align
from .bytecode import calls, strings, require, walk, class_names
from .field_evidence import call_sites


TRANSFER = "TakeControlOfEnemyUnit"
FULL = "take_control_supportline_full"
FRIEND, ENEMY = "friendly_unit", "enemy_unit"
CONTEXT = ("on", "safe_on")


@dataclass(frozen=True)
class Program:
    code: dict
    symbols: Symbols
    guard: int
    wrapper: int
    graph: int
    entry: int
    targets: tuple
    sites: tuple
    check_pair: int | None


def _only(items, role):
    matches = list(items)
    require(len(matches) == 1, f"{role} 缺少唯一依据，匹配 {len(matches)} 项")
    return matches[0]


def signature(fn):
    def kind(k):
        value = fn.types.get(k)
        return "string" if value == "string_like" else value
    return (tuple(kind(k) for k in fn.inputs), tuple(kind(k) for k in fn.outputs))


def contexts(fn):
    for pc, stmt in fn.steps.items():
        for expr in walk(stmt):
            if expr[0] in CONTEXT and expr[2][0] == "call":
                yield pc, expr[1], expr[2]


def _slot_type(fn, expr):
    value = fn.types.get(expr[1]) if expr[0] == "var" else None
    return "string" if value == "string_like" else value


def _infer_helpers(routines, syms, guard, graph, choices):
    """Resolve typed local calls when old symbols are absent.

    A two-object capacity predicate, a pair guard, and both role guards must
    be present. A result from structural inference stays yellow.
    """
    def unique(inputs, outputs, hint=None):
        return _only((f for f in routines.values() if signature(f) == (inputs, outputs)
                      and (hint is None or hint in strings(f))), f"辅助调用 {hint or outputs}")

    obj = ("object",)
    flags = ("bool", "string")
    space = unique(obj * 2, ("bool",) + flags, FULL)
    pair = unique(obj * 2, flags, FULL)
    mapping = class_names(routines)
    require(mapping, "双目标检查没有经函数子项核对的本地名称表")
    sites = list(call_sites(routines, mapping))
    resolved = {id(c): target for _, _, c, _, target in sites if target is not None}
    handoff = _only((c for caller, _, c, _, target in sites
                     if caller == guard.index and target == pair.index), "双目标检查的实参来源")
    require(handoff[3][:2] == choices and len(handoff[3]) == 4, "目标查询与检查顺序不符")
    syms.functions.update({space.index: "CheckCapacity", pair.index: "CheckTargets",
                            guard.index: "CanPlayFromHand"})
    for fn in (pair, guard, graph):
        for _, call in calls(fn):
            args = call[3]
            if len(args) == 5 and tuple(_slot_type(fn, a) for a in args) == obj * 2 + ("bool",) + flags:
                require(resolved.get(id(call)) == space.index, "容量检查的本地调用不一致")
                syms.method(call, "CheckCapacity")
            if len(args) == 4 and tuple(_slot_type(fn, a) for a in args) == obj * 2 + flags:
                require(resolved.get(id(call)) == pair.index, "双目标检查的本地调用不一致")
                syms.method(call, "CheckTargets")
    # The candidate/existing side comparison in each role predicate must agree
    # with the corresponding reason returned by its wrapper.
    predicates = [f for f in routines.values() if signature(f) == (obj, ("bool",))]
    require(len(predicates) == len(choices), "单位条件的调用数不匹配")
    role_slots = [None] * len(choices)
    role_wrappers = {}
    for role in (FRIEND, ENEMY):
        other = role == ENEMY
        outer = unique(obj, flags, role)
        direct = _only((x for _, x in calls(outer) if len(x[3]) == 1), role)
        pred = _only((fn for fn in predicates if any(
            c[1] == 0x1C and len(c[3]) == 1 and _slot_type(fn, c[3][0]) == "byte"
            for _, c in calls(fn)) == other), role)
        syms.functions[outer.index] = role
        role_wrappers[outer.index] = role
        require(resolved.get(id(direct)) == pred.index and direct[3] == [("var", outer.inputs[0])],
                "目标条件调用与本地名称表不符")
        syms.functions[pred.index] = "check_" + role
        syms.method(direct, syms.functions[pred.index])
    for _, call in calls(pair):
        if len(call[3]) != 3 or call[3][0][0] != "var":
            continue
        target = resolved.get(id(call))
        require(target in role_wrappers and call[3][0][1] in pair.inputs, "目标检查没有唯一的本地调用")
        i = pair.inputs.index(call[3][0][1])
        role = role_wrappers[target]
        require(role_slots[i] is None, "重复检查同一目标槽")
        syms.method(call, role)
        role_slots[i] = role
    require(set(role_slots) == {FRIEND, ENEMY}, "目标槽未唯一绑定")
    syms.reasons.append("按类函数表追到两个目标的实际判断函数，核对查询、传参、所属方条件和提示标记")
    syms.method(guard.steps[0][2], "GetTargetedCards")
    first = guard.steps[0][2][3]
    for f in (guard, space, *predicates):
        for _, recv, call in contexts(f):
            args = call[3]
            if recv[0] == "member" and len(args) == 2:
                output = _slot_type(f, args[1])
                if output == "byte":
                    syms.method(call, "GetSupportLineLocationBySide")
                    if args[0][0] == "member":
                        syms.member(args[0], "side")
                elif output == "bool" and _slot_type(f, args[0]) == "byte":
                    syms.method(call, "IsLocationFull")
            if recv[0] == "var" and len(args) == 1 and call[1] == 0x1C:
                # Only the conjunction is known. Avoid asserting which
                # individual reference means IsUnit versus IsLocatedOnBoard.
                syms.method(call, "OrdinaryUnitOnBoard")
        for _, call in calls(f):
            args = call[3]
            if call[1] == 0x1C and len(args) == 1 and _slot_type(f, args[0]) == "byte":
                syms.method(call, "GetOppositeSide")
            if call[1] != 0x68:
                continue
            if len(args) == 1:
                category = _slot_type(f, args[0])
                if category in ("bool", "object"):
                    syms.method(call, "Not_PreBool" if category == "bool" else "IsValid")
            elif len(args) == 2:
                attr = [x for x in args if x[0] == "on" and x[2][0] == "member"]
                if attr:
                    member = _only(attr, "目标字段")[2]
                    if ("const", 7) in args:
                        syms.member(member, "location")
                    elif f in predicates:
                        syms.member(member, "side")
                    syms.method(call, "EqualEqual_ByteByte")
                elif all(_slot_type(f, x) == "bool" for x in args):
                    if f in predicates:
                        syms.method(call, "BooleanAND")
                    elif args == first[1:3]:
                        syms.method(call, "BooleanOR")
    require(any(syms.name(c) == "BooleanOR" for _, c in calls(space)),
            "目标存在性与支援容量未共享同一逻辑运算")
    return tuple(role_slots), pair.index


def link_transfer(routines, reference=None):
    """Link by the transfer guard, persistent argument copies and helper ABI."""
    require(routines and all(not f.issue for f in routines.values()), "存在无法解析的指令段")
    literals = set().union(*(strings(f) for f in routines.values()))
    require({FULL, ENEMY} <= literals, "缺少控制权转移的目标与空间判断依据")
    guard = _only((f for f in routines.values() if signature(f) ==
                   ((), ("bool", "string", "string", "string", "object"))), "出牌检查")
    start = guard.steps[0]
    require(start[0] in CONTEXT and start[1][0] == "member" and start[2][0] == "call",
            "目标查询缺失")
    args = start[2][3]
    require(args[0] == ("self",) and len(args) in (3, 5), "目标查询签名不匹配")
    count = (len(args) - 1) // 2
    require(tuple(guard.types.get(v[1]) for v in args[1:]) == ("bool",) * count + ("object",) * count,
            "目标或存在标记类型不一致")
    choices = args[1 + count:]
    syms = align(routines, reference) if reference else Symbols()
    graph = _only((f for f in routines.values() if f.graph), "执行图")
    entry = syms.entries.get("OnPlayedFromHand")
    wrapper = _only((f for f in routines.values() if f.wrapper and f.wrapper[0] == graph.index
                     and (entry is None or f.wrapper[1] == entry)), "出牌入口")
    entry = wrapper.wrapper[1]
    require(entry in graph.steps, "出牌入口无有效跳转")
    syms.entries["OnPlayedFromHand"] = entry
    by_slot = {s[2][1]: s[1] for s in wrapper.steps.values() if s[0] == "save" and s[2][0] == "var"}
    carried = [by_slot[key] for key in wrapper.inputs[:count] if key in by_slot]
    require(len(set(carried)) == count, "目标未逐一传到执行图")
    syms.member(start[1], "cardFunction")
    sites = []
    for pc, recv, method in contexts(graph):
        params = method[3]
        if (recv == start[1] and len(params) == 2 and params[0][0] == "var"
                and params[0][1] in carried and params[1][0] == "member"
                and syms.name(method) in (None, TRANSFER)):
            sites.append((pc, carried.index(params[0][1]), method))
    require({slot for _, slot, _ in sites} == set(range(count)), "执行图缺少目标转移调用")
    require(len({method[1:3] for _, _, method in sites}) == 1, "转移调用不唯一")
    for _, _, method in sites:
        syms.method(method, TRANSFER)
        syms.member(method[3][1], "cardID")
    syms.reasons.append("在目标查询的同一接收对象上调用同一函数，传入出牌参数中的目标及实例字段")
    if count == 1:
        require(syms.functions.get(guard.index) == "CanPlayFromHand"
                and syms.name(start[2]) == "GetTargetedCard", "单目标检查缺少同结构符号参照")
        require(ENEMY in strings(guard) and FRIEND not in strings(guard), "无法唯一判定单目标所属方")
        roles, pair = (ENEMY,), None
    else:
        roles, pair = _infer_helpers(routines, syms, guard, graph, choices)
    return Program(routines, syms, guard.index, wrapper.index, graph.index, entry, roles,
                   tuple((pc, i) for pc, i, _ in sites), pair)
