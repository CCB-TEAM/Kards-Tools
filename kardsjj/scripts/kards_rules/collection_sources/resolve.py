"""Restrict list producers using independent declaration and loop evidence."""
from collections import Counter, defaultdict
from dataclasses import dataclass

from .. import bytecode, class_fields, helper_evidence, symbol_evidence as symbols
from ..bytecode import require
from ..entry_collections import elements, project, structure


def _shape_fields(body, start, fn):
    """Also keep Boolean and 16-byte scalar array shapes as incompatible with Int/Object."""
    fields = list(elements._fields(body, start, fn.offset))
    counts = Counter(v[1] for v in fields)
    found = defaultdict(list)
    for n, (p, var, typ, size, _) in enumerate(fields[:-1]):
        q, other, subtype, width, flags = fields[n + 1]
        end = fields[n + 2][0] if n + 2 < len(fields) else fn.offset
        if (size == 16 and fn.types.get(var) == "list" and counts[var] == 2 and q == p + 47 and var == other
                and subtype and subtype != typ and not flags):
            found[var].append((width, end - q))
    return {v: choices[0] for v, choices in found.items() if len(choices) == 1}


def shared_fields(body):
    functions = bytecode.decode(body)
    start, array_types = 0, {}
    for i, fn in functions.items():
        kinds = _shape_fields(body, start, fn)
        for j, pin in enumerate(helper_evidence._pins(fn)):
            if pin in kinds:
                array_types[i, j] = kinds[pin]
        start = fn.offset + fn.size + 8
    return array_types


def _typed(site, signature, slot, shared, local, members):
    for j, (kind, is_output, _) in enumerate(signature):
        pin = site.pins[j]
        if pin.origin == "var" and kind == "list":
            actual = local.get((site.owner, (pin.index, pin.suffix)))
            declared = shared.get((slot, j))
            if actual and declared and actual != declared:
                return False
        elif pin.origin == "member" and not is_output:
            field = members.get((pin.index, pin.suffix))
            if field:
                if field.startswith("list["):
                    if kind != "list":
                        return False
                    declared = elements.KINDS.get(shared.get((slot, j)))
                    if declared and field != "list[" + elements.VARIABLE_TYPES[declared] + "]":
                        return False
                elif field in ("bool", "object", "byte", "num", "name") and kind != field:
                    return False
    return True


def _role_map(export, fragments):
    anchors = {}
    for p in fragments:
        c = p.cursor
        fn = export.routines[c.owner]
        for pc, label in ((c.increment, "Add_IntInt"), (c.less, "Less_IntInt"), (c.read, "Array_Get"),
                          (c.length, "Array_Length"), (c.invert, "Not_PreBool"), (c.conjunction, "BooleanAND")):
            if pc is None:
                continue
            raw = fn.steps[pc]
            if raw[0] == "set":
                raw = raw[2]
            call = raw[2] if raw[0] == "on" else raw
            require(call[0] == "call" and anchors.setdefault(call[1:3], label) == label, "role_conflict")
    return anchors


def _ranked(anchors, candidate):
    return (all(anchors.get(k, v) == v for k, v in candidate.ranks.items())
            and symbols._ordered({**anchors, **candidate.ranks}))


def _consistent(choices, order):
    """Unknown groups impose no constraints. Never select a best-scoring name."""
    for _ in range(sum(len(v) for v in choices.values()) + 1):
        narrowed = {}
        for key, group in choices.items():
            narrowed[key] = [v for v in group if all(
                any(symbols._compatible(v, b, key[1], other[1], order) for b in neighbors)
                for other, neighbors in choices.items() if other != key and neighbors)]
        if all(len(narrowed[k]) == len(choices[k]) for k in choices):
            return narrowed
        choices = narrowed
    raise ValueError("non_convergent_symbols")


@dataclass
class Symbols:
    base: dict
    typed: dict
    choices: dict
    declarations: dict
    compatible: dict
    association: dict
    library: dict
    conflict: set

    def names(self, key):
        return [item.model.name for item in self.choices.get(key, ())]

    def unique(self, key, name):
        group = self.choices.get(key, ())
        return (key not in self.conflict and len(group) == 1 and group[0].model.name == name
                and group[0].exact >= 2)

    def slots(self, key, name):
        return sorted(set(self.association.get(name, ())) & set(self.compatible.get(key, ())))


def solve(export, local, shared, model, fragments):
    base, slots, conflict = symbols._predict(export.calls, model.table, model.order, model.library, model.association)
    anchors = dict(export.fields["anchors"])
    roles = _role_map(export, fragments)
    members = {(v["index"], v["suffix"]): v["kind"] for v in export.fields["members"]
               if v["scope"] == "class"}
    compatible = {}
    for key, declarations in slots.items():
        sites = export.calls.groups[key]
        compatible[key] = [i for i in declarations
                           if all(_typed(site, model.library[i], i, shared, local, members) for site in sites)]
    typed = {}
    for key, group in base.items():
        typed[key] = [v for v in group
                      if key not in slots or set(compatible[key]).intersection(model.association[v.model.name])]
    ranked = {key: [v for v in group if (key not in roles or v.model.name == roles[key])
                    and _ranked(anchors, v)] for key, group in typed.items()}
    narrowed = _consistent(ranked, model.order)
    conflict = set(conflict) | {key for key, group in base.items() if group and not narrowed[key]}
    return Symbols(base, typed, narrowed, slots, compatible, model.association, model.library, conflict)


def writers(export, cursor, solution):
    """Only direct member calls that could actually write the selected local."""
    if cursor.array[0] != "var":
        return []
    fn = export.routines[cursor.owner]
    out = []
    for pc, node in fn.steps.items():
        if (node[0] != "on" or node[1][0] != "member" or node[2][:2] != ("call", symbols.DYNAMIC)
                or cursor.array not in node[2][3]):
            continue
        args, key = node[2][3], node[2][1:3]
        if args.count(cursor.array) != 1:
            return []
        j = args.index(cursor.array)
        if any(solution.library[i][j][:2] == ("list", True) for i in solution.declarations.get(key, ())):
            out.append((pc, key, j))
    return out


def _provider_options(group, slot, allowed, solution):
    result = {}
    for choice in group:
        label = choice.model.name
        matches = [i for i in solution.association[label] if i in allowed
                   and solution.library[i][slot][:2] == ("list", True)]
        if matches:
            result[label] = sorted(matches)
    return result


def source(export, part, solution):
    c = part.cursor
    found = writers(export, c, solution)
    require(len(found) == 1, "no_unique_writer")
    pc, key, pin = found[0]
    fn = export.routines[c.owner]
    steps = list(fn.steps)
    follow = dict(zip(steps, steps[1:]))
    direct = follow.get(pc) == c.start or fn.steps.get(follow.get(pc)) == ("jump", c.start)
    base = _provider_options(solution.base[key], pin, solution.declarations[key], solution)
    typed = _provider_options(solution.typed[key], pin, solution.compatible[key], solution)
    choices = _provider_options(solution.choices[key], pin, solution.compatible[key], solution)
    name = next(iter(choices)) if len(choices) == 1 else None
    slots = choices.get(name, [])
    supported = (name is not None and solution.unique(key, name)
                 and solution.slots(key, name) == slots)
    before = [i for i in solution.declarations[key] if solution.library[i][pin][1]]
    after = [i for i in solution.compatible[key] if solution.library[i][pin][1]]
    return dict(owner=c.owner, length_pc=c.length, array_kind=part.kind, writer_pc=pc, reference=key[1],
                output_index=pin, direct=direct, base=base, typed=typed, candidates=choices,
                non_writer_candidates=sorted(set(solution.names(key)) - choices.keys()),
                untyped_declarations=before, typed_declarations=after,
                name=name, exclusive=bool(supported and len(slots) == 1),
                sole_typed_routine=bool(supported and len(slots) == 1 and after == slots),
                exact_support=solution.choices[key][0].exact if len(solution.choices[key]) == 1 else None,
                routine=slots[0] if supported and len(slots) == 1 else None,
                status="conflict" if key in solution.conflict else "unknown" if not choices
                else "ambiguous" if not name else "single_name" if not supported or len(slots) != 1
                else "inferred", grade="yellow", execution_verified=False)


def fragments(export, local, shared, cursor_rows, element_model, model):
    if not cursor_rows:
        return [], None
    options = project.options_for(export, model)
    parts = []
    for fn, _, cursor, issue in cursor_rows:
        if issue:
            continue
        try:
            parts.append(project.project(fn, cursor, local, element_model, options))
        except ValueError:
            continue
    return parts, solve(export, local, shared, model, parts)
