"""Typed operation projections and a separate, explicitly synthetic traversal harness."""
from dataclasses import dataclass

from .. import class_fields, novel_candidates, symbol_evidence
from ..bytecode import require
from .elements import VARIABLE_TYPES


LIBRARY = "/Script/Engine.Default__KismetArrayLibrary"


def _alias(pin):
    if pin[0] == "var":
        return "__local_%s_%s" % pin[1]
    return "__member_%s_%s" % class_fields._member_key(pin)


def _operand(pin, kind=None):
    if pin[0] == "const":
        require(type(pin[1]) is int and pin[1] in (0, 1), "invalid_integer")
        return {"int": pin[1]}
    require(pin[0] in ("member", "var"), "unbound_operand")
    value = dict(var=_alias(pin), scope="local" if pin[0] == "var" else "instance")
    if kind:
        value["element_type"] = kind
    return value


@dataclass
class Projection:
    cursor: object
    kind: str
    rows: dict
    body: str
    body_issue: str

    def report(self):
        c = self.cursor
        return dict(owner=c.owner, length_pc=c.length, read_pc=c.read, branch_pc=c.branch,
                    element_type=self.kind, input_scope=c.array[0], break_guard=bool(c.break_pin),
                    body=self.body, body_issue=self.body_issue, source_sites=sorted(self.rows),
                    source_projection_sha256=novel_candidates._digest(list(self.rows.values())),
                    input_binding="external", producer_verified=False, consumer_verified=False,
                    whole_entry=False, whole_card=False, grade="yellow", execution_verified=False)

    def trial_program(self):
        """Copy only declared operations, and close omitted code with instrumented control edges."""
        c = self.cursor
        order = [c.start, c.seed_index]
        head = len(order)
        if c.break_pin:
            order.append(c.invert)
        order += [c.length, c.less]
        if c.break_pin:
            order.append(c.conjunction)
        order += [c.branch, c.index, c.push, c.read]
        if self.body:
            order.append(c.append)
        order += ["resume", c.increment, c.copy, "repeat", "exit"]
        # Source addresses are never inferred from a list's sort order.
        require(len(set(order)) == len(order), "cursor_role_collision")
        program = []
        for pc, addr in enumerate(order):
            if addr == "resume":
                row = dict(op="popFlow")
            elif addr == "repeat":
                row = dict(op="jump", to=head)
            elif addr == "exit":
                row = dict(op="return")
            elif addr == c.branch:
                # A false branch leaves the selected fragment, regardless of
                # the caller's original continuation stack.
                row = dict(op="jumpIfNot", to=order.index("exit"), cond=self.rows[addr]["cond"])
            elif addr == c.push:
                row = dict(op="pushFlow", to=order.index(c.increment))
            else:
                row = self.rows[addr]
            program.append(dict(row, i=pc, bo=pc))
        return dict(steps=program, entrypoints={"CursorProbe": 0}), dict(
            source=_alias(c.array), item=_alias(c.item), index=_alias(c.iterator),
            stop=_alias(c.break_pin) if c.break_pin else None,
            output=_alias(c.output) if self.body else None,
            item_pc=order.index(c.read) + 1, condition_pc=order.index(c.branch))


def _append(cursor, kind, rows, fn, options):
    c = cursor
    raw = fn.steps[c.append]
    call = raw[2][2]
    option = options.get(call[1:3])
    require(option and option["name"] == "Array_Add" and option["status"] == "unique"
            and option["exact_support"] >= 2, "ambiguous_append")
    target = _operand(c.output, c.output_kind)
    item = _operand(c.item)
    if c.field:
        require(kind == "Object" and c.output_kind == "Int", "invalid_id_conversion")
        item = dict(var="cardID", scope="instance", ctx=item)
    else:
        require(c.output_kind == kind, "incompatible_append")
    require(raw[1] not in (c.item, c.iterator, fn.steps[c.start][1], fn.steps[c.increment][1]),
            "aliased_append_output")
    expr = dict(call="Array_Add", args=[target, item], ctx=dict(obj=LIBRARY))
    rows[c.append] = dict(bo=c.append, i=c.append, op="set", dst=_alias(raw[1]), dst_scope="local", src=expr)
    return "append_card_id" if c.field else "append_item"


def project(fn, cursor, declarations, model, options):
    c = cursor
    kind = c.element(model, declarations)
    require(kind in ("Object", "Int") and fn.types.get(c.item[1]) == VARIABLE_TYPES[kind],
            "unconfirmed_element")
    code, rows = fn.steps, {}
    def put(pc, **data):
        require(pc not in rows, "cursor_role_collision")
        rows[pc] = dict(i=pc, bo=pc, **data)

    def assign(pc, src):
        put(pc, op="set", dst=_alias(code[pc][1]), dst_scope="local", src=src)

    def check(call, label):
        option = options.get(call[1:3])
        require(option and label in option["candidates"] and option["status"] != "conflict",
                "no_evidence_" + label)

    for pc in (c.start, c.seed_index, c.index, c.copy):
        assign(pc, _operand(code[pc][2]))
    for pc, name in ((c.increment, "Add_IntInt"), (c.less, "Less_IntInt"),
                     (c.invert, "Not_PreBool"), (c.conjunction, "BooleanAND")):
        if pc is not None:
            call = code[pc][2]
            check(call, name)
            assign(pc, dict(math=name, args=[_operand(x) for x in call[3]]))
    check(code[c.length][2][2], "Array_Length")
    check(code[c.read][2], "Array_Get")
    array = _operand(c.array, kind)
    assign(c.length, dict(call="Array_Length", args=[array], ctx=dict(obj=LIBRARY)))
    cond = code[c.branch]
    if cond[0] == "unless":
        put(c.branch, op="jumpIfNot", cond=_operand(cond[-1]), to=cond[1])
    else:
        put(c.branch, op="popFlowIfNot", cond=_operand(cond[-1]))
    put(c.push, op="pushFlow", to=c.increment)
    put(c.read, op="call", fn="Array_Get", args=[array, _operand(c.iterator), _operand(c.item)],
        outs=[dict(param=2, slot=_alias(c.item))], recv=dict(obj=LIBRARY))
    body, issue = "", "unresolved_body"
    if c.append is not None:
        try:
            body = _append(c, kind, rows, fn, options)
        except ValueError as exc:
            issue = str(exc)
        else:
            issue = ""
    return Projection(c, kind, rows, body, issue)


def options_for(export, model):
    return {(v["opcode"], v["reference"]): v for v in symbol_evidence._rows(export.calls, model)}
