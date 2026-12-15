"""Confirm call-site outputs from complete, typed shared declarations.

A KLink statement may omit a write or rely on an implicit ID conversion.
Resolve a slot only when the complete local declaration, argument count,
receiver and caller's destination type agree. No extra argument is invented.
"""
from . import helper_evidence as he
from .bytecode import calls, decode, require, strings, walk, class_names
from .field_evidence import call_sites


DRAW = "DrawCardsFromDeckBySide"
BOARD = "SpawnCardOnBattlefield"
HAND = "SpawnCardInHandBySide"
DECK = "SpawnCardInDeckBySide"
MOVE = "ForceCardChangeLocation"
SIGNATURES = {DRAW: "num byte num bool bool out:list num",
              DECK: "byte name num num byte bool bool bool bool bool out:list",
              HAND: he.HAND, BOARD: he.SPAWN[BOARD],
              MOVE: "num num byte num out:bool out:byte out:num"}


def _evidence(fn):
    sig = he._signature(fn).split()
    slots, types, addresses, early = [], [], [], []
    for i, key in enumerate(he._pins(fn)):
        if key not in fn.outputs:
            continue
        var = ("var", key)
        writes = []
        for pc, expr in fn.steps.items():
            nodes = sum(t == var for t in walk(expr))
            if not nodes:
                continue
            require(nodes == 1 and expr[:2] == ("set", var), "共享声明的返回槽不是独立赋值")
            writes.append(pc)
        require(writes and sig[i] == "out:" + fn.types[key], "共享声明与写入类型不符")
        slots.append(i)
        types.append(fn.types[key])
        addresses.append(writes)
        early.append(he._can_return_without_write(fn, writes))
    return dict(routine=fn.index, signature=sig, slots=slots, types=types, writes=addresses, may_skip=early)


def declarations(code):
    mapping = class_names(code)
    require(mapping and all(not f.issue for f in code.values()), "共用函数声明或指令不完整")
    fs = {label: he._function(code, signature) for label, signature in SIGNATURES.items()}
    groups = {label: _evidence(fn) for label, fn in fs.items()}
    # Require the independent references inside the reviewed library, not
    # the order in which KLink serialized the calls.
    links = {(caller, pc): target for caller, pc, _, _, target in call_sites(code, mapping) if target is not None}
    draw = fs[DRAW]
    single = links.get((draw.index, 114))
    require(single is not None and groups[DRAW]["writes"] == [[430, 539]]
            and draw.steps[430][2][0] == "array" and draw.steps[430][2][-1] == []
            and draw.steps[539][2] == draw.steps[228][2][2][3][0]
            and draw.steps[228][2][2][3][1] == draw.steps[114][3][-1], "抽牌列表累积与空列表分支不符")
    move = fs[MOVE]
    require("cantMove" in strings(move) and groups[MOVE]["may_skip"] == [False] * 3
            and he._literal(move.steps[634][2], True)
            and all(he._literal(move.steps[pc][2], False) for pc in (159, 218, 503)),
            "移动成功与拒绝路径的三个输出未核实")
    board, hand, deck = (fs[k] for k in (BOARD, HAND, DECK))
    require(links[hand.index, 333] == links[deck.index, 371] and
            he._literal(hand.steps[333][3][5], True) and he._literal(deck.steps[371][3][5], False)
            and hand.steps[549][2] == hand.steps[333][3][-1]
            and deck.steps[829][2][2][3] == [deck.steps[1178][2], deck.steps[371][3][-1]]
            and board.steps[415][2] == board.steps[297][3][-1] and he._literal(board.steps[447][2], 0),
            "生成的编号来源、列表或返回位置未核实")
    return groups


def inspect(manifest):
    body, source = he.reviewed_export(manifest)
    return dict(source=source, methods=declarations(decode(body)))


def apply(program, routines, names, contracts):
    """Repair real lists/multiple returns and record the two ID adapters.

    The hand API returns an engine object and binds the ID through an implicit
    KLink path. The battlefield adapter must run before the trailing flag.
    Their ABI is audited here and concretely handled in the isolated drivers.
    """
    changes = []
    for fn in routines.values():
        if fn.wrapper or fn.index in names.detached:
            continue
        block = program["steps"] if fn.graph else program.get("locals", {}).get(names.functions.get(fn.index), [])
        steps = {s["bo"]: s for s in block}
        for pc, call in calls(fn):
            name = names.name(call)
            if name not in contracts:
                continue
            step = steps.get(pc)
            if not step or step.get("op") != "call" or step.get("fn") != name:
                continue
            decl = contracts[name]
            require(decl["signature"] == SIGNATURES[name].split()
                    and decl["slots"] == [i for i, p in enumerate(decl["signature"]) if p.startswith("out:")]
                    and decl["types"] == [decl["signature"][i][4:] for i in decl["slots"]],
                    "输出位置与共享声明不符")
            if [o["param"] for o in step.get("outs", [])] == decl["slots"]:
                continue
            raw = fn.steps[pc]
            require(raw[0] in ("on", "safe_on") and raw[2] is call and call[1] == 0x45
                    and step.get("recv") == {"var": "cardFunction", "scope": "instance"}
                    and len(call[3]) == len(step["args"]) == len(decl["signature"]),
                    "共享函数接收对象或参数数量不同")
            outputs = []
            for slot, kind in zip(decl["slots"], decl["types"], strict=True):
                pin, var = call[3][slot], step["args"][slot]
                require(pin[0] == "var" and pin[1] not in fn.inputs and fn.types.get(pin[1]) == kind
                        and var.get("scope") == "local" and var.get("var")
                        and names.locals.get((fn.index, pin[1])) == var["var"],
                        "本地输出变量的所属范围或类型不符")
                outputs.append(dict(param=slot, slot=var["var"]))
            old = [x["param"] for x in step.get("outs", [])]
            require(not old or name == MOVE and old == [2, 3, 4, 5, 6], "未核实的旧输出声明变化")
            strategy = {HAND: "implicit_id", BOARD: "isolated_spawn"}.get(name, "declared")
            if strategy == "declared":
                step["outs"] = outputs
            changes.append(dict(routine=fn.index, pc=pc, method=name, target=decl["routine"],
                                previous=old, current=decl["slots"], types=decl["types"],
                                handling=strategy, may_skip=any(decl["may_skip"])))
    if changes:
        names.reasons.append(f"已按当前共享声明核对 {len(changes)} 处旧输出标注差异，结果仍以实际离线执行为限")
    return changes
