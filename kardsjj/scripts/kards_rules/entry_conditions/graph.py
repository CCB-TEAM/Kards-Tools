"""Address-preserving control flow, including the Blueprint execution-flow stack."""
from collections import defaultdict, deque
from dataclasses import dataclass

from ..bytecode import require, walk
from .. import class_fields


@dataclass(frozen=True)
class Loop:
    check: int
    branch: int
    start: int
    increment: int
    copy: int
    counter: tuple
    lower: int
    upper: int


def loops(fn):
    """Recognize literal-bound counter patterns, not array-length comparisons."""
    pcs = list(fn.steps)
    ops = list(fn.steps.values())
    for j, test in enumerate(ops[:-1]):
        if not class_fields._math(test, 2) or not class_fields._local(fn, test[1], "bool"):
            continue
        branch = ops[j + 1]
        x, upper = test[2][3]
        if (branch[0] not in ("unless", "pop_unless") or branch[-1] != test[1]
                or not class_fields._local(fn, x, "num") or upper[0] != "const" or type(upper[1]) is not int):
            continue
        seeds = [(i, op[2][1]) for i, op in enumerate(ops) if op[:2] == ("set", x)
                 and op[2][0] == "const" and type(op[2][1]) is int]
        increments = [i for i, op in enumerate(ops[:-2]) if class_fields._math(op, 2)
                      and class_fields._local(fn, op[1], "num") and op[1] != x
                      and op[2][3] == [x, ("const", 1)] and type(op[2][3][1][1]) is int
                      and ops[i + 1] == ("set", x, op[1])
                      and (i + 2 == j or ops[i + 2] == ("jump", pcs[j]))]
        if len(seeds) != 1 or len(increments) != 1:
            continue
        (seed, lower), inc = seeds[0], increments[0]
        if (not 0 <= lower <= upper[1] <= 12 or seed + 1 >= len(ops)
                or (seed + 1 != j and ops[seed + 1] != ("jump", pcs[j]))
                or sum(v == x for e in ops for v in walk(e)) != 4):
            continue
        yield Loop(pcs[j], pcs[j + 1], pcs[seed], pcs[inc], pcs[inc + 1], x[1], lower, upper[1])


def _successors(pc, stack, node, following):
    tag = node[0]
    if tag == "return":
        require(node[1] == ("const", None), "nonempty_return")
        return ()
    if tag == "jump":
        return ((node[1], stack),)
    if tag == "pop":
        require(stack, "empty_pop")
        return ((stack[-1], stack[:-1]),)
    require(pc in following, "missing_successor")
    nxt = following[pc]
    if tag == "push":
        return ((nxt, stack + (node[1],)),)
    if tag == "pop_unless":
        require(stack, "empty_pop_branch")
        return ((nxt, stack), (stack[-1], stack[:-1]))
    if tag == "unless":
        return ((nxt, stack), (node[1], stack))
    return ((nxt, stack),)


def _acyclic(edges, cuts):
    # After cutting the verified counter increments no cycle may remain.
    degrees = {state: 0 for state in edges}
    for point, successors in edges.items():
        if point[0] not in cuts:
            for other in successors:
                degrees[other] += 1
    pending = deque(k for k, n in degrees.items() if not n)
    count = 0
    while pending:
        point = pending.popleft()
        count += 1
        if point[0] not in cuts:
            for other in edges[point]:
                degrees[other] -= 1
                if degrees[other] == 0:
                    pending.append(other)
    return count == len(edges)


def _bounded(edges, entry, loop):
    """Check all remaining paths with a concrete induction variable.

    A syntactically plausible increment can still be skipped, reset or
    reached again from a false exit. Only cut the loop after excluding those.
    """
    for point, targets in edges.items():
        for dest in targets:
            require(dest[0] != loop.copy or point[0] == loop.increment, "skipped_increment")
            require(dest[0] != loop.branch or point[0] == loop.check, "skipped_comparison")
    pending, expanded, reached = deque([(entry, None)]), {}, set()
    while pending:
        state = pending.popleft()
        if state in expanded:
            continue
        point, value = state
        pc, targets = point[0], edges[point]
        if pc == loop.start:
            require(value is None, "counter_reset")
            value = loop.lower
        elif pc == loop.copy:
            require(value is not None and value <= loop.upper, "counter_overflow")
            value += 1
        elif pc == loop.branch:
            require(value is not None, "counter_uninitialized")
            targets = (targets[0 if value <= loop.upper else 1],)
        reached.add(point)
        expanded[state] = tuple((other, value) for other in targets)
        pending.extend(expanded[state])
    require(reached == edges.keys() and _acyclic(expanded, set()), "unknown_counter_flow")


class Graph:
    def __init__(self, fn, entry):
        require(fn.graph and entry in fn.steps, "missing_event")
        pcs = list(fn.steps)
        following = dict(zip(pcs, pcs[1:]))
        self.prefix = []
        first = fn.steps[pcs[0]]
        if first[0] == "push" and pcs[0] != entry:
            self.prefix = [dict(bo=pcs[0], i=pcs[0], op="pushFlow", to=first[1])]
        self.entry = (entry, (first[1],) if self.prefix else ())
        pending = deque([self.entry])
        self.edges, self.body = {}, {}
        while pending:
            point = pending.popleft()
            if point in self.edges:
                continue
            pc, stack = point
            require(pc in fn.steps and len(stack) < 32 and len(self.edges) < 2048, "incomplete_graph")
            self.body[pc] = fn.steps[pc]
            self.edges[point] = _successors(pc, stack, fn.steps[pc], following)
            pending.extend(self.edges[point])
        require(any(not targets for targets in self.edges.values()), "no_exit")
        self.loops = [x for x in loops(fn) if x.check in self.body]
        require(all({x.increment, x.copy, x.start, x.branch} <= self.body.keys() for x in self.loops),
                "partial_counter")
        require(_acyclic(self.edges, {x.copy for x in self.loops}), "unsupported_cycle")
        require(len(self.loops) <= 1, "multiple_counters")
        for loop in self.loops:
            _bounded(self.edges, self.entry, loop)
        self.branches = {pc for (pc, _), successors in self.edges.items() if len(successors) == 2}

    def verify_assignments(self, rows, seeds):
        """Every incoming path must initialize a local before it is consumed."""
        writes, reads = defaultdict(set), defaultdict(set)

        def collect(value, into):
            if isinstance(value, list):
                for item in value:
                    collect(item, into)
            elif isinstance(value, dict):
                if value.get("scope") == "local" and "var" in value:
                    into.add(value["var"])
                for sub in value.values():
                    collect(sub, into)

        for pc, row in rows.items():
            if "dst" in row:
                require(row["dst_scope"] == "local", "member_write")
                writes[pc].add(row["dst"])
            outs = {v["param"] for v in row.get("outs", [])}
            for j, arg in enumerate(row.get("args", [])):
                collect(arg, writes[pc] if j in outs else reads[pc])
            for key in ("src", "cond", "recv", "values"):
                collect(row.get(key), reads[pc])
            require(not writes[pc].intersection(seeds), "input_alias")
        pending = deque([self.entry])
        available = {self.entry: set(seeds)}
        while pending:
            state = pending.popleft()
            outgoing = available[state] | writes[state[0]]
            for other in self.edges[state]:
                if other not in available or not available[other] <= outgoing:
                    available[other] = available.get(other, outgoing) & outgoing
                    pending.append(other)
        require(all(reads[pc] <= available[pc, stack] for pc, stack in self.edges), "partial_assignment")

    def trace(self, history):
        """Validate the actual top-level VM instruction sequence including the final return."""
        expected = {self.entry}
        taken = []
        for pc in history:
            matches = [state for state in expected if state[0] == pc]
            require(len(matches) == 1, "unexpected_execution_path")
            state = matches[0]
            if len(expected) == 2:
                taken.append((previous[0], self.edges[previous][0] == state))
            previous, expected = state, self.edges[state]
        require(not expected, "execution_stopped_early")
        return taken
