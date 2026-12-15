"""Scoped class fields, local edges, loop patterns and inherited method signatures.

Class declaration and local edge reads are independent of KLink. Inferred names
remain diagnostics even when every held-out example has the same label.
"""
from collections import Counter, defaultdict
import json
import re
import struct

from . import alignment, asset_registry, bytecode, compiler, field_evidence, helper_evidence, inventory
from . import symbol_evidence as symbols
from .bytecode import require


_HEADER = struct.Struct("<7IQ")
_KINDS = {(8, 51): "object", (4, 47): "num", (1, 53): "bool", (12, 47): "name",
          (1, 51): "byte", (1, 102): "enum", (16, 47): "string_like"}


def _properties(body, props, end):
    count, = struct.unpack_from("<I", body, props)
    begin = props + 4
    starts = [begin + m.start() - 16 for m in re.finditer(rb"\x01\0\x20\0\x01\0\0\0", body[begin:end])]
    require(count == len(starts) and (starts or [end])[0] == begin, "类成员声明数量不一致")
    declared = {}
    for at, following in zip(starts, starts[1:] + [end]):
        width = following - at
        require(width >= 47, "类成员声明截断")
        typ, ext, index, suffix, _, _, size, flags = _HEADER.unpack_from(body, at)
        key = index, suffix
        require(not ext and max(typ, index, suffix) < 100000 and key not in declared, "类成员编号冲突")
        kind = _KINDS.get((size, width), "unknown")
        if flags == 0x202000 and (size, width) == (16, 51):
            kind = "graph_frame"
        elif size == 16 and width in (94, 98):
            _, extra, name, serial, inner, dim, value, mask = _HEADER.unpack_from(body, at + 47)
            require((name, serial) == key and (extra, inner, dim, mask) == (0, 1, 1, 0),
                    "集合成员与子属性不同")
            kind = "list[" + _KINDS.get((value, width - 47), "unknown") + "]"
        elif size == 80:
            # Complex collection declarations are retained without guessing
            # their container or nested types solely from their in-memory size.
            kind = "unknown_collection"
        declared[key] = dict(index=index, suffix=suffix, type_index=typ, kind=kind,
                             width=size, declaration_bytes=width, property_flags=flags)
    return declared


class _ScopeReader(symbols._Reader):
    """Retain the terminal owner of each FFieldPath the normal reader skips."""
    def __init__(self, body):
        super().__init__(body)
        self.scope = {}

    def expr(self):
        node = super().expr()
        if node[0] in ("var", "member", "default"):
            self.scope[id(node)] = struct.unpack_from("<i", self.body, self.at - 4)[0]
        return node


def _member_key(node):
    return node[1], node[2] if len(node) > 2 else 0


def _scopes(body, routines, parent, declared, anchors):
    fields, receivers, variables = {}, set(), Counter()
    for fn in routines.values():
        reader = _ScopeReader(body[fn.offset + 8:fn.offset + 8 + fn.size])
        steps = reader.read(fn.compiled)
        require(steps == fn.steps, "变量路径复读不一致")
        for expr in steps.values():
            for node in bytecode.walk(expr):
                tag = node[0]
                if tag == "var":
                    owner = reader.scope[id(node)]
                    require(owner == fn.index, "函数变量的所有者不一致")
                    if node[1] not in fn.types:
                        role = "unknown"
                    elif node[1] in fn.inputs:
                        role = "input"
                    elif node[1] in fn.outputs:
                        role = "output"
                    else:
                        role = "temporary"
                    variables[role] += 1
                if tag in ("on", "safe_on") and node[1][0] == "member" and node[2][:2] == ("call", 0x45):
                    if reader.scope[id(node[1])] == parent:
                        receivers.add(_member_key(node[1]))
                if tag not in ("member", "default"):
                    continue
                key, owner = _member_key(node), reader.scope[id(node)]
                domain = "class" if owner == 1 else "inherited" if owner == parent else "external"
                if domain == "class":
                    require(key in declared, "卡内成员缺少对应声明")
                entry = fields.setdefault((owner, *key), dict(index=key[0], suffix=key[1], owner=owner,
                    scope=domain, uses=0, kind=declared[key]["kind"] if domain == "class" else None, name=None))
                entry["uses"] += 1
    # The rank rule is a tested spelling hint only. A different name may sort
    # into the same gap in another release or even in an unseen current card.
    if len(receivers) == 1:
        i, serial = next(iter(receivers))
        if not serial:
            fields[parent, i, 0]["name"] = "cardFunction"
            anchors[i] = "cardfunction"
            if ((parent, i + 1, 0) in fields and i + 1 not in anchors
                    and symbols._ordered({**anchors, i + 1: "cardid"})):
                fields[parent, i + 1, 0]["name"] = "cardID"
    for member in fields.values():
        member["name_status"] = "inferred" if member["name"] else "unknown"
    return sorted(fields.values(), key=lambda x: (x["owner"], x["index"], x["suffix"])), dict(variables)


def _returns(fn):
    return {n[1][1] for n in fn.steps.values() if n[0] == "return" and n[1][0] == "var"}


def _edges(routines, mapping):
    local = []
    categories = Counter()
    for source, pc, call, receiver, target in field_evidence.call_sites(routines, mapping):
        if target is None:
            category = {0x68: "math", 0x1C: "import", 0x45: "external_method"}.get(call[1], "other")
            categories[category] += 1
            continue
        source_fn, dest = routines[source], routines[target]
        if call[1] == 0x46 and dest.graph and source_fn.wrapper:
            categories["dispatch"] += 1
            continue
        categories["local"] += 1
        returns = _returns(dest)
        pins = [key for key in helper_evidence._pins(dest) if key not in returns]
        fields = [("out:" if k in dest.outputs else "") + dest.types[k] for k in pins]
        arity = len(pins) == len(call[3])
        mismatches = []
        for j, (key, arg) in enumerate(zip(pins, call[3])):
            if key in dest.outputs and arg[0] not in ("var", "member"):
                mismatches.append(j)
            elif (arg[0] == "var" and arg[1] in source_fn.types
                  and source_fn.types[arg[1]] != dest.types[key]):
                mismatches.append(j)
        local.append(dict(source=source, pc=pc, opcode=call[1], reference=call[2], target=target,
                          parameters=fields, return_types=[dest.types.get(k) for k in sorted(returns)],
                          supplied=len(call[3]), argument_count_matches=arity, mismatched_types=mismatches,
                          event=bool(dest.wrapper)))
    return local, dict(categories)


def _local(fn, pin, kind):
    return pin[0] == "var" and fn.types.get(pin[1]) == kind


def _math(expr, count):
    return expr[0] == "set" and expr[2][:2] == ("call", 0x68) and len(expr[2][3]) == count


def _loops(fn):
    code = list(fn.steps.values())
    pcs = list(fn.steps)
    for i in range(len(code) - 4):
        length, less = code[i:i + 2]
        if (length[0] != "set" or length[2][0] not in ("on", "safe_on") or not _math(less, 2)
                or length[2][1][0] != "object" or length[2][2][:2] != ("call", 0x1C)):
            continue
        lib, size = length[2][1:]
        counter, right = less[2][3]
        if (len(size[3]) != 1 or right != length[1] or not _local(fn, right, "num")
                or not _local(fn, counter, "num") or not _local(fn, less[1], "bool")):
            continue
        head, j, cond, extras = i, i + 2, less[1], []
        if i > 0 and _math(code[j], 2) and _math(code[i - 1], 1):
            negated, conjunction = code[i - 1], code[j]
            if (conjunction[2][3] != [negated[1], cond] or not _local(fn, negated[1], "bool")
                    or not _local(fn, conjunction[1], "bool") or not _local(fn, negated[2][3][0], "bool")):
                continue
            extras = [(pcs[i - 1], negated[2], "Not_PreBool"), (pcs[j], conjunction[2], "BooleanAND")]
            head, j, cond = i - 1, j + 1, conjunction[1]
        if j + 2 >= len(code):
            continue
        test, assign, enter = code[j:j + 3]
        if (test[0] not in ("unless", "pop_unless") or test[-1] != cond or assign[0] != "set"
                or not _local(fn, assign[1], "num") or assign[2] != counter or enter[0] not in ("jump", "push")):
            continue
        index = assign[1]
        if index == counter or not any(n == ("set", counter, ("const", 0))
                                       and type(n[2][1]) is int for n in code):
            continue
        increments = []
        for q, inc in enumerate(code[:-2]):
            if (not _math(inc, 2) or inc[2][3] != [counter, ("const", 1)]
                    or type(inc[2][3][1][1]) is not int or not _local(fn, inc[1], "num")):
                continue
            if code[q + 1] != ("set", counter, inc[1]):
                continue
            if q + 2 == head or code[q + 2] == ("jump", pcs[head]):
                increments.append((pcs[q], inc[2], "Add_IntInt"))
        if len(increments) != 1:
            continue
        yield from increments
        yield pcs[i], size, "Array_Length"
        yield pcs[i + 1], less[2], "Less_IntInt"
        yield from extras
        for pc, expr in fn.steps.items():
            if expr[0] not in ("on", "safe_on") or expr[1] != lib or expr[2][:2] != ("call", 0x1C):
                continue
            call = expr[2]
            if len(call[3]) == 3 and call[3][:2] == [size[3][0], index] and call[3][2][0] == "var":
                yield pc, call, "Array_Get"


def _ordinal(keys):
    universe = sorted(set(keys))
    return tuple(universe.index(key) for key in keys)


def _native_methods(routines, slots):
    methods = []
    for fn in routines.values():
        if fn.parent is None or fn.parent >= 0 or fn.graph:
            continue
        ordinal = _ordinal((slots[fn.index], *fn.inputs, *fn.outputs))
        method = dict(index=fn.index, local_name=list(slots[fn.index]), parent=fn.parent,
                      kind="event" if fn.wrapper else "override", order=list(ordinal),
                      inputs=[fn.types[key] for key in fn.inputs], outputs=[fn.types[key] for key in fn.outputs])
        if fn.wrapper:
            graph, pc = fn.wrapper
            saved = {node[2][1]: node[1] for node in fn.steps.values()
                     if node[0] == "save" and node[2][0] == "var"}
            require(graph in routines and routines[graph].graph and pc in routines[graph].steps,
                    "事件派发入口越界")
            method.update(graph=graph, entry=pc, slots=[list(saved[x]) if x in saved else None for x in fn.inputs])
        methods.append(method)
    return methods


def _loop_names(routines):
    groups = defaultdict(list)
    for fn in routines.values():
        for pc, call, name in _loops(fn):
            groups[call[1], call[2]].append((fn.index, pc, name))
    result = []
    for (op, key), hits in sorted(groups.items()):
        labels = {name for _, _, name in hits}
        result.append(dict(opcode=op, reference=key, group="math" if op == 0x68 else "array_api",
                           status="inferred" if len(labels) == 1 else "conflict",
                           name=next(iter(labels)) if len(labels) == 1 else None,
                           sites=sorted({(ix, pc) for ix, pc, _ in hits})))
    return result


def inspect_record(body, routines=None):
    """Static reads only. A missing label has no effect on dispatch or serialization."""
    if routines is None:
        routines = bytecode.decode(body)
    require(routines and all(not fn.issue for fn in routines.values()), "本地程序缺失或未完整解码")
    table, parent, props, end = field_evidence._class_tables(body, routines)
    slots = {index: key for key, index in table.items()}
    declared = _properties(body, props, end)
    meta = struct.unpack_from("<15i", body, end + 12 + len(routines) * 12)
    anchors = symbols._anchors(body, routines)
    anchors.update({meta[2]: "engine", meta[7]: "none"})
    for fn in routines.values():
        if fn.graph:
            anchors[slots[fn.index][0]] = "executeubergraph_"
    fields, variables = _scopes(body, routines, parent, declared, anchors)
    edges, counts = _edges(routines, table)
    return dict(parent=parent, declarations=list(declared.values()), members=fields, variables=variables,
                anchors=sorted(anchors.items()) if symbols._ordered(anchors) else [],
                call_kinds=counts, local_calls=edges, methods=_native_methods(routines, slots),
                operations=_loop_names(routines), execution_verified=False)


def _shape(row):
    return row["kind"], tuple(row["inputs"]), tuple(row["outputs"]), tuple(row["order"])


def _label(method, source):
    if method["kind"] == "event":
        matches = [key for key, pc in source.entries.items() if pc == method["entry"]]
        return matches[0] if len(matches) == 1 else None
    return source.functions.get(method["index"])


def _templates(samples):
    patterns = defaultdict(lambda: defaultdict(set))
    for card_id, (record, labels) in samples.items():
        for method in record["methods"]:
            label = _label(method, labels)
            if label:
                patterns[_shape(method)][label].add(card_id)
    return patterns


def _suggest(method, record, patterns):
    options = patterns.get(_shape(method), {})
    anchors = dict(record["anchors"])
    candidates = sorted(name for name in options
                        if symbols._ordered({**anchors, method["local_name"][0]: name.casefold()}))
    # Sorting is only a consistency check. Do not break ties between different
    # event names with the same visible declaration or a single training card.
    sole = candidates[0] if len(options) == len(candidates) == 1 else None
    support = len(options[sole]) if sole else 0
    name = sole if support >= 2 else None
    status = ("inferred" if name else "unknown" if not options else "conflict" if not candidates
              else "insufficient" if sole else "ambiguous")
    return dict(status=status, name=name, candidates=candidates, support=support,
                declaration_labels=len(options))


def _holdout(samples):
    errors, names = [], Counter()
    results = defaultdict(Counter)
    for fold in range(5):
        training = {k: v for k, v in samples.items() if symbols._fold(k, 5) != fold}
        patterns = _templates(training)
        for card_id in sorted(samples.keys() - training.keys()):
            record, labels = samples[card_id]
            for method in record["methods"]:
                expected = _label(method, labels)
                if not expected:
                    continue
                answer = _suggest(method, record, patterns)
                counts = results[method["kind"]]
                counts["total"] += 1
                counts[answer["status"]] += 1
                if answer["name"]:
                    names[answer["name"]] += 1
                    if answer["name"] != expected:
                        counts["wrong"] += 1
                        errors.append(dict(id=card_id, kind=method["kind"], expected=expected,
                                           predicted=answer["name"], index=method["index"]))
    # Physical field reads and loop patterns are fixed, with no sample labels
    # used as input. Compare every named result to the independently aligned IR.
    for card_id, (record, labels) in samples.items():
        for member in record["members"]:
            key = member["index"], member["suffix"]
            expected = labels.members.get(key if key[1] else key[:1])
            if not expected:
                continue
            counts = results["members"]
            counts["total"] += 1
            if member["name"]:
                counts["inferred"] += 1
                names[member["name"]] += 1
                if member["name"] != expected:
                    counts["wrong"] += 1
                    errors.append(dict(id=card_id, kind="members", expected=expected,
                                       predicted=member["name"], index=member["index"]))
        for op in record["operations"]:
            expected = labels.methods.get((op["opcode"], op["reference"]))
            counts = results["operations"]
            if not expected:
                counts["unlabeled"] += 1
                continue
            counts["total"] += 1
            if op["name"]:
                counts["inferred"] += 1
                names[op["name"]] += 1
                if op["name"] != expected:
                    counts["wrong"] += 1
                    errors.append(dict(id=card_id, kind="operations", expected=expected,
                                       predicted=op["name"], index=op["reference"]))
    return dict(cards=len(samples), folds=5, summary={k: dict(v) for k, v in results.items()},
                labels=dict(names), errors=errors)


def _summary(records):
    counts, names, scope, vars_used, methods, properties = (Counter() for _ in range(6))
    for row in records.values():
        counts["cards"] += 1
        counts["local_edges"] += len(row["local_calls"])
        counts["return_calls"] += sum(bool(e["return_types"]) for e in row["local_calls"])
        counts["parameter_issues"] += sum(not e["argument_count_matches"] or bool(e["mismatched_types"])
                                          for e in row["local_calls"])
        counts["loop_cards"] += bool(row["operations"])
        counts["loop_symbols"] += len(row["operations"])
        vars_used.update(row["variables"])
        scope.update(m["scope"] for m in row["members"])
        properties.update(m["kind"] for m in row["declarations"])
        for group in ("methods", "operations", "members"):
            names.update(m["name"] for m in row[group] if m.get("name"))
        for m in row["methods"]:
            if "status" in m:
                methods[m["status"]] += 1
    return dict(counts, scopes=dict(scope), variable_uses=dict(vars_used), declarations=dict(properties),
                method_status=dict(methods), labels=dict(names))


def inspect_fields(manifest=inventory.STEAM, home=alignment.HOME, *, inventory_result=None):
    """Check declarations, then compare hints with whole cards held out."""
    refs, digest = alignment.load_index(home)
    helpers = helper_evidence.inspect_helpers(manifest)
    result = inventory_result if inventory_result is not None else inventory.scan(manifest)
    if "registry" not in result:
        result = asset_registry.augment(result, manifest)
    all_records, samples, fresh, changed, issues = {}, {}, {}, {}, {}
    for item in result["cards"]:
        if item["status"] != "matched":
            continue
        reader = asset_registry if item.get("record_source") == "registry" else inventory
        body = reader.read_record(item, manifest)
        routines = bytecode.decode(body)
        if not routines:
            continue
        key = item["id"]
        try:
            record = inspect_record(body, routines)
        except (ValueError, KeyError, IndexError, struct.error) as exc:
            issues[key] = str(exc)
            continue
        all_records[key] = record
        record.update(sha256=item["sha256"], official=bool(item.get("official_id")))
        if key not in refs:
            if record["official"]:
                fresh[key] = record
            continue
        try:
            _, labels, _ = compiler.compile_current(item, routines, refs[key], helpers, training=True)
        except (ValueError, KeyError, TypeError, IndexError):
            changed[key] = record
            continue
        samples[key] = record, labels
    validated = _holdout(samples)
    patterns = _templates(samples)
    for records in (fresh, changed):
        for rec in records.values():
            for method in rec["methods"]:
                method.update(_suggest(method, rec, patterns))
    current = asset_registry._source(manifest)[2]
    require(all(result["registry"]["source"][k] == v for k, v in current.items()), "分析期间安装内容变化")
    return dict(source=dict(result["source"], reference_sha256=digest), summary=_summary(all_records),
                new_summary=_summary(fresh), changed_summary=_summary(changed),
                changed_official=sum(r["official"] for r in changed.values()), validation=validated,
                cards=fresh, changed_cards=changed, issues=issues, execution_verified=False,
                bindings_reusable=False)


if __name__ == "__main__":
    report = inspect_fields()
    report.pop("cards")
    report.pop("changed_cards")
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
