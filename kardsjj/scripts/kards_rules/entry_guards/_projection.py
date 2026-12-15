"""Emit from the held-out method's own instructions and verify its query contract."""
from .. import compiler, flow, native_signatures as native, passive_events as queries
from .. import shared_signatures as shared
from ..bytecode import require
from ..native_signatures import _report
from ..passive_events.scenes import PLAY
from ..signature_bodies import _paths
from ..signature_bodies._projection import _serial
from ..storage import digest


def steps(layout, labels):
    layout.check(labels)
    slots = {k: _serial(v, k) for k, v in zip(layout.slots, labels.slots, strict=True)}
    props = dict(zip(layout.props, labels.fields, strict=True))
    calls = {pc: info for (pc, _), info in zip(layout.sites, labels.calls, strict=True)}
    require(len(set(slots.values())) == len(slots), "aliased_local_spellings")

    def operand(e):
        if e[0] == "member":
            return dict(scope="instance", var=props[e[1]])
        if e[0] == "var":
            return dict(scope="local", var=slots[e[1]])
        if e == ("self",):
            return dict(self=True)
        require(e[0] == "const", "unsupported_argument")
        if e[1] is None:
            return dict(none=True)
        key = {bool: "bool", int: "int", str: "str"}[type(e[1])]
        return {key: e[1]}

    def project(pc, e):
        if e[0] in ("on", "call"):
            name, pins = calls[pc]
            call = e if e[0] == "call" else e[2]
            args = [operand(v) for v in call[3]]
            require(tuple(sorted(set(pins))) == pins and all(0 <= i < len(args)
                    and args[i].get("scope") == "local" for i in pins), "unknown_out_slot")
            outs = [dict(param=i, slot=args[i]["var"]) for i in pins]
            row = dict(op="call", fn=name, args=args, outs=outs)
            if e[0] == "on":
                row["recv"] = operand(e[1])
            return row
        if e[0] == "set":
            dst = operand(e[1])
            return dict(op="set", dst=dst["var"], dst_scope=dst["scope"], src=operand(e[2]))
        if e[0] == "jump":
            return dict(op="jump", to=e[1])
        if e[0] == "unless":
            require(e[2][0] == "var" and layout.fn.types[e[2][1]] == "bool", "wrong_guard_type")
            return dict(op="jumpIfNot", cond=operand(e[2]), to=e[1])
        require(e == ("return", ("const", None)), "unexpected_query_end")
        return dict(op="return")

    result = [dict(i=pc, bo=pc, **project(pc, layout.fn.steps[pc])) for pc in layout.ordinal]
    outputs = [slots[k] for k in layout.fn.outputs]
    exits = _paths.check(layout.graph, {s["i"]: s for s in result}, [], outputs, {})
    return result, outputs, exits


def _native(group, aliases, method, pc, call, name, pins, row):
    h = group["methods"][str(call[2])]
    require(name in h["typed"] and name in h["ranked"] and h["order_consistent"]
            and not h["assignment"] and h["arity"] == len(call[3])
            and h["scope"] == "normal" and h["opcode"] == 0x1c and h["library_index"] == 0
            and h["consensus_outputs"] == list(pins), "incompatible_native_contract")
    require(not h["compiler_candidate"] or h["name"] == name, "other_native_signature")
    a = aliases[name]
    require(a["opcode"] == h["opcode"] and a["library"] is None
            and (a["arity"], a["scope"]) == (h["arity"], h["scope"]) and a["cards"] >= 3
            and a["generated"] == list(pins) and {tuple(x["outputs"]) for x in a["annotations"]} == {pins},
            "native_out_disagreement")
    sites = [s for s in h["sites"] if (s["routine"], s["pc"]) == (method, pc)]
    require(len(sites) == 1 and all(sites[0]["parameters"][i][1] in a["kinds"][str(i)]
                                    for i in range(len(call[3]))), "native_pin_type")
    actual = [s for s in _report._locals(h, a) or [] if (s["routine"], s["pc"]) == (method, pc)]
    require(len(actual) == 1 and [(v["parameter"], v["name"]) for v in actual[0]["values"]]
            == [(o["param"], o["slot"]) for o in row["outs"]], "unknown_native_output_stem")
    return dict(typed=len(h["typed"]), ranked=len(h["ranked"]), signature_status=h["status"],
                other_hypothesis=h["hypothesis"] if h["hypothesis"] != name else None)


def build(item, body, layout, labels, support, shared_proof, native_proof, manifest):
    key = item["id"]
    require(key not in support and item["static"]["select_target"] is True, "unverified_target_gate")
    shared_hints = shared.bindings(shared_proof, item, body, allow_context=True, manifest=manifest)
    native.bindings(native_proof, item, body, allow_context=True, manifest=manifest)
    projected, outputs, exits = steps(layout, labels)
    program = dict(asset=item["asset"], definition=compiler.definition(item),
                   steps=[], entrypoints={}, locals={PLAY: projected}, local_inputs={PLAY: []},
                   local_outputs={PLAY: outputs})
    require(flow.scope(program, PLAY)["included"] == [PLAY], "not_a_closed_query")
    queries.shape(program, PLAY)
    effects = []
    by_pc = {r["i"]: r for r in projected}
    for (pc, call), (name, pins) in zip(layout.sites, labels.calls, strict=True):
        row = by_pc[pc]
        if call[1] == 0x45:
            hint = shared_hints.get(call[1:3])
            require(hint and hint["name"] == name and hint["outputs"] == list(pins)
                    and any((v["routine"], v["pc"]) == (layout.fn.index, pc) for v in hint["sites"]),
                    "unverified_library_call")
            if pc == 0:
                require(name == "GetTargetedCard" and hint["declaration"] == 155 and
                        hint["signature"] == ["object", "out:bool", "out:object"]
                        and hint["evidence"] == "selected_object_guard", "wrong_shared_guard")
            proof = dict(declaration=hint["declaration"], evidence=hint["evidence"])
        else:
            proof = _native(native_proof["groups"][key], native_proof["aliases"], layout.fn.index,
                            pc, call, name, pins, row)
        effects.append(dict(pc=pc, name=name, reference=call[2], outputs=list(pins), **proof))
    require(effects[0]["pc"] == 0 and effects[0].get("declaration") == 155, "missing_query_gate")
    return dict(name=PLAY, wrapper=layout.fn.index, effects=effects, calls=len(effects),
                addresses=list(layout.ordinal), branches=sorted(layout.graph.branches), exits=exits,
                outputs=outputs, member_writes=[r["i"] for r in projected if r.get("dst_scope") == "instance"],
                layout_sha256=layout.exact, shape_sha256=layout.bare, literal_sha256=layout.strings,
                support=len(support), references_sha256=digest(sorted(support)),
                program_sha256=digest(program), program=program, whole_card=False, eligible=False,
                evidence="inferred", execution_verified=False, normal_play_verified=False,
                trial=dict(status="not_run"))
