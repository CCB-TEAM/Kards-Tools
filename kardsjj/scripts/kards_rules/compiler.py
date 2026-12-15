"""Lower checked client expressions to transient KLink input for offline trials.

Symbol labels and missing type annotations may come from the independently
installed KLink reference. Step order, branches, constants and invocation
arguments are re-emitted from the live installation. No opaque fallback.
"""
from collections import Counter
from copy import deepcopy

from .alignment import align
from .bytecode import require, class_names
from .field_evidence import call_sites


def _value(scope, node, hints, names, statement=False):
    """Regenerate a value, never return the previous reference's executable step."""
    op = node[0]
    if op in ("on", "safe_on", "class_on"):
        key = "recv" if statement else "ctx"
        result = _value(scope, node[2], hints, names, statement)
        result[key] = _value(scope, node[1], hints[key], names)
        return result
    if op in ("var", "member"):
        if op == "var":
            result = {"var": names.locals[(scope, node[1])], "scope": "local"}
        else:
            result = {"var": names.members[node[1:]], "scope": "instance"}
        if "element_type" in hints:
            result["element_type"] = hints["element_type"]
        return result
    if op == "self":
        return {"self": True}
    if op == "struct_member":
        return {"var": names.literals[("property", node[1])],
                "ctx": _value(scope, node[2], hints["ctx"], names)}
    if op == "const":
        v = node[1]
        if v is None:
            return {"none": True}
        return {{str: "str", int: "int", bool: "bool", float: "float"}[type(v)]: v}
    if op == "text":
        return {"str": node[3][0][1] if node[3] else ""}
    if op in ("object", "name"):
        return {"obj" if op == "object" else "name": names.literals[node]}
    if op == "struct":
        return {"struct": names.literals[("struct", node[1])],
                "array": [_value(scope, x, h, names) for x, h in zip(node[3], hints["array"], strict=True)]}
    if op == "switch":
        values = [node[1], node[3]] + [arg for key, _, value in node[2] for arg in (key, value)]
        return {"math": "__SwitchValue", "args": [_value(scope, v, hint, names)
                for v, hint in zip(values, hints["args"], strict=True)]}
    if op in ("array_get", "call"):
        raw = node[1:] if op == "array_get" else node[3]
        args = [_value(scope, arg, hint, names) for arg, hint in zip(raw, hints["args"], strict=True)]
        fn = "Array_Get" if op == "array_get" else names.name(node)
        require(fn, f"未绑定的调用 {scope}/{node[1:3]}")
        if statement:
            outs = [{"param": p["param"], "slot": args[p["param"]]["var"]} for p in hints["outs"]]
            return {"op": hints["op"], "fn": fn, "args": args, "outs": outs}
        return {"math" if "math" in hints else "call": fn, "args": args}
    raise ValueError(f"未实现的表达式 {op}")


def _body(fn, annotations, names):
    rows = []
    labels = {x["bo"]: x for x in annotations}
    for pc, expr in fn.steps.items():
        op = expr[0]
        if op == "dispatch":
            continue
        hint = labels[pc]
        step = dict(bo=pc, i=pc)
        if op in ("on", "safe_on", "class_on", "call"):
            step.update(_value(fn.index, expr, hint, names, True))
        elif op in ("set", "set_array"):
            dest = _value(fn.index, expr[1], {}, names)
            step.update(dst=dest["var"], dst_scope=dest["scope"])
            if op == "set":
                step.update(op="set", src=_value(fn.index, expr[2], hint["src"], names))
            else:
                values = [_value(fn.index, x, h, names) for x, h in zip(expr[2], hint["values"], strict=True)]
                step.update(op="setArray", values=values)
        elif op in ("jump", "push"):
            step.update(op="jump" if op == "jump" else "pushFlow", to=expr[1])
        elif op == "pop":
            step.update(op="popFlow")
        elif op in ("unless", "pop_unless"):
            step.update(op="jumpIfNot" if op == "unless" else "popFlowIfNot",
                        cond=_value(fn.index, expr[-1], hint["cond"], names))
            if op == "unless":
                step.update(to=expr[1])
        elif op in ("return", "end"):
            if op == "return":
                require(expr[1] == ("const", None) or
                        (expr[1][0] == "var" and expr[1][1] in fn.outputs),
                        "不能安全降低带有附加操作的返回值")
            step.update(op="return")
        else:
            raise ValueError(f"未知语句 {op}")
        rows.append(step)
    require(len(rows) == len(annotations), "指令未完整生成")
    return rows


def definition(item):
    """Use numbers read from the local record. Legacy-only metadata stays explicit."""
    fields = {"kredits": "cost", "type": "kind", "attack": "attack", "defense": "defense",
              "range": "range", "operationcost": "operation_cost", "faction": "faction"}
    result = {k: item[v] for k, v in fields.items() if item.get(v) is not None}
    require("kredits" in result and "type" in result, "缺少客户端基础属性")
    return result


def emit(item, routines, names, template):
    """Only an aligned candidate can be emitted; every unknown expression raises."""
    require(names.compared and routines and all(not f.issue for f in routines.values()), "候选没有完整结构")
    program = dict(asset=item["asset"], entrypoints={}, steps=[], definition=definition(item))
    entries = {f.wrapper[1] for f in routines.values() if f.wrapper}
    for label, entry in names.entries.items():
        require(entry in entries, "找不到执行入口")
        program["entrypoints"][label] = entry
    for fn in routines.values():
        if fn.wrapper:
            continue
        if fn.graph:
            program["steps"] = _body(fn, template["steps"], names)
            continue
        name = names.functions[fn.index]
        program.setdefault("locals", {})[name] = _body(fn, template["locals"][name], names)
        for key, slots in (("local_inputs", fn.inputs), ("local_outputs", fn.outputs)):
            program.setdefault(key, {})[name] = [names.locals[(fn.index, ref)] for ref in slots]
    if template.get("instance_defaults"):
        # Not available in the unnamed function export. This is a documented
        # legacy assumption confined to yellow experimental evaluation.
        program["instance_defaults"] = deepcopy(template["instance_defaults"])
    require(program["steps"] or program.get("locals"), "空候选")
    return program


def _shifted(fn, rows, additions):
    """Explain a new trailing boolean by matching the entire relocated graph.

    The candidate is diagnostic only. The new parameter cannot be silently
    dropped or treated as a default without evidence of its meaning.
    """
    statements = [(pc, s) for pc, s in fn.steps.items() if s[0] != "dispatch"]
    require(len(statements) == len(rows), "结构改变")
    new_pc = {s["bo"]: pc for (pc, _), s in zip(statements, rows)}
    require(len(new_pc) == len(rows), "原始地址重复")
    for (pc, raw), hints in zip(statements, rows):
        hints["bo"] = hints["i"] = pc
        if "to" in hints:
            hints["to"] = new_pc[hints["to"]]
        if raw[0] in ("on", "safe_on", "class_on"):
            raw = raw[2]
        if raw[0] != "call" or "args" not in hints:
            continue
        extra = raw[3][len(hints["args"]):]
        if extra:
            require(len(extra) == 1 and extra[0][0] == "const" and type(extra[0][1]) is bool,
                    "不是单个新增的布尔参数")
            additions.append((hints["fn"], len(hints["args"]) + 1, extra[0][1]))
            hints["args"].append({"bool": extra[0][1]})
    return new_pc


def _relocate(routines, reference):
    hints = deepcopy(reference)
    added = []
    graph = next((f for f in routines.values() if f.graph), None)
    if graph:
        offsets = _shifted(graph, hints["steps"], added)
        hints["entrypoints"] = {key: offsets[pc] for key, pc in hints["entrypoints"].items()}
    # An unambiguous local body may have moved as well. An equal length alone
    # is never accepted: align() must subsequently validate the full module.
    for name, old in hints.get("locals", {}).items():
        choices = []
        for fn in routines.values():
            if fn.graph or fn.wrapper:
                continue
            rows = deepcopy(old)
            additions = []
            try:
                _shifted(fn, rows, additions)
            except (ValueError, IndexError, KeyError, TypeError):
                continue
            if additions:
                choices.append((rows, additions))
        if len(choices) == 1:
            hints["locals"][name] = choices[0][0]
            added.extend(choices[0][1])
    require(added, "无可确认的新参数")
    names = align(routines, hints)
    changes = [dict(name=k[0], new_parameter=k[1], value=k[2], occurrences=count)
               for k, count in Counter(added).items()]
    return hints, names, changes


def detect_call_change(routines, reference):
    """Conservatively identify affected shared calls even when every address after them moved."""
    try:
        _, names, changes = _relocate(routines, reference)
        return dict(changes=changes, dependencies=names.dependency_list(), compared=names.compared,
                    reason="新增调用参数语义未证实，已隔离")
    except (KeyError, ValueError, TypeError, IndexError, StopIteration):
        return None


def compile_current(item, routines, reference, helpers=None, *, training=False):
    try:
        program, names, changes = _match(item, routines, reference, helpers)
    except ValueError as original:
        if training or not helpers or helpers.get("status") != "inferred" or not reference:
            raise
        # A reconstructed predicate must never be used as a label for learning other symbols.
        from . import guard_changes
        try:
            try:
                hints, names = guard_changes.reconcile(routines, reference)
            except (ValueError, TypeError, KeyError, IndexError, StopIteration):
                from .evolution import reconcile_receiver
                hints, names = reconcile_receiver(routines, reference)
            program = emit(item, routines, names, hints)
            for change in names.guard_changes:
                guard_changes.verify(program, change)
            changes = []
        except (ValueError, TypeError, KeyError, IndexError, StopIteration):
            from . import graph_deltas
            try:
                program, names, changes = graph_deltas.match(item, routines, reference, helpers)
            except (ValueError, TypeError, KeyError, IndexError, StopIteration):
                raise original from None
    mapping = class_names(routines)
    if mapping:
        for caller, pc, call, _, target in call_sites(routines, mapping):
            if target is None or caller in names.detached or call[1] == 0x46:
                continue
            actual = names.name(call)
            wrapper = routines[target].wrapper
            expected = (names.entries.get(actual) == wrapper[1] if wrapper
                        else actual == names.functions.get(target))
            require(actual and expected and target not in names.detached,
                    f"段 {caller} 地址 {pc} 的目标与本地函数表不符")
    if helpers and helpers.get("status") == "limited":
        from .library_delta import check_sites
        check_sites(item, helpers, routines, names)
    if helpers and helpers.get("result_slots"):
        from . import result_slots
        names.output_changes = result_slots.apply(program, routines, names, helpers["result_slots"])
    return program, names, changes


def _match(item, routines, reference, helpers):
    """Keep new arguments and displaced jumps. Only the audited ABI is executable."""
    try:
        return _compile_complete(item, routines, reference, helpers)
    except ValueError as original:
        if not reference:
            raise
        candidates = []
        locals_count = sum(not f.wrapper and not f.graph for f in routines.values())
        if locals_count != len(reference.get("locals", {})) + 1:
            raise
        for fn in routines.values():
            if not _detachable(fn, routines):
                continue
            kept = {ix: routine for ix, routine in routines.items() if ix != fn.index}
            try:
                program, names, changes = _compile_complete(item, kept, reference, helpers)
            except (ValueError, KeyError, TypeError, IndexError):
                continue
            if "ShouldHighlightInHand" in names.methods.values():
                continue
            names.detached.append(fn.index)
            names.reasons.append(f"段 {fn.index} 无输入、单布尔输出，未见当前程序直接调用，保留为未绑定段")
            candidates.append((program, names, changes))
        if len(candidates) != 1:
            raise original from None
        return candidates[0]


def _detachable(fn, routines):
    """A separate, unbound inherited predicate may never become an inferred no-op.

    The retained trial scope uses only independently aligned entrypoints.
    An explicit call, delegate, member write or conflicting shape blocks it.
    """
    from .bytecode import walk
    if (fn.graph or fn.wrapper or fn.parent is None or fn.parent >= 0 or fn.issue or fn.inputs
            or len(fn.outputs) != 1 or fn.types.get(fn.outputs[0]) != "bool"):
        return False
    mapping = class_names(routines)
    if mapping and any(t == fn.index for _, _, _, _, t in call_sites(routines, mapping)):
        return False
    for entry in routines.values():
        for expr in entry.steps.values():
            for op in walk(expr):
                if op[0] in ("bind", "delegate", "multicast"):
                    return False
                if entry is fn and op[0] in ("set", "set_array") and op[1][0] != "var":
                    return False
                if op[0] == "call" and op[1] in (0x1c, 0x46, 0x68) and op[2] == fn.index:
                    return False
    return True


def _compile_complete(item, routines, reference, helpers):
    try:
        names = align(routines, reference)
    except ValueError as original:
        if not reference or not helpers or helpers.get("status") != "inferred":
            raise
        try:
            return _compile_changed(item, routines, reference, helpers)
        except (KeyError, ValueError, IndexError, TypeError):
            try:
                from .evolution import reconcile
                template, names = reconcile(routines, reference, helpers)
                return emit(item, routines, names, template), names, []
            except (KeyError, ValueError, IndexError, TypeError):
                raise original from None
    return emit(item, routines, names, reference), names, []


def _compile_changed(item, routines, reference, helpers):
    from .bytecode import calls
    wrappers = helpers["spawn"]["wrappers"]
    require(helpers["spawn"]["methods"] == {"false": 3, "true": 6}, "入场方法尚未识别")
    hints, names, changes = _relocate(routines, reference)
    require(all(c["name"] in wrappers for c in changes), "未核对的新参数")
    sites = Counter()
    for routine in routines.values():
        for pc, raw in calls(routine):
            label = names.name(raw)
            if label not in wrappers:
                continue
            decl = wrappers[label]
            flag, out = decl["added_bool_slot"], decl["output_slot"]
            args = raw[3]
            require(len(args) == flag + 1 and args[flag][0] == "const"
                    and type(args[flag][1]) is bool, "新布尔参数不明确")
            kind = "list" if label == "SpawnMultipleCardsOnBattlefield" else "num"
            require(args[out][0] == "var" and routine.types.get(args[out][1]) == kind,
                    f"{label} 输出类型不符")
            sites[label, flag + 1, args[flag][1]] += 1
    require(sites == Counter({(c["name"], c["new_parameter"], c["value"]): c["occurrences"]
                              for c in changes}), "存在未对应的入场调用")
    names.reasons.append("入场方式的两个数值来自本机共用函数，实际事件名仍靠推断")
    return emit(item, routines, names, hints), names, changes


def literal_cards(program):
    """Collect explicit card identities in nested expressions, independent of card names."""
    def visit(node):
        if isinstance(node, list):
            for child in node:
                yield from visit(child)
        elif isinstance(node, dict):
            for key, child in node.items():
                if key in ("name", "str") and isinstance(child, str) and child.startswith("card_"):
                    yield child
                else:
                    yield from visit(child)
    return sorted(set(visit(program.get("steps", []))) | set(visit(program.get("locals", {}))))
