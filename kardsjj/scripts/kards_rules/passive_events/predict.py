"""Independent, bounded interpretation of the query subset of current IR.

No implicit zeroes, nil receivers, external calls, game mutations or fallthrough
results. An unknown instruction anywhere disqualifies the method, even when a
particular synthetic input skips it.
"""
from ..bytecode import require
from ..pool_trials.filters import ARRAY
from .scenes import COST, DAMAGE, FORMALS, HAND, PLAY, UNITS, snapshot


LIB = {"var": "cardFunction", "scope": "instance"}
TYPE_TESTS = {"IsUnit": UNITS, "IsTank": ("tank",), "IsInfantry": ("infantry",),
              "IsArtillery": ("artillery",), "IsAirUnit": ("fighter", "bomber"),
              "IsGroundUnit": ("infantry", "tank", "artillery"), "IsOrder": ("order",),
              "IsGotcha": ("gotcha",), "IsLocation": ("location",)}
CARD_CALLS = {*TYPE_TESTS, *COST, "IsSameSideUnit", "IsVeteran", "IsDamaged", "GetCombatKeywords",
              "getTotalAttack", "getTotalDefense", "getHasAlpine", "HasCustomAbility", "CustomName1HasAttribute"}
LIB_CALLS = {"GetTargetedCard", "GetCardsInHandBySide", "GetDeckByside",
             "GetOperationKreditsSpentThisTurn", "GetLeftMostCardInHand", "JSON_GetInt", "JSON_GetBool"}
COMBAT = ("Ambush", "Blitz", "Fury", "Guard", "HeavyArmor", "Shock", "Smokescreen")
ENUM = {"EnumCompareFaction", "EnumCompareCardLocation"}
MATH = {"EqualEqual_IntInt", "EqualEqual_ByteByte", "NotEqual_ByteByte", "BooleanAND", "BooleanOR",
        "Not_PreBool", "Less_IntInt", "LessEqual_IntInt", "Greater_IntInt", "GreaterEqual_IntInt"}
ATTR = {"cardID": "id", "faction": "faction_id", "side": "owner", "location": "zone",
        "rarity": "rarity_id", "maxDefense": "max_defense", "hasBeenAttackedThisTurn": "attacked",
        "selectTargetOnPlayedFromHand": "select"}
TAGS = {"hasGuard": "Guard", "hasCovert": "Covert", "hasDeployment": "Deployment",
        "hasDestruction": "Destruction"}


def _local(expr):
    return (expr.get("scope") == "local" and type(expr.get("var")) is str and bool(expr["var"])
            and set(expr) <= {"scope", "var", "element_type"}
            and expr.get("element_type") in (None, "Int", "Object", "Byte"))


def _expr(expr):
    for key, t in (("bool", bool), ("int", int), ("str", str)):
        if set(expr) == {key} and type(expr[key]) is t:
            return
    if _local(expr) or set(expr) in ({"none"}, {"self"}) and next(iter(expr.values())) is True:
        return
    if "var" in expr:
        field = expr["var"]
        require(expr.get("scope") == "instance"
                and (set(expr) == {"scope", "var"} and field in ("cardID", "side", "faction")
                     or set(expr) == {"scope", "var", "ctx"} and _local(expr["ctx"])
                     and (field in ATTR or field in TAGS)), "unknown_member:" + field)
        return
    if "call" in expr:
        require(expr["call"] == "Array_Length" and expr["ctx"] == ARRAY and set(expr) == {"call", "args", "ctx"}
                and len(expr["args"]) == 1 and _local(expr["args"][0]), "unverified_array")
        return
    require(set(expr) == {"math", "args"} and expr["math"] in MATH
            and len(expr["args"]) == (1 if expr["math"] == "Not_PreBool" else 2), "unknown_expression")
    for arg in expr["args"]:
        _expr(arg)


def shape(program, query):
    expected_in, expected_out = FORMALS[query]
    require(program["local_inputs"][query] == expected_in and program["local_outputs"][query] == expected_out,
            "unverified_formals")
    steps = program["locals"][query]
    require(steps and len(steps) <= 256 and steps[0]["i"] == 0 and steps[-1]["op"] == "return"
            and all(type(s["i"]) is int and s["i"] == s["bo"] and s["i"] >= 0 for s in steps)
            and [s["i"] for s in steps] == sorted({s["i"] for s in steps}), "bad_program_addresses")
    calls = {s.get("fn") for s in steps if s["op"] in ("call", "math")}
    blocked = sorted(calls - CARD_CALLS - LIB_CALLS - ENUM - {"GetOppositeSide"})
    if blocked:
        raise ValueError("unverified_call:" + ",".join(blocked))
    require(not set(calls).intersection(program["locals"]), "shadowed_call")
    for s in steps:
        op = s["op"]
        fields = set(s) - {"op", "i", "bo"}
        if op == "return":
            require(not fields, "unknown_return")
        elif op in ("jump", "jumpIfNot"):
            require(fields == ({"to"} if op == "jump" else {"cond", "to"})
                    and type(s["to"]) is int and s["to"] != s["i"]
                    and any(t["i"] == s["to"] for t in steps), "invalid_jump")
            if "cond" in s:
                _expr(s["cond"])
        elif op == "setArray":
            require(fields == {"dst", "dst_scope", "values"} and s["values"] == [] and s["dst_scope"] == "local"
                    and type(s["dst"]) is str and s["dst"], "unverified_array_write")
        elif op == "set":
            require(fields == {"dst", "dst_scope", "src"} and type(s["dst"]) is str and s["dst"],
                    "ambiguous_write")
            # The host temporarily sets this exact override and restores its old
            # value in finally. No other instance write is permitted.
            require(s["dst_scope"] == "local" or
                    (query == PLAY and s["dst_scope"] == "instance" and s["dst"] == "targetOverride"
                     and s["src"] == {"var": "CallFunc_GetTargetedCard_card", "scope": "local"}),
                    "instance_write")
            _expr(s["src"])
        elif op in ("call", "math"):
            fn, args = s["fn"], s["args"]
            require(fields == ({"fn", "args", "outs"} if fn in ENUM or fn == "GetOppositeSide"
                               and "recv" not in s else {"fn", "args", "outs", "recv"}), "invalid_call")
            require((op == "math") == (fn in ENUM), "wrong_opcode")
            if fn in LIB_CALLS:
                require(s["recv"] == LIB, "unverified_library")
            elif "recv" in s:
                require(_local(s["recv"]), "ambiguous_receiver")
            if fn in ("GetTargetedCard", "GetLeftMostCardInHand"):
                require(args[0] == {"self": True} and (fn != "GetTargetedCard" or query == PLAY), "invalid_self")
                outputs = [1, 2]
            elif fn in ("JSON_GetInt", "JSON_GetBool"):
                require(set(args[1]) == {"str"} and type(args[1]["str"]) is str and args[1]["str"]
                        and ((query == DAMAGE and fn == "JSON_GetInt" and args[0] == {"self": True})
                             or (query == HAND and fn == "JSON_GetBool"
                                 and args[0] == {"var": "targetedCard", "scope": "local"})), "unbound_json")
                outputs = [2, 3]
            elif fn == "GetCombatKeywords":
                outputs = [0, 1]
            elif fn in ("HasCustomAbility", "CustomName1HasAttribute"):
                require(set(args[0]) == {"str"} and type(args[0]["str"]) is str and args[0]["str"].isascii()
                        and args[0]["str"] and ";" not in args[0]["str"], "ambiguous_attribute")
                outputs = [1]
            elif fn in ("GetCardsInHandBySide", "GetDeckByside", "IsSameSideUnit", "IsVeteran"):
                outputs = [1]
            else:
                outputs = [2] if fn in ENUM else [0]
            require(len(args) == outputs[-1] + 1 and all(_local(args[i]) for i in outputs)
                    and s["outs"] == [{"param": i, "slot": args[i]["var"]} for i in outputs], "bad_output_slots")
            for arg in args[:outputs[0]]:
                _expr(arg)
        else:
            raise ValueError("unsupported_op:" + op)
    # A shared failure block may precede the last tests. Accept backward
    # jumps only when the graph is still provably acyclic.
    indices = {s["i"]: i for i, s in enumerate(steps)}
    seen, visiting = set(), set()

    def visit(i):
        if i in seen:
            return
        require(i not in visiting, "cyclic_control_flow")
        visiting.add(i)
        step = steps[i]
        if "to" in step:
            visit(indices[step["to"]])
        if step["op"] not in ("jump", "return"):
            visit(i + 1)
        visiting.remove(i)
        seen.add(i)

    visit(0)
    return steps


def _bool(x):
    require(type(x) is bool, "not_boolean")
    return x


def _int(x):
    require(type(x) is int and -(2**31) <= x < 2**31, "not_int32")
    return x


def _math(fn, args):
    if fn == "Not_PreBool":
        return not _bool(args[0])
    a, b = args
    if fn in ("BooleanAND", "BooleanOR"):
        a, b = _bool(a), _bool(b)
        return a and b if fn == "BooleanAND" else a or b
    a, b = _int(a), _int(b)
    if fn in ENUM:
        return int(a != b)
    return {"EqualEqual_IntInt": a == b, "EqualEqual_ByteByte": a == b, "NotEqual_ByteByte": a != b,
            "Less_IntInt": a < b, "LessEqual_IntInt": a <= b, "Greater_IntInt": a > b,
            "GreaterEqual_IntInt": a >= b}[fn]


def _read_card(fn, card, args):
    if fn in TYPE_TESTS:
        return card["kind"] in TYPE_TESTS[fn]
    if fn == "IsSameSideUnit":
        require(_int(args[0]) in (1, 2), "invalid_owner")
        return card["kind"] in UNITS and card["owner"] == args[0]
    if fn == "IsVeteran":
        require(args[0] is False, "unverified_veteran_flag")
        return "Veteran" in card["keywords"]
    if fn == "HasCustomAbility":
        return bool(card["abilities"].get(args[0]))
    if fn == "CustomName1HasAttribute":
        text = card["fields"].get("customName1", {}).get("value", "None")
        return args[0].lower() in text.lower().split(";")
    return {"getTotalAttack": card["attack"], "getTotalDefense": card["defense"],
            "IsDamaged": card["defense"] < card["max_defense"], "getHasAlpine": "Alpine" in card["keywords"],
            "getTotalKreditCost": max(0, min(99, card["cost"])), "getAndDecryptKredit": card["cost"]}[fn]


def predict(scene, profiles, steps):
    query = scene["query"]
    before = snapshot(scene, profiles)
    cards = {c["id"]: c for c in before["cards"]}
    target = None if scene["target"] is None else {"id": scene["target"]}
    ins, outs = FORMALS[query]
    local = {key: target for key in ins}
    trace, writes, assignments = [], [], set()

    def value(expr):
        if "var" in expr:
            key = expr["var"]
            if expr["scope"] == "local":
                require(key in local, "uninitialised_local")
                return local[key]
            subject = cards[value(expr["ctx"])["id"]] if "ctx" in expr else cards[31]
            return TAGS[key] in subject["keywords"] if key in TAGS else subject[ATTR[key]]
        if "math" in expr:
            return _math(expr["math"], [value(x) for x in expr["args"]])
        if "call" in expr:
            collection = value(expr["args"][0])
            require(type(collection) is list, "not_list")
            return len(collection)
        if "none" in expr:
            return None
        if "self" in expr:
            return {"id": 31}
        return next(iter(expr.values()))

    def query_values(fn, receiver, args):
        if fn == "GetTargetedCard":
            return [target is not None, target]
        if fn == "GetOppositeSide":
            return [3 - cards[receiver if receiver is not None else 31]["owner"]]
        if fn == "GetOperationKreditsSpentThisTurn":
            return [before["spent"]]
        if fn in ("JSON_GetInt", "JSON_GetBool"):
            item = cards[args[0]["id"]]["fields"].get(args[1], {})
            is_int = fn == "JSON_GetInt"
            found = item.get("type") == (3 if is_int else 4)
            supplied = item["value"] if found else "0"
            return [int(supplied) if is_int else supplied == "1", found]
        if fn == "GetCombatKeywords":
            words = [n for n, text in enumerate(COMBAT, 1) if text in cards[receiver]["keywords"]]
            return [words, len(words)]
        if fn in ("GetCardsInHandBySide", "GetDeckByside", "GetLeftMostCardInHand"):
            side = scene["owner"] if fn == "GetLeftMostCardInHand" else _int(args[0])
            require(side in (1, 2), "invalid_owner")
            zone = side if fn == "GetDeckByside" else 2 + side
            ids = [c["id"] for c in sorted(cards.values(), key=lambda c: c["slot"])
                   if c["owner"] == side and c["zone"] == zone]
            if fn == "GetLeftMostCardInHand":
                return [bool(ids), {"id": ids[0]} if ids else None]
            return [ids if fn == "GetDeckByside" else [{"id": n} for n in ids]]
        if fn in ENUM:
            return [_math(fn, args)]
        return [_read_card(fn, cards[receiver], args)]

    indexes = {s["i"]: i for i, s in enumerate(steps)}
    cursor = 0
    for _ in steps:
        s = steps[cursor]
        trace.append(s["i"])
        cursor += 1
        if s["op"] == "return":
            break
        if s["op"] in ("jumpIfNot", "jump"):
            if s["op"] == "jump" or not _bool(value(s["cond"])):
                cursor = indexes[s["to"]]
        elif s["op"] == "setArray":
            local[s["dst"]] = []
        elif s["op"] == "set":
            assigned = value(s["src"])
            if s["dst_scope"] != "local":
                require(assigned == target and target is not None, "different_override")
                continue
            local[s["dst"]] = assigned
            assignments.add(s["dst"])
        else:
            fn = s["fn"]
            # KismetVm.Frame aliases the cardFunction object to the source.
            receiver = 31 if s.get("recv") == LIB else None
            if "recv" in s and s["recv"] != LIB:
                recv = value(s["recv"])
                require(type(recv) is dict and recv.get("id") in cards, "null_receiver")
                receiver = recv["id"]
            inputs = [value(e) for e in s["args"][:s["outs"][0]["param"]]]
            results = query_values(fn, receiver, inputs)
            for output, item in zip(s["outs"], results, strict=True):
                slot = output["slot"]
                local[slot] = item
                if s["op"] == "call":
                    writes.append(dict(pc=s["i"], fn=fn, receiver=receiver, slot=slot, value=item))
    else:
        raise ValueError("no_return")
    require(assignments.issuperset(outs), "implicit_output")
    result = local[outs[0]]
    if query == DAMAGE:
        require(_int(result) >= 0, "negative_damage")
    else:
        _bool(result)
        require(type(local["reason"]) is str, "bad_reason")
        if query == PLAY:
            require(local["targetedCard"] in (None, target)
                    and all(type(local[k]) is str for k in ("reasonParam1", "reasonParam2")), "bad_target_output")
            result = dict(can=result, reason=local["reason"], reason_param1=local["reasonParam1"],
                          reason_param2=local["reasonParam2"])
    return dict(name=scene["name"], query=query, target=scene["target"], before=before, entry=0,
                length=len(steps), result=result, trace=trace, writes=writes, steps_executed=len(trace),
                returns=[dict(fn=query, outputs={k: local[k] for k in outs})])
