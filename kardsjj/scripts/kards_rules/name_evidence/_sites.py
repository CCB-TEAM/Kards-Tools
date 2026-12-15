"""Call addresses refer to one local function and one card export only."""
from .. import analysis, class_fields, compiler, field_evidence, symbol_evidence as symbols
from ..bytecode import require
from ..storage import digest
from ._branch import RANDOM, anchors_for


TAGS = {"getHasGameplayTag", "AddCustomGameplayTag", "RemoveCustomGameplayTag", "RemoveGameplayTag"}
CUSTOM = {f"CustomName{n}{suffix}" for n in (1, 2) for suffix in ("Add", "Remove", "HasAttribute")}
METHODS = TAGS | CUSTOM | {RANDOM, "HasBond"}


def _shape(fn, call, receiver, target):
    if call[:2] != ("call", 0x45) or target is not None or len(call[3]) != 3:
        return False
    if not receiver or receiver[0] != "member":
        return False
    pool, skip, output = call[3]
    return (skip[0] == "const" and type(skip[1]) is bool
            and ((pool[0] == "var" and fn.types.get(pool[1]) == "list") or pool[0] == "member")
            and output[0] == "var" and fn.types.get(output[1]) == "object")


def _field(fields, value):
    key = class_fields._member_key(value)
    matches = [f for f in fields if (f["index"], f["suffix"]) == key]
    return matches[0] if len(matches) == 1 else {}


def _tag_shape(fn, call):
    if call[:2] != ("call", 0x1c) or call[2] >= 0 or len(call[3]) != 2:
        return False
    tag, output = call[3]
    return (tag[0] == "struct" and tag[1] < 0 and tag[2] == 12 and len(tag[3]) == 1
            and tag[3][0][0] == "name" and tag[3][0][2] == 0 and output[0] == "var"
            and fn.types.get(output[1]) == "bool")


def _query(i, pc, call, receiver, fields, fn, slots):
    if receiver is None:
        scope = "self"
    elif receiver[0] == "var" and fn.types.get(receiver[1]) == "object":
        scope = "external_object"
    elif receiver[0] == "member":
        member = _field(fields, receiver)
        require(member.get("scope") == "class" and member.get("kind") == "object",
                "unconfirmed_tag_query_owner")
        scope = "member"
    else:
        raise ValueError("unconfirmed_tag_query_owner")
    tag, output = call[3]
    token = tag[3][0][1]
    return dict(routine=i, pc=pc, receiver=scope, method_import=call[2], struct_import=tag[1],
                index=token, same_local_token=token in slots, bool_output=list(output[1]),
                method_verified=False, label_verified=False, eligible=False)


def chooser(i, pc, call, receiver, fields, anchors):
    """No old per-card names enter this filter. Ambiguous object ownership fails closed."""
    pool, skip, output = call[3]
    if _field(fields, receiver).get("scope") != "inherited":
        return None
    if pool[0] == "member":
        member = _field(fields, pool)
        if member.get("scope") != "class" or member.get("kind") != "list[object]":
            return None
    c, r = call[2], receiver[1]
    if c == r or c in anchors or r in anchors or not symbols._ordered({**anchors, c: RANDOM.lower(), r: "cardfunction"}):
        return None
    return dict(routine=i, pc=pc, skip_custom_always=skip[1], receiver="cardFunction",
                receiver_index=r, method_index=c, input_scope=pool[0],
                input_index=list(pool[1]) if pool[0] == "var" else list(class_fields._member_key(pool)),
                output=list(output[1]), method_verified=False, eligible=False)


def _scope(receiver, fn, names):
    if not receiver or receiver == ("self",):
        return "self"
    if receiver[0] == "var":
        require(fn.types.get(receiver[1]) == "object", "nonobject_attribute_receiver")
        return "external_object"
    if receiver[0] == "member":
        return "cardFunction" if names.members.get(receiver[1:]) == "cardFunction" else "member"
    raise ValueError("unsupported_attribute_receiver")


def _tag(call, name, names, slots):
    index = 1 if name == "RemoveGameplayTag" else 0
    token = call[3][index]
    require(token[0] == "struct" and token[1] < 0 and token[2] == 12 and len(token[3]) == 1
            and names.literals.get(token[:2]) == "/Script/GameplayTags.GameplayTag", "unexpected_tag_parameter")
    value = token[3][0]
    require(value[0] == "name" and value[2] == 0 and value in names.literals, "unbound_gameplay_tag")
    return dict(index=value[1], argument=index, same_local_token=value[1] in slots,
                reference_label=names.literals[value], label_verified=False)


def _attribute(fn, call, receiver, name, names, slots):
    row = dict(method=name, receiver=_scope(receiver, fn, names), label_verified=False)
    if name in TAGS:
        row.update(_tag(call, name, names, slots))
        if name == "RemoveGameplayTag":
            row["receiver"] = "static_function"
    elif name in CUSTOM:
        first = call[3][0]
        require((first[0] == "const" and type(first[1]) is str) or
                (first[0] == "var" and fn.types.get(first[1]) == "string_like"), "untyped_custom_literal")
        row.update(slot=119 if name.startswith("CustomName1") else 120,
                   literal=first[1] if first[0] == "const" else None, dynamic=first[0] == "var")
    if name in ("HasBond", "getHasGameplayTag") or name.endswith("HasAttribute"):
        result = call[3][-1]
        require(call[:2] == ("call", 0x1c) and call[2] < 0 and result[0] == "var"
                and fn.types.get(result[1]) == "bool", "unknown_query_output")
        row["bool_output"] = list(result[1])
    return row


def _names(item, profile, routines, index, helpers):
    program, names, _ = compiler.compile_current(item, routines, index.get(item["id"]), helpers)
    analysis._apply_profile(program, profile)
    require(digest(program) == item["program_sha256"] and names.dependency_list() == item["dependencies"],
            "stale_name_program")
    return names, program


def _check_step(step, pc, skip, slot):
    args = step.get("args", ())
    require(step.get("op") == "call" and step.get("fn") == RANDOM and step.get("bo") == step.get("i") == pc
            and step.get("recv") == {"var": "cardFunction", "scope": "instance"}
            and len(args) == 3 and set(args[1]) == {"bool"} and args[1]["bool"] is skip
            and args[2].get("var") == slot and args[2].get("scope") == "local"
            and step.get("outs") == [{"param": 2, "slot": slot}], "chooser_output_or_skip_changed")


def inspect(body, item, profile, anchors, slots, routines, index, helpers, full):
    """Find the raw sites first. Compare to previously compiled programs in a separate pass."""
    if not routines or any(f.issue for f in routines.values()):
        require(not item.get("compiled"), "missing_name_routine")
        return [], [], [], []
    mapping, parent, props, end = field_evidence._class_tables(body, routines)
    sites = list(field_evidence.call_sites(routines, mapping))
    possible = [s for s in sites if _shape(routines[s[0]], *s[2:])]
    raw_tags = [s for s in sites if full and _tag_shape(routines[s[0]], s[2])]
    predicted, inferred, attributes = {}, {}, []
    methods = METHODS if full else CUSTOM | {RANDOM}
    if possible or raw_tags:
        declared = class_fields._properties(body, props, end)
        anchors = {**anchors_for(body, routines), **anchors}
        fields, _ = class_fields._scopes(body, routines, parent, declared, {})
        for i, pc, call, receiver, _ in possible:
            witness = chooser(i, pc, call, receiver, fields, anchors)
            if witness:
                require((i, pc) not in predicted, "ambiguous_chooser_pc")
                witness.update(graph=bool(routines[i].graph), sha256=item["sha256"])
                predicted[i, pc] = witness
    queries = [_query(i, pc, c, rec, fields, routines[i], slots) for i, pc, c, rec, _ in raw_tags]
    if not item.get("compiled"):
        return [], list(predicted.values()), [], queries
    if not predicted and not queries and not methods.intersection(item["dependencies"]):
        return [], [], [], []
    names, program = _names(item, profile, routines, index, helpers)
    for i, pc, call, receiver, target in sites:
        name = names.name(call)
        if name not in methods:
            continue
        require(target is None, "unexpected_local_attribute_call")
        if name != RANDOM:
            attributes.append(dict(routine=i, pc=pc, **_attribute(routines[i], call, receiver, name, names, slots)))
            continue
        require(_shape(routines[i], call, receiver, target)
                and names.members.get(receiver[1:]) == "cardFunction"
                and (i, pc) not in inferred and (i, pc) in predicted,
                "unreviewed_random_call")
        local = None if routines[i].graph else names.functions[i]
        body_steps = program["steps"] if local is None else program["locals"][local]
        matching = [s for s in body_steps if s.get("i") == pc]
        require(len(matching) == 1, "unconfirmed_chooser_address")
        _check_step(matching[0], pc, call[3][1][1], names.locals[i, call[3][2][1]])
        predicted[i, pc].update(local=local, output_param=2, program_sha256=item["program_sha256"])
        inferred[i, pc] = call[3][1][1]
    require({key: x["skip_custom_always"] for key, x in predicted.items()} == inferred
            and bool(inferred) == (RANDOM in item["dependencies"]), "held_out_chooser_disagreement")
    fields = ("routine", "pc", "receiver", "index", "same_local_token", "bool_output")
    require([[q[k] for k in fields] for q in queries] ==
            [[q[k] for k in fields] for q in attributes if q["method"] == "getHasGameplayTag"],
            "held_out_tag_shape_disagreement")
    return list(predicted.values()), [], attributes, queries
