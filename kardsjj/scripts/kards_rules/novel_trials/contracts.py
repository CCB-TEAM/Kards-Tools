"""Recheck entry arity, formal positions and call slots against local bytes."""
from .. import bytecode, class_fields, compiler, flow, novel_candidates as novel, symbol_evidence
from ..bytecode import require


# These are the only harness contracts we can independently observe. Each
# declaration must still be present in the pinned local helper library.
ENTRIES = {
    "OnPlayedFromHand": ("event", ["object", "object"], [], ["K2Node_Event_targetCard", "__input_1"], []),
    "OnMoveToFrontline": ("event", ["bool", "num"], [], ["__input_0", "__input_1"], []),
    "GetPlayFromHandDamage": ("override", ["object"], ["num"], ["targetCard"], ["damage"]),
}
METHODS = {"MakeCardsFight": 210, "CustomAbilityAdd": 49, "GetLocationCardBySide": 143,
           "DamageCard": 51, "selectCardToDraw": 265}


def _match_arg(node, arg, typ, names, used):
    if node[0] == "var":
        if node[1] in names:
            pos, label = names[node[1]]
            if pos is not None:
                used.add(pos)
            require(arg == {"var": label, "scope": "local"}, "input_binding")
            return
    if node[0] == "const":
        require(novel._digest(arg) == novel._digest(novel._literal(node[1], typ)), "argument_literal")
        return
    if node[0] == "member" and typ in ("num", "byte"):
        require(arg == dict(var="cardID" if typ == "num" else "side", scope="instance"), "field_binding")
        return
    if node[0] == "on" and typ == "num" and node[2][0] == "member":
        require("ctx" in arg and arg == dict(var="cardID", scope="instance", ctx=arg["ctx"]), "target_field")
        _match_arg(node[1], arg["ctx"], "object", names, used)
        return
    raise ValueError("unobserved_argument")


def check(item, body, entry, library):
    """Return the exact expected address trace, captured slots, and ordered calls."""
    name = entry["name"]
    require(name in ENTRIES and entry.get("grade") == "yellow" and entry.get("whole_card") is False
            and entry.get("execution_verified") is False, "unapproved_entry")
    p = entry["program"]
    require(novel._digest(p) == entry["projected_sha256"], "projection_changed")
    require(p["asset"] == item["asset"] and p["definition"] == compiler.definition(item), "source_definition")
    kind, inputs, outputs, labels, results = ENTRIES[name]
    require((entry["kind"], entry["inputs"], entry["outputs"]) == (kind, labels, results), "formal_names")
    functions = bytecode.decode(body)
    methods = [m for m in class_fields.inspect_record(body, functions)["methods"]
               if m.get("graph", m["index"]) == entry["owner"] and m.get("entry", 0) == entry["entry"]]
    require(len(methods) == 1 and (methods[0]["kind"], methods[0]["inputs"], methods[0]["outputs"])
            == (kind, inputs, outputs), "formal_types")
    fn = functions[entry["owner"]]
    keys = novel._keys(methods[0], fn)
    require(len(keys) == len(set(keys)) == len(inputs + outputs) and
            [fn.types.get(k) for k in keys] == inputs + outputs, "formal_slots")
    names = {key: (i, label) for i, (key, label) in enumerate(zip(keys, labels))}
    path = novel._scope(fn, entry["entry"])
    address = [s["bo"] for s in path]
    require(address == entry["assignment_order"] and flow.scope(p, name)["included"] == [name], "entry_path")
    if kind == "override":
        require(not p["steps"] and not p["entrypoints"] and list(p["locals"]) == [name] and
                p["local_inputs"] == {name: labels} and p["local_outputs"] == {name: results}, "unexpected_override")
        rows = p["locals"][name]
        require(novel.evaluate_constant(p, name) == entry["constant_result"], "constant_mismatch")
    else:
        require(not p["locals"] and p["entrypoints"] == {name: entry["entry"]}, "unexpected_event")
        rows = p["steps"]
    first = next(iter(fn.steps))
    prefix = []
    if kind == "event" and fn.steps[first][0] == "push" and first != entry["entry"]:
        require(rows[0] == dict(i=0, bo=0, op="pushFlow", to=fn.steps[first][1]) and first == 0, "graph_dispatch")
        rows = rows[1:]
        prefix = [0, -1]
    require([r["bo"] for r in rows] == sorted(address) and all(r["i"] == r["bo"] for r in rows), "offsets")
    table = {r["bo"]: r for r in rows}
    calls, capture, used = [], labels + results, set()
    for control in path:
        pc = control["bo"]
        row, node = table[pc], fn.steps[pc]
        if node[0] == "set":
            require(kind == "override" and node[1] == ("var", keys[-1]) and node[2][0] == "const"
                    and row == dict(i=pc, bo=pc, op="set", dst=results[0], dst_scope="local",
                                    src=novel._literal(node[2][1], outputs[0])), "constant_body")
            continue
        if node[0] != "on":
            require(row == dict(control, i=pc), "branch_changed")
            continue
        effect = entry["effects"][len(calls)]
        symbol = row["fn"]
        target = METHODS.get(symbol)
        require(target and target == effect["shared_routine"] and symbol == effect["name"] and pc == effect["pc"]
                and set(row) == {"i", "bo", "op", "recv", "fn", "args", "outs"}
                and row["op"] == "call" and row["recv"] == dict(var="cardFunction", scope="instance")
                and node[2][:3] == ("call", symbol_evidence.DYNAMIC, effect["reference"]), "call_binding")
        signature = library[target]
        require(len(signature) == len(row["args"]) == len(node[2][3]), "arity")
        outs = []
        for i, ((typ, out, _), value, arg) in enumerate(zip(signature, node[2][3], row["args"])):
            if not out:
                _match_arg(value, arg, typ, names, used)
                continue
            require(value[0] == "var" and value[1] not in names and fn.types[value[1]] == typ, "output_type")
            slot = "__tmp_%s_%s" % value[1]
            require(arg == dict(var=slot, scope="local") and slot not in capture, "output_binding")
            names[value[1]] = (None, slot)
            capture.append(slot)
            outs.append(dict(param=i, slot=slot))
        require(row["outs"] == outs and effect["outs"] == [x["param"] for x in outs], "output_positions")
        calls.append(row)
    require(len(calls) == len(entry["effects"]), "missing_call")
    require(entry["used_inputs"] == sorted(used) and
            entry["external_inputs"] == sorted(i for i in used if labels[i].startswith("__input_")), "external_slot")
    return prefix + address, capture, calls
