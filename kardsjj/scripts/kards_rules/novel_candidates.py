"""Reconstruct isolated, review-only entry programs from current local bytecode.

The target's legacy IR is never a generator input. Training observes names and
signatures from other aligned cards. No action is sent to the game or KLink.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json

from . import alignment, asset_registry, bytecode, class_fields, compiler, flow, helper_evidence, inventory
from . import symbol_evidence as symbols
from .bytecode import require


@dataclass
class _Export:
    item: dict
    routines: dict
    fields: dict
    calls: object


@dataclass
class _Training:
    export: _Export
    names: alignment.Symbols
    reference: dict


@dataclass
class _Schema:
    model: object
    methods: dict
    argument_names: dict
    declaration_order: dict
    member_roles: dict
    arrays: dict
    contracts: dict


def _keys(method, routine):
    if method["kind"] == "event":
        return [tuple(slot) if slot else None for slot in method["slots"]]
    return [*routine.inputs, *routine.outputs]



def output_contracts(references, shared):
    """Compare explicit statement outputs against independently inferred declarations.

    Pass an alignment.load_index()[0] dictionary or already aligned projections
    as references and symbol_evidence.inspect_symbols()["shared"] as shared.
    Nested value expressions do not have a statement-style output annotation.
    """
    groups = defaultdict(lambda: defaultdict(Counter))
    arities = defaultdict(Counter)
    for card_id, program in references.items():
        local = set(program.get("locals", {})) | set(program.get("entrypoints", {}))
        for steps in (program.get("steps", []), *program.get("locals", {}).values()):
            for row in steps:
                name = row.get("fn")
                if row.get("op") != "call" or not name or name in local:
                    continue
                args, outs = row.get("args", []), row.get("outs", [])
                slots = tuple(o["param"] for o in outs)
                valid = (len(set(slots)) == len(slots)
                         and all(type(o["param"]) is int and 0 <= o["param"] < len(args)
                                 and o.get("slot") and args[o["param"]].get("var") == o["slot"] for o in outs))
                groups[name][slots, valid][card_id] += 1
                arities[name][len(args)] += 1
    report = {}
    for name, variants in sorted(groups.items()):
        definition = shared.get(name, {})
        possible = definition.get("routines", [])
        signature = definition["signatures"][str(possible[0])] if len(possible) == 1 else None
        expected = [i for i, kind in enumerate(signature) if kind.startswith("out:")] if signature is not None else None
        observed, cards, wrong = [], set(), set()
        for (slots, valid), consumers in sorted(variants.items()):
            observed.append(dict(slots=list(slots), calls=sum(consumers.values()),
                                 cards=sorted(consumers), valid_slots=valid))
            cards.update(consumers)
            if not valid or (expected is not None and list(slots) != expected):
                wrong.update(consumers)
        report[name] = dict(status="conflict" if wrong else "unresolved" if signature is None else "matched",
                            routines=possible, expected=expected, observed=observed, cards=len(cards),
                            calls=sum(arities[name].values()), conflict_cards=sorted(wrong),
                            arities=dict(arities[name]), current_arity=len(signature) if signature is not None else None,
                            inconsistent=len(variants) > 1, execution_verified=False)
    return report


def _learn(samples, library):
    methods, argument_names, calls = {}, defaultdict(lambda: defaultdict(set)), {}
    for key, sample in samples.items():
        export, names = sample.export, sample.names
        methods[key] = export.fields, names
        calls[key] = export.calls, names
        for method in export.fields["methods"]:
            name = class_fields._label(method, names)
            if not name:
                continue
            owner = method.get("graph", method["index"])
            for j, slot in enumerate(_keys(method, export.routines[owner])):
                label = names.locals.get((owner, slot))
                if label:
                    argument_names[name, j][label].add(key)
    model = symbols._fit(calls, library)
    declaration_order = {positions[0]: name.casefold() for name, positions in model.association.items()
                         if len(positions) == 1}
    stable = {k: next(iter(v)) for k, v in argument_names.items()
              if len(v) == 1 and len(next(iter(v.values()))) >= 2}
    # Learn only a position's owner and primitive type, never its value or recipe.
    evidence = defaultdict(lambda: defaultdict(set))
    arrays = defaultdict(lambda: defaultdict(set))
    field_types = defaultdict(lambda: defaultdict(set))
    for card_id, sample in samples.items():
        exported = sample.export
        native = {(v["index"], v["suffix"]) for v in exported.fields["members"] if v["scope"] == "inherited"}
        for idx, fn in exported.routines.items():
            if idx in sample.names.detached:
                continue
            for pc, node in bytecode.calls(fn):
                name = sample.names.name(node)
                slots = model.association.get(name, ())
                if node[1] != symbols.DYNAMIC or len(slots) != 1:
                    continue
                decl = library[slots[0]]
                if len(decl) != len(node[3]):
                    continue
                for i, arg in enumerate(node[3]):
                    origin = arg[0]
                    if origin == "on":
                        arg = arg[2]
                    if arg[0] != "member" or class_fields._member_key(arg) not in native:
                        continue
                    label = sample.names.members.get(arg[1:])
                    if label and not decl[i][1]:
                        evidence[name, i, origin][label].add(card_id)
                        field_types[label][decl[i][0]].add(name)
        program = sample.reference
        for rows in [program["steps"], *program.get("locals", {}).values()]:
            for row in rows:
                if row.get("fn") not in model.association:
                    continue
                for i, arg in enumerate(row["args"]):
                    if "element_type" in arg:
                        arrays[row["fn"], i][arg["element_type"]].add(card_id)
    roles = {}
    for key, options in evidence.items():
        if len(options) != 1:
            continue
        label, occurrences = next(iter(options.items()))
        types = field_types[label]
        if len(occurrences) >= 2 and len(types) == 1 and len(next(iter(types.values()))) >= 2:
            roles[key] = (label, next(iter(types)))
    elements = {k: next(iter(v)) for k, v in arrays.items()
                if len(v) == 1 and len(next(iter(v.values()))) >= 2}
    contracts = output_contracts({k: v.reference for k, v in samples.items()}, symbols._definitions(model))
    return _Schema(model, class_fields._templates(methods), stable, declaration_order, roles, elements, contracts)


def _overlap(local, ref, declarations, slot):
    """Check an anonymous shared method against both lexical neighborhoods."""
    if slot in declarations:
        return symbols._ordered({**local, ref: declarations[slot]})
    lower = [key for table, point in ((local, ref), (declarations, slot))
             for n, key in table.items() if n < point]
    upper = [key for table, point in ((local, ref), (declarations, slot))
             for n, key in table.items() if n > point]
    return max(lower, default="") <= min(upper, default="\U0010ffff")


def _scope(fn, entry):
    # Preserve logical addresses and both outcomes of each control-flow node.
    codes = {"push": "pushFlow", "pop": "popFlow", "pop_unless": "popFlowIfNot",
             "jump": "jump", "unless": "jumpIfNot", "return": "return", "end": "return"}
    skeleton = []
    for pc, expr in fn.steps.items():
        row = dict(bo=pc, op=codes.get(expr[0], expr[0]))
        if expr[0] in ("push", "jump", "unless"):
            row["to"] = expr[1]
        skeleton.append(row)
    rows = flow.reachable(skeleton, entry, graph=fn.graph)
    require(rows and any(v["op"] == "return" for v in rows), "no_reachable_exit")
    # Follow unconditional transfers, including backward jumps to a fresh
    # block. The same logical address and return stack must not recur.
    next_pc = dict(zip(fn.steps, list(fn.steps)[1:]))
    first = next(iter(fn.steps))
    stack = (fn.steps[first][1],) if fn.graph and fn.steps[first][0] == "push" and first != entry else ()
    seen, pc, sequence = set(), entry, []
    while True:
        require((pc, stack) not in seen and len(seen) < 10000 and len(stack) <= len(rows), "loop")
        seen.add((pc, stack))
        sequence.append(pc)
        node = fn.steps[pc]
        if node[0] == "return":
            break
        if node[0] == "push":
            stack += (node[1],)
        if node[0] == "jump":
            pc = node[1]
        elif node[0] == "pop":
            require(stack, "empty_stack")
            pc, stack = stack[-1], stack[:-1]
        else:
            require(pc in next_pc and node[0] not in ("unless", "pop_unless"), "conditional")
            pc = next_pc[pc]
    require({pc for pc, _ in seen} == {r["bo"] for r in rows}, "incomplete_flow")
    require(len(sequence) == len(rows), "repeated_block")
    table = {r["bo"]: r for r in rows}
    return [table[pc] for pc in sequence]


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":"),
                                     sort_keys=True).encode()).hexdigest()


def _literal(value, expected):
    kind = {bool: "bool", int: "int", float: "float", str: "str"}.get(type(value))
    allowed = {"bool": {"bool"}, "num": {"int", "float"}, "byte": {"int"}, "string_like": {"str"}}
    require(kind in allowed.get(expected, ()), "literal_type")
    return {kind: value}


class _Entry:
    """Only explicit function arguments, owner-proved members and constants."""
    def __init__(self, schema, export, method, name, options):
        self.schema, self.export, self.method, self.name = schema, export, method, name
        self.options = options
        self.fn = export.routines[method.get("graph", method["index"])]
        self.pc = method.get("entry", 0)
        self.keys = _keys(method, self.fn)
        self.member_names = {(x["index"], x["suffix"]): x["name"] for x in export.fields["members"]
                             if x["scope"] == "inherited" and x["name"]}
        self.anchors = dict(export.fields["anchors"])
        require(self.anchors and not method["local_name"][1], "entry_rank")
        self.anchors[method["local_name"][0]] = name.casefold()
        for (index, suffix), label in self.member_names.items():
            require(not suffix and self.anchors.get(index, label.casefold()) == label.casefold(), "member_rank")
            self.anchors[index] = label.casefold()
        require(symbols._ordered(self.anchors), "rank_conflict")
        self.inputs, self.outputs = {}, {}
        self.used_inputs, self.unbound_inputs, self.scratch, self.members = set(), set(), set(), set()
        self.methods, self.effects, self.temp_types = {}, [], {}
        self._arguments()

    def _arguments(self):
        require(all(self.keys) and len(set(self.keys)) == len(self.keys), "incomplete_input_slots")
        types = self.method["inputs"] + self.method["outputs"]
        require(len(types) == len(self.keys), "missing_parameter")
        for j, (key, typ) in enumerate(zip(self.keys, types)):
            require(self.fn.types.get(key) == typ, "parameter_type")
            label = self.schema.argument_names.get((self.name, j))
            if j < len(self.method["inputs"]):
                if not label:
                    # This is an explicitly numbered input to the isolated
                    # projection, never a fallback to a missing host binding.
                    label = f"__input_{j}"
                    self.unbound_inputs.add(j)
                self.inputs[key] = label
            else:
                require(label, "unknown_result_slot")
                self.outputs[key] = label
        names = [*self.inputs.values(), *self.outputs.values()]
        require(len(set(names)) == len(names), "slot_alias")

    def _member(self, node, role):
        require(node[0] == "member" and self.member_names.get(class_fields._member_key(node)) == role,
                "unresolved_member")
        self.members.add(role)
        return {"var": role, "scope": "instance"}

    def _read(self, node, expected):
        if node[0] == "const":
            return _literal(node[1], expected)
        if node[0] == "self" and expected == "object":
            return {"self": True}
        if node[0] == "var":
            key = node[1]
            if key in self.temp_types:
                require(self.temp_types[key] == expected, "incompatible_temporary")
                return {"var": f"__tmp_{key[0]}_{key[1]}", "scope": "local"}
            require(key in self.inputs and self.fn.types[key] == expected, "unresolved_read")
            self.used_inputs.add(self.keys.index(key))
            return {"var": self.inputs[key], "scope": "local"}
        if node[0] == "member" and expected == "byte":
            return self._member(node, "side")
        if node[0] == "member" and expected == "num":
            return self._member(node, "cardID")
        if node[0] == "on" and expected == "num":
            return dict(self._member(node[2], "cardID"), ctx=self._read(node[1], "object"))
        raise ValueError("unresolved_value")

    def _effect(self, pc, expr):
        receiver = self._member(expr[1], "cardFunction")
        call = expr[2]
        require(call[:2] == ("call", symbols.DYNAMIC), "unresolved_callee")
        key = call[1:3]
        match = self.options.get(key)
        require(match and match["status"] == "unique" and match["exact_support"] >= 2, "unsupported_method")
        label = match["name"]
        contract = self.schema.contracts.get(label)
        require(contract and contract["status"] == "matched" and contract["cards"] >= 2,
                "output_contract:" + label)
        proposed = self.schema.model.association[label]
        require(len(proposed) == 1, "multiple_declarations")
        slot = proposed[0]
        inferred = {}
        for i, arg in enumerate(call[3]):
            known = self.schema.member_roles.get((label, i, arg[0]))
            if arg[0] != "member" or not known:
                continue
            member = class_fields._member_key(arg)
            if member[1] or known not in (("side", "byte"), ("cardID", "num")):
                continue
            require(any((v["index"], v["suffix"]) == member and v["scope"] == "inherited"
                        for v in self.export.fields["members"]), "unresolved_owner")
            require(self.member_names.setdefault(member, known[0]) == known[0], "inconsistent_role")
            require(self.anchors.setdefault(member[0], known[0].casefold()) == known[0].casefold(),
                    "reused_member_name")
            inferred[i] = known[1]
        require(symbols._ordered(self.anchors), "inconsistent_role_order")
        choices = [i for i in match["shared_slots"]
                   if _overlap(self.anchors, key[1], self.schema.declaration_order, i)
                   and all(self.schema.model.library[i][j][0] == kind for j, kind in inferred.items())]
        require(choices == [slot], "declaration_not_exclusive")
        require(self.anchors.setdefault(key[1], label.casefold()) == label.casefold(), "method_rank")
        require(symbols._ordered(self.anchors), "method_order")
        self.methods[key] = label
        signature = self.schema.model.library[slot]
        require(len(signature) == len(call[3]), "arity")
        args, outs = [], []
        for i, (arg, (kind, out, _)) in enumerate(zip(call[3], signature)):
            if out:
                require(arg[0] == "var" and self.fn.types.get(arg[1]) == kind, "out_type")
                dest = arg[1]
                require(dest not in self.keys and dest not in self.scratch, "output_alias")
                self.scratch.add(dest)
                temp = f"__tmp_{dest[0]}_{dest[1]}"
                target = {"var": temp, "scope": "local"}
                if kind == "list":
                    element = self.schema.arrays.get((label, i))
                    require(element, "untyped_list")
                    target["element_type"] = element
                args.append(target)
                outs.append(dict(param=i, slot=temp))
            else:
                args.append(self._read(arg, kind))
        for output in outs:
            j = output["param"]
            self.temp_types[call[3][j][1]] = signature[j][0]
        self.effects.append(dict(pc=pc, name=label, shared_routine=slot, reference=key[1],
                                 outs=[v["param"] for v in outs], exclusive_without_rank=match["exclusive"]))
        return dict(op="call", recv=receiver, fn=label, args=args, outs=outs)

    def build(self):
        graph = self.method["kind"] == "event"
        skeleton = _scope(self.fn, self.pc)
        rows, assigned = [], set()
        first = next(iter(self.fn.steps))
        if graph and self.fn.steps[first][0] == "push" and self.pc != first:
            rows.append(dict(bo=first, i=first, op="pushFlow", to=self.fn.steps[first][1]))
        for entry in skeleton:
            pc = entry["bo"]
            n = self.fn.steps[pc]
            row = dict(entry, i=pc)
            if graph and n[0] == "on":
                row.update(self._effect(pc, n))
            elif not graph and n[0] == "set":
                require(n[1][0] == "var" and n[1][1] in self.outputs and n[2][0] == "const", "unknown_write")
                key = n[1][1]
                require(key not in assigned, "reassigned_result")
                assigned.add(key)
                row.update(dst=self.outputs[key], dst_scope="local", src=self._read(n[2], self.fn.types[key]))
            elif n[0] == "return":
                require(n[1] == ("const", None), "unknown_return")
            elif graph and n[0] in ("jump", "push", "pop"):
                pass
            else:
                raise ValueError("unsupported_" + n[0])
            rows.append(row)
        require(bool(self.effects) if graph else bool(assigned) and assigned == set(self.outputs),
                "no_complete_output")
        program = dict(asset=self.export.item["asset"], definition=compiler.definition(self.export.item),
                       entrypoints={}, steps=[], locals={}, local_inputs={}, local_outputs={})
        rows.sort(key=lambda x: x["bo"])
        if graph:
            program["entrypoints"][self.name] = self.pc
            program["steps"] = rows
        else:
            program["locals"][self.name] = rows
            program["local_inputs"][self.name] = list(self.inputs.values())
            program["local_outputs"][self.name] = list(self.outputs.values())
        emitted = _projection(program, self.name)
        require([row["bo"] for row in emitted] == sorted(row["bo"] for row in skeleton), "projection_drift")
        require(flow.scope(program, self.name)["included"] == [self.name], "unexpected_closure")
        pending = sorted(self.used_inputs & self.unbound_inputs)
        report = dict(name=self.name, owner=self.fn.index, entry=self.pc, kind=self.method["kind"],
                      statements=len(skeleton), effects=self.effects, members=sorted(self.members),
                      inputs=list(self.inputs.values()), used_inputs=sorted(self.used_inputs),
                      external_inputs=pending, outputs=list(self.outputs.values()),
                      grade="yellow", evidence="inferred", whole_card=False, execution_verified=False,
                      assignment_order=[row["bo"] for row in skeleton],
                      projected_sha256=_digest(program))
        return report, program


def _projection(program, name):
    if name in program["entrypoints"]:
        return flow.reachable(program["steps"], program["entrypoints"][name])
    steps = program["locals"][name]
    return flow.reachable(steps, steps[0]["bo"], graph=False)


def _load(data, manifest, refs, helpers):
    samples, targets, changed = {}, {}, {}
    for item in data["cards"]:
        if item["status"] != "matched":
            continue
        key = item["id"]
        reader = asset_registry if item.get("record_source") == "registry" else inventory
        raw = reader.read_record(item, manifest)
        code = bytecode.decode(raw)
        if not code or any(fn.issue for fn in code.values()):
            continue
        labels = None
        if key in refs:
            try:
                baseline, labels, _ = compiler.compile_current(item, code, refs[key], helpers, training=True)
            except (ValueError, TypeError, KeyError, IndexError):
                pass
        fields = class_fields.inspect_record(raw, code)
        calls = symbols._extract(raw, code, labels.detached if labels else ())
        export = _Export(item, code, fields, calls)
        if labels:
            samples[key] = _Training(export, labels, baseline)
        elif key in refs:
            changed[key] = export
        elif item.get("official_id"):
            targets[key] = export
    return samples, targets, changed


def _build(schema, export):
    options = None
    for method in export.fields["methods"]:
        hint = class_fields._suggest(method, export.fields, schema.methods)
        if not hint["name"]:
            yield method, "entry_" + hint["status"], None, None
            continue
        if options is None:
            rows = symbols._rows(export.calls, schema.model)
            options = {(r["opcode"], r["reference"]): r for r in rows}
        try:
            builder = _Entry(schema, export, method, hint["name"], options)
            details, program = builder.build()
        except ValueError as error:
            yield method, str(error), None, None
            continue
        yield method, "", details, program


def _equivalent(sample, method, details, program):
    name = details["name"]
    if name != class_fields._label(method, sample.names):
        return False
    fn = sample.export.routines[details["owner"]]
    # Compare the generated projection against the held-out, aligned
    # projection. Alpha-rename only isolated temporary output variables.
    aliases = {}
    for expr in fn.steps.values():
        for node in bytecode.walk(expr):
            if node[0] == "var":
                slot = node[1]
                old = sample.names.locals.get((fn.index, slot))
                if old:
                    aliases[f"__tmp_{slot[0]}_{slot[1]}"] = old
    def rename(obj):
        if isinstance(obj, list):
            return [rename(v) for v in obj]
        if isinstance(obj, dict):
            return {k: aliases.get(v, v) if k in ("slot", "var") and isinstance(v, str) else rename(v)
                    for k, v in obj.items()}
        return obj
    if details["kind"] == "override":
        for table in ("local_inputs", "local_outputs"):
            if program[table].get(name) != sample.reference.get(table, {}).get(name):
                return False
    return _digest(rename(_projection(program, name))) == _digest(_projection(sample.reference, name))


def _validate(samples, library):
    counts = Counter(tested=0, selected=0, agreed=0, wrong=0)
    groups, calls = defaultdict(Counter), defaultdict(Counter)
    errors, qualified = [], set()
    for fold in range(5):
        known = {k: v for k, v in samples.items() if symbols._fold(k, 5) != fold}
        schema = _learn(known, library)
        for key in sorted(samples.keys() - known.keys()):
            sample = samples[key]
            for method, issue, details, program in _build(schema, sample.export):
                if not class_fields._label(method, sample.names):
                    continue
                counts["tested"] += 1
                if issue:
                    continue
                ok = _equivalent(sample, method, details, program)
                qualified.add(key)
                counts["selected"] += 1
                counts["agreed" if ok else "wrong"] += 1
                groups[details["name"]]["agreed" if ok else "wrong"] += 1
                for op in details["effects"]:
                    calls[op["name"]]["agreed" if ok else "wrong"] += 1
                if not ok:
                    errors.append({"id": key, "entry": details["name"], "methods": [r["name"] for r in details["effects"]]})
    return dict(counts, cards=len(samples), selected_cards=len(qualified), entries=dict(groups),
                methods=dict(calls), errors=errors)


def evaluate_constant(program, name):
    """Interpret only a closed set of literal local assignments, never effects."""
    require(not program.get("steps") and not program.get("entrypoints"), "not_constant_program")
    body = program["locals"][name]
    outputs = program["local_outputs"][name]
    require(body and body[-1]["op"] == "return" and outputs, "missing_output_exit")
    values = {}
    for step in body[:-1]:
        require(step["op"] == "set" and step["dst_scope"] == "local"
                and step["dst"] in outputs and step["dst"] not in values, "unsupported_assignment")
        data = step["src"]
        require(len(data) == 1, "non_literal")
        kind, value = next(iter(data.items()))
        require({"int": int, "float": float, "bool": bool, "str": str}.get(kind) is type(value), "non_literal")
        values[step["dst"]] = value
    require(set(values) == set(outputs), "incomplete_exit")
    return values


def _project(schema, records, validation, include_programs):
    result, counts, blocked = {}, Counter(), Counter()
    for key, export in records.items():
        entries = []
        issues = []
        offers = list(_build(schema, export))
        repeated = Counter(details["name"] for _, _, details, _ in offers if details)
        for method, issue, details, program in offers:
            counts["methods"] += 1
            if not issue and repeated[details["name"]] > 1:
                issue = "duplicate_entry"
            if not issue:
                entry = validation["entries"].get(details["name"], {})
                effects = [validation["methods"].get(e["name"], {}) for e in details["effects"]]
                if entry.get("wrong") or any(x.get("wrong") for x in effects):
                    issue = "heldout_counterexample"
            if issue:
                blocked[issue] += 1
                issues.append(dict(index=method["index"], reason=issue))
                continue
            details["matched_holdouts"] = entry.get("agreed", 0)
            details["operations_covered_by_holdout"] = all(v.get("agreed") for v in effects)
            if details["kind"] == "override":
                details["constant_result"] = evaluate_constant(program, details["name"])
                counts["constant_evaluated"] += 1
            if details["external_inputs"]:
                counts["needs_external_inputs"] += 1
            if include_programs:
                details["program"] = program
            entries.append(details)
        counts["entries"] += len(entries)
        counts["cards_with_entries"] += bool(entries)
        result[key] = dict(sha256=export.item["sha256"], entries=entries, blocked=issues,
                           whole_card=False, execution_verified=False)
    return dict(counts, cards=len(records), blocked=dict(blocked)), result


def inspect_candidates(manifest=inventory.STEAM, home=alignment.HOME, *, inventory_result=None, include_programs=False):
    """Recover isolated current entry paths. Never installs or executes any card effect.

    Use include_programs=True only for a private, in-memory analysis. External
    input positions are explicit zero-based slots unavailable in the old host.
    """
    refs, digest = alignment.load_index(home)
    helpers = helper_evidence.inspect_helpers(manifest)
    library = symbols._library(helper_evidence._read(manifest))
    data = inventory_result if inventory_result is not None else inventory.scan(manifest)
    if "registry" not in data:
        data = asset_registry.augment(data, manifest)
    samples, fresh, changed = _load(data, manifest, refs, helpers)
    require(not (samples.keys() & (fresh.keys() | changed.keys())), "training_leak")
    schema = _learn(samples, library)
    validation = _validate(samples, library)
    summary, cards = _project(schema, fresh, validation, include_programs)
    revised, variants = _project(schema, changed, validation, include_programs)
    current = asset_registry._source(manifest)[2]
    require(all(data["registry"]["source"][k] == v for k, v in current.items()), "client_changed")
    conflicts = {k: v for k, v in output_contracts(refs, symbols._definitions(schema.model)).items()
                 if v["status"] == "conflict" or v["inconsistent"]}
    return dict(source=dict(data["source"], reference_sha256=digest, helper_sha256=helper_evidence.DIGEST),
                validation=validation, summary=summary, cards=cards, changed_summary=revised,
                changed_cards=variants, output_differences=conflicts, execution_verified=False,
                bindings_reusable=False, active_cards=0)


if __name__ == "__main__":
    report = inspect_candidates()
    for label in ("cards", "changed_cards"):
        report[label] = {k: v["entries"] for k, v in report[label].items() if v["entries"]}
    report["output_differences"] = {k: {"expected": v["expected"], "status": v["status"],
                                       "groups": [(x["slots"], x["calls"]) for x in v["observed"]]}
                                   for k, v in report["output_differences"].items()}
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
