"""Small typed extensions to isolated entry reconstruction."""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace

from .. import (bytecode, class_fields, compiler, flow, novel_candidates as novel,
                result_slots, symbol_evidence as symbols)
from ..bytecode import require
from ..selection_scenes import fixed_pool


SELECTOR = "GetChooseSpawnCards"
LOOKUP = "GetStaticCard"
SPAWN_NAMES = {result_slots.BOARD: 2, result_slots.HAND: 1, result_slots.DECK: 1}


def _lookup(fn, node):
    return (node[0] == "set" and node[1][0] == "var" and fn.types.get(node[1][1]) == "object"
            and node[2][:2] == ("call", symbols.MATH) and node[2][2] < 0
            and len(node[2][3]) == 1 and node[2][3][0][0] == "name")


@dataclass
class Evidence:
    schema: object
    verified: dict
    lookup_cards: int
    lookup_count: int
    defaults: int


def learn(samples, library, proof):
    """Only names/roles from other cards, with a separately read current contract."""
    schema = novel._learn(samples, library)
    contracts, verified = dict(schema.contracts), {}
    for name, signature in proof.items():
        inferred = contracts.get(name)
        if not inferred or inferred["routines"] != [signature["routine"]]:
            continue
        roles = [(("out:" if out else "") + typ) for typ, out, _ in library[signature["routine"]]]
        if (roles != signature["signature"] or inferred["expected"] != signature["slots"]
                or inferred["cards"] < 2 or set(inferred["arities"]) != {len(roles)}):
            continue
        # Only the independently audited omissions and the known over-broad
        # location annotation are eligible. Never use arbitrary old slots.
        if any(not group["valid_slots"] or not (group["slots"] == signature["slots"] or
               (not group["slots"] and name != result_slots.MOVE) or
               (name == result_slots.MOVE and group["slots"] == [2, 3, 4, 5, 6]))
               for group in inferred["observed"]):
            continue
        verified[name] = signature
        contracts[name] = dict(inferred, status="matched")
    examples, defaults = defaultdict(set), defaultdict(set)
    total = Counter()
    for key, sample in samples.items():
        for idx, fn in sample.export.routines.items():
            if idx in sample.names.detached:
                continue
            for node in fn.steps.values():
                if _lookup(fn, node):
                    method = sample.names.name(node[2])
                    examples[method].add(key)
                    total[method] += 1
                if (node[0] == "on" and node[2][:2] == ("call", symbols.DYNAMIC)
                        and sample.names.name(node[2]) == result_slots.BOARD):
                    arg = node[2][3][4]
                    if arg[0] != "var" or fn.types.get(arg[1]) != "string_like":
                        continue
                    label = sample.names.locals.get((idx, arg[1]), "")
                    base = label.removesuffix("_" + str(arg[1][1] - 1)) if arg[1][1] else label
                    defaults[base].add(key)
    return Evidence(replace(schema, contracts=contracts), verified,
                    len(examples[LOOKUP]) if set(examples) == {LOOKUP} else 0, total[LOOKUP],
                    len(defaults["Temp_text_Variable"]) if set(defaults) == {"Temp_text_Variable"} else 0)


def _temp(key):
    return "__tmp_%s_%s" % key


class Extended(novel._Entry):
    """Keep all base caller, field-owner, position and control-flow checks."""

    def __init__(self, evidence, export, method, name, options, literals):
        super().__init__(evidence.schema, export, method, name, options)
        self.proof = evidence
        self.literals = literals
        self.defaults, self.used_names = [], set()
        if literals:
            for index, spelling in literals.anchors.items():
                require(self.anchors.setdefault(index, spelling) == spelling, "name_collision")
            require(symbols._ordered(self.anchors), "name_order")

    def _effect(self, pc, expr):
        self.active = expr[2]
        return super()._effect(pc, expr)

    def _read(self, node, expected):
        if node[0] == "name" and expected == "name":
            slot = SPAWN_NAMES.get(self.methods.get(self.active[1:3]))
            require(slot is not None and node is self.active[3][slot], "not_a_spawn_literal")
            require(self.literals and node in self.literals.mapping, "unknown_spawn_name")
            self.used_names.add(node)
            return {"name": self.literals.mapping[node]}
        if node[0] == "var" and expected == "string_like" and node[1] not in self.temp_types:
            key = node[1]
            require(self.methods.get(self.active[1:3]) == result_slots.BOARD and self.proof.defaults >= 2
                    and node is self.active[3][4] and self.fn.types.get(key) == expected
                    and key not in self.keys and key not in self.fn.inputs and key not in self.fn.outputs
                    and sum(t == node for x in self.fn.steps.values() for t in bytecode.walk(x)) == 1,
                    "unexplained_temporary")
            require(self.anchors.setdefault(key[0], "temp_text_variable") == "temp_text_variable"
                    and symbols._ordered(self.anchors), "temporary_rank")
            # The local has exactly one read and no initialization instruction.
            # Preserve its identity. Do not manufacture an empty string or
            # conclude which value the native host supplies.
            self.defaults.append(_temp(key))
            return dict(var=_temp(key), scope="local")
        return super()._read(node, expected)

    def build_event(self):
        details, program = super().build()
        methods = sorted({x["name"] for x in details["effects"]} & self.proof.verified.keys())
        require(methods, "not_an_extension")
        require(not self.used_names or self.used_names == self.literals.mapping.keys(), "partial_name_binding")
        details.update(declared_outputs=methods, uninitialized_temporaries=self.defaults,
                       destinations=sorted(self.literals.related) if self.used_names else [])
        return details, program

    def build_selector(self):
        require(self.name == SELECTOR and not self.fn.graph and self.proof.lookup_cards >= 2, "lookup_declaration")
        require(not self.inputs and list(self.outputs.values()) == ["cards", "markAsSeen", "keepOrder"]
                and [self.fn.types[k] for k in self.outputs] == ["list", "bool", "bool"], "selector_signature")
        require(self.literals, "no_literal_permutation")
        assigned, objects, arrays = {}, {}, {}
        imports, rows, addresses = set(), [], []
        path = novel._scope(self.fn, self.pc)
        for step in path:
            pc = step["bo"]
            node = self.fn.steps[pc]
            if node[0] == "return":
                require(node[1] == ("const", None), "nonempty_exit")
                rows.append(dict(i=pc, bo=pc, op="return"))
                continue
            require(node[0] in ("set", "set_array") and node[1][0] == "var", "unsupported_selector")
            dest = node[1][1]
            require(dest not in assigned and dest in self.fn.types, "duplicate_write")
            label = self.outputs.get(dest, _temp(dest))
            row = dict(i=pc, bo=pc, dst=label, dst_scope="local", op="set")
            if _lookup(self.fn, node):
                symbol = node[2][3][0]
                require(dest not in self.outputs and symbol in self.literals.mapping, "foreign_object")
                imports.add(node[2][2])
                addresses.append(pc)
                objects[dest] = self.literals.mapping[symbol]
                row["src"] = dict(math=LOOKUP, args=[dict(name=objects[dest])])
            elif node[0] == "set_array":
                require(dest not in self.outputs and self.fn.types[dest] == "list"
                        and all(v[0] == "var" and v[1] in objects for v in node[2]), "invalid_object_array")
                order = [v[1] for v in node[2]]
                require(len(order) == len(set(order)) and set(order) == objects.keys(), "array_permutation")
                arrays[dest] = tuple(objects[v] for v in order)
                row.update(op="setArray", values=[dict(var=assigned[v], scope="local") for v in order])
            elif label == "cards":
                require(node[2][0] == "var" and node[2][1] in arrays, "not_the_array")
                row["src"] = dict(var=assigned[node[2][1]], scope="local", element_type="Object")
            elif label in ("markAsSeen", "keepOrder"):
                require(node[2][0] == "const" and type(node[2][1]) is bool, "nonliteral_switch")
                row["src"] = {"bool": node[2][1]}
            else:
                raise ValueError("unknown_assignment")
            rows.append(row)
            assigned[dest] = label
        require(len(imports) == len(arrays) == 1 and len(objects) == len(self.literals.mapping)
                and self.outputs.keys() <= assigned.keys(), "incomplete_selector")
        program = dict(asset=self.export.item["asset"], definition=compiler.definition(self.export.item),
                       steps=[], entrypoints={}, locals={self.name: rows}, local_inputs={self.name: []},
                       local_outputs={self.name: list(self.outputs.values())})
        # The return order comes from the bytecode's array operands. A second
        # independently serialized sequence in slot 51 must agree exactly.
        pool = fixed_pool(program)
        require(pool and pool == self.literals.related and flow.scope(program, self.name)["included"] == [self.name],
                "offer_order")
        return dict(name=self.name, owner=self.fn.index, entry=self.pc, kind="override", inputs=[],
                    outputs=list(self.outputs.values()), external_inputs=[], effects=[], assigned_objects=addresses,
                    assignment_order=[x["bo"] for x in path], destinations=list(pool), lookup=LOOKUP,
                    lookup_cards=self.proof.lookup_cards, grade="yellow", evidence="inferred",
                    whole_card=False, execution_verified=False, projected_sha256=novel._digest(program)), program
