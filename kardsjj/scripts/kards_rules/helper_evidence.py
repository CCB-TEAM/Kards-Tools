"""Reproducible evidence from one reviewed, plaintext card-function export.

Numeric references are local to this file. Derive the shape of the calls and
their data flow before assigning inferred KLink names. Never execute this file
as game code or export its bytecode. No symbol mapping is carried to a new build.
"""
from collections import Counter, defaultdict
import hashlib
import json

from . import alignment, inventory
from .bytecode import calls, decode, require, strings, walk, class_names
from .field_evidence import call_sites


BUILD = "27198077"
OFFSET, SIZE = 7_805_034_890, 807_661
DIGEST = "34d448f4e63b93149dfb81531c8a46e10f270779a757e9f3546e1e8c5cd3b736"
SPAWN = {
    "SpawnCardOnBattlefield": "byte bool name num string_like bool num byte bool bool out:num bool",
    "SpawnCardInFrontline": "name byte num string_like bool out:num byte num bool bool",
    "SpawnNextToCard": "name num byte out:num bool bool byte bool bool",
    "SpawnMultipleCardsOnBattlefield": "byte bool list num bool out:list bool bool",
}
HAND = "byte name num bool bool bool string_like string_like byte out:num"
BOARD = "name byte byte num num bool bool num byte bool bool out:num"
CHANGES = {"ChangeAttack": "Change Attack", "ChangeDefense": "Change Defense",
           "ChangeHeavyArmor": "Change Heavy Armor", "ChangeKreditCost": "Change Kredit Cost"}


def reviewed_export(manifest):
    """A new build can only re-enter this analysis via the same unique plaintext body."""
    acf, listing, pak = inventory._paths(manifest)
    build = inventory._build(acf)
    require(isinstance(build, str) and build.isascii() and build.isdecimal() and int(build) > 0,
            "当前构建的共享函数尚未比对")
    if build != BUILD:
        from . import relocation
        found = relocation.locate_helper(manifest, diagnose=False)
        require(found["status"] == "exact" and len(found["matches"]) == 1
                and found["source"]["steam_build"] == build, "新版本没有唯一的相同共享函数记录")
        entry = found["entry"]
        body = relocation.read_body(found, manifest)
        require(len(body) == entry["size"] == SIZE and hashlib.sha256(body).hexdigest() == DIGEST,
                "新版本共享函数内容变化")
        return body, dict(steam_build=build, offset=entry["offset"], size=len(body), sha256=DIGEST,
                          reviewed_on=BUILD, exact_plaintext=True, rescanned=True)
    files = {s.split("\t", 1)[0] for s in listing.read_text("utf-8-sig").splitlines()}
    require(inventory.PREFIX + "BP_CardFunctions.uexp" in files, "共享函数不在清单中")
    with pak.open("rb") as stream:
        body = inventory._entry(stream, OFFSET, SIZE)
    require(hashlib.sha256(body).hexdigest() == DIGEST, "共享函数候选记录已变化，拒绝沿用旧解释")
    require(inventory._build(acf) == build, "读取共享函数时客户端版本变化")
    return body, dict(steam_build=build, offset=OFFSET, size=SIZE, sha256=DIGEST)


def _read(manifest):
    return reviewed_export(manifest)[0]


def _pins(fn):
    # Declaration order matters: output parameters can precede trailing inputs.
    return tuple(k for k in fn.types if k in fn.inputs or k in fn.outputs)


def _signature(fn):
    return " ".join(("out:" if k in fn.outputs else "") + fn.types[k] for k in _pins(fn))


def _one(items, label):
    result = list(items)
    require(len(result) == 1, f"{label} 候选数为 {len(result)}")
    return result[0]


def _function(code, signature, predicate=lambda f: True):
    return _one((f for f in code.values() if not f.issue and _signature(f) == signature
                 and predicate(f)), signature)


def _instruction(fn, pc, op):
    expr = fn.steps.get(pc, ())
    require(expr and expr[0] == op, f"段 {fn.index}，地址 {pc} 应为 {op}")
    return expr


def _literal(expr, value):
    return expr[0] == "const" and type(expr[1]) is type(value) and expr[1] == value


def _switch(fn, pc, argument):
    """Resolve the two constant assignments immediately before a method selection."""
    call = _instruction(fn, pc, "call")
    require(call[1] == 0x45 and len(call[3]) == 2, "入场调用形状发生变化")
    switch = call[3][1]
    require(switch[0] == "switch" and len(switch[2]) == 2, "未发现二元入场方式选择")
    before = [expr for addr, expr in fn.steps.items() if addr < pc][-3:]
    require(len(before) == 3 and all(x[0] == "set" for x in before), "入场参数赋值缺失")
    assignments = {x[1]: x[2] for x in before}
    require(assignments.get(switch[1]) == ("var", argument), "入场开关未取自新增参数")
    methods = {}
    for key, _, dst in switch[2]:
        value = assignments.get(dst)
        require(key[0] == "const" and type(key[1]) is bool and value and value[0] == "const"
                and type(value[1]) is int, "选择分支的输入或结果不是预期常量")
        methods[str(key[1]).lower()] = value[1]
    require(methods == {"false": 3, "true": 6}, "入场方式映射已变化")
    return call[1:3], methods


def _entry_callback(fn):
    card, method = (("var", k) for k in fn.inputs)
    own = fn.steps.get(440)
    other = fn.steps.get(623)
    return (own and own[:2] == ("on", card) and own[2][0] == "call" and own[2][3] == [method]
            and other and other[0] == "on" and other[1] != card
            and other[2][0] == "call" and other[2][3] == [card, method])


def _spawn(code):
    board = _function(code, BOARD)
    wrappers = {name: _function(code, spec) for name, spec in SPAWN.items()}
    multiple = wrappers["SpawnMultipleCardsOnBattlefield"]
    single_ref, methods = _switch(board, 1943, board.inputs[10])
    multi_ref, _ = _switch(multiple, 2879, multiple.inputs[-1])
    require(single_ref == multi_ref, "多个生成接口的入场接收函数不同")
    callback = _function(code, "object byte", _entry_callback)
    # The old CanCardBeBuffed reference documents this exact predicate at
    # 0/41 -> 730. Its shared numeric reference also gates spawned cards.
    gate = _function(code, "object out:bool", lambda f: f.steps.get(41, ())[:2] == ("unless", 730))
    old_check = _instruction(gate, 0, "on")[2]
    check = _instruction(board, 656, "on")[2]
    require(check[:3] == old_check[:3] and check[0] == "call"
            and _instruction(board, 697, "unless")[1:] == (1884, check[3][0])
            and _instruction(board, 2019, "jump")[1] == 734,
            "单次生成的潜伏检查路径不一致")
    forwarded = set()
    details = {}
    for name, fn in wrappers.items():
        pins = _pins(fn)
        out = pins.index(fn.outputs[0])
        tail = pins.index(fn.inputs[-1])
        require(tail == len(pins) - 1 and out < tail, "新增布尔应在原输出槽之后")
        if fn == multiple:
            pc = 2879
        else:
            pc, call = _one(((p, node) for p, node in calls(fn)
                             if node[1] == 0x45 and len(node[3]) == len(_pins(board))
                             and node[3][10] == ("var", pins[-1])), f"{name} 转发")
            forwarded.add(call[1:3])
        details[name] = dict(routine=fn.index, output_slot=out, added_bool_slot=tail, forward_pc=pc)
    require(len(forwarded) == 1, "单次生成转发至不同函数")
    hand = _function(code, HAND)
    require(not any(c[1:3] in forwarded or c[1:3] == single_ref for _, c in calls(hand)),
            "手牌生成接口出现了新的战场入口")
    return dict(wrappers=details, board_routine=board.index, forwarded_slot=10,
                enter_switch_pc=1943, methods=methods, likely_enter_routine=callback.index,
                own_hook_pc=440, observer_hook_pc=623, single_gate_pc=697,
                gate_hint="IsUnrevealedCovertCard", gate_hint_routine=gate.index,
                hand_routine=hand.index, hand_arity=len(_pins(hand)))


def _ownership(code):
    change = _function(code, "num num byte byte byte bool byte bool")
    candidate = _function(
        code, "object num",
        lambda f: any(len(c[3]) == 8 and _literal(c[3][5], False)
                      and c[3][1] == ("var", f.inputs[1]) for _, c in calls(f)))
    release = _function(code, "object num byte byte")
    take = _instruction(candidate, 41, "call")
    give_back = _instruction(release, 41, "call")
    require(take[1:3] == give_back[1:3] and len(take[3]) == len(give_back[3]) == 8
            and take[3][:5] == give_back[3][:5] and take[3][1] == ("var", candidate.inputs[1])
            and _literal(give_back[3][5], True) and _literal(take[3][5], False)
            and _literal(take[3][6], 0) and give_back[3][6] == ("var", release.inputs[2])
            and _literal(give_back[3][7], True) and _literal(take[3][7], True),
            "控制权取得与释放调用不能配对")
    require(_instruction(change, 116, "unless")[2] == ("var", change.inputs[5])
            and _instruction(change, 602, "unless")[1] == 2590
            and _instruction(change, 738, "unless")[1] == 2683
            and _instruction(change, 913, "unless")[1] == 928,
            "单位或容量条件与控制权转移路径不一致")
    single = _function(code, "object out:bool out:object",
                       lambda f: any("GetTargetedCard" in s for s in strings(f)))
    dual = _function(code, "object out:bool out:bool out:object out:object")
    require(any("GetTargetedCard" in s for s in strings(dual)), "缺少双目标获取旁证")
    writes = [e[1][1] for e in dual.steps.values() if e[0] == "set" and e[1][1] in dual.outputs]
    require(tuple(writes) == dual.outputs, "双目标输出顺序不一致")
    return dict(take_routine=candidate.index, release_routine=release.index,
                common_call_pc=41, release_flag_slot=5, change_routine=change.index,
                single_target=single.index, two_targets=dual.index,
                two_target_outputs=[dual.types[key] for key in dual.outputs])


def _damage(code):
    damage = _function(code, "object num num bool bool bool out:bool")
    apply = _function(code, "object object num bool bool bool",
                      lambda f: f.inputs[3:5] == (damage.inputs[3], damage.inputs[5]))
    read = _instruction(damage, 311, "on")
    compare = _instruction(damage, 352, "set")
    output = ("var", damage.outputs[0])
    require(_instruction(damage, 251, "call")[3][3:5] == [("var", key) for key in apply.inputs[3:5]]
            and read[1] == ("var", damage.inputs[0]) and read[2][0] == "call"
            and compare[2][0] == "call" and compare[2][3] == [read[2][3][0], ("const", 0)]
            and _literal(compare[2][3][1], 0)
            and _instruction(damage, 386, "set")[1:] == (output, compare[1]),
            "目标结算后判定链不完整")
    for pc in (410, 675):
        assignment = _instruction(damage, pc, "set")
        require(assignment[1] == output and _literal(assignment[2], False),
                "无效目标应写入 false")
    # The pinned KLink source documents oldDefense at PC62, and the boolean
    # passed to NotifyDamageCard at PC1431. Compare bindings across the calls.
    old = _instruction(apply, 21, "on")[2]
    after = _instruction(apply, 1304, "on")[2]
    cmp = _instruction(apply, 1345, "set")
    destroyed = _instruction(apply, 1379, "set")
    notify = _instruction(apply, 1431, "on")[2]
    require(read[2][:3] == old[:3] == after[:3] and compare[2][:3] == cmp[2][:3]
            and _literal(cmp[2][3][1], 0)
            and cmp[2][3] == [after[3][0], ("const", 0)] and destroyed[2] == cmp[1]
            and notify[3][3] == destroyed[1] and notify[3][5] == _instruction(apply, 62, "set")[1]
            and _instruction(apply, 62, "set")[2] == old[3][0], "伤害通知与返回值证据不一致")
    return dict(routine=damage.index, output_slot=6, comparison_pc=352, result_pc=386,
                apply_routine=apply.index, notify_pc=1431, invalid_target=False,
                interpretation="post-effect total defense <= 0")


def _can_return_without_write(fn, write_pcs):
    """Conservative control-flow reachability. No assumptions about predicates."""
    next_pc = dict(zip(fn.steps, list(fn.steps)[1:]))
    pending = [(0, ())]
    seen = set()
    while pending:
        pc, stack = pending.pop()
        if (pc, stack) in seen or pc in write_pcs:
            continue
        require(pc in fn.steps and len(stack) <= len(fn.steps) and len(seen) < 50_000,
                "控制流不完整，无法确认输出写入路径")
        seen.add((pc, stack))
        op, *args = fn.steps[pc]
        if op == "return":
            return True
        if op in ("jump", "unless"):
            pending.append((args[0], stack))
        if op == "push":
            stack = (*stack, args[0])
        if op in ("pop", "pop_unless"):
            require(stack, "控制流栈缺少返回地址")
            pending.append((stack[-1], stack[:-1]))
        if op not in ("jump", "pop"):
            require(op not in ("end", "dispatch") and pc in next_pc, "无法确认控制流终点")
            pending.append((next_pc[pc], stack))
    return False


def _changes(code):
    result = {}
    for name, label in CHANGES.items():
        fn = _function(code, "object num num byte bool out:bool",
                       lambda f: any(f"[{label}]" in s for s in strings(f)))
        out, = fn.outputs
        writes = []
        for pc, expr in fn.steps.items():
            if ("var", out) not in walk(expr):
                continue
            require(expr[:2] == ("set", ("var", out)) and expr[2][0] == "const"
                    and expr[2][1] is False, f"{name} 出参出现未知访问或赋值")
            writes.append(pc)
        require(writes and out[1] == 0, f"{name} 出参声明或写入未识别")
        # Existence of a path with no write does not imply a particular value,
        # even if every assignment visible in the function writes false.
        result[name] = dict(routine=fn.index, signature=_signature(fn).split(),
                            output_slot=_pins(fn).index(out), output_type=fn.types[out],
                            output_property=out[0], write_pcs=writes, literal_writes=[False],
                            structural_unassigned_return=_can_return_without_write(fn, writes),
                            return_value_verified=False)
    require(len({row["output_property"] for row in result.values()}) == 1,
            "属性修改函数输出标识不一致")
    return result


def inspect_helpers(manifest=inventory.STEAM):
    body, source = reviewed_export(manifest)
    code = decode(body)
    require(code and all(not fn.issue for fn in code.values()), "存在未解码共享函数")
    mapping = class_names(code)
    require(mapping, "共享库的内部函数索引表无法与函数子项核对")
    spawn, control, damage = _spawn(code), _ownership(code), _damage(code)
    links = {(caller, pc, target) for caller, pc, _, _, target in call_sites(code, mapping)
             if target is not None}
    required = [(control[k], control["common_call_pc"], control["change_routine"])
                for k in ("take_routine", "release_routine")]
    required.append((damage["routine"], 251, damage["apply_routine"]))
    required.extend((fn["routine"], fn["forward_pc"], spawn["board_routine"])
                    for name, fn in spawn["wrappers"].items() if name != "SpawnMultipleCardsOnBattlefield")
    require(all(edge in links for edge in required), "共用函数声明与实际调用目标不符")
    return dict(source=source,
                decoded_routines=len(code), status="inferred", live_verified=False,
                class_bindings=len(mapping), checked_edges=[list(e) for e in required],
                spawn=spawn, control=control, damage=damage, helpers=_changes(code))


def _corresponding_call(code, graph, rows, index, arity, added):
    """A call-site comparison, explicitly weaker than aligning the complete program."""
    reference = rows[index]
    if len(reference.get("args", ())) != arity:
        return None
    matches = []
    for fn in code.values():
        if fn.issue or fn.graph != graph or fn.wrapper:
            continue
        statements = [(pc, expr) for pc, expr in fn.steps.items() if expr[0] != "dispatch"]
        if len(statements) != len(rows):
            continue
        pc, expr = statements[index]
        if expr[0] not in ("on", "safe_on") or expr[2][0] != "call":
            continue
        args = expr[2][3]
        if len(args) != arity + int(added):
            continue
        # Compare the legacy prefix only to constrain the symbol hypothesis.
        # The new argument is recorded from this actual site, never defaulted.
        prefix = (*expr[:2], (*expr[2][:3], args[:arity]))
        try:
            alignment._match_value(fn.index, prefix, reference, alignment.Symbols())
        except (KeyError, ValueError, TypeError, IndexError):
            continue
        flag = None
        if added:
            flag = (str(args[-1][1]).lower() if args[-1][0] == "const" and type(args[-1][1]) is bool
                    else "nonliteral")
        matches.append((fn.index, pc, flag))
    return matches[0] if len(matches) == 1 else None


def summarize_calls(manifest=inventory.STEAM, home=alignment.HOME):
    """Bounded offline diagnostic. Counts do not represent executable coverage."""
    evidence = inspect_helpers(manifest)
    refs, digest = alignment.load_index(home)
    data = inventory.scan(manifest)
    require(data["source"]["steam_build"] == BUILD, "检测时版本变化")
    cards = {row["id"]: row for row in data["cards"]}
    arities = {k: item["added_bool_slot"] for k, item in evidence["spawn"]["wrappers"].items()}
    arities.update(SpawnCardInHandBySide=evidence["spawn"]["hand_arity"],
                   TakeControlOfEnemyUnit=2, DamageCard=7, GetTargetedCard=3)
    arities.update({k: len(item["signature"]) for k, item in evidence["helpers"].items()})
    old_count, used, affected = Counter(), defaultdict(list), set()
    for name, ref in refs.items():
        groups = [(True, ref.get("steps", []))]
        groups.extend((False, rows) for rows in ref.get("locals", {}).values())
        program = None
        for graph, rows in groups:
            for i, row in enumerate(rows):
                label = row.get("fn")
                if label not in arities:
                    continue
                old_count[label] += 1
                item = cards.get(name)
                if not item or item["status"] != "matched":
                    continue
                if program is None:
                    program = decode(inventory.read_record(item, manifest))
                match = _corresponding_call(program, graph, rows, i, arities[label], label in SPAWN)
                if match is None:
                    continue
                routine, pc, flag = match
                used[label].append((name, routine, pc, flag))
                if label in SPAWN:
                    affected.add(name)
    counts = {}
    for label in arities:
        sites = used[label]
        names = {s[0] for s in sites}
        counts[label] = dict(reference_sites=old_count[label], matched_sites=len(sites),
                             cards=len(names), official_cards=sum(bool(cards[k].get("official_id")) for k in names))
        if label in SPAWN:
            counts[label]["trailing_values"] = dict(Counter(s[-1] for s in sites))
            examples = {}
            for name, routine, pc, flag in sites:
                examples.setdefault(flag, dict(card=name, routine=routine, pc=pc))
            counts[label]["examples"] = examples
    return dict(evidence, reference_sha256=digest, call_sites=counts, spawn_cards=len(affected),
                spawn_official_cards=sum(bool(cards[k].get("official_id")) for k in affected),
                scope="matched statement ordinal and old argument prefix only, not whole-card execution")


if __name__ == "__main__":
    print(json.dumps(summarize_calls(), ensure_ascii=False, indent=2))
