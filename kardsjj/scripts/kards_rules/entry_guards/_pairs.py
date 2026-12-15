"""Trace two-target dispatch. No virtual callback name or unhandled predicate is executed."""
from .. import bytecode, field_evidence as fields, helper_evidence as helpers
from .. import native_signatures as native, shared_signatures as shared
from ..bytecode import require
from ..signature_bodies import _paths
from ..storage import digest


def _select(node, caller):
    require(node[0] == "switch" and len(node[2]) == 2, "missing_target_select")
    values = []
    for (case, _, src), expected in zip(node[2], (False, True), strict=True):
        require(case[0] == "const" and case[1] is expected and src[:2] == ("on", caller)
                and src[2][0] == "member" and len(src[2]) == 2, "unverified_target_select")
        values.append(src[2][1])
    return node[1], values


def library(raw):
    routines = bytecode.decode(raw)
    ownership = helpers._ownership(routines)
    dual = routines[ownership["two_targets"]]
    single = routines[ownership["single_target"]]
    chooser = helpers._function(routines, "object object out:bool out:object out:string_like")
    require((single.index, dual.index, chooser.index) == (155, 158, 27), "different_selection_library")
    caller = ("var", dual.inputs[0])
    check = dual.steps[0][2]
    require(check[:2] == ("call", 0x68) and check[3] == [caller] and single.steps[0] == dual.steps[0],
            "different_caller_check")
    assignments = {node[1]: node[2] for node in dual.steps.values() if node[0] == "set"}
    switches = []
    for test, output in zip(dual.outputs[:2], dual.outputs[2:], strict=True):
        check_switch = assignments[assignments["var", test]]
        require(check_switch[:3] == check[:3] and len(check_switch[3]) == 1,
                "unrelated_object_check")
        selected = _select(assignments["var", output], caller)
        require(selected == _select(check_switch[3][0], caller), "object_and_flag_mismatch")
        key, pair = selected
        override = assignments[assignments[key]]
        require(override[:3] == check[:3] and override[3] == [("on", caller, ("member", pair[1]))],
                "unrelated_override")
        switches.append(pair)
    values = [e[2][2][1] for e in single.steps.values() if e[0] == "set" and
              e[1] == ("var", single.outputs[-1]) and e[2][:2] == ("on", caller)]
    require(values == switches[0][::-1] and len(set(switches[0]+switches[1])) == 4,
            "single_and_first_target_differ")
    mapping = fields.function_map(raw, routines)
    callback = ("var", chooser.inputs[0])
    first = ("var", chooser.inputs[1])
    out, picked, reason = [("var", i) for i in chooser.outputs]
    test, pool, take, both = [chooser.steps[pc] for pc in (5, 140, 361, 420)]
    require(test[:2] == both[:2] == ("on", callback) and test[2][:2] == both[2][:2] == ("call", 0x1b)
            and len(test[2][3]) == 3 and test[2][3][0] == first and test[2][2] != both[2][2]
            and chooser.steps[68] == ("unless", 616, test[2][3][1]), "unverified_first_filter")
    selector = fields.local_target(mapping, pool)
    require(selector == 113 and helpers._signature(routines[selector]) == "bool out:list"
            and chooser.steps[82][:2] == ("on", callback) and chooser.steps[82][2][3][-1] == pool[3][0]
            and take == chooser.steps[502] and take[2][3][0] == pool[3][1], "unknown_candidate_array")
    candidate = take[2][3][-1]
    require(both[2][3][:2] == [first, candidate] and chooser.steps[492] == ("pop_unless", both[2][3][2])
            and chooser.steps[561] == ("set", out, ("const", True))
            and chooser.steps[572] == ("set", picked, candidate)
            and chooser.steps[616] == chooser.steps[678] == ("set", out, ("const", False))
            and chooser.steps[627] == ("set", picked, callback)
            and chooser.steps[646] == ("set", reason, test[2][3][2])
            and chooser.steps[689] == ("set", picked, ("const", None)), "wrong_selection_result")
    return dict(dual=dual.index, single=single.index, first_slots=switches[0], second_slots=switches[1],
                chooser=chooser.index, candidate_array=selector, first_filter_pc=5, pair_filter_pc=420,
                candidate_pc=361, accepted_pc=561, first_failed_pc=616, no_candidate_pc=678,
                virtual_methods=[test[2][2], both[2][2]], callback_names_confirmed=False,
                execution_verified=False)


def sites(group, declaration, routine):
    return [(s["pc"], int(n)) for n, m in group["methods"].items()
            if m["declaration_candidates"] == [declaration] for s in m["sites"] if s["routine"] == routine]


def _variables(fn, args, kinds):
    require(len(args) == len(kinds) and all(v[0] == "var" and fn.types.get(v[1]) == kind
            for v, kind in zip(args, kinds)) and len(set(args)) == len(args), "incorrect_pair_slots")


class Dispatch:
    def __init__(self, fn, method, routines, mapping, hints):
        self.fn, self.routines, self.mapping, self.hints = fn, routines, mapping, hints
        self.graph = _paths.scope(fn, method)
        self.used, self.endpoints = set(), []
        self.owner = None

    def at(self, pc):
        self.used.add(pc)
        return self.fn.steps[pc]

    def next(self, pc):
        (point,) = self.graph.edges[pc, ()]
        require(not point[1], "stacked_pair_path")
        return point[0]

    def branch(self, pc, flag):
        require(self.at(pc)[0] == "unless" and self.at(pc)[2] == flag, "unrelated_pair_branch")
        (yes, no) = self.graph.edges[pc, ()]
        require(not yes[1] and not no[1], "stacked_pair_branch")
        return yes[0], no[0]

    def math(self, pc, name, operands):
        node = self.at(pc)
        require(node[0] == "set" and node[2][:2] == ("call", 0x68) and node[2][3] == operands,
                "different_pair_predicate")
        hint = self.hints.get(node[2][1:3])
        require(hint and hint["name"] == name and hint["assignment"] and any(
            s["routine"] == self.fn.index and s["pc"] == pc for s in hint["sites"]), "unknown_pair_operator")
        _variables(self.fn, [node[1]], ["bool"])
        return self.branch(self.next(pc), node[1])

    def local(self, pc, operands, opcode):
        node = self.at(pc)
        require(node[:2] == ("call", opcode) and node[3][:-2] == operands, "incorrect_local_call")
        target = fields.local_target(self.mapping, node)
        require(target is not None, "unknown_local_callback")
        callee = self.routines[target]
        expect = ["object"] * len(operands) + ["out:bool", "out:string_like"]
        require(not callee.issue and helpers._signature(callee).split() == expect, "unknown_local_contract")
        _variables(self.fn, node[3], [k.removeprefix("out:") for k in expect])
        return target, *node[3][-2:]

    def result(self, pc, success, target, reason, path):
        start = pc
        values = [("const", success), reason, ("const", ""), ("const", ""), target]
        for key, expected in zip(self.fn.outputs, values, strict=True):
            stmt = self.at(pc)
            require(stmt[:2] == ("set", ("var", key)), "pair_missing_output")
            if expected is None:
                require(stmt[2][0] == "const" and type(stmt[2][1]) is str and stmt[2][1],
                        "empty_pair_rejection")
            else:
                require(digest(stmt[2]) == digest(expected), "pair_wrong_output")
            pc = self.next(pc)
        if self.at(pc)[0] == "jump":
            pc = self.next(pc)
        require(self.at(pc) == ("return", ("const", None)), "pair_return_missing")
        self.endpoints.append(dict(path=path, writes_pc=start, return_pc=pc, accepted=success,
                                   selected=None if target == ("const", None) else list(target[1])))

    def shared(self, site):
        pc, slot = site
        node = self.at(pc)
        require(node[0] == "on" and node[1][0] == "member" and node[2][:3] == ("call", 0x45, slot)
                and node[2][3][0] == ("self",) and self.owner in (None, node[1]), "incorrect_pair_library")
        self.owner = node[1]
        return node[2][3][1:]

    def trace(self, start, chooser):
        pc = start[0]
        args = self.shared(start)
        _variables(self.fn, args, ["bool", "bool", "object", "object"])
        first_flag, second_flag, first, second = args
        some, none = self.math(self.next(pc), "BooleanOR", [first_flag, second_flag])
        self.result(none, False, ("const", None), None, "absent")
        first_fn = None
        if self.at(some)[:2] == ("call", 0x45):
            first_fn, valid, why = self.local(some, [first], 0x45)
            some, invalid = self.branch(self.next(some), valid)
            require(self.local(invalid, [first], 0x45) == (first_fn, valid, why), "wrong_failure_callback")
            self.result(self.next(invalid), False, first, why, "invalid_first")
        search, given = self.math(some, "Not_PreBool", [second_flag])
        require(search == chooser[0], "other_second_target_source")
        choices = self.shared(chooser)
        _variables(self.fn, choices, ["object", "bool", "object", "string_like"])
        require(choices[0] == first and second not in choices, "missing_first_constraint")
        found, empty = self.branch(self.next(search), choices[1])
        self.result(found, True, first, ("const", ""), "alternative_found")
        self.result(empty, False, first, choices[3], "no_alternative")
        pair_fn, okay, reason = self.local(given, [first, second], 0x1b)
        matched, failed = self.branch(self.next(given), okay)
        self.result(matched, True, second, ("const", ""), "explicit_pair_valid")
        self.result(failed, False, second, reason, "explicit_pair_invalid")
        require(len({e["return_pc"] for e in self.endpoints}) == 1, "inconsistent_pair_return")
        complete = self.used == self.graph.body.keys()
        require(complete or pc != self.graph.entry[0], "incomplete_pair_entry")
        return dict(status="dispatch_only", dual_pc=pc, chooser_pc=search, pair_pc=given,
                    direct_first=first_fn, direct_pair=pair_fn, slots=[list(v[1]) for v in args],
                    full_dispatch=complete, covered=len(self.used), remaining=len(self.graph.body)-len(self.used),
                    outcomes=self.endpoints, unresolved_callbacks=True,
                    execution_verified=False, eligible=False)


def _dependencies(entry, mapping, routines, hints):
    pending = [entry["direct_pair"]]
    if entry["direct_first"] is not None:
        pending.append(entry["direct_first"])
    visited, records = set(), []
    while pending:
        index = pending.pop()
        if index in visited:
            continue
        visited.add(index)
        current = routines[index]
        require(not current.issue and not current.graph and not current.wrapper, "unknown_pair_body")
        calls, missing = [], 0
        for caller, pc, call, receiver, target in fields.call_sites({index: current}, mapping):
            require(caller == index, "different_callback_owner")
            name = None
            if target is not None:
                pending.append(target)
            else:
                hint = hints.get(call[1:3])
                if hint and any(s["routine"] == index and s["pc"] == pc for s in hint["sites"]):
                    name = hint["name"]
                if not name:
                    missing += 1
            calls.append(dict(pc=pc, opcode=call[1], ref=call[2], local=target, name=name))
        records.append(dict(routine=index, signature=helpers._signature(current), parent=current.parent,
                            calls=calls, unknown=missing))
    return sorted(records, key=lambda r: r["routine"])


def inspect(item, body, routines, method, shared_proof, native_proof, manifest, library):
    group = shared_proof["groups"][item["id"]]
    fn = routines[method["index"]]
    starts = sites(group, library["dual"], fn.index)
    if not starts:
        return None
    shared_hints = shared.bindings(shared_proof, item, body, allow_context=True, manifest=manifest)
    hints = native.bindings(native_proof, item, body, allow_context=True, manifest=manifest)
    hints.update(shared_hints)
    try:
        require(len(starts) == 1, "multiple_dual_operations")
        choices = sites(group, library["chooser"], fn.index)
        require(len(choices) == 1, "no_unique_alternative_search")
        mapping = fields.function_map(body, routines)
        entry = Dispatch(fn, method, routines, mapping, hints).trace(starts[0], choices[0])
        entry["dependencies"] = _dependencies(entry, mapping, routines, hints)
        entry["unknown_sites"] = sum(m["unknown"] for m in entry["dependencies"])
        return entry
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        return dict(status="blocked", reason=str(exc)[:120], execution_verified=False, eligible=False)
