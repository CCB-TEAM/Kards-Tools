"""Conservative alignment to local KLink symbol hints.

A numeric reference belongs only to one export. A matching instruction layout
does not establish that a different build still assigns the same function name.
A failed match never silently supplies the previous program.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
import hashlib
import json

from .bytecode import require


HOME = Path.home() / "Documents/KardsTest/KLink-offline-27198077"


@dataclass
class Symbols:
    methods: dict = field(default_factory=dict)
    members: dict = field(default_factory=dict)
    locals: dict = field(default_factory=dict)
    entries: dict = field(default_factory=dict)
    reasons: list = field(default_factory=list)
    literals: dict = field(default_factory=dict)
    functions: dict = field(default_factory=dict)
    detached: list = field(default_factory=list)
    scalar_changes: list = field(default_factory=list)
    guard_changes: list = field(default_factory=list)
    receiver_changes: list = field(default_factory=list)
    current_recovery: list = field(default_factory=list)
    equivalent_bodies: list = field(default_factory=list)
    output_changes: list = field(default_factory=list)
    compared: int = 0

    def copy(self):
        return Symbols(**{k: v.copy() if hasattr(v, "copy") else v for k, v in vars(self).items()})

    @staticmethod
    def bind(table, key, name):
        require(name is not None and table.setdefault(key, name) == name, f"符号不一致 {key} {name}")

    def method(self, node, name):
        self.bind(self.methods, node[1:3], name)

    def member(self, node, name):
        require(node[0] == "member", "预期对象字段")
        self.bind(self.members, node[1:], name)

    def name(self, node):
        return self.methods.get(node[1:3])

    def dependency_list(self):
        return sorted(set(self.methods.values()) - set(self.functions.values()))


def load_index(home=HOME):
    raw = (Path(home) / "BotData/card-ir.json").read_bytes()
    return json.loads(raw.decode("utf-8-sig")), hashlib.sha256(raw).hexdigest()


def _match_value(scope, node, src, symbols):
    key = node[0]
    if key == "struct_member":
        require(set(src) == {"var", "ctx"} and isinstance(src["var"], str) and bool(src["var"])
                and node[2][0] == "var", "结构字段读取缺少本地对象或字段名")
        symbols.bind(symbols.literals, ("property", node[1]), src["var"])
        _match_value(scope, node[2], src["ctx"], symbols)
        return
    if key in ("on", "safe_on", "class_on"):
        receiver = src.get("ctx", src.get("recv"))
        require(receiver is not None, "接收对象缺失")
        _match_value(scope, node[1], receiver, symbols)
        _match_value(scope, node[2], {k: v for k, v in src.items() if k not in ("recv", "ctx")}, symbols)
        return
    require("ctx" not in src and "recv" not in src, "接收对象新增")
    if key == "var":
        require("var" in src and src.get("scope", "local") == "local", "局部变量不一致")
        symbols.bind(symbols.locals, (scope, node[1]), src["var"])
    elif key == "member":
        require("var" in src and src.get("scope") == "instance", "实例变量不一致")
        symbols.member(node, src["var"])
    elif key == "call":
        name = src.get("fn") or src.get("math") or src.get("call")
        require(bool(name) and len(node[3]) == len(src["args"]), "函数参数数量或类型不一致")
        if "math" in src or src.get("op") == "math":
            require(node[1] == 0x68, "运算类型变化")
        symbols.method(node, name)
        for arg, param in zip(node[3], src["args"]):
            _match_value(scope, arg, param, symbols)
        for out in src.get("outs", []):
            require(src["args"][out["param"]].get("var") == out["slot"], "输出槽不一致")
    elif key in ("name", "object"):
        expected = "obj" if key == "object" else "name"
        require(expected in src, "对象或名称引用不一致")
        symbols.bind(symbols.literals, node, src[expected])
    elif key == "switch":
        require(src.get("math") == "__SwitchValue", "多路选择类型不一致")
        args = [node[1], node[3]] + [v for key, _, outcome in node[2] for v in (key, outcome)]
        require(len(args) == len(src["args"]), "多路选择的分支数变化")
        for arg, hint in zip(args, src["args"], strict=True):
            _match_value(scope, arg, hint, symbols)
    elif key in ("array_get", "struct"):
        if key == "array_get":
            require(src.get("math") == "Array_Get", "数组读取与旧符号不符")
            actual, expected = node[1:], src["args"]
        else:
            require("struct" in src and "array" in src, "结构常量不符")
            symbols.bind(symbols.literals, ("struct", node[1]), src["struct"])
            actual, expected = node[3], src["array"]
        require(len(actual) == len(expected), "复合参数数量变化")
        for arg, param in zip(actual, expected):
            _match_value(scope, arg, param, symbols)
    elif key == "text":
        require(isinstance(src.get("str"), str) and node[1] in (0, 1, 2, 3)
                and all(arg[0] == "const" and isinstance(arg[1], str) for arg in node[3]),
                "本地化常量缺少可比明文")
        value = node[3][0][1] if node[3] else ""
        require(src["str"] in ("null", value), "本地化常量内容不同")
        if src["str"] != value:
            symbols.reasons.append("旧工具的文本占位值已由本机常量补齐")
    elif key == "self":
        require(src.get("self") is True, "自身引用不一致")
    elif key == "const":
        value = node[1]
        expected = {bool: "bool", int: "int", str: "str", float: "float", type(None): "none"}[type(value)]
        if value is None:
            require("none" in src, "空值类型变化")
        else:
            require(expected in src and src[expected] == value, "常量内容或类型变化")
    else:
        raise ValueError(f"无法核对表达式 {key}")


def _compare(fn, reference, symbols):
    ops = {"jump": "jump", "unless": "jumpIfNot", "return": "return", "end": "return",
           "push": "pushFlow", "pop": "popFlow", "pop_unless": "popFlowIfNot",
           "set": "set", "set_array": "setArray"}
    steps = {pc: x for pc, x in fn.steps.items() if x[0] != "dispatch"}
    require(bool(steps) and list(steps) == [s["bo"] for s in reference], "语句数量或逻辑地址不同")
    for (pc, raw), ref in zip(steps.items(), reference):
        op = raw[0]
        try:
            if op in ("on", "safe_on", "call", "class_on"):
                require(ref["op"] in ("call", "math"), "不是相同类型调用")
                _match_value(fn.index, raw, ref, symbols)
            else:
                require(ops.get(op) == ref["op"], f"操作不同 {op}")
                if op in ("jump", "unless", "push"):
                    require(raw[1] == ref["to"], "跳转地址变化")
                if op in ("unless", "pop_unless"):
                    _match_value(fn.index, raw[-1], ref["cond"], symbols)
                if op in ("set", "set_array"):
                    _match_value(fn.index, raw[1], {"var": ref["dst"], "scope": ref["dst_scope"]}, symbols)
                    if op == "set":
                        _match_value(fn.index, raw[2], ref["src"], symbols)
                    else:
                        require(len(raw[2]) == len(ref["values"]), "数组长度变化")
                        for x, value in zip(raw[2], ref["values"]):
                            _match_value(fn.index, x, value, symbols)
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            raise ValueError(f"段 {fn.index} 地址 {pc} {exc}") from exc
        symbols.compared += 1


def align(routines, reference):
    """Return only consistent symbol hints. No transfer of legacy control flow."""
    require(bool(reference), "没有配套符号参照")
    require(bool(routines) and all(not f.issue for f in routines.values()), "有指令段未解析")
    result = Symbols()
    graphs = [f for f in routines.values() if f.graph]
    require(len(graphs) == int(bool(reference.get("steps"))), "事件图数量变化")
    wrappers = [f for f in routines.values() if f.wrapper]
    if graphs:
        graph = graphs[0]
        _compare(graph, reference["steps"], result)
        result.entries.update(reference["entrypoints"])
        expected = sorted(result.entries.values())
        require(expected == sorted(f.wrapper[1] for f in wrappers), "出牌或触发入口变化")
        require(all(f.wrapper[0] == graph.index and f.wrapper[1] in graph.steps for f in wrappers),
                "事件派发地址不一致")
    unordered = [f for f in routines.values() if not f.graph and not f.wrapper]
    require(len(reference.get("locals", {})) == len(unordered), "局部函数数量变化")
    # Keep overloaded helpers separate. Ambiguous pairs remain unresolved.
    for name, body in reference.get("locals", {}).items():
        valid = []
        issue = "缺少同结构函数"
        for fn in unordered:
            candidate = result.copy()
            try:
                _compare(fn, body, candidate)
                for names, slots in (("local_inputs", fn.inputs), ("local_outputs", fn.outputs)):
                    labels = reference.get(names, {}).get(name)
                    if labels is not None:
                        require(len(labels) == len(slots), "参数数量变化")
                        for key, label in zip(slots, labels):
                            candidate.bind(candidate.locals, (fn.index, key), label)
                valid.append((fn, candidate))
            except ValueError as e:
                if len(fn.steps) == len(body) or len(unordered) == 1:
                    issue = str(e)
        if len(valid) > 1:
            from .evolution import interchangeable
            if interchangeable(valid, reference, name, routines):
                pair = sorted(f.index for f, _ in valid)
                valid = valid[:1]
                valid[0][1].equivalent_bodies.append(pair)
                valid[0][1].reasons.append(f"段 {pair} 的输入输出、指令及对应参照完全相同，入口名称顺序仍未确认")
        require(len(valid) == 1, f"{name} {issue}" if not valid else f"同构函数冲突 {name}")
        fn, result = valid[0]
        result.functions[fn.index] = name
        unordered.remove(fn)
    require(result.compared > 0, "无可核对的执行语句")
    result.reasons.append(f"旧内核符号与本机 {result.compared} 个语句地址、操作及可比参数匹配，编号含义仍属推断")
    return result


def dependency_counts(index, names):
    """Count distinct consumers (not number of calls) in a named reference."""
    consumers = defaultdict(set)
    def visit(node, used, local):
        if isinstance(node, list):
            for child in node:
                visit(child, used, local)
        elif isinstance(node, dict):
            for tag in ("fn", "math", "call"):
                if isinstance(node.get(tag), str) and node[tag] not in local:
                    used.add(node[tag])
            for child in node.values():
                visit(child, used, local)
    for name in names:
        record = index.get(name, {})
        deps = set()
        visit(record.get("steps", []), deps, record.get("locals", {}))
        visit(record.get("locals", {}), deps, record.get("locals", {}))
        for function in deps:
            consumers[function].add(name)
    return {key: sorted(value) for key, value in sorted(consumers.items(), key=lambda x: (-len(x[1]), x[0]))}
