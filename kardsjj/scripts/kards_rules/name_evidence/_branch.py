"""Signed shape checks on the shared object chooser, scoped to the reviewed export."""
from collections import Counter

from .. import bytecode, field_evidence, helper_evidence as helper, static_evidence as static
from .. import symbol_evidence as symbols
from ..bytecode import require
from ..storage import digest


PRIORITY = "AlwaysSelectedAsRandom"
RANDOM = "GetRandomCard"
SIGNATURE = "list bool out:object"


def _var(node, fn, kind):
    return node[0] == "var" and fn.types.get(node[1]) == kind


def anchors_for(raw, routines):
    # Width four alone cannot distinguish integer and float. In this export
    # two different property names would both be called IntProperty.
    anchors = symbols._anchors(raw, routines)
    counts = Counter(anchors.values())
    return {i: word for i, word in anchors.items() if counts[word] == 1 and word != "intproperty"}


def _draw(fn, mapping, pool, output, offsets):
    at_length, at_last, at_roll, at_pick, at_write = offsets
    length, last, roll, read, write = (fn.steps[p] for p in offsets)
    require(length[0] == last[0] == write[0] == "set"
            and length[2][0] == read[0] == "on" and length[2][1] == read[1]
            and length[2][2][:3] == ("call", 0x1c, -123) and length[2][2][3] == [pool]
            and last[2][:3] == ("call", 0x68, -163) and last[2][3] == [length[1], ("const", 1)]
            and roll[:2] == ("call", 0x45) and roll[3][:2] == [("const", 0), last[1]]
            and _var(roll[3][2], fn, "num") and read[2][:3] == ("call", 0x1c, -117)
            and read[2][3][:2] == [pool, roll[3][2]] and write[1] == output
            and read[2][3][2] == write[2], "unexpected_random_selection_path")
    return dict(length_pc=at_length, maximum_pc=at_last, draw_pc=at_roll,
                fetch_pc=at_pick, output_pc=at_write, target=field_evidence.local_target(mapping, roll))


def _branch(fn, routines, mapping):
    """Check binding, direction, both pools, re-entry and the null case."""
    pool, skip = (("var", key) for key in fn.inputs)
    output, = (("var", key) for key in fn.outputs)
    s = fn.steps
    require(s[5][2][2][3] == [pool] and s[64][2][3] == [s[5][1], ("const", 0)]
            and s[98] == ("unless", 347, s[64][1]) and s[347] == ("set", output, ("const", None))
            and s[112] == ("unless", 363, skip), "chooser_gate_changed")
    element, test, push = s[552], s[611], s[745][2]
    require(element == s[686] and element[0] == test[0] == push[0] == "on"
            and element[2][:3] == ("call", 0x1c, -117) and element[2][3][0] == pool
            and _var(test[1], fn, "object") and element[2][3][2] == test[1] == push[2][3][1]
            and test[2][:3] == ("call", 0x1c, -204) and test[2][3][0] == ("const", PRIORITY)
            and _var(test[2][3][1], fn, "bool") and s[676] == ("pop_unless", test[2][3][1])
            and s[547] == ("push", 814) and push[2][:3] == ("call", 0x1c, -112)
            and s[883] == ("jump", 409), "chooser_object_or_priority_guard_changed")
    filtered = push[2][3][0]
    require(filtered != pool and _var(filtered, fn, "list") and s[888][2][2][3] == [filtered]
            and s[947][2][3] == [s[888][1], ("const", 0)] and s[981] == ("unless", 126, s[947][1])
            and s[64][2][:3] == s[947][2][:3] == ("call", 0x68, -144), "chooser_fallback_changed")
    ordinary = _draw(fn, mapping, pool, output, (126, 185, 227, 264, 323))
    preferred = _draw(fn, mapping, filtered, output, (995, 1054, 1096, 1133, 1192))
    require(ordinary["target"] in routines and ordinary["target"] == preferred["target"],
            "chooser_stream_changed")
    stream = routines[ordinary["target"]]
    rolls = [stream.steps[i][2] for i in (51, 205, 280)]
    require(helper._signature(stream) == "num num out:num" and
            all(r[:3] == ("call", 0x68, -160) and r[3][0] == rolls[0][3][0] for r in rolls)
            and rolls[0][3][1:] == [("const", 1), ("const", 10)]
            and rolls[1][3][1:] == [("const", 0), ("const", 1)]
            and rolls[2][3][1:] == [("var", k) for k in stream.inputs], "chooser_stream_unbound")
    # The derived instruction fingerprints also catch edits between the tested statements.
    require(digest(list(fn.steps.items())) == "b5f4fc312d8a8a8b4dddc57315922a8a088268faf013885940aa2704a2d9f231"
            and digest(list(stream.steps.items())) == "bb17ea2faca251b89b2ea60f9f37de8f4ca735596248fca6a491eb27faaed291",
            "chooser_other_statements_changed")
    return dict(routine=fn.index, signature=SIGNATURE, signature_matches=1, empty_output_pc=347,
                skip_pc=112, skip_true="input", skip_false="priority_or_input", read_pc=552,
                query_pc=611, predicate_pc=676, append_pc=745, fallback_pc=981, label=PRIORITY,
                original=ordinary, preferred=preferred, stream_routine=stream.index,
                stream_pcs=[51, 205, 280], method_name_verified=False, execution_verified=False)


def review(manifest):
    raw, source = helper.reviewed_export(manifest)
    require(source["steam_build"] == static.BUILD, "unreviewed_name_schema")
    routines = bytecode.decode(raw)
    mapping = field_evidence.function_map(raw, routines)
    require(len(routines) == len(mapping) == 300 and not any(f.issue for f in routines.values()),
            "incomplete_name_helper")
    choices = [fn for fn in routines.values() if helper._signature(fn) == SIGNATURE]
    require(len(choices) == 1, "ambiguous_chooser_declaration")
    fn = choices[0]
    key, = [pair for pair, index in mapping.items() if index == fn.index]
    anchors = anchors_for(raw, routines)
    require(key[1] == 0 and key[0] not in anchors and symbols._ordered({**anchors, key[0]: RANDOM.lower()}),
            "chooser_spelling_outside_anchors")
    branch = _branch(fn, routines, mapping)
    query, write, calls = Counter(), Counter(), []
    for i, pc, c, receiver, target in field_evidence.call_sites(routines, mapping):
        if target == fn.index:
            require(c[3][1][0] == "const" and type(c[3][1][1]) is bool, "indirect_chooser_guard")
            calls.append(dict(routine=i, pc=pc, skip_custom_always=c[3][1][1]))
        if c[1] != 0x1c or c[2] not in (-203, -204):
            continue
        args = c[3]
        require(receiver and _var(receiver, routines[i], "object") and args[0][0] == "const"
                and type(args[0][1]) is str and args[0][1]
                and ((c[2] == -204 and len(args) == 2 and _var(args[1], routines[i], "bool"))
                     or (c[2] == -203 and len(args) == 1)), "untyped_custom_method")
        (query if c[2] == -204 else write)[args[0][1]] += 1
    require(query[PRIORITY] == 1 and PRIORITY not in write and calls, "nonunique_priority_literal")
    bond = [dict(routine=i, pc=p) for i, f in routines.items() for p, e in f.steps.items()
            if ("const", "ability.bond") in bytecode.walk(e)]
    return source, dict(branch, callers=calls, query_literals=dict(query), mutation_literals=dict(write),
                        bond_literals=bond)
