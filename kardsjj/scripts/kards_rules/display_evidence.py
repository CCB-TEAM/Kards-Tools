"""Isolated numeric label projection. A presentation-only change never counts as an effect."""
import re

from . import helper_evidence as he
from .bytecode import class_names, decode, require, walk
from .field_evidence import call_sites
from .storage import digest


NAME = "AddNumberToText"
SIGNATURE = "num string_like byte out:num"
BODY = "997d5f22e3639c988555143eb934289a19d1453a83f0ef32adf1f86cd98be789"
MODES = ("display0", "display1", "display0")


def declaration(code):
    fn = he._function(code, SIGNATURE, lambda f: any("{1}" in marker for marker in he.strings(f)))
    require(not fn.issue and digest(list(fn.steps.items())) == BODY, "显示数值的指令已变化")
    ident, value, style, out = [("var", key) for key in he._pins(fn)]
    require(not any(out == z for e in fn.steps.values() for z in walk(e)), "原函数已读取或写入输出")
    steps = fn.steps
    targets = {(i, pc): t for i, pc, _, _, t in call_sites(code, class_names(code)) if t is not None}
    card = steps[966][3][1]
    require(targets[fn.index, 966] == 118 and he._signature(code[118]) == "num out:object"
            and steps[966][3][0] == ident and steps[998][3][0][1] == card
            and steps[1391][1] == ("on", card, ("member", 1757)), "显示数值未写到同一实例")
    require(steps[228][2] == style and steps[736][2][1] == steps[228][1] and
            [(k[1], v) for k, _, v in steps[736][2][2]] == [(0, value), (1, steps[604][1]), (2, steps[503][1])]
            and steps[59][2] == steps[334][2] == value and steps[575][2][3] == [value]
            and steps[1391][2][1] == steps[658][1] and steps[658][2] == steps[575][1]
            and steps[1391][2][2][0][2] == steps[1305][1] and steps[1391][2][2][1][2] == steps[998][3][1],
            "数值格式、原标签或样式选择变化")
    # The branch calling an external observer has unknown semantics. Keep
    # this evidence restricted to the branch jumping directly to return.
    require(targets[fn.index, 1484] == 183 and he._signature(code[183]) == "out:bool"
            and steps[1507] == ("unless", 1630, steps[1484][3][0]) and steps[1630][0] == "return",
            "显示通知的分支不明确")
    return dict(routine=fn.index, signature=SIGNATURE.split(), output_slot=3, output_type="num",
                write=1391, read_target=118, member=1757, writes_result=False, styles=[0, 1, 2],
                branch=1507, observer_gate=183, assumed_false=True, excluded_call=1558,
                display_only=True, execution_verified=False, body_sha256=BODY)


def inspect(manifest):
    body, source = he.reviewed_export(manifest)
    return dict(source=source, declaration=declaration(decode(body)))


def verify(row, expected, positive, *, owners=(31,)):
    """Recompute the numeric suffix independently using a symbolic original label."""
    events = [e for e in row.get("evidence", []) if e.get("fn") == NAME]
    if not events or len(events) != expected:
        return False
    history = {}
    for ev in events:
        who, number, style = ev.get("target"), ev.get("input"), ev.get("style")
        if (type(who) is not int or who not in owners or ev.get("source") != who
                or type(number) is not str or not re.fullmatch(r"(?:-?[0-9]{1,10})?", number)
                or type(style) is not int or style not in (0, 1, 2) or ev.get("observer") is not False
                or ev.get("written") is not True or ev.get("originalNull") is not True
                or type(ev.get("forced")) is not int or ev["forced"] != int(positive)):
            return False
        formatted = (number, f"<green>{number}</>", f"<red>{number}</>")[style]
        suffix = f" ({formatted})" if number else ""
        if ev.get("before") != history.get(who, "") or ev.get("suffix") != suffix or ev.get("readback") != suffix:
            return False
        history[who] = suffix
    return True
