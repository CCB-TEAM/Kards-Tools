"""Conservative event reachability, keeping the execution-flow return stack."""
from .bytecode import require
from .compiler import literal_cards


def _walk(row):
    if isinstance(row, list):
        for item in row:
            yield from _walk(item)
    elif isinstance(row, dict):
        for label in ("fn", "call", "math"):
            if isinstance(row.get(label), str):
                yield row[label]
        for child in row.values():
            yield from _walk(child)


def reachable(rows, entry, graph=True):
    """Both outcomes of every condition are possible. Never follow dead fallthrough."""
    steps = {s["bo"]: s for s in rows}
    require(len(rows) == len(steps) and entry in steps, "流程入口或地址重复")
    addresses = list(steps)
    following = dict(zip(addresses, addresses[1:]))
    first = rows[0]
    initial = (first["to"],) if (graph and first["op"] == "pushFlow" and first["bo"] != entry) else ()
    work = [(entry, initial)]
    visited, seen = set(), set()
    while work:
        pc, stack = work.pop()
        if (pc, stack) in visited:
            continue
        require(pc in steps and len(stack) <= len(steps) and len(visited) < 30000, "流程图无法封闭")
        visited.add((pc, stack))
        seen.add(pc)
        row = steps[pc]
        op = row["op"]
        if op == "return":
            continue
        if op in ("jump", "jumpIfNot"):
            work.append((row["to"], stack))
            if op == "jump":
                continue
        if op in ("popFlow", "popFlowIfNot"):
            require(stack, "缺少流程返回位置")
            work.append((stack[-1], stack[:-1]))
            if op == "popFlow":
                continue
        if op == "pushFlow":
            stack = stack + (row["to"],)
        require(pc in following, "指令缺少后继")
        work.append((following[pc], stack))
    return [s for s in rows if s["bo"] in seen]


def scope(program, entry):
    """Only use the projection if all addressed bodies can be traversed."""
    result, visited = [], set()
    queue = [entry]
    while queue:
        method = queue.pop()
        if method in visited:
            continue
        visited.add(method)
        if method in program["entrypoints"]:
            block = reachable(program["steps"], program["entrypoints"][method])
        else:
            body = program["locals"][method]
            block = reachable(body, body[0]["bo"], graph=False)
        for row in block:
            for name in _walk(row):
                if name in program.get("locals", {}) or name in program["entrypoints"]:
                    queue.append(name)
        result.extend(block)
    return dict(complete=True, statements=len(result), functions=sorted(set(_walk(result))),
                literals=literal_cards({"steps": result}), included=sorted(visited))


def hand_scope(program):
    if "OnPlayedFromHand" not in program.get("entrypoints", {}):
        return {}
    try:
        return scope(program, "OnPlayedFromHand")
    except (KeyError, ValueError, TypeError, IndexError) as exc:
        return dict(complete=False, reason=str(exc))
