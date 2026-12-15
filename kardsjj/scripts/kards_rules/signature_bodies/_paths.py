"""Recover one complete acyclic event or local override, including every return."""
from collections import defaultdict, deque

from ..bytecode import require
from ..entry_conditions.graph import Graph, _acyclic, _successors


def scope(fn, method):
    if method["kind"] == "event":
        graph = Graph(fn, method["entry"])
        # Even a syntactically bounded loop needs an independently checked counter method.
        require(not graph.loops, "counter_not_reviewed")
        return graph
    require(not fn.graph and not fn.wrapper and next(iter(fn.steps)) == 0, "invalid_local_start")
    pcs = list(fn.steps)
    following = dict(zip(pcs, pcs[1:]))
    # Local functions have no dispatch or event prefix. Use the same continuation semantics.
    graph = Local()
    pending = deque([graph.entry])
    while pending:
        point = pending.popleft()
        if point in graph.edges:
            continue
        pc, stack = point
        require(pc in fn.steps and len(stack) < 32 and len(graph.edges) < 2048, "invalid_local_graph")
        graph.body[pc] = fn.steps[pc]
        graph.edges[point] = _successors(pc, stack, fn.steps[pc], following)
        pending.extend(graph.edges[point])
    require(any(not other for other in graph.edges.values()) and _acyclic(graph.edges, set()),
            "cyclic_or_incomplete_override")
    require(set(graph.body) == {pc for pc, e in fn.steps.items() if e[0] != "end"},
            "uncovered_local_statements")
    graph.branches = {p for (p, _), other in graph.edges.items() if len(other) == 2}
    return graph


class Local:
    def __init__(self):
        self.entry, self.edges, self.body, self.prefix = (0, ()), {}, {}, []

    trace = Graph.trace


def _reads(node):
    if isinstance(node, list):
        for value in node:
            yield from _reads(value)
    elif isinstance(node, dict):
        if "var" in node:
            if node.get("scope") == "local" or node["var"].startswith("__class_"):
                yield node["scope"], node["var"]
        for value in node.values():
            yield from _reads(value)


def check(graph, steps, inputs, outputs, defaults):
    """Intersect writes across all incoming branches. No default for an uninitialized slot."""
    reads, writes = defaultdict(set), defaultdict(set)
    initial = {("local", key) for key in inputs} | {("instance", key) for key in defaults}
    required = {("local", key) for key in outputs}
    require(set(steps) == set(graph.body), "partial_program")
    for pc, step in steps.items():
        if "dst" in step:
            writes[pc].add((step["dst_scope"], step["dst"]))
        outs = {out["param"] for out in step.get("outs", [])}
        for i, value in enumerate(step.get("args", [])):
            if i in outs:
                require(value["scope"] == "local" and "ctx" not in value, "nonlocal_output")
                writes[pc].add(("local", value["var"]))
            else:
                reads[pc].update(_reads(value))
        for attr in ("src", "cond", "recv"):
            reads[pc].update(_reads(step.get(attr)))
        require(not any(scope == "local" and name in inputs for scope, name in writes[pc]), "overwritten_input")
    available, pending = {graph.entry: initial}, deque([graph.entry])
    while pending:
        point = pending.popleft()
        known = available[point] | writes[point[0]]
        for other in graph.edges[point]:
            if other not in available or not available[other] <= known:
                available[other] = available.get(other, known) & known
                pending.append(other)
    exits = []
    for point, targets in graph.edges.items():
        pc = point[0]
        require(reads[pc] <= available[point], "read_before_assignment")
        if not targets:
            require(steps[pc]["op"] == "return" and required <= available[point], "unset_result")
            exits.append(pc)
    return sorted(set(exits))
