"""Generate a transient direct-entry program using only the selected record's own operands."""
from .. import bytecode, class_fields, compiler, flow, novel_candidates as novel, symbol_evidence
from ..bytecode import require
from ..storage import digest
from . import _evidence, _paths


def _serial(name, key):
    return name if not key[1] else f"{name}_{key[1]-1}"


def _field(key):
    return f"__class_{key[0]}_{key[1]}"


def _normalize(kind):
    return "byte" if kind == "enum" else kind


def _swap_pair(steps, hints, evidence):
    """Two saved member reads are then passed to a method returning the prior values.

    A second call on the same source object must consume those same two returned slots.
    This pattern is narrower than merely finding adjacent field names.
    """
    moves = [v for v in steps.values() if v[0] not in ("jump", "push", "pop", "return")]
    if len(moves) != 4:
        return {}
    save, number, first, second = moves
    if (save[0] != "set" or number[0] != "set" or save[1][0] != "member" or number[1][0] != "member"
            or save[2][0] != "on" or save[2][:2] != number[2][:2] or save[2][2][0] != "member"
            or number[2][2][0] != "member" or first[0] != "on" or second[:2] != first[:2]
            or first[2][:2] != ("call", 0x45) or first[2][:3] != second[2][:3]):
        return {}
    info = hints.get(first[2][1:3])
    if not info or info.get("name") != "ForceCardChangeLocation" or info.get("conditional"):
        return {}
    a, b = first[2][3], second[2][3]
    require(info["signature"] == ["num", "num", "byte", "num", "out:bool", "out:byte", "out:num"]
            and a[2:4] == [save[1], number[1]] and b[2:4] == a[5:7] and a[1] == b[1]
            and a[0][0] == b[0][0] == "on" and a[0][1] != b[0][1] == save[2][1]
            and a[0][2] == b[0][2] == a[1], "incomplete_location_exchange")
    loc, slot = save[2][2], number[2][2]
    require(len(loc) == len(slot) == 2 and slot[1] == loc[1]+1
            and len(evidence.adjacent.get(("location", "locationNumber"), ())) >= 2,
            "location_fields_not_adjacent")
    for j, word in enumerate(("location", "locationNumber"), 2):
        method = info["name"]
        aliases = evidence.roles.get((method, j, "member"), {})
        stem = _evidence.single(evidence.outputs.get((method, j+3), {}), "missing_location_output")
        require(set(aliases) == {word} and stem.casefold() == f"callfunc_{method}_old{word}".casefold(),
                "ambiguous_location_output")
    return {loc[1]: ("location", "byte"), slot[1]: ("locationNumber", "num")}


class Builder:
    def __init__(self, item, fields, routines, evidence, method, hints, default):
        self.item, self.fields, self.evidence = item, fields, evidence
        self.method, self.hints, self.default = method, hints, default
        self.fn = routines[method.get("graph", method["index"])]
        proposal = class_fields._suggest(method, fields, evidence.methods)
        self.name, self.support = proposal["name"], proposal["support"]
        require(self.name and proposal["declaration_labels"] == 1, "ambiguous_entry")
        self.graph = _paths.scope(self.fn, method)
        self.anchors = dict(fields["anchors"])
        require(self.anchors and not method["local_name"][1], "missing_local_rank")
        self._rank(method["local_name"][0], self.name)
        self.pair = _swap_pair(self.graph.body, hints, evidence)
        self.labels, self.origins = {}, {}
        self.externals, self.inputs, self.outputs, self.used_inputs = [], {}, {}, set()
        self.members, self.defaults, self.effects = {}, {}, []
        self._parameters()
        self._bind_calls()

    def _rank(self, index, stem):
        value = stem.casefold()
        require(self.anchors.setdefault(index, value) == value and symbol_evidence._ordered(self.anchors),
                "inconsistent_spelling_order")

    def _label(self, slot, stem, origin):
        require(slot in self.fn.types and stem and self.origins.setdefault(slot, origin) == origin,
                "untyped_or_reused_name")
        if not stem.startswith("__"):
            self._rank(slot[0], stem)
            value = _serial(stem, slot)
        else:
            value = stem
        require(self.labels.setdefault(slot, value) == value, "contradictory_local_labels")
        return value

    def _parameters(self):
        keys = novel._keys(self.method, self.fn)
        types = self.method["inputs"] + self.method["outputs"]
        require(len(keys) == len(set(keys)) == len(types) and all(keys), "incomplete_parameters")
        for j, (key, kind) in enumerate(zip(keys, types)):
            require(self.fn.types.get(key) == kind, "parameter_type_changed")
            values = self.evidence.formals.get((self.name, j), {})
            if j < len(self.method["inputs"]):
                if not values and self.method["kind"] == "event":
                    stem = f"__input_{j}"
                    self.externals.append(j)
                else:
                    stem = _evidence.single(values, "ambiguous_input")
                self.inputs[key] = self._label(key, stem, "input")
            else:
                stem = _evidence.single(values, "ambiguous_output")
                self.outputs[key] = self._label(key, stem, "result")

    def _bind_calls(self):
        for pc, node in self.graph.body.items():
            sites = [v for v in bytecode.walk(node) if v[0] == "call"]
            if not sites:
                continue
            require(len(sites) == 1, "nested_call")
            c, = sites
            key = c[1:3]
            info = self.hints.get(key)
            require(info and not info["eligible"] and not info["execution_verified"], "unresolved_callee")
            hits = [s for s in info["sites"] if s["routine"] == self.fn.index and s["pc"] == pc]
            require(len(hits) == 1, "callee_address_not_verified")
            name = info["name"]
            if c[1] == 0x45:
                self._rank(c[2], name)
                require(node[0] == "on" and node[2] == c and len(c[3]) == len(info["signature"])
                        and [j for j, v in enumerate(info["signature"]) if v.startswith("out:")]
                        == info["outputs"] and not info.get("adapter"), "unknown_shared_shape")
                for j in info["outputs"]:
                    slot = c[3][j]
                    require(slot[0] == "var" and self.fn.types.get(slot[1]) == info["signature"][j][4:],
                            "invalid_shared_output")
                    stem = _evidence.single(self.evidence.outputs.get((name, j), {}), "shared_variable_missing")
                    require(stem.casefold().startswith("callfunc_" + name.casefold() + "_"), "unknown_output_stem")
                    self._label(slot[1], stem, name)
            else:
                require(c[1] in (0x1c, 0x68) and c[2] < 0 and not info.get("library")
                        and info["assignment"] == (node[0] == "set"), "unsupported_native_shape")
                values, = [s["values"] for s in info["locals"] if s["routine"] == self.fn.index and s["pc"] == pc]
                for v in values:
                    param = v["parameter"]
                    arg = node[1] if param is None else c[3][param]
                    require(arg == ("var", (v["index"], v["suffix"])) and self.fn.types[arg[1]] == v["kind"]
                            and self._label(arg[1], v["base"], name) == v["name"], "native_destination_changed")
            self.effects.append(dict(pc=pc, opcode=c[1], reference=c[2], declaration=info.get("declaration"),
                                     name=name, outputs=info["outputs"], conditional=info["conditional"],
                                     evidence=info["evidence"]))
        require(self.effects, "no_effect_calls")

    def _member(self, node, kind, role=None, *, writing=False):
        key = class_fields._member_key(node)
        matches = [f for f in self.fields["members"] if (f["index"], f["suffix"]) == key]
        require(len(matches) == 1, "ambiguous_field_owner")
        prop = matches[0]
        if prop["scope"] == "class":
            require(_normalize(prop["kind"]) == kind and kind in ("bool", "byte", "num"), "class_type")
            value = _field(key)
            if self.default and self.default["index"] == key[0] and not key[1]:
                support = self.evidence.defaults
                require(kind == "num" and len(support) >= 2 and all(s["matches"] for s in support.values()),
                        "unverified_default_layout")
                self.defaults[value] = self.default["value"]
        else:
            require(prop["scope"] == "inherited" and not key[1] and not writing, "invalid_inherited_access")
            if prop["name"] == "cardFunction" and kind == "library":
                value = "cardFunction"
            elif prop["name"] == "cardID" and kind == "num":
                require(len(self.evidence.adjacent.get(("cardFunction", "cardID"), ())) >= 2, "weak_id_role")
                value = "cardID"
            elif key[0] in self.pair and self.pair[key[0]][1] == kind:
                value = self.pair[key[0]][0]
            elif role and kind == "byte":
                value = _evidence.single(self.evidence.roles.get(role, {}), "unknown_byte_member")
                require(value == "side", "unknown_side_member")
            else:
                raise ValueError("unknown_inherited_member")
            self._rank(key[0], value)
        require(self.members.setdefault(key, (value, kind)) == (value, kind), "changed_member_type")
        return dict(var=value, scope="instance")

    def _local(self, node, kind, *, reading=True):
        key = node[1]
        require(node[0] == "var" and self.fn.types.get(key) == kind and key in self.labels, "untagged_local")
        if reading and key in self.inputs:
            self.used_inputs.add(list(self.inputs).index(key))
        return dict(var=self.labels[key], scope="local")

    def _read(self, node, kind, role=None):
        require(kind in ("object", "num", "byte", "bool", "string_like", "library"), "unsupported_pin_type")
        if node[0] == "var":
            return self._local(node, kind)
        if node[0] == "self":
            require(kind == "object", "unexpected_self")
            return {"self": True}
        if node[0] == "member":
            return self._member(node, kind, role)
        if node[0] == "on":
            require(node[2][0] == "member", "unknown_context")
            prop = self._member(node[2], kind, role)
            require(not prop["var"].startswith("__class_"), "foreign_class_field")
            return dict(prop, ctx=self._read(node[1], "object"))
        require(node[0] == "const", "unsupported_expression")
        label = {"object": (type(None), "none"), "num": (int, "int"), "byte": (int, "int"),
                 "bool": (bool, "bool"), "string_like": (str, "str")}.get(kind)
        require(label and type(node[1]) is label[0] and (kind != "byte" or 0 <= node[1] < 256),
                "literal_kind_changed")
        return {label[1]: True if node[1] is None else node[1]}

    def _call(self, pc, expr, *, assignment=False):
        receiver = None
        if expr[0] == "on":
            _, receiver, expr = expr
        require(expr[0] == "call", "unsupported_call_context")
        info = self.hints[expr[1:3]]
        name, shared = info["name"], expr[1] == 0x45
        if shared:
            require(not assignment and receiver and receiver[0] == "member", "wrong_shared_receiver")
            expected = [k.removeprefix("out:") for k in info["signature"]]
        else:
            site, = [s for s in info["sites"] if s["routine"] == self.fn.index and s["pc"] == pc]
            require(assignment == info["assignment"] and (not assignment or expr[1] == 0x68),
                    "unreviewed_expression")
            expected = [k for _, k in site["parameters"][:len(expr[3])]]
        args, outs = [], []
        for j, (value, kind) in enumerate(zip(expr[3], expected, strict=True)):
            if j in info["outputs"]:
                arg = self._local(value, kind, reading=False)
                outs.append(dict(param=j, slot=arg["var"]))
            else:
                arg = self._read(value, kind, (name, j, value[0]))
            args.append(arg)
        opcode = "math" if expr[1] == 0x68 else "call"
        if assignment:
            require(not outs and not receiver, "unexpected_expression_output")
            return {opcode: name, "args": args}
        result = dict(op=opcode, fn=name, args=args, outs=outs)
        if receiver:
            result["recv"] = self._read(receiver, "library" if shared else "object")
        return result

    def _step(self, pc, node):
        op = node[0]
        if op in ("call", "on"):
            return self._call(pc, node)
        if op == "set":
            dst, src = node[1:]
            if dst[0] == "member":
                k = class_fields._member_key(dst)
                props = [m for m in self.fields["members"] if (m["index"], m["suffix"]) == k]
                require(len(props) == 1 and props[0]["scope"] == "class", "inherited_write")
                kind = _normalize(props[0]["kind"])
                dest = self._member(dst, kind, writing=True)
            else:
                require(dst[0] == "var" and dst[1] in self.fn.types, "unknown_assignment")
                kind = self.fn.types[dst[1]]
                dest = self._local(dst, kind, reading=False)
            result = self._call(pc, src, assignment=True) if src[0] == "call" else self._read(src, kind)
            return dict(op="set", dst=dest["var"], dst_scope=dest["scope"], src=result)
        flow_ops = {"return": "return", "jump": "jump", "push": "pushFlow", "pop": "popFlow",
                    "unless": "jumpIfNot", "pop_unless": "popFlowIfNot"}
        require(op in flow_ops and (op != "return" or node[1] == ("const", None)), "unreviewed_opcode")
        row = dict(op=flow_ops[op])
        if op in ("push", "jump", "unless"):
            row["to"] = node[1]
        if op in ("unless", "pop_unless"):
            row["cond"] = self._read(node[-1], "bool")
        return row

    def build(self):
        rows = {pc: dict(i=pc, bo=pc, **self._step(pc, node)) for pc, node in sorted(self.graph.body.items())}
        require(len(set(self.labels.values())) == len(self.labels), "aliased_locals")
        initial = list(self.inputs.values())
        returns = list(self.outputs.values())
        exits = _paths.check(self.graph, rows, initial, returns, self.defaults)
        program = dict(asset=self.item["asset"], definition=compiler.definition(self.item),
                       steps=[], entrypoints={}, locals={}, local_inputs={}, local_outputs={})
        if self.defaults:
            program["instance_defaults"] = dict(self.defaults)
        if self.method["kind"] == "event":
            program["steps"] = [*self.graph.prefix, *rows.values()]
            program["entrypoints"][self.name] = self.graph.entry[0]
        else:
            program["locals"][self.name] = list(rows.values())
            program["local_inputs"][self.name] = initial
            program["local_outputs"][self.name] = returns
        projection = novel._projection(program, self.name)
        closure = flow.scope(program, self.name)
        require([r["bo"] for r in projection] == list(rows)
                and closure["included"] == [self.name], "closure_not_self_contained")
        effects = sorted(self.effects, key=lambda r: r["pc"])
        hint = dict(name=self.name, kind=self.method["kind"], owner=self.fn.index,
                    wrapper=self.method["index"], entry=self.graph.entry[0], entry_support=self.support,
                    branches=sorted(self.graph.branches), exits=exits, addresses=list(rows), inputs=initial,
                    outputs=returns, used_inputs=sorted(self.used_inputs), external_inputs=sorted(
                        self.used_inputs & set(self.externals)), effects=effects,
                    members=[dict(index=k[0], suffix=k[1], name=v[0], kind=v[1])
                             for k, v in sorted(self.members.items())],
                    default=self.default if self.defaults else None,
                    conditional=any(v["conditional"] for v in effects),
                    program_sha256=digest(program), program=program,
                    whole_card=False, eligible=False, execution_verified=False,
                    normal_play_verified=False, evidence="inferred")
        return hint, self.graph
