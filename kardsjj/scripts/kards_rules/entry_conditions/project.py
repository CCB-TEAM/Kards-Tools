"""Narrow candidate lowering for complete controlled paths with real return slots."""
from .. import (bytecode, class_fields, compiler, flow, novel_candidates as novel,
                result_slots, symbol_evidence as symbols)
from ..bytecode import require
from ..entry_extensions import recovery
from .evidence import CHOOSE, DAMAGE, LOCATION, MULTIPLE, OTHER, location_add
from .graph import Graph


def _local(key):
    return dict(var=recovery._temp(key), scope="local")


class Project(recovery.Extended):
    def __init__(self, evidence, export, method, name, options, literals, votes, multi):
        super().__init__(evidence, export, method, name, options, literals)
        self.votes, self.multi = votes, multi
        self.graph = Graph(self.fn, self.pc)
        self.origins, self.math, self.local_programs = {}, {}, {}
        self.contract_only, self.positions = [], []
        self.loop_ops = {}
        for loop in self.graph.loops:
            votes.check("loop", ("Add_IntInt", "LessEqual_IntInt"))
            self.loop_ops.update({loop.increment: "Add_IntInt", loop.check: "LessEqual_IntInt"})

    def _assign(self, pin, kind, origin, *, repeat=False):
        require(pin[0] == "var" and self.fn.types.get(pin[1]) == kind and pin[1] not in self.keys
                and pin[1] not in self.fn.inputs and pin[1] not in self.fn.outputs, "destination_type")
        key = pin[1]
        if key in self.scratch:
            require(repeat and self.origins.get(key) == origin and self.temp_types.get(key) == kind,
                    "reused_temporary")
        self.temp_types[key] = kind
        self.scratch.add(key)
        self.origins[key] = origin
        return recovery._temp(key)

    def _inherited(self, node, label):
        key = class_fields._member_key(node)
        require(not key[1] and any((r["index"], r["suffix"]) == key and r["scope"] == "inherited"
                                   for r in self.export.fields["members"]), "unknown_field_owner")
        require(self.member_names.setdefault(key, label) == label
                and self.anchors.setdefault(key[0], label.casefold()) == label.casefold()
                and symbols._ordered(self.anchors), "field_order")
        return self._member(node, label)

    def _read(self, node, expected):
        if (node[0] == "var" and expected == "string_like" and node[1] not in self.temp_types
                and self.methods.get(self.active[1:3]) == result_slots.HAND and node is self.active[3][7]):
            self.votes.check("hand_text", "Temp_text_Variable")
            key = node[1]
            require(self.fn.types.get(key) == expected and key not in self.keys
                    and key not in self.fn.inputs and key not in self.fn.outputs
                    and sum(x == node for expr in self.fn.steps.values() for x in bytecode.walk(expr)) == 1
                    and self.anchors.setdefault(key[0], "temp_text_variable") == "temp_text_variable"
                    and symbols._ordered(self.anchors), "hand_text_scope")
            self.defaults.append(recovery._temp(key))
            return _local(key)
        raw = super()._read(node, expected)
        if expected == "list":
            require(node[0] == "var" and self.origins.get(node[1]) == "id_array", "unknown_list")
            raw["element_type"] = "Int"
        return raw

    def _standalone(self, pc, node):
        require(node[2] < 0 or node[1] == 0x1B, "unbound_local_call")
        if node[1] == symbols.IMPORT:
            option = self.options.get(node[1:3])
            require(option and option["status"] == "unique" and option["exact_support"] >= 2,
                    "unresolved_import")
            label = option["name"]
            require(label in (CHOOSE, OTHER) and len(node[3]) == 1, "unsupported_import")
            self.votes.check("byte_query", label)
            slot = self._assign(node[3][0], "byte", label)
            args = [dict(var=slot, scope="local")]
        else:
            require(node[1] == 0x1B and len(node[3]) == 2, "unsupported_local_call")
            target = bytecode.class_names(self.export.routines).get((node[2], 0))
            matches = [m for m in self.export.fields["methods"] if m["index"] == target and m["kind"] == "override"]
            require(len(matches) == 1, "local_dispatch")
            method = matches[0]
            label = class_fields._suggest(method, self.export.fields, self.schema.methods)["name"]
            require(label == DAMAGE and method["inputs"] == ["object"] and method["outputs"] == ["num"],
                    "local_declaration")
            _, program = novel._Entry(self.schema, self.export, method, label, self.options).build()
            novel.evaluate_constant(program, label)
            self.local_programs[label] = program
            slot = self._assign(node[3][1], "num", label)
            args = [self._read(node[3][0], "object"), dict(var=slot, scope="local")]
        self.effects.append(dict(pc=pc, name=label, reference=node[2], outs=[len(args) - 1]))
        return dict(op="call", fn=label, args=args, outs=[dict(slot=slot, param=len(args) - 1)])

    def _typed_special(self, pc, raw, option):
        """For a previously unseen origin combination require a full typed declaration.

        The prior role map alone does not prove these calls. A different receiver,
        a missing output, or a different path feeding a parameter is rejected.
        """
        node, call = raw[1], raw[2]
        label = option["name"]
        contract = self.schema.contracts.get(label)
        require(contract and contract["status"] == "matched" and contract["cards"] >= 2
                and len(contract["routines"]) == 1, "unknown_special_contract")
        routine = contract["routines"][0]
        pins = self.schema.model.library[routine]
        require(len(pins) == len(call[3]) and len(call[3]) > 2 and
                option["status"] == "unique" and self._member(node, "cardFunction"), "unknown_call")
        if label == result_slots.BOARD:
            arg = call[3][0]
            require(label in self.proof.verified and self.proof.verified[label]["routine"] == routine
                    and option["shared_slots"] == [routine], "board_declaration")
            if arg[0] == "member":
                require(self.schema.member_roles.get((label, 0, "member")) == ("side", "byte"), "side_scope")
                self._inherited(arg, "side")
            else:
                require(arg[0] == "var" and self.origins.get(arg[1]) == OTHER, "side_not_produced")
        elif label == MULTIPLE:
            require(routine == self.multi["wrapper"] and call[3][0][0] == call[3][1][0] == "var"
                    and self.origins.get(call[3][0][1]) == "id_array" and self.origins.get(call[3][1][1]) == DAMAGE
                    and self.schema.arrays.get((label, 0)) == self.schema.arrays.get((label, 3)) == "Int",
                    "multiple_argument_roles")
        else:
            raise ValueError("unsupported_origin_combination")
        require([candidate for candidate in option["shared_slots"]
                 if novel._overlap(self.anchors, call[2], self.schema.declaration_order, candidate)] == [routine],
                "multiple_declaration_matches")
        require(self.anchors.setdefault(call[2], label.casefold()) == label.casefold()
                and symbols._ordered(self.anchors), "method_rank")
        self.active, self.methods[call[1:3]] = call, label
        args, outs = [], []
        for i, (arg, (kind, out, _)) in enumerate(zip(call[3], pins, strict=True)):
            if not out:
                args.append(self._read(arg, kind))
                continue
            slot = self._assign(arg, kind, label)
            dest = dict(var=slot, scope="local")
            if kind == "list":
                dest["element_type"] = "Int"
            args.append(dest)
            outs.append(dict(param=i, slot=slot))
        positions = [v["param"] for v in outs]
        require(positions == contract["expected"], "special_output")
        self.contract_only.append(pc)
        self.effects.append(dict(pc=pc, name=label, shared_routine=routine, reference=call[2], outs=positions))
        return dict(op="call", fn=label, recv=self._member(node, "cardFunction"), args=args, outs=outs)

    def _shared(self, pc, raw):
        require(raw[1][0] == "member" and raw[2][:2] == ("call", symbols.DYNAMIC), "unknown_receiver")
        call = raw[2]
        option = self.options.get(call[1:3])
        require(option and option.get("name"), "unknown_method")
        if option["exact_support"] < 2:
            row = self._typed_special(pc, raw, option)
        else:
            row = self._effect(pc, raw)
        for out in row["outs"]:
            key = call[3][out["param"]][1]
            self.origins[key] = row["fn"]
        return row

    def _set(self, pc, node):
        _, dest, expr = node
        if node[0] == "set_array":
            require(1 <= len(expr) <= 16 and all(x[0] == "on" and x[2][0] == "member" for x in expr),
                    "unknown_array_body")
            label = self._assign(dest, "list", "id_array")
            return dict(op="setArray", dst=label, dst_scope="local", values=[self._read(v, "num") for v in expr])
        if any(pc in (loop.start, loop.copy) for loop in self.graph.loops):
            label = self._assign(dest, "num", "counter", repeat=True)
            return dict(op="set", dst=label, dst_scope="local", src=self._read(expr, "num"))
        require(expr[:2] == ("call", symbols.MATH) and expr[2] < 0, "unsupported_assignment")
        match = self.options.get(expr[1:3])
        require(match and match["candidates"], "unknown_operator")
        args = expr[3]
        if pc in self.loop_ops:
            operator = self.loop_ops[pc]
            arguments = [self._read(v, "num") for v in args]
            kind = "bool" if operator == "LessEqual_IntInt" else "num"
        elif location_add(node, self.origins):
            self.votes.check("location", ("locationNumber", "Add_IntInt"))
            obj, field = args[0][1:]
            arguments = [dict(self._inherited(field, "locationNumber"), ctx=self._read(obj, "object")),
                         self._read(args[1], "num")]
            operator, kind = "Add_IntInt", "num"
            self.positions.append(pc)
        elif (len(args) == 2 and args[0][0] == "var" and self.origins.get(args[0][1]) == CHOOSE
              and args[1][0] == "const" and type(args[1][1]) is int and args[1][1] in (0, 1)):
            self.votes.check("choice", "NotEqual_ByteByte")
            operator, kind = "NotEqual_ByteByte", "bool"
            arguments = [self._read(v, "byte") for v in args]
        elif match["name"] == "IsValid" and len(args) == 1 and match["exact_support"] >= 2:
            operator, kind = "IsValid", "bool"
            arguments = [self._read(args[0], "object")]
        else:
            raise ValueError("unsupported_math")
        require(operator in match["candidates"] and self.math.setdefault(expr[2], operator) == operator,
                "inconsistent_operator")
        label = self._assign(dest, kind, operator, repeat=operator == "NotEqual_ByteByte")
        return dict(op="set", dst=label, dst_scope="local", src=dict(math=operator, args=arguments))

    def _lower(self, pc, node):
        if node[0] == "on":
            return self._shared(pc, node)
        if node[0] == "call":
            return self._standalone(pc, node)
        if node[0] in ("set", "set_array"):
            return self._set(pc, node)
        basic = {"push": "pushFlow", "pop": "popFlow", "jump": "jump", "return": "return",
                 "unless": "jumpIfNot", "pop_unless": "popFlowIfNot"}
        require(node[0] in basic, "unsupported_instruction")
        row = dict(op=basic[node[0]])
        if node[0] in ("push", "jump", "unless"):
            row["to"] = node[1]
        if node[0] in ("unless", "pop_unless"):
            row["cond"] = self._read(node[-1], "bool")
        return row

    def _names(self):
        if not self.used_names:
            return []
        # The name permutation covers the whole asset. Names that a different
        # event consumes must also be in verified spawn-name positions.
        justified = set()
        for fn in self.export.routines.values():
            for _, call in bytecode.calls(fn):
                option = self.options.get(call[1:3], {})
                label = option.get("name")
                if option.get("status") != "unique" or label not in recovery.SPAWN_NAMES:
                    continue
                proof = self.proof.verified.get(label)
                if (not proof or option["shared_slots"] != [proof["routine"]]
                        or len(call[3]) != len(proof["signature"])):
                    continue
                ref = call[3][recovery.SPAWN_NAMES[label]]
                if ref[0] == "name":
                    justified.add(ref)
        require(self.literals.mapping.keys() == justified, "unjustified_name")
        return sorted(self.literals.mapping[node] for node in self.used_names)

    def build(self):
        require(self.graph.branches or any(class_fields._math(s, 2) for s in self.graph.body.values()),
                "not_a_condition_or_position")
        rows = {pc: dict(i=pc, bo=pc, **self._lower(pc, node)) for pc, node in self.graph.body.items()}
        require(self.effects and (self.graph.branches or self.positions), "not_an_extension")
        self.graph.verify_assignments(rows, set(self.inputs.values()) | set(self.defaults))
        steps = self.graph.prefix + [rows[pc] for pc in sorted(rows)]
        program = dict(asset=self.export.item["asset"], definition=compiler.definition(self.export.item),
                       entrypoints={self.name: self.pc}, steps=steps,
                       locals={}, local_inputs={}, local_outputs={})
        for name, body in self.local_programs.items():
            for table in ("locals", "local_inputs", "local_outputs"):
                program[table][name] = body[table][name]
        require(set(flow.scope(program, self.name)["included"]) == {self.name, *self.local_programs},
                "unexpected_dependency")
        require({x["bo"] for x in novel._projection(program, self.name)} == set(rows), "flow_changed")
        entry = dict(name=self.name, owner=self.fn.index, kind="event", entry=self.pc, grade="yellow",
                     evidence="inferred", whole_card=False, execution_verified=False, effects=self.effects,
                     inputs=list(self.inputs.values()), used_inputs=sorted(self.used_inputs),
                     external_inputs=sorted(self.used_inputs & self.unbound_inputs), outputs=[],
                     branches=sorted(self.graph.branches), positions=self.positions,
                     counters=[dict(pc=x.branch, lower=x.lower, upper=x.upper) for x in self.graph.loops],
                     operators=sorted(set(self.math.values())), locals=sorted(self.local_programs),
                     destinations=self._names(), uninitialized_temporaries=self.defaults,
                     declaration_only=self.contract_only, projected_sha256=novel._digest(program))
        return entry, program


def project(export, evidence, votes, multi, literals):
    schema = evidence.schema
    options = None
    for method in export.fields["methods"]:
        if method["kind"] != "event":
            continue
        name = class_fields._suggest(method, export.fields, schema.methods)["name"]
        if not name:
            continue
        if options is None:
            options = {(r["opcode"], r["reference"]): r for r in symbols._rows(export.calls, schema.model)}
        try:
            builder = Project(evidence, export, method, name, options, literals, votes, multi)
            entry, program = builder.build()
        except ValueError as exc:
            yield method, str(exc), None, None, None
        else:
            yield method, "", entry, program, builder.graph
