"""Reconstruct changed byte-valued entry predicates. Always lower the current graph."""
from copy import deepcopy

from ..alignment import align
from ..bytecode import class_names, require, walk

EVENT = "OnOtherCardEnterPlay"
EQUAL, EITHER, BOTH = "EqualEqual_ByteByte", "BooleanOR", "BooleanAND"
TESTS = ("unless", "pop_unless")
BRANCHES = ("jumpIfNot", "popFlowIfNot")


def _slot(name):
    return dict(var=name, scope="local")


def _assignment(pc, dst, op, left, right):
    return dict(op="set", bo=pc, i=pc, dst_scope="local", dst=dst, src=dict(math=op, args=[left, right]))


def _input(routines, fn, address):
    (wrapper,) = [f for f in routines.values() if f.wrapper == (fn.index, address)]
    pins = wrapper.inputs
    require([wrapper.types[i] for i in pins] == ["object", "byte"] and not wrapper.outputs,
            "入场事件参数不同")
    copies = [s for s in wrapper.steps.values() if s[0] == "save"]
    require([c[2] for c in copies] == [("var", i) for i in pins]
            and [fn.types[c[1]] for c in copies] == ["object", "byte"], "入场事件传参不符")
    key = copies[1][1]
    require(sum(s[0] == "save" and s[1] == key for f in routines.values()
                for s in f.steps.values()) == 1, "多个入口共用这个入场字段")
    return ("var", key)


def _binary(fn, node):
    if (node[0] == "set" and node[1][0] == "var" and fn.types.get(node[1][1]) == "bool"
            and node[2][:2] == ("call", 0x68) and node[2][2] < 0 and len(node[2][3]) == 2):
        return node[2]
    return None


def _pairs(fn, rows):
    """Identify two typed equality candidates and the single writer feeding a condition."""
    binary = {pc: _binary(fn, s) for pc, s in rows.items()}
    by_slot = {}
    uses = {}
    for pc, s in rows.items():
        for item in walk(s):
            if item[0] == "var":
                uses.setdefault(item, []).append(pc)
        if binary[pc]:
            by_slot[s[1]] = pc
    for join, op in binary.items():
        if not op or any(x[0] != "var" or x not in by_slot for x in op[3]):
            continue
        a, b = [by_slot[x] for x in op[3]]
        left, right = binary[a], binary[b]
        method = left[3][0]
        if (not a < b < join or method[0] != "var" or fn.types.get(method[1]) != "byte"
                or right[3][0] != method or left[2] != right[2] or left[2]+1 != op[2]):
            continue
        literals = [side[3][1] for side in (left, right)]
        if any(x[0] != "const" or type(x[1]) is not int or not 0 <= x[1] <= 255 for x in literals):
            continue
        if literals[0] == literals[1] or any(uses[rows[p][1]] != [p, join] for p in (a, b)):
            continue
        output = rows[join][1]
        if len(uses[output]) != 2 or uses[output][0] != join:
            continue
        last = uses[output][-1]
        end = last
        if binary[last]:
            if (binary[last][3][1] != output or binary[last][2] != op[2]+1
                    or len(uses[rows[last][1]]) != 2 or uses[rows[last][1]][0] != last):
                continue
            end = uses[rows[last][1]][1]
            output = rows[last][1]
        if rows[end][0] not in TESTS or rows[end][-1] != output or end <= join:
            continue
        # No path may jump into the middle of the boolean computation.
        targets = {s[1] for s in rows.values() if s[0] in ("jump", "push", "unless")}
        if any(a < pc <= end for pc in targets) or any(
                s[0] in ("jump", "return", "pop", "unless", "pop_unless", "end")
                for pc, s in rows.items() if a <= pc < end):
            continue
        yield (a, b, join, last), end, method, [x[1] for x in literals]


def _old_three(steps, slot):
    """A previous 3-way disjunction can shrink to a pair. Only its own constants may disappear."""
    for i, first in enumerate(steps[:-5]):
        block = steps[i:i+6]
        if any(r["op"] != "set" or r.get("dst_scope") != "local" for r in block[:5]):
            continue
        if [r["src"].get("math") for r in block[:5]] != [EQUAL]*3 + [EITHER]*2:
            continue
        a, b, c, combine, output, test = block
        if test["op"] not in BRANCHES or test["cond"] != _slot(output["dst"]):
            continue
        if (combine["src"]["args"] != [_slot(a["dst"]), _slot(b["dst"])]
                or output["src"]["args"] != [_slot(combine["dst"]), _slot(c["dst"])]):
            continue
        values = []
        for r in block[:3]:
            args = r["src"]["args"]
            if len(args) == 2 and args[0] == slot and set(args[1]) == {"int"}:
                values.append(args[1]["int"])
        if len(set(values)) == 3 and all(type(v) is int and 0 <= v <= 255 for v in values):
            yield i, values


def _map(steps, pcs, removed):
    """Rebase retained labels, including jumps to the beginning of an inserted expression."""
    addresses = iter(pcs)
    result = {}
    for row in steps:
        entry = current = next(addresses)
        while current in removed:
            current = next(addresses)
        result[row["bo"]] = (entry, current)
    require(next(addresses, None) is None and len(result) == len(steps), "条件之外存在未绑定语句")
    for s in steps:
        s["bo"] = s["i"] = result[s["bo"]][1]
        if "to" in s:
            s["to"] = result[s["to"]][0]
    return {k: pair[0] for k, pair in result.items()}


def _normalize_queries(steps, rows, start, finish):
    """A compiler can schedule a pure negation before an unrelated single-output type query."""
    touched = []
    for i in range(len(steps)-1):
        query, neg = steps[i:i+2]
        p, q = query["bo"], neg["bo"]
        if (not start < p < q < finish or query.get("op") != "call" or query.get("fn") != "IsInfantry"
                or neg.get("src", {}).get("math") != "Not_PreBool" or rows[p][0] != "set"):
            continue
        require(neg["dst_scope"] == "local" and len(query["args"]) == len(query["outs"]) == 1
                and query["outs"][0] == {"slot": query["args"][0]["var"], "param": 0}
                and query["args"][0]["scope"] == query["recv"]["scope"] == "local"
                and len(neg["src"]["args"]) == 1 and neg["src"]["args"][0]["scope"] == "local"
                and len({query["recv"]["var"], query["args"][0]["var"], neg["dst"],
                         neg["src"]["args"][0]["var"]}) == 4, "取反与查询之间存在变量依赖")
        steps[i:i+2] = [dict(neg, bo=p, i=p), dict(query, bo=q, i=q)]
        touched.append([p, q])
    return touched


def _candidate(routines, fn, reference, rows, sites, end, method, values):
    from ..flow import reachable
    a, b, join, last = sites
    name = "K2Node_Event_method" + ("_" + str(method[1][1]-1) if method[1][1] else "")
    slot = _slot(name)
    template = deepcopy(reference)
    steps = template["steps"]
    previous, moved = [], []
    merged = end != last
    if len(rows) == len(steps)-2 and not merged:
        (start, previous), = _old_three(steps, slot)
        original = steps[start:start+5]
        # Remove the old computation as one block. No other branches can read its interior.
        lost = {s["bo"] for s in original[1:]}
        require(not lost.intersection(template["entrypoints"].values())
                and not any(r.get("to") in lost for r in steps), "旧条件包含其他跳入点")
        steps[start:start+5] = [original[0], original[1], original[3]]
        steps[start+1]["src"]["args"][1]["int"] = values[1]
        steps[start]["src"]["args"][1]["int"] = values[0]
        steps[start+3]["cond"] = _slot(original[3]["dst"])
        mapping = _map(steps, rows, set())
        require([s["bo"] for s in steps[start:start+4]] == list(sites), "替换位置不匹配")
    else:
        require(len(rows) == len(steps)+4, "入场条件以外的长度变化")
        mapping = _map(steps, rows, set(sites))
        moved = _normalize_queries(steps, rows, a, end)
        retained = {s["bo"]: s for s in steps}
        # The same event byte must have a pre-existing typed comparison in a retained instruction.
        require(any((entry := _binary(fn, rows[pc])) and method in entry[3]
                    and s.get("src", {}).get("math") in (EQUAL, "NotEqual_ByteByte")
                    and slot in s["src"]["args"] for pc, s in retained.items()), "入场方式缺少可比来源")
        first, second, combined, extra = ["CurrentPredicate_" + str(p) for p in sites]
        steps.extend([_assignment(a, first, EQUAL, slot, dict(int=values[0])),
                      _assignment(b, second, EQUAL, slot, dict(int=values[1])),
                      _assignment(join, combined, EITHER, _slot(first), _slot(second))])
        if merged:
            test = retained[end]
            require(test["op"] in BRANCHES and test["cond"].get("scope") == "local", "旧条件不直接读取局部变量")
            steps.append(_assignment(last, extra, BOTH, test["cond"], _slot(combined)))
            test["cond"] = _slot(extra)
        else:
            require(rows[end][0] == "unless" and rows[rows[end][1]] == ("return", ("const", None)),
                    "附加筛选的失败分支并非空返回")
            steps.append(dict(bo=end, i=end, op="jumpIfNot", to=rows[end][1], cond=_slot(combined)))
        steps.sort(key=lambda s: s["bo"])
    template["entrypoints"] = {label: mapping[pc] for label, pc in template["entrypoints"].items()}
    entry = template["entrypoints"][EVENT]
    require(_input(routines, fn, entry) == method, "入场事件的方式参数不符")
    require(not any(node[0] in ("set", "set_array") and node[1] == method for node in rows.values()),
            "入场输入被覆盖")
    owners = {k for k, pc in template["entrypoints"].items()
              if set(sites) & {s["bo"] for s in reachable(steps, pc)}}
    require(owners == {EVENT} and all(pc <= a or pc > end for pc in template["entrypoints"].values()),
            "新增判断与其他入口交叉")
    names = align(routines, template)
    _anchors(fn, rows, steps, sites, names, previous)
    names.reasons[-1] = f"按本机指令重建 {names.compared} 个步骤，入场条件单独对照，其余与原参照对应"
    names.reasons.append("本机入场方式条件按字节输入、布尔连接和跳转重新生成。运算符及事件名称仍依赖符号推断")
    names.guard_changes = [dict(event=EVENT, entry=entry, field=name, previous=previous, values=values,
                                comparisons=[a, b], combine=join, gate=last if merged else None,
                                branch=end, moved=moved, inferred=True)]
    return template, names


def _anchors(fn, rows, steps, sites, names, previous):
    a, b, join, last = sites
    # The observed import order is relative to this card only. Anchor both sides of an unknown
    # boolean operator in unchanged statements. A lone byte equality cannot distinguish AND from OR.
    eq, either = rows[a][2][2], rows[join][2][2]
    anchors = {row[2][2]: s["src"]["math"] for s in steps if s["bo"] not in sites
               and (row := rows[s["bo"]]) and _binary(fn, row) and s["src"].get("math")}
    if not previous:
        require(anchors.get(eq) == EQUAL and
                (anchors.get(either) == EITHER or anchors.get(either+1) == BOTH),
                "布尔运算缺少两侧参照")
    require(rows[a][1][1][0] == rows[b][1][1][0] and rows[join][1][1][0] < rows[a][1][1][0],
            "局部返回属性次序不同")
    if rows[last][0] == "set":
        require(rows[last][1][1][0] < rows[join][1][1][0], "布尔连接返回属性次序不同")
    local = [v for (ix, _), v in names.locals.items() if ix == fn.index]
    require(len(set(local)) == len(local), "不同临时量共用名称")


def verify(program, change):
    """Compare all byte values against the emitted expression, independently from reachability."""
    steps = {s["bo"]: s for s in program["steps"]}
    a, b = change["comparisons"]
    pcs = [a, b, change["combine"]]
    gate = change["gate"]
    if gate is not None:
        pcs.append(gate)
    expression = [steps[pc] for pc in pcs]
    test = steps[change["branch"]]
    require(test["op"] in BRANCHES and test["cond"] == _slot(expression[-1]["dst"])
            and program["entrypoints"][change["event"]] == change["entry"]
            and len(set(pcs)) == len(pcs) and pcs == sorted(pcs) and pcs[-1] < test["bo"],
            "入场条件顺序或跳转读取点不符")
    require([r["src"]["math"] for r in expression] == [EQUAL, EQUAL, EITHER] + ([BOTH] if gate else [])
            and all(r["op"] == "set" and r["dst_scope"] == "local" for r in expression),
            "入场条件表达式不符")
    scenarios = 0
    for previous in ((False, True) if gate is not None else (True,)):
        for method in range(256):
            values = {change["field"]: method}
            if gate is not None:
                values[steps[gate]["src"]["args"][0]["var"]] = previous
            for row in expression:
                src = row["src"]
                left, right = (arg["int"] if set(arg) == {"int"} else values[arg["var"]]
                               for arg in src["args"])
                if src["math"] == EQUAL:
                    require(type(left) is type(right) is int, "入场判断值应为整数")
                    result = left == right
                else:
                    require(type(left) is type(right) is bool, "逻辑运算需要布尔值")
                    result = (left and right) if src["math"] == BOTH else (left or right)
                values[row["dst"]] = result
            require(values[test["cond"]["var"]] == (previous and method in change["values"]),
                    "生成后的条件与本机输入范围不一致")
            scenarios += 1
    change["comparisons_checked"] = scenarios
    return scenarios


def reconcile(routines, reference):
    require(reference and EVENT in reference["entrypoints"] and class_names(routines), "缺少入场声明")
    fn, = [r for r in routines.values() if r.graph]
    rows = {pc: s for pc, s in fn.steps.items() if s[0] != "dispatch"}
    require(len(rows)-len(reference["steps"]) in (4, -2), "不适用入场条件变化")
    matches = []
    for sites, end, method, values in _pairs(fn, rows):
        try:
            matches.append(_candidate(routines, fn, reference, rows, sites, end, method, values))
        except (ValueError, KeyError, IndexError, TypeError, StopIteration):
            continue
    require(len(matches) == 1, "入场条件无法唯一对应")
    return matches[0]
