"""Typed custom integer arrays. Verify the setter and the appender separately."""
from . import helper_evidence as he, more_helpers
from .bytecode import decode, require


KINDS = {"JSON_SetIntArray": False, "JSON_AddToIntArray": True}


def _call(expr, arguments, label):
    require(expr[0] == "call" and expr[3] == arguments, f"{label} 的参数流不符")
    return expr[1:3]


def _step(fn, pc):
    return he._instruction(fn, pc, "set")


def _field_write(fn, scalar, array, pc, encode, assign):
    owner, key, _ = [("var", x) for x in fn.inputs]
    field = ("on", owner, ("member", scalar["card_member"]))
    boxed = _step(fn, pc)
    pack = _call(boxed[2], [array], "数组封装")
    store = _step(fn, encode)
    require(_call(store[2], [field, key, boxed[1]], "字段写入") == (0x68, scalar["write_reference"])
            and _step(fn, assign)[1:] == (field, store[1]), "未回写对应卡牌的私有字段")
    return pack


def _set(code, scalar):
    candidates = [f for f in code.values() if he._signature(f) == "object string_like list out:bool"]
    # All three setters iterate an input list, but only one converts integers.
    require(len(candidates) == 3, "数组字段类型族发生变化")
    fn = he._one((f for f in candidates if f.steps.get(253, (None,))[0] == "set"
                  and f.steps[253][2][:3] == ("call", 0x68, scalar["conversion_reference"])),
                 "整数数组赋值")
    require(tuple(fn.steps) == (0, 5, 28, 51, 110, 148, 162, 189, 194, 253, 290, 358, 359,
                                396, 473, 522, 533, 538, 580, 607, 612, 614), "数组循环控制流改变")
    source = ("var", fn.inputs[2])
    start, temp = _step(fn, 5), _step(fn, 28)
    length, compare = _step(fn, 51), _step(fn, 110)
    at = he._instruction(fn, 194, "on")
    item = at[2][3][-1]
    convert, add, inc = _step(fn, 253), _step(fn, 290), _step(fn, 538)
    array = add[2][2][3][0]
    require(fn.steps[0] == ("push", 612) and he._literal(start[2], 0) and he._literal(temp[2], 0)
            and fn.steps[148] == ("unless", 359, compare[1])
            and fn.steps[162] == ("set", temp[1], start[1]) and fn.steps[189] == ("push", 538)
            and fn.steps[358] == ("pop",) and fn.steps[533] == ("jump", 612)
            and fn.steps[580] == ("set", start[1], inc[1]) and fn.steps[607] == ("jump", 51),
            "数组遍历或终止条件不同")
    require(at[1] == length[2][1] == add[2][1] and at[1][0] == "object"
            and item[0] == "var" and fn.types.get(item[1]) == "num"
            and fn.types.get(array[1]) == "list" and array != source, "数组作用域或元素类型不同")
    _call(length[2][2], [source], "数组长度")
    _call(compare[2], [start[1], length[1]], "循环条件")
    _call(inc[2], [start[1], ("const", 1)], "循环步长")
    _call(at[2], [source, temp[1], item], "按下标取值")
    _call(convert[2], [item], "元素类型转换")
    append = _call(add[2][2], [array, convert[1]], "写入元素")
    pack = _field_write(fn, scalar, array, 359, 396, 473)
    result = more_helpers._write(fn, 522, False)
    return dict(result, assignment_pc=473, mode="replace"), append, pack


def _append(code, scalar, append, pack):
    fn = he._function(code, "object string_like num out:bool",
                      lambda f: tuple(f.steps) == (0, 62, 76, 144, 181, 208, 245, 313, 350,
                                                   427, 476, 487, 489))
    owner, key, number = [("var", x) for x in fn.inputs]
    field = ("on", owner, ("member", scalar["card_member"]))
    test, read, decode_array = (_step(fn, pc) for pc in (0, 76, 144))
    _call(test[2], [field, key, ("const", 5)], "旧值类型判断")
    _call(read[2], [field, key], "旧值读取")
    _call(decode_array[2], [read[1]], "旧数组解包")
    assign, convert, add = (_step(fn, pc) for pc in (181, 208, 245))
    require(fn.steps[62] == ("unless", 208, test[1]) and assign[2] == decode_array[1]
            and assign[1][0] == "var" and fn.types.get(assign[1][1]) == "list"
            and _call(convert[2], [number], "整数编码") == (0x68, scalar["conversion_reference"])
            and _call(add[2][2], [assign[1], convert[1]], "向原数组追加") == append
            and _field_write(fn, scalar, assign[1], 313, 350, 427) == pack, "数组追加的类型或顺序不符")
    return dict(more_helpers._write(fn, 476, True), assignment_pc=427, mode="append")


def helpers(code):
    require(code and all(not fn.issue for fn in code.values()), "共享函数有未解析段")
    scalar = more_helpers._writer(code, "num", 3)
    setter, add, box = _set(code, scalar)
    appender = _append(code, scalar, add, box)
    return {"JSON_SetIntArray": setter, "JSON_AddToIntArray": appender}


def inspect(manifest):
    body, source = he.reviewed_export(manifest)
    return dict(source=source, helpers=helpers(decode(body)))


def verify_write(sample):
    name = sample.get("fn")
    if name not in KINDS or sample.get("returned") is not KINDS[name]:
        return False
    prior, given, result = (sample.get(k) for k in ("before", "input", "value"))
    def numbers(seq):
        return type(seq) is list and all(type(x) is int and -(2**31) <= x < 2**31 for x in seq)
    return (numbers(prior) and numbers(given) and numbers(result) and sample.get("originalNull") is True
            and isinstance(sample.get("key"), str) and bool(sample["key"])
            and (result == prior + given and len(given) == 1 if KINDS[name] else result == given))


def verify_outputs(row, evidence):
    """Verify the actual caller write, separately from the object side effect."""
    receipts = [w for w in evidence if w.get("fn") in KINDS]
    outputs = [out for out in row.get("outputs", []) if out.get("fn") in KINDS]
    if len(receipts) != len(outputs):
        return False
    for output, proof in zip(outputs, receipts):
        slots = output.get("expectedSlots", [])
        if (output["fn"] != proof["fn"] or len(slots) != 1 or not slots[0] or output.get("warning")
                or output.get("write") != f"{slots[0]} = {KINDS[output['fn']]}"):
            return False
    return True
