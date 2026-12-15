"""Cross-check compatible signatures and the result arrays written by the local shared library."""
from .. import bytecode, field_evidence, helper_evidence
from ..bytecode import require
from ..entry_conditions import evidence


ALL = "GetAllCards"
NEIGHBORS = "GetAdjacentCards"
READ = "JSON_GetIntArray"
SUPPORT = "GetCardsInSupportLineBySide"
BOARD = "GetCardsOnBoardBySide"
SIDE = (SUPPORT, BOARD)
OPPOSITE = "GetOppositeSide"
MULTIPLE = "DamageMultipleCards"
PIN = "PinUnit"
ROUTINES = {ALL: 111, NEIGHBORS: 109, READ: 195, SUPPORT: 123, BOARD: 124}


def _write(fn, pc, arg, slot=0):
    require(fn.steps.get(pc) == ("set", ("var", fn.outputs[slot]), arg), "unverified_shared_output")


def _append(fn, pc, array, op):
    node = fn.steps[pc]
    require(node[0] == "set" and node[2][0] == "on" and node[2][1][0] == "object"
            and node[2][2][:3] == op and node[2][2][3][0] == array, "distinct_array_append")


def inspect(body, shared):
    routines = bytecode.decode(body)
    all_cards, adjacent, read, support, board = [routines[ROUTINES[n]] for n in (ALL, NEIGHBORS, READ, *SIDE)]
    require(helper_evidence._signature(all_cards) == "out:list" and shared[111, 0] == (8, 51), "all_schema")
    fetch = all_cards.steps[0]
    require(fetch[0] == "on" and fetch[1][0] == "member" and fetch[2][:2] == ("call", 0x45)
            and len(fetch[2][3]) == 1, "all_dependency")
    _write(all_cards, 45, fetch[2][3][0])
    require(helper_evidence._signature(adjacent) == "object bool out:list" and shared[109, 2] == (8, 51),
            "adjacent_schema")
    for pc, compare in ((799, 841), (1156, 1198)):
        expr = adjacent.steps[pc]
        check = adjacent.steps[compare]
        require(expr[0] == check[0] == "set" and expr[2][:2] == check[2][:2] == ("call", 0x68)
                and expr[2][3][1] == ("const", 1) and check[2][3][1] == expr[1], "adjacent_delta")
    require(adjacent.steps[799][2][2] != adjacent.steps[1156][2][2]
            and adjacent.steps[841][2][:3] == adjacent.steps[1198][2][:3]
            and adjacent.steps[841][2][3][0] == adjacent.steps[1198][2][3][0], "adjacent_comparison")
    append = adjacent.steps[1087][2][2][:3]
    accumulator = adjacent.steps[610][2]
    for pc in (1087, 1444):
        _append(adjacent, pc, accumulator, append)
    _write(adjacent, 610, accumulator)
    require(adjacent.steps[573][2][0] == "array" and adjacent.steps[573][2][3] == [], "empty_exit")
    _write(adjacent, 573, adjacent.steps[573][2])
    require(helper_evidence._signature(read) == "object string_like out:list out:bool"
            and shared[195, 2] == (4, 47) and shared[193, 2] != shared[195, 2] != shared[197, 2],
            "private_array_schema")
    _append(read, 500, read.steps[645][2], append)
    _write(read, 645, read.steps[645][2])
    _write(read, 672, ("const", True), 1)
    _write(read, 699, read.steps[699][2])
    _write(read, 726, ("const", False), 1)
    require(support.inputs == board.inputs and support.outputs == board.outputs
            and helper_evidence._signature(support) == helper_evidence._signature(board) ==
            "byte bool bool out:list" and shared[123, 3] == shared[124, 3] == (8, 51), "side_schema")
    for fn, at, exit_pc in ((support, 968, 1037), (board, 835, 904)):
        require(fn.steps[51] == fetch, "side_dependency")
        _append(fn, at, fn.steps[exit_pc][2], append)
        _write(fn, exit_pc, fn.steps[exit_pc][2])
    require(support.steps[511][2][3] == [("var", support.inputs[0]), ("self",)]
            and support.steps[549][2][3][1] == support.steps[511][1]
            and board.steps[444][2][3] == [board.steps[362][2][3][0], ("const", 0)], "side_distinction")
    mapping = field_evidence.function_map(body, routines)
    lookup, pin = routines[118], routines[229]
    require(helper_evidence._signature(lookup) == "num out:object" and
            helper_evidence._signature(pin) == "num num", "consumer_schema")
    via = lookup.steps[0]
    require(via[:2] == fetch[:2] and via[2][:2] == ("call", 0x45)
            and via[2][3][0] == ("var", lookup.inputs[0]), "lookup_dependency")
    _write(lookup, 54, via[2][3][1])
    use = pin.steps[5]
    require(use[:2] == ("call", 0x45) and mapping.get((use[2], 0)) == 118
            and use[3][0] == ("var", pin.inputs[0]) and pin.steps[37][2] == use[3][1], "pin_lookup")
    target = pin.steps[37][1]
    require(pin.steps[99][:2] == ("on", target) and pin.steps[99][2][3][0] == ("const", "cantBePinned")
            and pin.steps[681][3][0] == target and pin.steps[681][3][2] == ("var", pin.inputs[1])
            and pin.steps[681][3][5] == ("const", "pinned"), "pin_role")
    return dict(declarations=ROUTINES, shared_list_provider_sites=[0, 51], same_side_declaration=True,
                distinct_side_predicates=True, same_side_semantics_verified=False,
                adjacent_append_sites=[1087, 1444], integer_array_writes=[645, 699],
                found_boolean_writes=[672, 726], multi=evidence.multi_declaration(body),
                consumers=dict(GetCardFromID=118, PinUnit=229), pin_uses_lookup=[5, 37],
                pin_target_and_instigator_site=681)
