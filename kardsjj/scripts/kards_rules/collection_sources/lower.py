"""Join typed array providers to their readers. Ambiguous providers require both alternatives."""
from dataclasses import dataclass
import re

from .. import class_fields, compiler, flow, novel_candidates, symbol_evidence
from ..bytecode import require
from ..entry_collections import drawing, project, structure
from . import contracts


@dataclass
class Plan:
    mode: str
    query: str
    actor: str
    definition: dict
    program: dict
    pins: dict
    source_sites: list
    event: dict | None = None

    def report(self):
        return dict(mode=self.mode, name=self.query, source_sites=self.source_sites,
                    program_sha256=novel_candidates._digest(self.program),
                    closed_path=next(iter(self.event["entrypoints"])) if self.event else None,
                    trigger_verified=False, whole_card=False, execution_verified=False, trial=dict(status="not_run"))


def _native(export, node, label):
    prop = structure.member(export, node)
    require(prop["scope"] == "inherited" and prop["name"] == label, "unknown_member")
    return dict(var=label, scope="instance")


def _shared(export, node, name, args, outputs):
    require(node[0] == "on" and node[2][:2] == ("call", symbol_evidence.DYNAMIC)
            and len(node[2][3]) == len(args), "bad_receiver")
    receiver = _native(export, node[1], "cardFunction")
    return dict(op="call", recv=receiver, fn=name, args=args,
                outs=[dict(param=i, slot=args[i]["var"]) for i in outputs])


def _constant_false(node):
    require(node[0] == "const" and node[1] is False, "unsupported_switch")
    return {"bool": False}


def _produce(export, fn, c, d, name):
    node = fn.steps[d["writer_pc"]]
    args = node[2][3]
    require(args[d["output_index"]] == c.array and d["candidates"].get(name) == [contracts.ROUTINES[name]],
            "source_disagreement")
    array = project._operand(c.array, d["array_kind"])
    pins = dict(source=array["var"], target=None, found=None, field=None, consumer=None, output=None)
    outs = [d["output_index"]]
    if name == contracts.ALL:
        actual = [array]
    elif name == contracts.NEIGHBORS:
        subject = args[0]
        if subject[0] == "member":
            prop = structure.member(export, subject)
            require(prop["scope"] == "class" and prop["kind"] == "object", "unknown_adjacent_owner")
        else:
            require(class_fields._local(fn, subject, "object"), "unconfirmed_target")
        target = project._operand(subject)
        pins["target"] = target["var"]
        actual = [target, _constant_false(args[1]), array]
    elif name == contracts.READ:
        require(args[0] == ("self",) and args[1][0] == "const" and isinstance(args[1][1], str)
                and re.fullmatch(r"[A-Za-z0-9_]{1,64}", args[1][1]) and class_fields._local(fn, args[3], "bool"),
                "unknown_storage")
        flag = project._operand(args[3])
        actual = [dict(self=True), dict(str=args[1][1]), array, flag]
        pins.update(found=flag["var"], field=args[1][1])
        outs.append(3)
    elif name in contracts.SIDE:
        require(class_fields._local(fn, args[0], "byte"), "unknown_side")
        actual = [project._operand(args[0]), _constant_false(args[1]), _constant_false(args[2]), array]
    else:
        raise ValueError("unsupported_provider")
    return _shared(export, node, name, actual, outs), pins


def _next_call(export, fn, c, name, solution):
    pcs = list(fn.steps)
    pos = pcs.index(c.read) + 1
    pc = pcs[pos]
    node = fn.steps[pc]
    if node[0] != "on" or node[2][:2] != ("call", 0x45):
        return None
    key, args = node[2][1:3], node[2][3]
    if name == contracts.NEIGHBORS:
        if not solution.unique(key, contracts.PIN):
            return None
        require(solution.slots(key, contracts.PIN) == [229] and fn.steps[pcs[pos + 1]] == ("pop",)
                and args[0][:2] == ("on", c.item), "pin_context")
        target = dict(_native(export, args[0][2], "cardID"), ctx=project._operand(c.item))
        actual = [target, _native(export, args[1], "cardID")]
        return pc, _shared(export, node, contracts.PIN, actual, [])
    if name == contracts.READ:
        if not solution.unique(key, "GetCardFromID"):
            return None
        require(solution.slots(key, "GetCardFromID") == [118] and args[0] == c.item
                and class_fields._local(fn, args[1], "object"), "lookup_type")
        actual = [project._operand(a) for a in args]
        return pc, _shared(export, node, "GetCardFromID", actual, [1])
    return None


def _pack(rows):
    """Renumber a private diagnostic program. Original locations stay in the report."""
    order = {v["bo"]: i for i, v in enumerate(rows)}
    require(len(order) == len(rows), "duplicate_step")
    steps = [dict(r, bo=i, i=i, **({"to": order[r["to"]]} if "to" in r else {}))
             for i, r in enumerate(rows)]
    return dict(steps=steps, entrypoints={"ProviderProbe": 0}), order


def _identity(export):
    key = export.item["id"]
    return key, dict(compiler.definition(export.item), name=key)


def segment(export, part, d, solution):
    c, name = part.cursor, d["name"]
    require(not part.body and not c.break_pin and d["status"] == "inferred" and
            name in (contracts.ALL, contracts.NEIGHBORS, contracts.READ), "unsupported_source")
    fn = export.routines[c.owner]
    call, pins = _produce(export, fn, c, d, name)
    stage, loc = part.trial_program()
    sites = [d["writer_pc"], *part.rows]
    rows = [dict(call, bo=-1)]
    if name == contracts.READ:
        pcs = list(fn.steps)
        gate, after = pcs[pcs.index(d["writer_pc"]) + 1:][:2]
        cond = fn.steps[gate]
        require(cond[0] == "pop_unless" and project._alias(cond[-1]) == pins["found"]
                and (after == c.start or fn.steps[after] == ("jump", c.start)), "unproven_found_branch")
        rows.append(dict(bo=-2, op="jumpIfNot", cond=project._operand(cond[-1]), to=stage["steps"][-1]["bo"]))
        sites.append(gate)
    else:
        require(d["direct"], "not_direct_source")
    following = _next_call(export, fn, c, name, solution)
    for row in stage["steps"]:
        if following and row["bo"] == loc["item_pc"]:
            pc, consumer = following
            rows.append(dict(consumer, bo=-3))
            sites.append(pc)
            if consumer["outs"]:
                pins["consumer"] = consumer["outs"][0]["slot"]
        rows.append(row)
    program, order = _pack(rows)
    pins.update(read_at=order[-3 if following else loc["item_pc"]], item=loc["item"],
                lookup_at=order[loc["item_pc"]] if pins["consumer"] else -1)
    mode = following[1]["fn"] if following else "reader_only"
    return Plan(mode, name, *_identity(export), program, pins, sorted(sites))


def _side_prefix(export, fn, c, d, solution):
    pcs = list(fn.steps)
    i = pcs.index(d["writer_pc"])
    require(i >= 2 and d["direct"], "indirect_source")
    clear, opposite = pcs[i-2:i]
    library = fn.steps[c.read][1]
    clean, query = fn.steps[clear], fn.steps[opposite]
    side = fn.steps[d["writer_pc"]][2][3][0]
    require(clean[:2] == ("on", library) and clean[2][0] == "call" and clean[2][3] == [c.output]
            and solution.unique(clean[2][1:3], "Array_Clear"), "unknown_initializer")
    require(query[:2] == ("call", 28) and query[3] == [side] and solution.unique(query[1:3], contracts.OPPOSITE),
            "unknown_opposing_side")
    return {
        clear: dict(op="call", fn="Array_Clear", recv=dict(obj=project.LIBRARY),
                    args=[project._operand(c.output, "Int")], outs=[]),
        opposite: dict(op="call", fn=contracts.OPPOSITE, args=[project._operand(side)],
                       outs=[dict(param=0, slot=project._alias(side))]),
    }


def _side_exit(export, fn, c, solution):
    require(fn.steps[c.branch][0] == "unless", "unknown_exit")
    pc = fn.steps[c.branch][1]
    node = fn.steps[pc]
    require(node[0] == "on" and node[2][0] == "call" and solution.unique(node[2][1:3], contracts.MULTIPLE)
            and solution.slots(node[2][1:3], contracts.MULTIPLE) == [52], "unknown_consumer")
    array, amount, via, dest = node[2][3]
    require(array == c.output and amount[0] == "const" and type(amount[1]) is int and 1 <= amount[1] <= 4
            and class_fields._local(fn, dest, "list") and dest != c.array, "unknown_multi_arguments")
    args = [project._operand(array, "Int"), dict(int=amount[1]), _native(export, via, "cardID"),
            project._operand(dest, "Int")]
    return pc, _shared(export, node, contracts.MULTIPLE, args, [3])


def alternatives(export, part, d, solution, schema, declarations):
    """Never select one same-signature source to run as the card's actual rule."""
    require(part.body == "append_card_id" and not part.cursor.break_pin and not solution.conflict
            and d["status"] == "ambiguous" and set(d["candidates"]) == set(contracts.SIDE)
            and d["typed_declarations"] == [123, 124], "not_a_distinguishable_pair")
    group = solution.choices[0x45, d["reference"]]
    require(len(group) == 2 and min(v.exact for v in group) >= 2, "insufficient_pair_evidence")
    c = part.cursor
    fn = export.routines[c.owner]
    prefix = _side_prefix(export, fn, c, d, solution)
    after_pc, after = _side_exit(export, fn, c, solution)
    dest = fn.steps[after_pc][2][3][-1]
    require(declarations.get((fn.index, dest[1])) == (4, 47), "unknown_result_element")
    methods = [m for m in export.fields["methods"] if m.get("graph") == c.owner and
               class_fields._suggest(m, export.fields, schema.methods)["name"] == "OnMoveToFrontline"]
    require(len(methods) == 1 and methods[0]["inputs"] == ["bool", "num"], "unknown_entry")
    method = methods[0]
    path = flow.reachable(drawing._skeleton(fn), method["entry"])
    plans = []
    for name in contracts.SIDE:
        call, pins = _produce(export, fn, c, d, name)
        rows = {**part.rows, **prefix, d["writer_pc"]: call, after_pc: after}
        rows = {pc: dict(op, bo=pc, i=pc) for pc, op in rows.items()}
        event = drawing._entry(fn, method, "OnMoveToFrontline", path, rows)
        actual = list(event["steps"])
        actual.insert(1, dict(bo=-1, op="jump", to=method["entry"]))
        program, order = _pack(actual)
        require(order[c.read] + 1 == order[c.append], "changed_body_order")
        pins.update(read_at=order[c.append], item=project._alias(c.item), output=project._alias(c.output),
                    lookup_at=-1, result=after["outs"][0]["slot"], amount=after["args"][1]["int"])
        plans.append(Plan("paired_event", name, *_identity(export), program, pins, sorted(rows), event))
    delta = [(x.get("fn"), y.get("fn")) for x, y in zip(*(p.program["steps"] for p in plans), strict=True)
             if x != y and dict(x, fn=y.get("fn")) == y]
    require(delta == [contracts.SIDE] and sum(x != y for x, y in zip(
            *(p.program["steps"] for p in plans), strict=True)) == 1, "not_one_variable")
    return plans
