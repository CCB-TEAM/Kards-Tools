"""Lower complete, isolated candidate entries with typed native queries and integer guards."""
from dataclasses import dataclass

from .. import bytecode, class_fields, novel_candidates, result_slots, symbol_evidence
from ..bytecode import require
from ..entry_conditions import graph, project
from ..entry_collections import structure
from . import evidence


EQUAL = "EqualEqual_IntInt"
GREATER = "Greater_IntInt"
AT_LEAST = "GreaterEqual_IntInt"
PAIR = (GREATER, AT_LEAST)
BUFF, ABILITY = evidence.ABILITIES
ALLOWED_SHARED = {"ChangeOperationCost": 41, "DamageCard": 51, "GetLocationCardBySide": 143,
                  "DiscardRandomCardFromHand": 60, result_slots.DRAW: 64, evidence.TURN: 157}


class _Graph(graph.Graph):
    def verify_assignments(self, rows, seeds):
        # The parent analysis only tracks locals. Class writes must have been
        # checked separately, with externally seeded fields made explicit.
        local = {}
        for pc, row in rows.items():
            if row.get("dst_scope") != "instance":
                local[pc] = row
                continue
            require(row["op"] == "set" and row["dst"].startswith("__flag_")
                    and row["src"].get("bool") is False, "unknown_member_change")
            local[pc] = {k: v for k, v in row.items() if k not in ("dst", "dst_scope")}
        super().verify_assignments(local, seeds)


@dataclass
class Context:
    rules: object
    votes: object
    multi: dict
    profiles: dict
    formals: dict | None = None


class Project(project.Project):
    def __init__(self, context, export, method, name, solution, details, fields, alternative):
        self.solution, self.details, self.fields = solution, details, fields
        self.ranks = evidence._ranks(export, solution)
        self.profiles = context.profiles
        self.alternative = alternative
        self.used_alternatives = []
        self.declarations = []
        self.provenance, self.flags = [], set()
        self.per_site = evidence.inspect(export, complete=False)
        options = {key: symbol_evidence._row(key, export.calls.groups[key], candidates,
                   solution.compatible.get(key), key in solution.conflict, context.rules.schema.model)
                   for key, candidates in solution.choices.items()}
        super().__init__(context.rules, export, method, name, options, None, context.votes, context.multi)
        self.normalized = []
        for j in sorted(self.unbound_inputs):
            slot = self.keys[j]
            formal = evidence.formal(name, j, slot, context.formals or {}, self.ranks)
            if formal and formal["alias"] not in self.inputs.values():
                self.inputs[slot] = formal["alias"]
                self.unbound_inputs.remove(j)
                self.normalized.append(formal)
        self.graph = _Graph(self.fn, self.pc)
        require(not self.graph.loops, "loop_not_supported")

    def _flag(self, node):
        prop = structure.member(self.export, node)
        require(prop["scope"] == "class" and prop["kind"] == "bool", "flag_type")
        key = "__flag_%d_%d" % (prop["index"], prop["suffix"])
        self.flags.add(key)
        return key

    def _read(self, node, expected):
        if node[0] == "member" and expected == "bool":
            return dict(scope="instance", var=self._flag(node))
        if expected == "num" and node[0] == "member" and node[1] in self.fields:
            return self._inherited(node, self.fields[node[1]]["name"])
        return super()._read(node, expected)

    def _choose(self, pc, call):
        tag = call[1:3]
        sites = [v for v in self.per_site.get(tag, ()) if v.owner == self.fn.index and v.pc == pc]
        require(len(sites) == 1 and tag not in self.solution.conflict, "unsupported_operand")
        use = sites[0]
        row = self.details.get(tag, {})
        name, proof = None, None
        if row.get("status") == "inferred":
            proof = "narrowed" if len(row["baseline"]) > 1 else "prior"
            name = row["name"]
        elif row.get("form_hypothesis") == BUFF:
            name, proof = BUFF, "form"
        elif row.get("field_hypothesis") and row["field_hypothesis"]["sufficient"]:
            name, proof = row["field_hypothesis"]["name"], "field_role"
        elif (row.get("field_hypothesis") and not row["field_hypothesis"]["sufficient"]
              and set(row["candidates"]) == set(PAIR) and self.alternative in PAIR):
            name, proof = self.alternative, "paired"
            self.used_alternatives.append(pc)
        elif len(self.solution.names(tag)) == 1:
            choice, = self.solution.names(tag)
            if self.solution.unique(tag, choice):
                name, proof = choice, "site"
        require(name and name in self.solution.names(tag), "ambiguous_operand")
        profile = self.profiles.get((tag[0], name, len(use.pins)))
        require(profile and profile.outputs == {(use.output_index,)}, "unconfirmed_slot")
        count = len(profile.shapes.get(use.shape, ()))
        require(proof == "paired" or count >= 2, "unconfirmed_input_form")
        require(all(a.startswith(("callfunc_", "k2node_switch")) for a in profile.aliases)
                and any(evidence.positioned(self.anchors, use.destination[0], a)
                        for a in profile.aliases), "unsupported_result_name")
        self.provenance.append(dict(pc=pc, name=name, evidence=proof, receiver=use.receiver,
                                    role=use.output_index, shape_support=count, result_type=use.result_type,
                                    direct_branch=use.branch, source_reference=tag[1]))
        return name

    def _native(self, pc, call, receiver=None):
        name = self._choose(pc, call)
        require(name in (*evidence.ABILITIES, evidence.OPPOSITE), "unknown_native")
        actual = call[3]
        row = dict(op="call", fn=name)
        if receiver is not None:
            require(class_fields._local(self.fn, receiver, "object"), "native_receiver")
            row["recv"] = self._read(receiver, "object")
        args = []
        if name == ABILITY:
            require(actual[0][0] == "const" and isinstance(actual[0][1], str)
                    and 1 <= len(actual[0][1]) <= 64, "unknown_ability")
            args.append(dict(str=actual[0][1]))
        if name in evidence.ABILITIES:
            args.append(self._member(actual[len(args)], "cardID"))
        require(len(actual) == len(args) + 1, "arity")
        kind = "byte" if name == evidence.OPPOSITE else "bool"
        slot = self._assign(actual[-1], kind, name)
        outs = [dict(param=len(args), slot=slot)]
        self.effects.append(dict(pc=pc, name=name, reference=call[2], outs=[len(args)]))
        args.append(dict(var=slot, scope="local"))
        return dict(row, args=args, outs=outs)

    def _set(self, pc, node):
        if node[0] != "set":
            raise ValueError("unknown_assignment")
        _, dest, expr = node
        if dest[0] == "member":
            require(expr[0] == "const" and expr[1] is False, "non_boolean_write")
            return dict(op="set", dst=self._flag(dest), dst_scope="instance", src={"bool": False})
        require(expr[:2] == ("call", symbol_evidence.MATH), "unknown_operator")
        name = self._choose(pc, expr)
        if name == "IsValid":
            require(len(expr[3]) == 1, "validation_arity")
            args = [self._read(expr[3][0], "object")]
        else:
            require(name in (EQUAL, *PAIR) and len(expr[3]) == 2, "unsupported_test")
            a, b = expr[3]
            if name == EQUAL:
                require(a[0] == "on" and a[2] == b and b[0] == "member", "unconfirmed_identity")
            elif self.provenance[-1]["evidence"] == "paired":
                require(a[0] == "var" and self.origins.get(a[1]) == evidence.TURN
                        and b[0] == "member" and b[1] in self.fields, "not_turn_comparison")
            else:
                require(a[0] == "member" and a[1] in self.fields and b[0] == "const"
                        and type(b[1]) is int and b[1] == 0, "unsupported_field_comparison")
            args = [self._read(v, "num") for v in expr[3]]
        require(self.math.setdefault(expr[2], name) == name, "operator_conflict")
        key = self._assign(dest, "bool", name)
        return dict(op="set", dst=key, dst_scope="local", src=dict(math=name, args=args))

    def _shared_output(self, pc, call, label, expected):
        """Use the result role and lexical neighborhood as independent constraints."""
        key = call[1:3]
        roles = self.schema.contracts[label]
        require(roles["status"] == "matched" and len(roles["expected"]) == 1
                and self.solution.unique(key, label), "no_output_contract")
        slot, = roles["expected"]
        output = call[3][slot]
        require(class_fields._local(self.fn, output, "num") and output[1] not in self.keys
                and output[1] not in (*self.fn.inputs, *self.fn.outputs), "untyped_shared_output")
        uses = [at for at, statement in self.fn.steps.items()
                for ref in bytecode.walk(statement) if ref == output]
        require(uses.count(pc) == 1 and not any(op[0] == "set" and op[1] == output
                                              for op in self.fn.steps.values()), "overwritten_result")
        if label == evidence.TURN:
            order = list(self.fn.steps)
            guard = order[order.index(pc)+1]
            statement = self.fn.steps[guard]
            require(uses == [pc, guard] and class_fields._math(statement, 2)
                    and statement[2][3][0] == output, "unknown_turn_result_use")
        else:
            require(label == "DiscardRandomCardFromHand" and uses == [pc], "unresolved_discard_output")
        candidates = self.solution.compatible[key]
        accepted = []
        table = self.schema.model.table.get((key[0], "member", len(call[3])+1), {})
        for i in candidates:
            signature = self.schema.model.library[i]
            if [j for j, (_, out, _) in enumerate(signature) if out] != [slot]:
                continue
            if not novel_candidates._overlap(self.ranks, key[1], self.schema.declaration_order, i):
                continue
            aliases = [m.outputs.get(slot) for name, m in table.items()
                       if i in self.schema.model.association.get(name, ())]
            if aliases and all(aliases) and not any(evidence.positioned(self.ranks, output[1][0], a)
                                                    for a in aliases):
                continue
            accepted.append(i)
        require(accepted == [expected], "declaration_still_ambiguous")
        self.options[key] = dict(self.options[key], shared_slots=accepted)
        self.declarations.append(dict(pc=pc, name=label, result_slot=slot, raw=candidates,
                                      by_role=accepted, output_read=len(uses) > 1))

    def _lower(self, pc, node):
        if node[:2] == ("call", symbol_evidence.IMPORT):
            return self._native(pc, node)
        if node[0] == "on" and node[2][:2] == ("call", symbol_evidence.IMPORT):
            return self._native(pc, node[2], node[1])
        if node[0] == "on":
            require(node[2][:2] == ("call", symbol_evidence.DYNAMIC), "unknown_callee")
            option = self.options.get(node[2][1:3], {})
            label = option.get("name")
            expected = ALLOWED_SHARED.get(label)
            require(expected and self.solution.slots(node[2][1:3], label) == [expected], "not_in_scope")
            if label in (evidence.TURN, "DiscardRandomCardFromHand"):
                self._shared_output(pc, node[2], label, expected)
        if node[0] == "call":
            raise ValueError("unknown_dependency")
        return super()._lower(pc, node)

    def build(self):
        entry, program = super().build()
        require(self.provenance and any(v["name"] in (*evidence.ABILITIES, EQUAL) for v in self.provenance),
                "no_new_operand")
        require(len(self.used_alternatives) == int(self.alternative is not None), "not_one_comparison")
        entry.update(operands=self.provenance, flags=sorted(self.flags), alternative=self.alternative,
                     automation_enabled=False, normal_play_verified=False, result_uses=self.declarations,
                     normalized_inputs=[r for r in self.normalized if r["index"] in self.used_inputs])
        return entry, program


def candidates(context, export, solution, details, fields):
    for method in export.fields["methods"]:
        if method["kind"] != "event":
            continue
        name = class_fields._suggest(method, export.fields, context.rules.schema.methods)["name"]
        if not name:
            continue
        try:
            fn = export.routines[method["graph"]]
            scope = graph.Graph(fn, method["entry"])
            variants = [tag for tag, d in details.items() if d["field_hypothesis"]
                        and not d["field_hypothesis"]["sufficient"] and set(d["candidates"]) == set(PAIR)
                        and any(v["owner"] == fn.index and v["pc"] in scope.body for v in d["sites"])]
            require(len(variants) <= 1, "multiple_alternatives")
            plans = []
            for choice in PAIR if variants else (None,):
                builder = Project(context, export, method, name, solution, details, fields, choice)
                entry, program = builder.build()
                plans.append((entry, program, builder.graph))
            if variants:
                first, second = [v[1]["steps"] for v in plans]
                delta = [(a, b) for a, b in zip(first, second, strict=True) if a != b]
                require(len(delta) == 1, "multiple_changes")
                (x, y), = delta
                require(x["src"]["math"] == GREATER and dict(x, src=dict(x["src"], math=AT_LEAST)) == y,
                        "different_guard")
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            yield method, name, str(exc)[:120], None
        else:
            yield method, name, "", plans
