"""Recompute membership, branch gates, lowest-cost ties and padded random-stream consumption."""
from ..bytecode import require
from ..catalog_contexts.filters import draw
from ..storage import digest
from ..veteran_contexts.verification import _unit
from . import fixtures as fx, receipts


def eligible(desc, state, actor, data):
    """GetAllCards follows instance creation order. GetDeckByside follows deck position."""
    family = desc["family"]
    source = state["deck"] if desc["order"] == "slot" else state["battle"]
    pool = []
    for uid in source:
        card = _unit(state, uid)
        if card["zone"] != actor or card["owner"] != actor:
            continue
        name = card["name"]
        definition = data["definitions"][name]
        stats = definition["stats"]
        kind = stats["kind"]
        match family:
            case "minimum" | "order":
                matches = kind == "order"
            case "countermeasure":
                matches = kind == "gotcha"
            case "name":
                matches = name == desc["value"]
            case "tag":
                matches = desc["value"] in data["labels"][name]
            case "threshold":
                matches = uid > desc["threshold"]
            case "unit" | "covert":
                matches = kind in fx.UNITS and (family == "unit" or "Covert" in definition["keywords"])
            case "faction":
                matches = stats["faction"] == desc["value"]
            case "self":
                matches = uid == 31
            case _:
                raise ValueError("unknown_filter")
        if matches:
            require(name not in data.get("opaque", {}) or family == "self", "unresolved_random_preference")
            pool.append(uid)
    return pool


def minimum(state, candidates):
    """Keep the first tied cost and record every comparison operand in engine order."""
    latest = None
    reads = []
    for uid in candidates:
        cost = _unit(state, uid)["cost"]
        if latest is not None:
            previous = _unit(state, latest)["cost"]
            reads.extend([(uid, cost), (latest, previous)])
            if cost >= previous:
                continue
        latest = uid
    return latest, reads


def _board(state, actor):
    return [u for u in state["battle"] if u not in (1, 41) and _unit(state, u)["owner"] == actor
            and _unit(state, u)["zone"] in (actor+4, 7)]


def _gate(state, actor, desc):
    if desc["opposing"]:
        return len(_board(state, 3-actor)) >= len(_board(state, actor))
    if desc["event"] == fx.DISCARD:
        return (_unit(state, 31)["zone"] == actor and _unit(state, 22)["owner"] == actor
                and _unit(state, 42)["owner"] != actor)
    if desc["event"] == fx.UPGRADE:
        return _unit(state, 22)["owner"] == actor and _unit(state, 31)["zone"] == actor+4
    if desc["event"] == fx.END:
        return state["active"] == actor and _unit(state, 31)["zone"] == actor+4
    return True


def _read(row, state, actor, desc, data, remaining, pool):
    name, result, args = row["fn"], row["result"], row["inputs"]
    subject = row["subject"] if row["subject"] is not None else 31
    card = _unit(state, subject)
    stats = {} if subject in (1, 41) else data["definitions"][card["name"]]["stats"]
    if name == "GetDeckByside":
        require(args == [actor, None] and result == remaining, "wrong_deck_enumeration")
    elif name == "GetAllCards":
        require(args == [None] and result == state["battle"], "wrong_battle_enumeration")
    elif name == "GetCardsOnBoardBySide":
        require(args[0] in (1, 2) and args[1:] == [True, True, None] and result == _board(state, args[0]),
                "wrong_gate_members")
    elif name == "GetOppositeSide":
        require(result == 3-actor, "wrong_opponent")
    elif name == "GetLocationCardBySide":
        require(args == [None, None, actor] and result == [1, 1], "wrong_hq_lookup")
    elif name == "GetCardFromID":
        require(args == [result, None] and result in state["battle"], "unresolved_instance_id")
    elif name in ("getTotalKreditCost", "getAndDecryptKredit"):
        require(type(result) is int and result == card["cost"] and args == [None], "wrong_cost_read")
    elif name == "getHasGameplayTag":
        require(args == [[desc["value"]], None] and result is (desc["value"] in data["labels"][card["name"]]),
                "wrong_tag_read")
    elif name == "IsSideActive":
        require(args == [actor, None] and result is (actor == state["active"]), "wrong_actor_check")
    elif name in ("IsOrder", "IsGotcha", "IsUnit", "IsLocatedInDeck", "IsLocatedOnBoard"):
        expected = {"IsOrder": stats.get("kind") == "order", "IsGotcha": stats.get("kind") == "gotcha",
                    "IsUnit": stats.get("kind") in fx.UNITS, "IsLocatedInDeck": card["zone"] == card["owner"],
                    "IsLocatedOnBoard": card["zone"] in (5, 6, 7)}
        require(args == [None] and result is expected[name], "unconfirmed_predicate_"+name)
    elif name == "Array_Get":
        require(len(args) == 3 and args[2] is None and args[0] in (state["battle"], remaining, pool)
                and type(args[1]) is int and 0 <= args[1] < len(args[0]) and result == args[0][args[1]],
                "incorrect_array_read")
    elif name in ("Array_Length", "Array_IsNotEmpty"):
        require(len(args) == 1 and isinstance(args[0], list) and
                digest(result) == digest(len(args[0]) if name == "Array_Length" else bool(args[0])),
                "incorrect_collection_length")
    elif name == "WhichChooseOne":
        require(desc["choice"] and args == [None] and type(result) is int and result == 0,
                "wrong_no_target_choice")
    elif name == "ShowNotification":
        require(args[0] == actor and not pool and result is None, "unconfirmed_notification")
    elif name == "GetClientSide":
        require(result in (1, 2) and not pool, "unexpected_client_side")
    else:
        raise ValueError("unsupported_read_"+name)


def plans(row, window, data):
    case = row["scene"]
    if not case["enabled"] or window is None:
        return []
    state = window["before"]
    actor = case["owner"]
    desc = data["predicates"][case["name"]]
    family = desc["family"]
    gate = _gate(state, actor, desc)
    members = eligible(desc, state, actor, data) if gate else []
    pool = members[:]
    remaining = state["deck"][:]
    source = [r for r in row["receipts"] if window["start"] < r["start"] <= window["end"]]
    random = family not in ("minimum", "self")
    rolls, cursor = state["seed"], state["cursor"]
    result, appended, removed, prices, visited = [], [], [], [], []
    rng = None
    for event in source:
        fn, args = event["fn"], event["inputs"]
        require(event["cursor"] == cursor, "unrecorded_rng_change")
        if fn == "GetRandomCard":
            require(random and rng is None and pool and args == [pool, False, None] and appended == members,
                    "wrong_random_candidates")
            rng = draw(rolls, pool)
            require(event["result"] == rng["selected"] and event["consumed"] == len(rng["ranges"]),
                    "wrong_random_source")
            rolls, cursor = rng["end"], cursor+event["consumed"]
        elif fn == fx.DRAW:
            require(gate and len(result) < desc["maximum"] and row["trace"][event["start"]-1]["pc"] == desc["pc"],
                    "unexpected_specific_draw")
            entry = dict(position=event["start"], pool=pool[:], deck=remaining[:])
            if random:
                require(rng is not None and pool, "missing_random_lookup")
                selected = rng["selected"]
                entry["rng"] = rng
                rng = None
            elif family == "minimum":
                selected, operands = minimum(state, pool)
                require(operands == prices and visited == remaining and
                        (not result or (result[-1]["id"] or 0) > desc["threshold"]), "wrong_minimum_search")
                entry["costs"] = [[uid, _unit(state, uid)["cost"]] for uid in pool]
                prices, visited = [], []
            else:
                require(family == "self" and pool == [31], "invalid_self_draw")
                selected = 31
            require(args == [31, selected, actor, desc["seen"]], "different_selected_entity")
            result.append(dict(entry, id=selected))
            if selected is not None:
                remaining.remove(selected)
                pool.remove(selected)
        elif fn == "Array_Add":
            require(random and not result and args[1] in pool and args[0] == appended, "unbound_pool_append")
            appended.append(args[1])
        elif fn == "Array_RemoveItem":
            require(family == "countermeasure" and args[1] == result[-1]["id"], "unexpected_pool_removal")
            removed.append(args[1])
        elif fn == "Array_Length" and args == [None]:
            # KLink measures a missing collection as zero. Require an unused instance slot and no additions.
            pg = data["staged"][case["name"]]
            site = row["trace"][event["start"]-1]["pc"]
            step, = [s for s in pg["steps"] if s["i"] == site]
            key, = step["src"]["args"]
            require(step["src"]["call"] == "Array_Length" and key.get("scope") == "instance"
                    and key.get("element_type") == "Object" and type(event["result"]) is int
                    and event["result"] == 0 and not members and not appended and not result
                    and all(key["var"] not in _unit(window[k], 31)["variables"] for k in ("before", "after"))
                    and any(s.get("src", {}).get("call") == "Array_Add" and s["src"]["args"][0] == key
                            for s in pg["steps"]), "unexplained_empty_collection")
        elif fn in receipts.READS or fn in ("Array_Length", "Array_IsNotEmpty", "Array_Get"):
            _read(event, state, actor, desc, data, remaining, pool)
            if fn == "getTotalKreditCost":
                prices.append((event["subject"], event["result"]))
            elif fn == "IsOrder":
                visited.append(event["subject"])
    require(cursor == window["after"]["cursor"] and rolls == window["after"]["seed"] and rng is None,
            "unconsumed_random_result")
    if desc["opposing"]:
        require([r["inputs"][0] for r in source if r["fn"] == "GetCardsOnBoardBySide"] == [actor, 3-actor],
                "board_gate_not_evaluated")
    if gate and family != "self":
        enumeration = "GetDeckByside" if desc["order"] == "slot" else "GetAllCards"
        require(any(c["fn"] == enumeration for c in source), "missing_enumeration")
    if random:
        require(appended == members and len(result) == min(desc["maximum"], len(members)), "incomplete_membership")
    elif family == "minimum":
        require(result and not prices and not visited and
                (len(result) == desc["maximum"] or (result[-1]["id"] or 0) <= desc["threshold"]),
                "incomplete_minimum")
    else:
        require(len(result) == int(gate), "unobserved_self_selection")
    if family == "countermeasure":
        require(removed == [p["id"] for p in result], "no_without_replacement_proof")
    effects = [event["fn"] for event in source if event["fn"] in receipts.WRITES]
    intended = [s["fn"] for s in fx.turns.block(data["staged"][case["name"]], desc["event"])
                if s.get("fn") in receipts.WRITES and s["i"] > desc["pc"]]
    require(effects == ([] if desc["choice"] or not members else intended), "secondary_effect_sequence_changed")
    return result
