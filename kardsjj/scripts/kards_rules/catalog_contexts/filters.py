"""Small, fail-closed evaluator of static filter loops. No card names or effect execution."""
from collections import Counter
import hashlib

from .. import inventory, pool_trials as pools
from ..bytecode import require
from ..outputs import _uses
from ..pool_trials.filters import ARRAY, KIND
from ..random_trials.audit import roll


HAND = "SpawnCardInHandBySide"
RANDOM = "GetRandomCard"
FUNCTIONS = dict(var="cardFunction", scope="instance")
FACTION = {f: k for k, f in inventory.FACTIONS.items()}
ENTRY = ("OnDestroyed", "OnPlayedFromHand")


def _ref(expr):
    require(set(expr) <= {"var", "scope", "element_type"} and expr.get("scope") in ("instance", "local")
            and isinstance(expr.get("var"), str) and expr["var"], "ambiguous_reference")
    return expr["scope"], expr["var"]


def _int(value):
    require(type(value) is int and -(2**31) <= value < 2**31, "unverified_integer")
    return value


def _bool(value):
    require(type(value) is bool, "unverified_boolean")
    return value


def _shape(program, entry):
    steps = program["steps"]
    require(entry in ENTRY and entry in program["entrypoints"] and steps[0]["op"] == "pushFlow",
            "missing_dispatch")
    calls = Counter(s.get("fn") for s in steps)
    require(all(calls[x] == 1 for x in (RANDOM, HAND, pools.ACTIVE, "IsCardReserved")), "not_single_chain")
    require(all(s["i"] == s["bo"] and type(s["i"]) is int for s in steps)
            and len(set(s["i"] for s in steps)) == len(steps), "invalid_addresses")
    pick = next(s for s in steps if s.get("fn") == RANDOM)
    spawn = next(s for s in steps if s.get("fn") == HAND)
    slot = pools._out(pick, 2)
    require(slot and pick["args"][1] == {"bool": True} and pick["recv"] == spawn["recv"] == FUNCTIONS
            and pick["op"] == spawn["op"] == "call", "unverified_random_signature")
    args = spawn["args"]
    require(len(args) == 10 and spawn.get("outs") == []
            and args[0] == {"scope": "instance", "var": "side"}
            and args[1] == {"scope": "instance", "var": "name", "ctx": {"scope": "local", "var": slot}}
            and args[2] == {"scope": "instance", "var": "cardID"}
            and all(_bool(a["bool"]) is False and set(a) == {"bool"} for a in args[3:6])
            and args[6] == {"str": ""} and _ref(args[7])[0] == "local"
            and _int(args[8]["int"]) == 0 and set(args[8]) == {"int"}
            and _ref(args[9])[0] == "local", "unverified_spawn_signature")
    reads = Counter(_uses(program))
    require(reads[args[7]["var"]] == reads[args[9]["var"]] == 1, "ambiguous_spawn_output")
    return steps, pick, spawn


def predict(pool, scopes, name, program, entry, option):
    """Follow both the dispatch and loop counter, preserving all repeated reads.

    An unknown field, implicit default, unsupported branch or out-of-range
    index makes the entire predicted pool unavailable. The only non-filter
    call accepted after the pick is one hand spawn of exactly that result.
    """
    steps, pick, spawn = _shape(program, entry)
    values, trace, reads = {}, [], []
    indexes = {step["i"]: i for i, step in enumerate(steps)}
    stack = [steps[0]["to"]]
    cursor = indexes[program["entrypoints"][entry]]
    source = pool["definitions"][name]
    chosen = None
    completed = False
    roster = None
    flags = None
    choice_read = 0
    lookup = pool["definitions"]

    def attr(key, field):
        require(key in lookup and field in lookup[key] and field not in pool["unknown"].get(key, {}),
                "unknown_field:" + field)
        return lookup[key][field]

    def value(expr):
        if set(expr) == {"int"}:
            return _int(expr["int"])
        if set(expr) == {"bool"}:
            return _bool(expr["bool"])
        if expr.get("scope") == "instance" and expr.get("var") == "faction" and "ctx" in expr:
            require(set(expr) == {"ctx", "scope", "var"}, "ambiguous_faction")
            return FACTION[attr(value(expr["ctx"]), "faction")]
        if "var" in expr:
            ref = _ref(expr)
            require(ref in values, "uninitialised_variable")
            return values[ref]
        if expr.get("call"):
            require(expr.get("ctx") == ARRAY and set(expr) == {"call", "args", "ctx"}, "unverified_array")
            array, *items = [value(v) for v in expr["args"]]
            require(type(array) is list, "invalid_list")
            if expr["call"] == "Array_Length" and not items:
                return len(array)
            if expr["call"] == "Array_IsNotEmpty" and not items:
                return bool(array)
            if expr["call"] == "Array_Add" and len(items) == 1 and items[0] in lookup:
                require(array is not roster, "source_array_modified")
                array.append(items[0])
                return len(array) - 1
            raise ValueError("unverified_array_operation")
        require(set(expr) == {"math", "args"}, "unsupported_expression")
        op, args = expr["math"], expr["args"]
        if op == "__SwitchValue":
            require(len(args) == 6 and [value(args[i]) for i in (2, 4)] == [0, 1], "invalid_choice_switch")
            index = _int(value(args[0]))
            require(index == option and option in (0, 1), "wrong_choice")
            return value(args[3 + 2 * index])
        if op == "IsValid" and len(args) == 1:
            require(value(args[0]) is chosen and chosen is not None, "unverified_validity_check")
            return True
        x, y = [value(a) for a in args]
        if op == "BooleanAND":
            return _bool(x) & _bool(y)
        x, y = _int(x), _int(y)
        if op == "Add_IntInt":
            return _int(x + y)
        return {"Less_IntInt": x < y, "LessEqual_IntInt": x <= y, "GreaterEqual_IntInt": x >= y,
                "NotEqual_ByteByte": x != y, "EqualEqual_ByteByte": x == y, "EqualEqual_IntInt": x == y}[op]

    for _ in range(100000):
        step = steps[cursor]
        pc, op = step["i"], step["op"]
        trace.append(pc)
        cursor += 1
        if op == "return":
            break
        if op == "pushFlow":
            stack.append(step["to"])
            continue
        if op in ("jump", "jumpIfNot", "popFlow", "popFlowIfNot"):
            if op.endswith("IfNot") and _bool(value(step["cond"])):
                continue
            cursor = indexes[stack.pop() if op.startswith("pop") else step["to"]]
            continue
        if op == "set":
            key = (step["dst_scope"], step["dst"])
            require(key[0] == "local" or key == ("instance", "chooseOne"), "unexpected_state_write")
            values[key] = value(step["src"])
            if key[0] == "instance":
                require(type(values[key]) is int and values[key] == option, "wrong_choice_binding")
            continue
        require(op in ("call", "math") and not completed, "unverified_operation")
        fn, args = step["fn"], step["args"]
        if fn == "Array_Clear":
            require(step["recv"] == ARRAY and len(args) == 1 and _ref(args[0]) not in values,
                    "array_reinitialised")
            values[_ref(args[0])] = []
            continue
        if fn == HAND:
            require(chosen is not None and value(args[1]["ctx"]) is chosen, "source_not_selected")
            completed = True
            continue
        slot = pools._out(step, len(args) - 1)
        require(slot and _ref(args[-1]) == ("local", slot), "missing_output:" + fn)
        if fn == "WhichChooseOne":
            require(option in (0, 1) and len(args) == 1, "unbound_selection")
            choice_read += 1
            result = option
        elif fn == "IsCardReserved":
            require(args[0] == {"scope": "instance", "var": "name"} and len(args) == 2
                    and step["recv"] == FUNCTIONS, "unknown_reserve_source")
            result = _bool(source["reserved"])
        elif fn == pools.ACTIVE:
            require(len(args) == 3 and step["recv"] == FUNCTIONS and roster is None, "repeated_read")
            flags = (_bool(value(args[0])), _bool(value(args[1])))
            roster = list(scopes[flags])
            result = roster
        elif fn == "Array_Get":
            array, i = value(args[0]), _int(value(args[1]))
            require(step["recv"] == ARRAY and len(args) == 3 and array is roster and roster is not None
                    and 0 <= i < len(array), "invalid_read")
            if not reads or reads[-1] != i:
                reads.append(i)
            result = array[i]
        elif fn == "EnumCompareFaction":
            require(op == "math" and len(args) == 3 and value(args[1]) in inventory.FACTIONS,
                    "unverified_faction")
            result = 0 if _int(value(args[0])) == value(args[1]) else 1
        elif fn == "IsUnit" or fn in KIND or fn == "getAndDecryptKredit":
            require(len(args) == 1, "invalid_property_call")
            card = value(step["recv"])
            if fn == "getAndDecryptKredit":
                result = _int(attr(card, "cost"))
            elif fn == "IsUnit":
                result = _bool(attr(card, "is_unit"))
            else:
                kinds = KIND[fn]
                result = attr(card, "kind") in (kinds if isinstance(kinds, list) else [kinds])
        elif fn == RANDOM:
            require(chosen is None and roster and reads == list(range(len(roster))), "incomplete_scan")
            candidates = value(args[0])
            require(type(candidates) is list and candidates and candidates is not roster, "missing_candidates")
            # Identity marker only. The actual choice is made by KLink and
            # checked separately with an independent random stream.
            result = chosen = object()
        else:
            raise ValueError("unverified_call:" + fn)
        values["local", slot] = result
    else:
        raise ValueError("loop_limit")
    require(completed and choice_read == int(option is not None), "incomplete_path")
    return dict(id=name, event=entry, option=option, special=flags[0], reserve=flags[1],
                candidates=candidates, pick_pc=pick["i"], pick_slot=pick["args"][-1]["var"],
                spawn_pc=spawn["i"], spawn_slot=spawn["args"][-1]["var"],
                steps=len(trace), trace_sha256=hashlib.sha256(",".join(map(str, trace)).encode()).hexdigest())


def draw(seed, candidates):
    """Independently reconstruct all padded range draws used by KLink's GetRandomCard."""
    require(type(seed) is int and 0 <= seed < 2**64 and candidates, "invalid_draw")
    stream = seed & 0xFFFFFFFF
    ranges = []

    def one(low, high):
        nonlocal stream
        before = stream
        stream, result, consumed = roll(stream, low, high)
        require(consumed == 1, "bad_range")
        ranges.append(dict(low=low, high=high, value=result, before=before, after=stream,
                           cursor=len(ranges)))
        return result

    for _ in range(one(1, 10)):
        one(0, 1)
    index = one(0, len(candidates) - 1)
    return dict(seed=seed, ranges=ranges, end=stream, index=index, selected=candidates[index])
