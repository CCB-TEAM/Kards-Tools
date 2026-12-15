"""Compare generated statements and complete entries to unseen reference programs."""
from collections import Counter, defaultdict
from types import SimpleNamespace

from .. import class_fields, novel_candidates
from ..bytecode import require
from ..entry_collections import project as arrays, validation as statements
from ..entry_conditions import evidence as conditions, validation as events
from ..entry_extensions import recovery
from . import evidence, project, validation


def _component(use, fn, label, fields):
    start = use.pc
    call, recv, _ = evidence._unwrap(fn.steps[start])
    args = call[3]
    dest = arrays._operand(("var", use.destination))
    raw = dict(bo=start, i=start)
    card_id = dict(var="cardID", scope="instance")
    if label in (project.BUFF, project.ABILITY, evidence.OPPOSITE):
        inputs = []
        if label == project.ABILITY:
            require(args[0][0] == "const" and isinstance(args[0][1], str), "missing_string")
            inputs.append(dict(str=args[0][1]))
        if label in evidence.ABILITIES:
            require(use.pins[len(inputs)][0] == "inherited_card_id", "unknown_giver")
            inputs.append(card_id)
        require(len(inputs) == use.output_index, "unexpected_outputs")
        if recv:
            raw["recv"] = arrays._operand(recv)
        return dict(raw, op="call", fn=label, args=[*inputs, dest],
                    outs=[dict(param=use.output_index, slot=dest["var"])])
    if label == "IsValid":
        require(args[0][0] == "var", "missing_object")
        values = [arrays._operand(args[0])]
    elif label == project.EQUAL:
        a, b = args
        require(a[0] == "on" and a[2] == b and a[1][0] == "var" and use.pins[1][0] == "inherited_card_id",
                "not_identity")
        values = [dict(card_id, ctx=arrays._operand(a[1])), card_id]
    elif label == project.GREATER:
        a, b = args
        require(a[0] == "member" and a[1] in fields and b[0] == "const" and type(b[1]) is int and b[1] == 0,
                "not_entered")
        values = [dict(var=fields[a[1]]["name"], scope="instance"), dict(int=0)]
    else:
        return None
    return dict(raw, op="set", dst=dest["var"], dst_scope="local", src=dict(math=label, args=values))


def inspect(samples, uses, declarations, labels, cursors, library, shared, facts, slots, multi):
    operations, outcomes = defaultdict(Counter), defaultdict(Counter)
    formals = defaultdict(Counter)
    errors = []

    def observe(train, profiles):
        rules = recovery.learn(train, library, slots)
        votes = conditions.operators({k: facts[k] for k in train})
        context = project.Context(rules, votes, multi, profiles, evidence.event_formals(train))

        def evaluate(row, base, details, fields):
            k = row.export.item["id"]
            for method in row.export.fields["methods"]:
                owner = method.get("graph")
                if not owner or owner in row.names.detached:
                    continue
                name = class_fields._suggest(method, row.export.fields, rules.schema.methods)["name"]
                if not name or name != class_fields._label(method, row.names):
                    continue
                fn = row.export.routines[owner]
                for j, slot in enumerate(novel_candidates._keys(method, fn)):
                    actual = row.names.locals.get((owner, slot))
                    if not actual or (name, j) in rules.schema.argument_names:
                        continue
                    match = evidence.formal(name, j, slot, context.formals, dict(row.export.fields["anchors"]))
                    if match:
                        correct = match["alias"] == actual
                        formals[name]["matched" if correct else "wrong"] += 1
                        if not correct:
                            errors.append(dict(id=k, kind="event_input", name=name, index=j))
            for tag, item in details.items():
                label = item["name"] if item["status"] == "inferred" else None
                if item["form_hypothesis"] == project.BUFF:
                    label = project.BUFF
                if item["field_hypothesis"] and item["field_hypothesis"]["sufficient"]:
                    label = item["field_hypothesis"]["name"]
                if not label or not row.names.methods.get(tag):
                    continue
                for use in uses[k][tag]:
                    if use.owner in row.names.detached:
                        continue
                    fn = row.export.routines[use.owner]
                    try:
                        ins = _component(use, fn, label, fields)
                    except (ValueError, KeyError, TypeError, IndexError):
                        continue
                    if not ins:
                        continue
                    diff = statements._compare(row, fn, SimpleNamespace(rows={use.pc: ins}))
                    operations[label]["wrong" if diff else "matched"] += 1
                    if diff:
                        errors.append(dict(id=k, kind="statement", owner=use.owner, pc=use.pc, label=label))
            for method, name, issue, variants in project.candidates(context, row.export, base, details, fields):
                if issue or not class_fields._label(method, row.names):
                    continue
                for entry, program, _ in variants:
                    result = events._compare(row, method, entry, program, rules)
                    outcomes[name][result] += 1
                    if result not in ("identical", "output_annotation", "external_input_name"):
                        errors.append(dict(id=k, kind="whole_entry", name=name, issue=result))
        return rules.schema.model, evaluate

    held = validation.validate(samples, uses, declarations, labels, cursors, library, shared, observe=observe)
    held.update(operations=dict(operations), complete_entries=dict(outcomes), event_formals=dict(formals),
                program_errors=errors)
    return held
