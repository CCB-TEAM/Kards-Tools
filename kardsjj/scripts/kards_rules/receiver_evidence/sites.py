"""Bind receiver syntax, slot ownership and call signatures within a single export.

A local variable is not assumed to hold a target. The meaning of an imported
function remains a symbol hypothesis even after its exact call form is checked.
"""
from collections import Counter

from .. import analysis, bytecode, class_fields, compiler, field_evidence, flow, helper_evidence
from ..bytecode import require
from ..storage import canonical, digest, fingerprint


OPPOSITE = "GetOppositeSide"
LOOKUP = "GetCardFromID"
TARGET = "GetTargetedCard"
LOCATION = "GetLocationCardBySide"
ACTIVE = "IsSideActive"
ABILITY = "HasCustomAbilityFromCard"
TYPES = {
    "IsUnit": ("infantry", "tank", "fighter", "bomber", "artillery", "antiair"),
    "IsInfantry": ("infantry",), "IsTank": ("tank",), "IsLocation": ("location",),
    "IsOrder": ("order",), "IsAirUnit": ("fighter", "bomber"), "IsArtillery": ("artillery",),
    "IsGroundUnit": ("infantry", "tank", "artillery"),
}
ZONES = ("IsLocatedOnBoard", "IsLocatedInHand", "IsLocatedInDeck")
NUMBERS = ("getTotalKreditCost", "getAndDecryptKredit", "getTotalAttack", "getTotalDefense",
           "getTotalOperationCost")
LIBRARY = {LOOKUP, TARGET, LOCATION, "GetCardsInHandBySide", "GetDeckByside",
           "GetSupportLineLocationBySide", "GetCardsOnBoardBySide"}
SIDE = {*LIBRARY - {LOOKUP, TARGET}, ACTIVE, "IsSameSideUnit"}
# Each tuple describes *all* parameter slots. A prefixed slot is an output.
SIGNATURES = {
    **{key: ("+bool",) for key in (*TYPES, *ZONES)}, **{key: ("+num",) for key in NUMBERS},
    OPPOSITE: ("+byte",), LOOKUP: ("id", "+object"), TARGET: ("self", "+bool", "+object"),
    "IsVeteran": ("false", "+bool"), ACTIVE: ("side", "+bool"), "IsSameSideUnit": ("side", "+bool"),
    ABILITY: ("attribute", "self_id", "+bool"),
    LOCATION: ("+object", "+num", "side"), "GetSupportLineLocationBySide": ("side", "+byte"),
    "GetCardsInHandBySide": ("side", "+list"), "GetDeckByside": ("side", "+list"),
    "GetCardsOnBoardBySide": ("side", "flag", "flag", "+list"),
}


class _Reader(class_fields._ScopeReader):
    """Also retain the exact logical size skipped by a missing EX_Context object."""
    def __init__(self, body):
        super().__init__(body)
        self.contexts = {}

    def expr(self):
        if self.body[self.at] not in (0x19, 0x1A, 0x12):
            return super().expr()
        tag = {0x19: "on", 0x1A: "safe_on", 0x12: "class_on"}[self.number(1)]
        receiver = self.expr()
        size, field = self.number(), self.field()
        start = self.pc
        expression = self.expr()
        obj = (tag, receiver, expression)
        self.contexts[id(obj)] = (size, self.pc - start, field)
        return obj


def library_evidence(body):
    """A unique integer-to-object relay, plus an independently marked target reader."""
    routines = bytecode.decode(body)
    table = field_evidence.function_map(body, routines)
    lookup, = (f for f in routines.values() if helper_evidence._signature(f) == "num out:object")
    target, = (f for f in routines.values() if helper_evidence._signature(f) == "object out:bool out:object"
               and any("GetTargetedCard" in s for s in bytecode.strings(f)))
    relay, assign, end, stop = lookup.steps.values()
    require(relay[0] == "on" and relay[1][0] == "member" and relay[2][:2] == ("call", 0x45)
            and len(relay[2][3]) == 2 and relay[2][3][0] == ("var", lookup.inputs[0])
            and relay[2][3][1][0] == "var" and lookup.types[relay[2][3][1][1]] == "object"
            and assign == ("set", ("var", lookup.outputs[0]), relay[2][3][1])
            and end == ("return", ("const", None)) and stop == ("end",)
            and lookup.outputs[0] == target.outputs[1], "unverified_lookup_relay")
    reads = [n[2] for n in target.steps.values() if n[:2] == ("set", ("var", target.outputs[1]))]
    require(len(reads) == 3 and reads[2] == ("const", None)
            and all(x[:2] == ("on", ("var", target.inputs[0])) and x[2][0] == "member" for x in reads[:2])
            and reads[0] != reads[1], "unverified_target_sources")
    related = Counter(i for i, _, _, _, to in field_evidence.call_sites(routines, table) if to == lookup.index)
    return dict(sha256=fingerprint(body), lookup=lookup.index, target=target.index,
                lookup_callers=len(related), lookup_calls=sum(related.values()), target_sources=2,
                label_inferred=True, underlying_id_lookup_verified=False)


def _plain(item):
    return {k: v for k, v in item.items() if k not in ("i", "bo")}


def _labels(fn, steps, program, fns):
    """Map reachable graph statements to their actual entry wrapper(s)."""
    labels = {}
    if not fn.graph:
        return labels
    for entry, addr in program["entrypoints"].items():
        matches = [f for f in fns.values() if f.wrapper == (fn.index, addr)]
        if len(matches) != 1:
            continue
        for step in flow.reachable(steps, addr):
            labels.setdefault(step["i"], []).append((entry, matches[0]))
    return labels


def _origin(receiver, raw, fn, pc, steps, wrappers):
    """Describe declared providers only. Never infer a non-null runtime value."""
    if not receiver:
        return "no_receiver"
    if raw[0] == "self":
        return "self"
    if raw[0] == "member":
        return "instance_field"
    if raw[1] in fn.inputs:
        return "formal_" + str(fn.inputs.index(raw[1]))
    slot = receiver["var"]
    peers = []
    for step in steps:
        if step.get("dst_scope") == "local" and step.get("dst") == slot:
            peers.append(("local_write", step["i"]))
        for out in step.get("outs", ()):
            if out["slot"] == slot:
                peers.append((step["fn"] + "#" + str(out["param"]), step["i"]))
    if not peers and len(wrappers) == 1:
        _, w = wrappers[0]
        params = [v[2][1] for v in w.steps.values() if v[:2] == ("save", raw[1]) and v[2][0] == "var"]
        if len(params) == 1 and params[0] in w.inputs and w.types[params[0]] == fn.types[raw[1]]:
            return "event_" + str(w.inputs.index(params[0]))
    # A writer's presence does not prove its execution. Distinguish a direct,
    # first-instruction local producer from a merely unique possible writer.
    if len(peers) == 1:
        kind, at = peers[0]
        if not fn.graph and at == 0 and at < pc:
            return "initial:" + kind
        return "candidate:" + kind
    return "unresolved"


def _slot(expr, role, fn, reader, declared, parent):
    if expr[0] == "var":
        key = expr[1]
        require(reader.scope[id(expr)] == fn.index and fn.types.get(key) == role, "local_type")
        return "formal" if key in fn.inputs else "local"
    require(expr[0] == "member", "not_a_slot")
    owner = reader.scope[id(expr)]
    if owner == parent:
        return "inherited"
    require(owner == 1 and declared[class_fields._member_key(expr)]["kind"] in
            (("byte", "enum") if role == "byte" else (role,)), "instance_type")
    return "instance"


def _argument(raw, emitted, kind, slot):
    if kind == "attribute":
        require(raw[0] == "const" and type(raw[1]) is str and raw[1].isascii() and 1 <= len(raw[1]) <= 80
                and emitted == {"str": raw[1]}, "unknown_attribute")
        return kind
    if kind == "self_id":
        require(slot(raw, "num") == "inherited" and emitted == {"var": "cardID", "scope": "instance"},
                "unknown_ability_giver")
        return kind
    if kind in ("self", "false", "flag"):
        valid = raw == ("self",) if kind == "self" else (
            raw[0] == "const" and type(raw[1]) is bool and (kind == "flag" or raw[1] is False))
        require(valid, "unknown_argument")
        return kind
    typ = "num" if kind == "id" else "byte"
    if raw[0] == "on":
        require(raw[2][0] == "member" and slot(raw[1], "object") in ("local", "formal", "instance")
                and emitted.get("var") in (("cardID",) if kind == "id" else ("side", "originalSide"))
                and "ctx" in emitted, "unknown_context_field")
        return "object_" + emitted["var"]
    if raw[0] == "array_get":
        require(kind == "id" and slot(raw[1], "list") == "local" and raw[2] == ("const", 0)
                and emitted["args"][0].get("element_type") == "Int", "unknown_id_array")
        return "id_array_first"
    if raw[0] == "const":
        require(kind == "side" and type(raw[1]) is int and raw[1] in (1, 2), "invalid_side")
        return "literal_side"
    form = slot(raw, typ)
    if form == "inherited":
        require(kind == "side" and emitted.get("var") in ("side", "originalSide"), "unknown_inherited_argument")
        return "self_" + emitted["var"]
    return form + "_" + kind


def _bind(legacy, step, node, fn, reader, names, declared, parent):
    """Check exact current and legacy argument roles. Never reuse old PCs."""
    method = step["fn"]
    require(step["op"] == "call" and step["bo"] == step["i"]
            and canonical(_plain(step)) == canonical(_plain(legacy)), "symbol_form_changed")
    raw, size = None, 0
    if node[0] == "on":
        _, raw, call = node
        size, length, field = reader.contexts[id(node)]
        require(size > 0 and size == length and field is None and "recv" in step, "receiver_span")
    else:
        require(node[0] == "call" and "recv" not in step, "unknown_receiver_context")
        call = node
    require(call[0] == "call" and names.name(call) == method and
            ((method in LIBRARY and call[1] == 0x45 and call[2] > 0)
             or (method not in LIBRARY and call[1] == 0x1C and call[2] < 0)), "wrong_method_family")

    def slot(expr, role):
        return _slot(expr, role, fn, reader, declared, parent)

    receiver = step.get("recv")
    if method in LIBRARY:
        require(raw and raw[0] == "member" and slot(raw, "object") == "inherited"
                and receiver == {"scope": "instance", "var": "cardFunction"}, "unknown_library")
        role = "library"
    elif raw is None:
        role = "implicit"
    elif raw == ("self",):
        require(receiver == {"self": True}, "self_changed")
        role = "self"
    else:
        role = slot(raw, "object")
        require(role != "inherited" and receiver.get("scope") == ("instance" if role == "instance" else "local"),
                "unknown_card_receiver")
    signature = SIGNATURES[method]
    require(len(signature) == len(call[3]) == len(step["args"]), "wrong_arity")
    outputs, argument = [], None
    for i, (kind, param, value) in enumerate(zip(signature, call[3], step["args"], strict=True)):
        if kind.startswith("+"):
            require(slot(param, kind[1:]) == "local" and value.get("scope") == "local", "unknown_result_type")
            outputs.append(dict(param=i, slot=value["var"]))
        else:
            form = _argument(param, value, kind, slot)
            if kind in ("side", "id", "self", "self_id"):
                argument = form
    require(step["outs"] == outputs and len(outputs) == len({o["slot"] for o in outputs}), "result_slots")
    return raw, dict(receiver=role, span=size, argument=argument, opcode=call[1], reference=call[2])


def _consumer(steps, row, origin):
    """Only accept a proven feeder and the exact adjacent use of the side."""
    slot = row["args"][0]
    i = steps.index(row)
    nxt = steps[i + 1]
    if origin == "initial:GetTargetedCard#2":
        require(steps[0]["args"][2] == row["recv"] and nxt["op"] == "set" and nxt["dst_scope"] == "local"
                and nxt["src"] == {"math": "EqualEqual_ByteByte",
                                   "args": [slot, {"var": "side", "scope": "instance"}]}, "unknown_side_compare")
    elif origin == "event_0":
        require(nxt.get("fn") in (ACTIVE, LOCATION) and nxt["args"][0 if nxt["fn"] == ACTIVE else 2] == slot,
                "unknown_side_consumer")
    else:
        raise ValueError("unknown_receiver_origin")
    return nxt


def _prefix(steps, i, consumer):
    if consumer not in (LOCATION, "EqualEqual_ByteByte"):
        return []
    require(i >= 2, "missing_guard")
    call, gate = steps[i - 2:i]
    if consumer == LOCATION:
        require(call.get("fn") == ABILITY and call.get("recv") == steps[i].get("recv")
                and gate["op"] == "popFlowIfNot" and gate["cond"] == call["args"][2], "unknown_event_guard")
    else:
        require(call.get("fn") == TARGET and gate["op"] == "jumpIfNot" and gate["cond"] == call["args"][1]
                and gate["to"] > steps[i + 1]["i"], "unknown_target_guard")
    return [call, gate]


def _reference_forms(previous, steps, fn, labels, names):
    """Only adapt the independently proven object and its one-use AND pair.

    _bind still compares the entire adapted legacy call, typed current operand,
    context span and output slots. Never substitute the current step as its own witness.
    """
    from copy import deepcopy
    from ..evolution import _threaded_pair

    old = deepcopy(previous)
    require(len(old) == len(steps), "receiver_graph_changed")
    used = set()
    for change in names.receiver_changes:
        pc, event, slot = change["pc"], change["event"], change["field"]
        (i,) = [j for j, step in enumerate(steps) if step["i"] == pc]
        ((label, wrapper),) = labels[pc]
        node, legacy = fn.steps[pc], old[i]
        require(label == event and node[0] == "on" and node[1][0] == "var"
                and legacy.get("fn") == change["method"] and change["method"] in (*ZONES, *TYPES)
                and "recv" not in legacy and i not in used, "receiver_delta_changed")
        actor = node[1][1]
        require(fn.types[actor] == "object" and names.locals[fn.index, actor] == slot
                and _origin(dict(var=slot), node[1], fn, pc, steps, [(event, wrapper)])
                == "event_" + str(change["parameter"]), "receiver_input_changed")
        if change["paired_outputs"]:
            require(i+1 not in used and i+1 < len(old), "receiver_pair_changed")
            _threaded_pair(old, legacy)
            used.add(i+1)
        legacy["recv"] = dict(var=slot, scope="local")
        used.add(i)
    return old


def inspect(item, manifest, index, helpers):
    """Read one live record and align against the pinned reference independently."""
    name = item["id"]
    data = analysis.read_record(item, manifest)
    require(fingerprint(data) == item["sha256"], "record_changed")
    fns = bytecode.decode(data)
    _, parent, props, end = field_evidence._class_tables(data, fns)
    declared = class_fields._properties(data, props, end)
    ref = index[name]
    program, symbols, _ = compiler.compile_current(item, fns, ref, helpers)
    analysis._apply_profile(program, analysis._profile(item, data))
    require(digest(program) == item["program_sha256"], "program_changed")
    for fn in fns.values():
        if fn.wrapper or fn.index in symbols.detached:
            continue
        label = "graph" if fn.graph else symbols.functions[fn.index]
        steps = program["steps"] if fn.graph else program["locals"][label]
        if not any(s.get("fn") in SIGNATURES for s in steps):
            continue
        old = ref["steps"] if fn.graph else ref["locals"][label]
        if fn.graph and symbols.guard_changes:
            # The reconstructed expression adds only typed assignments and a branch. Preserve the
            # order of all calls and independently compare the previous receiver at each call site.
            callers = [i for i, s in enumerate(steps) if s["op"] == "call"]
            legacy = [s for s in old if s["op"] == "call"]
            require(len(callers) == len(legacy), "changed_call_count")
            old = dict(zip(callers, legacy, strict=True))
        reader = _Reader(data[fn.offset + 8:fn.offset + 8 + fn.size])
        raw = reader.read(fn.compiled)
        require(raw == fn.steps, "repeated_decode")
        labels = _labels(fn, steps, program, fns)
        if fn.graph and symbols.receiver_changes:
            try:
                old = _reference_forms(old, steps, fn, labels, symbols)
            except (KeyError, IndexError, ValueError, TypeError, AttributeError):
                # Keep the original comparison if the revision evidence is insufficient.
                # _bind quarantines each changed site while leaving other calls usable.
                pass
        for i, step in enumerate(steps):
            method = step.get("fn")
            if method not in SIGNATURES:
                continue
            pc = step["i"]
            wrappers = labels.get(pc, [])
            site = dict(id=name, method=method, segment=fn.index, pc=pc, function=label,
                        events={e: w.wrapper[1] for e, w in sorted(wrappers)} if fn.graph else {label: steps[0]["i"]})
            block = []
            try:
                recv, evidence = _bind(old[i], step, raw[pc], fn, reader, symbols, declared, parent)
                origin = _origin(step.get("recv"), recv, fn, pc, steps, wrappers)
                site.update(evidence, origin=origin)
                require(site["events"], "entry_unknown")
                block = [step]
                if method == OPPOSITE and recv and recv[0] != "self":
                    nxt = _consumer(steps, step, origin)
                    if nxt.get("fn"):
                        _bind(old[i + 1], nxt, raw[nxt["i"]], fn, reader, symbols, declared, parent)
                    site.update(consumer=nxt.get("fn", "EqualEqual_ByteByte"), consumer_pc=nxt["i"])
                    block.append(nxt)
                    prefix = _prefix(steps, i, site["consumer"])
                    if prefix:
                        _bind(old[i - 2], prefix[0], raw[prefix[0]["i"]], fn, reader, symbols, declared, parent)
                        site["guard"] = prefix[0]["fn"]
                        block = prefix + block
                site["shape"] = digest([_plain(s) for s in block])
            except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
                site.update(reason=str(e) if isinstance(e, ValueError) else "unknown_site")
                block = []
            yield site, block
