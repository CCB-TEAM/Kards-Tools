"""Match current declarations without using a consumer's previous program."""
from collections import Counter, defaultdict
from dataclasses import dataclass

from .. import bytecode, class_fields, field_evidence, helper_evidence, result_slots, symbol_evidence as symbols
from ..bytecode import require
from ..collection_sources import resolve as arrays
from ..storage import digest


@dataclass(frozen=True)
class Library:
    pins: dict
    arrays: dict
    by_arity: dict
    ranks: dict
    signatures: dict
    adapters: dict


def library(raw):
    routines = bytecode.decode(raw)
    mapping = field_evidence.function_map(raw, routines)
    require(len(mapping) == len(routines) == 300 and not any(f.issue for f in routines.values()),
            "unreviewed_shared_class")
    ranks = {i: name for (name, suffix), i in mapping.items() if suffix == 0}
    require(len(ranks) == len(routines) and len(set(ranks.values())) == len(ranks), "ambiguous_shared_names")
    pins, by_arity, signatures = {}, defaultdict(list), {}
    for i, fn in routines.items():
        keys = helper_evidence._pins(fn)
        pins[i] = tuple((fn.types[key], key in fn.outputs, key[0]) for key in keys)
        by_arity[len(keys)].append(i)
        signatures[i] = helper_evidence._signature(fn).split()
    checked = result_slots.declarations(routines)
    adapters = {}
    for name, strategy in ((result_slots.HAND, "implicit_id"), (result_slots.BOARD, "isolated_spawn")):
        evidence = checked[name]
        i = evidence["routine"]
        require(signatures[i] == evidence["signature"] and evidence["slots"] ==
                [j for j, p in enumerate(pins[i]) if p[1]], "shared_adapter_pin_mismatch")
        adapters[i] = dict(label=name, strategy=strategy, slots=evidence["slots"],
                           may_skip=any(evidence["may_skip"]), writes=evidence["writes"])
    return Library(pins, arrays.shared_fields(raw), dict(by_arity), ranks, signatures, adapters)


def reduce_order(ordered, ranks):
    """Keep every value admitting a strictly increasing complete matching."""
    positions = {r: key for key, r in ranks.items()}
    require(len(positions) == len(ranks), "duplicate_scope_rank")
    choices = symbols._chains([[ranks[i] for i in group] for group in ordered])
    return [tuple(positions[x] for x in candidates) for candidates in choices]


@dataclass(frozen=True)
class Site:
    owner: int
    pc: int
    graph: bool
    shape: tuple
    branch: tuple
    occurrences: tuple
    writable: tuple
    adjacent: tuple
    temporary: tuple


@dataclass(frozen=True)
class Group:
    receiver: int
    sites: tuple
    raw: tuple
    declarations: tuple
    patterns: tuple


def _shape(site, declared):
    result = []
    for p in site.pins[:-1]:
        if p.origin == "member":
            kind = declared.get((p.index, p.suffix))
            result.append(("class", kind) if kind else ("inherited_or_external", "?"))
        else:
            result.append((p.origin, p.kind))
    return tuple(result)


def _observations(routines):
    reads, steps, labels = Counter(), {}, {}
    for fn in routines.values():
        sequence = list(fn.steps.items())
        for index, (pc, expr) in enumerate(sequence):
            reads.update((fn.index, v[1]) for v in bytecode.walk(expr) if v[0] == "var")
            # Persistent-frame stores are not represented as ordinary variable
            # expressions. Conservatively exclude a possible same-key alias.
            reads.update((fn.index, v[1]) for v in bytecode.walk(expr) if v[0] == "save")
            steps[fn.index, pc] = sequence[index+1] if index+1 < len(sequence) else (None, None)
            labels[fn.index, pc] = expr
    return reads, steps, labels


def _point(fn, site, group, declared, reads, steps, labels):
    key = site.owner, site.pc
    original = labels[key]
    require(site.scope == "member" and original[0] == "on" and original[1] == ("member", site.receiver)
            and original[2][:3] == ("call", symbols.DYNAMIC, group), "shared_statement_shape")
    args = original[2][3]
    require(len(args)+1 == len(site.pins) and site.pins[-1].origin == "unused", "unknown_shared_assignment")
    following_pc, following = steps[key]
    branches = []
    writable = []
    counts = []
    adjacent, temporary = [], []
    order = {v: i for i, v in enumerate(fn.types)}
    for n, arg in enumerate(args):
        if arg[0] != "var":
            counts.append(0)
            continue
        counts.append(reads[site.owner, arg[1]])
        if arg[1] in fn.types and arg[1] not in fn.inputs:
            writable.append(n)
            if arg[1] not in fn.outputs:
                temporary.append(n)
            if n and args[n-1][0] == "var" and order.get(args[n-1][1], -2)+1 == order[arg[1]]:
                adjacent.append(n)
        if following and following[0] in ("unless", "pop_unless") and following[-1] == arg:
            require(fn.types.get(arg[1]) == "bool", "non_boolean_shared_guard")
            branches.append((n, following_pc, following[0]))
    return Site(site.owner, site.pc, bool(fn.graph), _shape(site, declared),
                tuple(branches), tuple(counts), tuple(writable), tuple(adjacent), tuple(temporary))


def _choices(sites, positions, lib, local, declared):
    options = []
    for j in lib.by_arity.get(len(sites[0].pins)-1, ()):
        signature = lib.pins[j]
        if not symbols._compatible_declaration(sites, signature):
            continue
        if any(o and any(n not in site.writable for site in positions)
               for n, (_, o, _) in enumerate(signature)):
            continue
        if all(arrays._typed(s, signature, j, lib.arrays, local, declared) for s in sites):
            options.append(j)
    return tuple(sorted(options))


def _contexts(local, select_target):
    """These motifs are empirical tests. None excludes a physical declaration."""
    patterns = defaultdict(set)
    controls = {}
    for idx, group in local.items():
        for site in group:
            controls[site.owner, site.pc] = idx
            if (select_target and site.branch and site.branch[0][0] == 1
                    and site.branch[0][2] == "unless" and site.shape ==
                    (("self", "object"), ("var", "bool"), ("var", "object"))):
                patterns[idx].add("selected_object_guard")
            if (len(site.shape) == 4 and site.shape[1] == ("const", "string_like")
                    and site.shape[2][0] == "var" and site.shape[3] == ("var", "bool")
                    and 3 in site.adjacent and {2, 3} <= set(site.temporary)
                    and site.branch and site.branch[0][0] == 3):
                patterns[idx].add("guarded_value_" + site.shape[2][1])
    return patterns, controls


def _pairs(local, patterns, controls, steps, labels):
    for i, group in local.items():
        for site in group:
            start = site.owner, site.pc
            pc, second = steps[start]
            j = controls.get((site.owner, pc))
            if j is None or i >= j:
                continue
            first = labels[start]
            x, y = first[2][3], second[2][3]
            if (len(x) == len(y) == 6 and first[1] == second[1]
                    and x[:2] == y[:2] and x[3:5] == y[3:5]
                    and site.shape[-3:] == (("const", "byte"), ("const", "bool"), ("var", "bool"))
                    and x[-1] != y[-1]):
                patterns[i].add("paired_first")
                patterns[j].add("paired_second")


def extract(body, routines, lib, *, select_target, detached=()):
    if not routines:
        return {}
    require(not any(f.issue for f in routines.values()), "unparsed_shared_consumer")
    calls = symbols._extract(body, routines, detached=detached).groups
    calls = {key: sites for (opcode, key), sites in calls.items() if opcode == symbols.DYNAMIC}
    if not calls:
        return {}
    _, parent, props, stop = field_evidence._class_tables(body, routines)
    members = class_fields._properties(body, props, stop)
    fields, _ = class_fields._scopes(body, routines, parent, members, {})
    owners = defaultdict(list)
    for field in fields:
        owners[field["index"], field["suffix"]].append(field)
    declared = {key: v[0]["kind"] for key, v in owners.items() if len(v) == 1 and v[0]["scope"] == "class"}
    receivers = {s.receiver for group in calls.values() for s in group}
    require(len(receivers) == 1, "shared_receiver_ambiguous")
    receiver, = receivers
    owner = owners[receiver, 0]
    require(len(owner) == 1 and owner[0]["scope"] == "inherited" and owner[0]["owner"] == parent
            and owner[0]["name"] == "cardFunction", "unconfirmed_shared_receiver")
    local, start = {}, 0
    for i, fn in routines.items():
        for var, kind in arrays._shape_fields(body, start, fn).items():
            local[i, var] = kind
        start = fn.offset + fn.size + 8
    reads, steps, labels = _observations(routines)
    sites, options = {}, {}
    for group, uses in sorted(calls.items()):
        sites[group] = tuple(_point(routines[s.owner], s, group, declared, reads, steps, labels) for s in uses)
        options[group] = _choices(uses, sites[group], lib, local, declared)
    patterns, positions = _contexts(sites, select_target)
    _pairs(sites, patterns, positions, steps, labels)
    ordered = reduce_order(list(options.values()), lib.ranks)
    return {i: Group(receiver, sites[i], options[i], ordered[n], tuple(sorted(patterns[i])))
            for n, i in enumerate(options)}


def trace(group):
    return [dict(routine=s.owner, pc=s.pc, graph=s.graph, shape_sha256=digest(s.shape),
                 guards=[dict(argument=n, pc=pc, mode=op) for n, pc, op in s.branch],
                 adjacent=list(s.adjacent),
                 unused_temporaries=[i for i in s.temporary if s.occurrences[i] == 1],
                 used_elsewhere=[i for i, count in enumerate(s.occurrences) if count > 1])
            for s in group.sites]
