"""Static evidence for hand selection and scalar JSON outputs.

The reviewed record exposes argument types and literal writes. Symbol labels
remain hypotheses supported by the separate, exact-ID caller comparisons.
"""
from collections import Counter
import json

from . import alignment, helper_evidence as he, inventory
from .bytecode import decode, require, walk


IR_DIGEST = "95b223d680cfd073d752e70ba12dc3edf931a0b7c4b7ba986bbdb73b6c060bbb"
HAND = "selectTargetFromHand"
SCALARS = {"JSON_SetInt": "num", "JSON_SetBool": "bool"}


def _write(fn, pc, value):
    """A straight-line literal output is evidence for normal completion only."""
    out, = fn.outputs
    target = ("var", out)
    occurrences = [addr for addr, node in fn.steps.items() if target in walk(node)]
    assignment = he._instruction(fn, pc, "set")
    require(occurrences == [pc] and assignment[1] == target and he._literal(assignment[2], value),
            "输出槽非唯一常量写入")
    instructions = list(fn.steps.values())
    require(instructions[-2:] == [("return", ("const", None)), ("end",)]
            and not he._can_return_without_write(fn, [pc]), "存在未写入的返回路径")
    return dict(routine=fn.index, signature=he._signature(fn).split(),
                output_slot=he._pins(fn).index(out), output_type=fn.types[out],
                output_property=out[0], write_pcs=[pc], literal_writes=[value],
                structural_unassigned_return=False, return_value_verified=False)


def _hand(code):
    hand = he._function(code, "num out:num")
    draw = he._function(code, "num bool bool out:num")
    require(tuple(hand.steps) == (0, 45, 68, 70), "选牌转发流程已变化")
    call = he._instruction(hand, 0, "on")
    require(call[1][0] == "member" and call[2][:2] == ("call", 0x45)
            and call[2][3] == [("var", hand.inputs[0])], "选牌参数不是单一编号")
    targets = set()
    for pc in (1361, 2846, 3425):
        other = he._instruction(draw, pc, "on")
        require(other[1] == call[1] and other[2][:2] == call[2][:2] and len(other[2][3]) == 4
                and other[2][3][0] == ("var", draw.inputs[0]), "可选抽牌与手牌选择接收对象不一致")
        targets.add(other[2][2])
    require(len(targets) == 1 and call[2][2] not in targets, "手牌来源和抽牌来源未分离")
    return dict(_write(hand, 45, 0), forward_pc=0, receiver=call[1][1],
                forward_reference=call[2][2], draw_comparison_routine=draw.index,
                selection_result="not_in_output_slot")


def _writer(code, category, tag):
    signature = f"object string_like {category} out:bool"
    writer = he._function(code, signature, lambda fn: tuple(fn.steps) == (0, 37, 114, 163, 174, 176))
    card, key, value = [("var", key) for key in writer.inputs]
    convert = he._instruction(writer, 0, "set")
    encode = he._instruction(writer, 37, "set")
    assign = he._instruction(writer, 114, "set")
    require(convert[2][:2] == ("call", 0x68) and convert[2][3] == [value]
            and encode[2][:2] == ("call", 0x68) and encode[2][3] == [assign[1], key, convert[1]]
            and assign[1][:2] == ("on", card) and assign[1][2][0] == "member"
            and assign[2] == encode[1], "标量转换、键或写回对象不一致")
    # The matching Get* reads the same member and key and explicitly tests a
    # type discriminator. Array and scalar setters have different flows.
    getter = he._function(code, f"object string_like out:{category} out:bool")
    check = he._instruction(getter, 0, "set")
    lookup = he._instruction(getter, 76, "set")
    require(he._pins(writer) == he._pins(getter) and check[2][:2] == ("call", 0x68)
            and check[2][3][:2] == [assign[1], key] and he._literal(check[2][3][2], tag)
            and he._instruction(getter, 62, "unless")[2] == check[1]
            and lookup[2][:2] == ("call", 0x68) and lookup[2][3] == [assign[1], key],
            "同类型读取函数不能佐证写回位置")
    others = [fn for fn in code.values() if he._signature(fn) == signature and fn.index != writer.index]
    require(len(others) == 2 and all(len(fn.steps) > len(writer.steps) for fn in others),
            "无法排除同签名的其他写入函数")
    return dict(_write(writer, 163, True), conversion_reference=convert[2][2], write_reference=encode[2][2],
                card_member=assign[1][2][1], assignment_pc=114, comparison_getter=getter.index,
                discriminator=tag, other_same_signature=[fn.index for fn in others])


def _helpers(code):
    require(code and all(not fn.issue for fn in code.values()), "共享函数未完整解析")
    boolean = _writer(code, "bool", 4)
    integer = _writer(code, "num", 3)
    string = _writer(code, "string_like", 2)
    family = (boolean, integer, string)
    require(len({row["conversion_reference"] for row in family}) == 3, "多个标量类型共享了同一转换")
    for key in ("card_member", "write_reference", "output_property"):
        require(len({row[key] for row in family}) == 1, f"标量写入函数的 {key} 不同")
    return {HAND: _hand(code), "JSON_SetBool": boolean, "JSON_SetInt": integer}


def _callers(manifest, home, helpers):
    references, digest = alignment.load_index(home)
    require(digest == IR_DIGEST, "旧符号参考发生变化，需重新核对调用点")
    data = inventory.scan(manifest)
    require(data["source"]["steam_build"] == he.BUILD, "核对期间构建变化")
    cards = {row["id"]: row for row in data["cards"] if row["status"] == "matched"}
    results = {label: Counter() for label in helpers}
    for key, ref in references.items():
        groups = [(True, ref.get("steps", []))] + [(False, rows) for rows in ref.get("locals", {}).values()]
        code = aligned = None
        for graph, rows in groups:
            for index, row in enumerate(rows):
                label = row.get("fn")
                if label not in helpers:
                    continue
                report = results[label]
                report["reference_sites"] += 1
                if key not in cards:
                    continue
                if code is None:
                    code = decode(inventory.read_record(cards[key], manifest))
                    try:
                        aligned = alignment.align(code, ref)
                    except ValueError:
                        aligned = None
                declaration = helpers[label]
                result = he._corresponding_call(code, graph, rows, index, len(declaration["signature"]), False)
                if result is None:
                    continue
                routine, pc, _ = result
                fn = code[routine]
                node = fn.steps[pc][2]
                output = declaration["output_slot"]
                argument = node[3][output]
                report["matched_sites"] += 1
                report["same_pc"] += pc == row["bo"]
                if ([s["param"] for s in row.get("outs", [])] != [output]
                        or argument[0] != "var" or fn.types.get(argument[1]) != declaration["output_type"]):
                    report["output_mismatch"] += 1
                    continue
                report["typed_outputs"] += 1
                uses = sum(part == argument for expr in fn.steps.values() for part in walk(expr))
                report["single_use_in_caller"] += uses == 1
                if aligned and aligned.name(node) == label:
                    report["full_record_sites"] += 1
                    if label == HAND:
                        report["card_id_inputs"] += aligned.members.get(node[3][0][1:]) == "cardID"
                        report["hand_selected_callbacks"] += "OnHandTargetSelected" in aligned.entries
                        report["hand_target_filters"] += "IsValidHandTarget" in aligned.functions.values()
    return {key: dict(value) for key, value in results.items()}


def inspect_more_helpers(manifest=inventory.STEAM, home=alignment.HOME, *, check_callers=False):
    body, source = he.reviewed_export(manifest)
    helpers = _helpers(decode(body))
    result = dict(source=dict(steam_build=source["steam_build"], sha256=source["sha256"]), helpers=helpers,
                  status="inferred", live_verified=False)
    if check_callers:
        result.update(reference_sha256=IR_DIGEST, call_sites=_callers(manifest, home, helpers))
    return result


if __name__ == "__main__":
    print(json.dumps(inspect_more_helpers(check_callers=True), ensure_ascii=False, indent=2))
