"""Narrow reconciliation for changed numeric and Boolean arguments.

No card IDs, inferred names for unknown methods, or changed control flow.
The current body is authoritative. A reconciled template is private to one
comparison and must still pass every full module and class-table check.
"""
from copy import deepcopy

from .alignment import align
from .bytecode import class_names, require
from .helper_evidence import HAND


def _current_signature(helpers, label):
    if label == "SpawnCardInHandBySide":
        spec = HAND.split()
        hand = helpers.get("spawn", {})
        if hand.get("hand_routine") and hand.get("hand_arity") == len(spec):
            return spec
    evidence = helpers.get("helpers", {}).get(label, {})
    if evidence.get("routine") and isinstance(evidence.get("signature"), list):
        return evidence["signature"]
    return []


def _reconcile(fn, row, node, helpers):
    if node[0] not in ("on", "safe_on") or node[1][0] != "member" or node[2][0] != "call":
        return []
    call, label = node[2], row.get("fn")
    if call[1] != 0x45 or row.get("op") != "call" or not label:
        return []
    slots = _current_signature(helpers, label)
    if not slots or len(slots) != len(call[3]) or len(slots) != len(row.get("args", [])):
        return []
    differences = []
    for index, (param, expected, actual) in enumerate(zip(slots, row["args"], call[3], strict=True)):
        if actual[0] != "const":
            continue
        value = actual[1]
        key = {bool: "bool", int: "int"}.get(type(value))
        if not key or set(expected) != {key} or type(expected[key]) != type(value) or expected[key] == value:
            continue
        # Enums, flags stored as bytes and object IDs can change interpretation
        # when the build changes. No coercion from integer to bool or enum.
        require(param == ("bool" if key == "bool" else "num"), "变动的参数与本机构建声明类型不同")
        require(not any(out["param"] == index for out in row.get("outs", [])), "变动的是输出位置")
        differences.append(dict(segment=fn.index, pc=row["bo"], method=label, parameter=index,
                                previous=expected[key], current=value, kind=key))
        expected[key] = value
    if differences:
        outputs = [i for i, tag in enumerate(slots) if tag.startswith("out:")]
        require(outputs == [o["param"] for o in row.get("outs", [])], "共享函数声明的输出位置改变")
        for index in outputs:
            actual = call[3][index]
            require(actual[0] == "var" and fn.types.get(actual[1]) == slots[index][4:],
                    "共享函数声明的输出类型改变")
    return differences


def reconcile(routines, reference, helpers):
    """Allow only typed input deltas in a known direct call at an unchanged PC."""
    require(helpers.get("status") == "inferred" and class_names(routines), "缺少当前版本的声明表")
    graph, = [fn for fn in routines.values() if fn.graph]
    template = deepcopy(reference)
    changes = []
    for row in template["steps"]:
        changes.extend(_reconcile(graph, row, graph.steps[row["bo"]], helpers))
    require(changes, "没有可单独核对的共享函数参数变化")
    names = align(routines, template)
    names.scalar_changes = changes
    names.reasons.append(f"按当前共享函数声明重新读取 {len(changes)} 处参数变化，旧值仅留作版本比较")
    return template, names


def _threaded_pair(steps, row):
    """Swap only two one-use boolean temporary names feeding the same conjunction."""
    def count(expr, names):
        if isinstance(expr, dict):
            return int(expr.get("var") in names) + sum(count(v, names) for v in expr.values())
        return sum(count(v, names) for v in expr) if isinstance(expr, list) else 0
    i = steps.index(row)
    other = steps[i+1]
    require(other.get("fn") == row["fn"] and "recv" not in other and len(other["args"]) == 1
            and other["args"][0]["scope"] == "local" and other["outs"] == [{"param":0, "slot":other["args"][0]["var"]}],
            "连续判断的布尔输出不同")
    a, b = row["args"][0], other["args"][0]
    require(a != b and count(steps, {a["var"], b["var"]}) == 4, "连续判断的输出还有其他读取点")
    (j,) = [j for j, s in enumerate(steps) if s.get("src", {}).get("math") == "BooleanAND"
            and s["src"]["args"][1] == b]
    check = steps[j+1]
    require(j > i+1 and check.get("src", {}).get("math") == "BooleanAND"
            and check["src"]["args"] == [dict(scope="local", var=steps[j]["dst"]), a]
            and steps[j]["dst_scope"] == "local", "判断结果不在同一逻辑与链上")
    for key in ("args", "outs"):
        row[key], other[key] = other[key], row[key]


def reconcile_receiver(routines, reference):
    """Recover a newly explicit event receiver on a previously typed native predicate."""
    from dataclasses import replace
    from .compiler import _shifted
    from .flow import reachable
    from .receiver_evidence.sites import TYPES, ZONES

    graph, = [f for f in routines.values() if f.graph]
    require(class_names(routines) and reference["steps"], "缺少事件声明")
    template, additions = deepcopy(reference), []
    moved = _shifted(graph, template["steps"], additions)
    require(not additions, "接收对象与参数同时变化")
    template["entrypoints"] = {k:moved[v] for k,v in template["entrypoints"].items()}
    old = dict(graph.steps)
    candidates = []
    for row in template["steps"]:
        pc = row["bo"]
        raw = graph.steps[pc]
        if raw[0] != "on" or "recv" in row or row.get("op") != "call":
            continue
        actor, call = raw[1], raw[2]
        require(row["fn"] in (*TYPES, *ZONES) and call[:2] == ("call", 0x1c) and call[2] < 0
                and len(call[3]) == 1 and call[3][0][0] == "var" and graph.types[call[3][0][1]] == "bool"
                and row["outs"] == [{"slot":row["args"][0]["var"], "param":0}]
                and actor[0] == "var" and graph.types[actor[1]] == "object", "非单输出的原生判断")
        # A different, already explicit call in the same class must independently identify the import.
        require(any(s.get("fn") == row["fn"] and s.get("recv", {}).get("scope") == "local"
                    and graph.steps[s["bo"]][0] == "on" and graph.steps[s["bo"]][2][:3] == call[:3]
                    for s in template["steps"]), "当前方法缺少显式接收对象参照")
        old[pc] = call
        candidates.append((row, actor))
    require(candidates, "没有新增的显式对象")
    # A disposable comparison recovers the name from other uses. Never emit this projection.
    projected = {**routines, graph.index:replace(graph, steps=old)}
    swapped = False
    try:
        prior = align(projected, template)
    except ValueError:
        (only,) = candidates
        _threaded_pair(template["steps"], only[0])
        prior = align(projected, template)
        swapped = True
    observations = []
    for row, actor in candidates:
        pc = row["bo"]
        label = prior.locals[graph.index, actor[1]]
        require(label.startswith("K2Node_Event_"), "新增接收对象不是同一事件传入的对象")
        (event, entry), = [(k, offset) for k, offset in template["entrypoints"].items()
                           if pc in {r["bo"] for r in reachable(template["steps"], offset)}]
        (wrapper,) = [f for f in routines.values() if f.wrapper == (graph.index, entry)]
        (_, _, value), = [s for s in wrapper.steps.values() if s[:2] == ("save", actor[1])]
        require(value[0] == "var" and value[1] in wrapper.inputs and wrapper.types[value[1]] == "object"
                and not any(s[0] in ("set", "set_array") and s[1] == actor for s in graph.steps.values())
                and all(out["slot"] != label for step in template["steps"] for out in step.get("outs", [])),
                "事件对象不是传入的原值")
        row["recv"] = dict(var=label, scope="local")
        observations.append(dict(event=event, pc=pc, method=row["fn"], field=label,
                                 parameter=wrapper.inputs.index(value[1]), paired_outputs=swapped))
    names = align(routines, template)
    names.receiver_changes = observations
    names.reasons[-1] = "本机新增了显式判断对象。已沿当前事件入参、相同查询的独立引用和全部跳转核对，字段名仍依赖推断"
    return template, names


def interchangeable(candidates, reference, name, routines):
    """Check symmetry *before* choosing between two indistinguishable locals.

    Two entries with different implicit engine roles may use the very same
    computation. Only allow an exchange when neither has a local call edge
    and every bytecode instruction, type, parameter and label is identical.
    """
    from .field_evidence import call_sites
    if len(candidates) != 2:
        return False
    (left, _), (right, _) = candidates
    if not all(getattr(left, k) == getattr(right, k) for k in ("steps", "inputs", "outputs", "types", "compiled")):
        return False
    if any(f.parent is None or f.parent >= 0 for f in (left, right)):
        return False
    reference_keys = ("locals", "local_inputs", "local_outputs")
    peers = [other for other in reference["locals"]
             if all(reference.get(field, {}).get(other) == reference.get(field, {}).get(name)
                    for field in reference_keys)]
    if len(peers) != 2 or not (mapping := class_names(routines)):
        return False
    indices = {left.index, right.index}
    return not any(target in indices for _, _, _, _, target in call_sites(routines, mapping))
