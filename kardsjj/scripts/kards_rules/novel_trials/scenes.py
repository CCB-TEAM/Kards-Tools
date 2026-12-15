"""Vary direct entry inputs on separate boards, never choose legal play targets."""
from copy import deepcopy

from ..bytecode import require


def variants(entry, cost):
    if entry == "OnPlayedFromHand":
        yield "normal", [2, 42]
        yield "mirror", [42, 2]
        yield "first_null", [None, 42]
        yield "second_null", [2, None]
        yield "both_null", [None, None]
        yield "swapped", [42, 2]
        yield "second_replaced", [2, 43]
        if cost > 0:
            yield "insufficient", [None, None]
    elif entry == "OnMoveToFrontline":
        yield "normal", [False, 0]
        yield "mirror", [False, 0]
        yield "changed_unused", [True, 1]
    elif entry == "GetPlayFromHandDamage":
        yield "normal", [2]
        yield "first_null", [None]
    else:
        raise ValueError("unknown_trial")


def binding_values(entry, arguments):
    if entry == "OnMoveToFrontline":
        require(len(arguments) == 2 and type(arguments[0]) is bool and type(arguments[1]) is int,
                "movement_signature")
        return arguments
    require(len(arguments) == (2 if entry == "OnPlayedFromHand" else 1) and
            all(v is None or type(v) is int and v in (2, 3, 42, 43) for v in arguments), "target_signature")
    return [None if v is None else {"card": v} for v in arguments]


def _expected(case, calls, before, values):
    """Independent narrow invariants on the simple, non-lethal fixtures.

    A matching state only checks these effects on this board. In particular a
    zero choice count must never imply that a missing selector returned none.
    """
    after = deepcopy(before)
    pieces, events = after["pieces"], []
    gaps = set()
    side = int(case["mirror"])
    hq = (1, 41)[side]

    def damage(target, amount, source):
        pieces[str(target)]["defense"] -= amount
        require(pieces[str(target)]["defense"] > 0, "destruction_outside_fixture")
        if target in (1, 41):
            after["hq"][side] -= amount
        events.append(dict(name="ZActionDamageCard",
                           fields=dict(cardID=target, damage=amount, attackerCardID=source)))

    for row in calls:
        fn, args = row["fn"], row["args"]
        outs = [values[o["slot"]] for o in row["outs"]]
        if fn == "MakeCardsFight":
            a, b = (values[x["var"]] for x in args[:2])
            if a is not None and b is not None:
                damage(b["card"], pieces[str(a["card"])]["attack"], a["card"])
                damage(a["card"], pieces[str(b["card"])]["attack"], b["card"])
        elif fn == "CustomAbilityAdd":
            target = values[args[1]["ctx"]["var"]]
            if target is not None:
                key = args[0]["str"]
                pieces[str(target["card"])]["abilities"][key] = [31]
                events.append(dict(name="ZActionCustomAbilityAdd",
                                   fields=dict(cardID=target["card"], giverID=31, ability=key)))
        elif fn == "GetLocationCardBySide":
            require(outs == [{"card": hq}, hq], "hq_outputs")
        elif fn == "DamageCard":
            require(values[args[0]["var"]] == {"card": hq}, "hq_output_not_forwarded")
            damage(hq, args[1]["int"], 31)
        elif fn == "selectCardToDraw":
            require(args[1:3] == [{"bool": False}, {"bool": False}], "unsupported_selection")
            gaps.add("GetChooseSpawnCards")
        else:
            raise ValueError("no_observation_rule")
    after["actions"] += len(events)
    return after, events, sorted(gaps)


def assess(case, result, entry, contract):
    if "error" in result:
        raise ValueError(result["error"])
    pcs, slots, calls = contract
    require(not any(result[k] for k in ("engine_gaps", "vm_gaps", "unsupported_ops", "unsupported_instructions",
                                         "faulted_programs", "unresolved_jumps", "step_limit_hits")), "vm_diagnostic")
    before, after = result["before"], result["after"]
    require(before["kredits"] == case["kredits"], "fixture_credit")
    if case["insufficient"]:
        require(case["kredits"] == case["cost"] - 1 and result["can_play"] is False
                and result["played"] is False and result["reason"] == "kredit 不足"
                and before == after and not result["events"] and not result["slots"]
                and not result["warnings"] and not result["pcs"]
                and result["programs_executed"] == result["steps_executed"] == 0, "credit_gate")
        return "credit_rejected", [], []
    require(result["pcs"] == pcs and result["programs_executed"] == 1
            and result["steps_executed"] == len(pcs), "execution_trace")
    values = result["slots"]
    require(set(slots) == values.keys(), "capture_slots")
    for slot, expected in zip(case["inputs"], binding_values(case["entry"], case["arguments"])):
        require(type(values[slot]) is type(expected) and values[slot] == expected, "target_binding")
    for slot, expected in entry.get("constant_result", {}).items():
        require(type(values[slot]) is type(expected) and values[slot] == expected, "return_value")
    expected, events, missing = _expected(case, calls, before, values)
    require(events == result["events"] and expected == after, "event_or_state_difference")
    unwritten = []
    for i, row in enumerate(calls):
        for out in row["outs"]:
            slot = out["slot"]
            if values[slot] is None:
                require(not any(arg.get("var") == slot or arg.get("ctx", {}).get("var") == slot
                                for other in calls[i + 1:] for arg in other["args"]), "unwritten_dependency")
                unwritten.append(row["fn"])
    require(result["warnings"] == [f"[!] {fn} 返回 null，输出槽未写入" for fn in unwritten], "unexpected_warning")
    return "dependency_gap" if missing else "projection_matched", missing, unwritten
