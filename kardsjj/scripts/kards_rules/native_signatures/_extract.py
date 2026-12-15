"""Read local import uses from reviewed bytes. Only reference cards pass through compare()."""
from collections import defaultdict
from dataclasses import dataclass

from .. import bytecode, class_fields, symbol_evidence as symbols
from ..bytecode import require
from ..name_evidence import _scope
from ..operand_sources import evidence as operands


@dataclass(frozen=True)
class Slot:
    index: int
    suffix: int
    temporary: bool
    early: bool
    next_use: str
    next_pc: int | None


@dataclass(frozen=True)
class Use:
    owner: int
    pc: int
    graph: bool
    receiver: str
    receiver_slot: tuple
    parameters: tuple
    slots: tuple
    loop: str | None

    @property
    def form(self):
        return self.receiver, self.parameters


@dataclass(frozen=True)
class Group:
    opcode: int
    reference: int
    scope: str
    library: int
    # Order relative to inherited event and override references, never their indices.
    events: str
    overrides: str
    uses: tuple

    @property
    def assigned(self):
        return self.scope.endswith("_assigned")

    @property
    def arity(self):
        return len(self.uses[0].parameters) - int(self.assigned)

    @property
    def shape(self):
        return self.opcode, self.scope, self.arity


def _position(reference, others):
    if not others:
        return "absent"
    if reference > max(others):
        return "before"
    if reference < min(others):
        return "after"
    return "between"


def _unwrap(expr):
    recv = dest = None
    if expr[0] == "set":
        _, dest, expr = expr
    if expr[0] in ("on", "safe_on", "class_on"):
        _, recv, expr = expr
    return expr, recv, dest


def _next(expr, slot):
    """A syntactic use in program order, not a control-flow or liveness claim."""
    if expr[0] in ("unless", "pop_unless") and expr[-1] == slot:
        return "branch"
    call, recv, dest = _unwrap(expr)
    if recv == slot:
        return "receiver"
    if dest == slot:
        return "assigned_again"
    if call[0] == "call":
        for j, arg in enumerate(call[3]):
            if arg == slot:
                return f"arg_{call[1]:02x}_{j}"
    return expr[0]


def _uses(fn):
    result = defaultdict(list)
    for pc, expr in fn.steps.items():
        for e in bytecode.walk(expr):
            if e[0] == "var":
                result[e[1]].append(pc)
    return result


def _slot(fn, pc, node, occurrences, bounds):
    if node[0] != "var":
        return None
    key = node[1]
    following = next((p for p in occurrences[key] if p > pc), None)
    usage = _next(fn.steps[following], node) if following is not None else "none"
    temporary = (key in fn.types and key not in fn.inputs and key not in fn.outputs
                 and occurrences[key].count(pc) == 1)
    return Slot(*key, temporary, bounds[0] < key[0] < bounds[1], usage, following)


def _receiver(recv):
    if recv is None:
        return "implicit", ()
    if recv[0] == "var":
        return "var", recv[1]
    if recv[0] == "member":
        return "member", class_fields._member_key(recv)
    if recv[0] == "object":
        return "library", (recv[1],)
    return recv[0], ()


def extract(body, item, fields, routines, *, detached=()):
    """Group all sites sharing one local import. No old name maps or program inputs."""
    anchors, _ = _scope._layout(body, item, fields, routines)
    bounds = min(anchors), max(anchors)
    table = class_fields.inspect_record(body, routines)
    members = defaultdict(list)
    for m in table["members"]:
        members[m["index"], m["suffix"]].append(m)
    loops = {}
    for op in table["operations"]:
        if op["status"] == "inferred":
            for owner, pc in op["sites"]:
                loops[owner, pc, op["opcode"], op["reference"]] = op["name"]
    events = [m["parent"] for m in table["methods"] if m["kind"] == "event"]
    overrides = [m["parent"] for m in table["methods"] if m["kind"] == "override"]
    typed = symbols._extract(body, routines, detached=detached)
    occurrences = {i: _uses(fn) for i, fn in routines.items() if not fn.wrapper and i not in detached}
    groups = {}
    for (opcode, index), sites in typed.groups.items():
        if opcode not in (symbols.IMPORT, symbols.MATH) or index >= 0:
            continue
        require(index not in groups and len({(s.scope, s.library, len(s.pins)) for s in sites}) == 1,
                "inconsistent_native_import")
        uses = []
        for site in sites:
            i, pc = site.owner, site.pc
            fn = routines[i]
            call, recv, dest = _unwrap(fn.steps[pc])
            require(call[:3] == ("call", opcode, index) and len(call[3]) + 1 == len(site.pins)
                    and bool(dest) == site.scope.endswith("_assigned"), "nested_native_call")
            args = [*call[3], dest] if dest else call[3]
            params = tuple(operands._operand(members, node, pin) for node, pin in zip(args, site.pins))
            slots = tuple(_slot(fn, pc, arg, occurrences[i], bounds) for arg in args)
            receiver, key = _receiver(recv)
            uses.append(Use(i, pc, fn.graph, receiver, key, params, slots, loops.get((i, pc, opcode, index))))
        groups[index] = Group(opcode, index, sites[0].scope, sites[0].library,
                              _position(index, events), _position(index, overrides), tuple(uses))
    return groups


@dataclass(frozen=True)
class Label:
    name: str
    library: str | None
    directions: tuple
    aliases: tuple


@dataclass(frozen=True)
class Sample:
    groups: dict
    labels: dict


def _stem(names, use, slot):
    value = names.locals.get((use.owner, (slot.index, slot.suffix)))
    if slot.suffix:
        tail = "_" + str(slot.suffix - 1)
        require(value and value.endswith(tail), "inconsistent_native_serial")
        return value[:-len(tail)]
    return value


def _annotations(step, group, use, names, name, library):
    call = step["src"] if group.assigned else step
    alias = call.get("math") or call.get("call") if group.assigned else call.get("fn")
    require(step.get("bo") == step.get("i") == use.pc and alias == name
            and len(call["args"]) == group.arity, "misplaced_reference_call")
    if library:
        require(call["ctx" if group.assigned else "recv"] == dict(obj=library),
                "unexpected_native_receiver")
    for j, slot in enumerate(use.slots):
        if not slot:
            continue
        label = names.locals[use.owner, (slot.index, slot.suffix)]
        if j == group.arity:
            require(step.get("dst") == label and step.get("dst_scope") == "local", "mismatched_assignment")
        else:
            require(call["args"][j].get("var") == label and call["args"][j].get("scope") == "local",
                    "unbound_native_argument")
    marked = []
    for out in step.get("outs", ()):
        j = out["param"]
        require(not group.assigned and type(j) is int and 0 <= j < group.arity and j not in marked
                and use.slots[j] and call["args"][j].get("var") == out.get("slot"),
                "unexpected_native_annotations")
        marked.append(j)
    return tuple(sorted(marked))


def compare(groups, names, program):
    """Only reference programs have statement annotations. Keep extra temporaries distinct."""
    blocks = {label: {s["i"]: s for s in block} for label, block in program.get("locals", {}).items()}
    graph = {s["i"]: s for s in program["steps"]}
    labels = {}
    for index, g in groups.items():
        name = names.methods[g.opcode, index]
        library = names.literals["object", g.library] if g.library else None
        directions, aliases = [], []
        for u in g.uses:
            block = graph if u.graph else blocks[names.functions[u.owner]]
            step = block[u.pc]
            marked = _annotations(step, g, u, names, name, library)
            explicit = (*marked, g.arity) if g.assigned else marked
            outputs = {}
            for j, slot in enumerate(u.slots):
                if slot is None:
                    continue
                stem = _stem(names, u, slot)
                if j in explicit:
                    require(slot.temporary and stem, "unreviewed_native_destination")
                    outputs[j] = stem
                elif stem and stem.casefold().startswith("callfunc_" + name.casefold() + "_"):
                    # A consumed output of a previous invocation can share the same FName.
                    # Filter these below by the name of the actual assignment target.
                    outputs[j] = stem
            require(set(explicit) <= outputs.keys(), "unnamed_native_destination")
            assigned = {outputs[j] for j in explicit}
            directions.append(marked)
            aliases.append(tuple((j, stem) for j, stem in outputs.items() if j in explicit or stem not in assigned))
        labels[index] = Label(name, library, tuple(directions), tuple(aliases))
    require(len({v.name for v in labels.values()}) == len(labels), "duplicate_native_import")
    return Sample(groups, labels)


def trace(group):
    return [dict(routine=u.owner, pc=u.pc, graph=u.graph, receiver=u.receiver,
                 receiver_slot=list(u.receiver_slot), parameters=[list(p) for p in u.parameters], loop=u.loop,
                 variables=[dict(index=v.index, suffix=v.suffix, temporary=v.temporary, early=v.early,
                                 next_use=v.next_use, next_pc=v.next_pc) if v else None for v in u.slots])
            for u in group.uses]
