"""Rebuild the payment and line placement outside the callback window."""
from collections import Counter
from copy import deepcopy

from .. import flow
from ..bytecode import require
from ..storage import digest
from ..veteran_contexts.verification import _frames, _template, _unit
from .effects import EDGE, LEFT, RIGHT


def _move(uid, original, zone, index, pos=0, reason="PlayCardPlayerMove"):
    return dict(id=uid, pos=pos, slot=index, reason=reason, to=zone, **{"from": original})


def _initial(row, scene, data, seed):
    state = deepcopy(row["initial"])
    side = scene["owner"]
    entities = [e for e in scene["entities"] if not scene["move"] or e["id"] != 31]
    ids = [1, 41] + [e["id"] for e in entities]
    require(side in (1, 2) and state["active"] == side and state["turn"] == 7
            and state["battle"] == ids and len(ids) == len(set(ids)) and not state["is_finished"]
            and [u["id"] for u in state["units"]] == sorted(ids)
            and state["hq"] == [scene["own_hq"], scene["enemy_hq"]]
            and state["credits"] == scene["slots"] and state["max"] == scene["limit"]
            and state["opposing"] == state["opponent_max"] == scene["rival"]
            and state["seed"] == seed & 0xffffffff and state["spent"] == state["front"] == state["cursor"] == 0
            and not state["played"] and not state["previous"], "wrong_preparation")
    for uid, owner, defense in zip((1, 41), (side, 3-side), state["hq"], strict=True):
        hq = _unit(state, uid)
        require(hq["owner"] == owner and hq["zone"] == 4+owner and hq["slot"] == 0
                and hq["defense"] == defense, "misplaced_headquarters")
    for e in entities:
        obj = _unit(state, e["id"])
        player = side if e["player"] == 1 else 3-side
        stats = data["definitions"][e["name"]]["stats"]
        zone = {"hand": 2+player, "support": 4+player, "deck": player}[e["zone"]]
        require(obj["name"] == e["name"] and obj["owner"] == player and obj["zone"] == zone
                and obj["slot"] == e["slot"] and obj["attack"] == stats["attack"]
                and obj["cost"] == stats["cost"] and obj["defense"] == stats["defense"]
                and obj["operation"] == stats["operation_cost"], "wrong_starting_card")
    require(state["deck"] == [e["id"] for e in entities if e["zone"] == "deck"], "different_top")
    return state


def prepare(row, scene, data, seed):
    state = _initial(row, scene, data, seed)
    side, hand = scene["owner"], scene["owner"]+2
    moves, start = [], 0
    if scene["prepaid"]:
        uid = scene["prepaid"]
        obj = _unit(state, uid)
        name = obj["name"]
        pg = data["programs"][name]
        call, ret = flow.reachable(pg["steps"], pg["entrypoints"][scene["event"]])
        require(data["definitions"][name]["stats"]["kind"] == "order" and obj["zone"] == hand
                and row["prior_legal"] and row["prior_acted"] and row["actions"] == 3
                and call["fn"] == "GainKreditSlot" and not call["outs"] and ret["op"] == "return"
                and row["trace"][:2] == [dict(kind="step", pc=s["i"], source=uid, fn=s.get("fn"))
                                         for s in (call, ret)]
                and row["receipts"][0] == dict(fn=call["fn"], source=uid, subject=uid, inputs=[uid, side],
                                               result=None, start=1, end=1, cursor=0, consumed=0),
                "unconfirmed_prior_order")
        start = 2
        state["credits"] -= obj["cost"]
        state["max"] += 1
        state["played"].append(uid)
        obj.update(slot=0, zone=8, entered_play_on_turn=7)
        moves.append(_move(uid, hand, 8, 0))
        require(digest(state) == digest(row["prepared"]), "unpaid_order")
    elif scene["move"]:
        uid = scene["move"]
        obj = _unit(state, uid)
        require(row["prior_acted"] and row["actions"] == 2 and obj["zone"] == 4+side
                and obj["operation"] > 0 and not obj["has_moved_this_turn"], "unconfirmed_move")
        state["spent"] = obj["operation"]
        state["credits"] -= obj["operation"]
        state["front"] = side
        obj.update(slot=0, zone=7, has_moved_this_turn=True)
        moves.append(_move(uid, side+4, 7, 0, reason="AdvancePlayerMove"))
        require(digest(state) == digest(row["prepared"]) == digest(row["preparation"]), "unpaid_move")
        creation, = row["created"]
        source = creation["unit"]
        require(creation["pos"] == 0 and creation["template"] == _template(data["profiles"][scene["name"]])
                and source["id"] == 31 and source["slot"] == 0, "missing_staged_hand")
        state["battle"].append(31)
        state["units"].append(deepcopy(source))
        state["units"].sort(key=lambda u: u["id"])
    else:
        require(not row["prior_acted"] and not row["actions"], "unexpected_prelude")
    require((scene["move"] or not row["created"]) and row["setup"] == row["prior_position"] == start,
            "unexpected_preparation")
    obj = _unit(state, 31)
    legal = scene["pack"] != "short"
    price = data["definitions"][scene["name"]]["stats"]["cost"]
    require(obj["name"] == scene["name"] and obj["owner"] == side and obj["zone"] == hand
            and price == obj["cost"] == state["credits"] + int(not legal), "wrong_play_cost")
    if scene["choice"] >= 0:
        require(row["target_queries"] == [dict(source=31, pos=0, direct=True, outputs=None,
                                               required=False, target=None)], "unbound_choice")
        obj["choose_one"] = scene["choice"]
    else:
        require(not row["target_queries"], "unexpected_target")
    if scene["mark"] and legal:
        slots = [u["slot"] for u in state["units"] if u["zone"] == hand and u["owner"] == side]
        require(sorted(slots) == list(range(len(slots))) and len(slots) > 1, "ambiguous_edge")
        for key, place in ((LEFT, 0), (RIGHT, len(slots)-1)):
            if obj["slot"] == place:
                obj["fields"][EDGE[key]] = "1"
    require(digest(state) == digest(row["before"]), "unexpected_state_before_payment")
    return state, start, moves


def check(row, scene, data, seed):
    require(row["scene"] == scene and not any(row[k] for k in (
        "error", "faults", "unimplemented_calls", "unsupported_ops", "waiting", "requested", "stop_further_actions",
        "truncated", "variant_fallbacks", "checks", "draw_checks", "exiles", "reveals", "applied", "rejected")),
        "incomplete_play")
    _frames(row, data["programs"])
    state, start, moves = prepare(row, scene, data, seed)
    allowed = scene["pack"] != "short"
    quiet = not (allowed and scene["enabled"])
    foreign = [f for f in row["output_frames"] if f["source"] != 31]
    require((not foreign if not start else len(foreign) == 1 and foreign[0]["source"] == scene["prepaid"]
             and foreign[0]["body"] == scene["event"] and foreign[0]["start"] == 0 and foreign[0]["end"] == start)
            and row["legal"] is allowed and row["acted"] is allowed and len(row["windows"]) == int(allowed)
            and row["state_issues"] == dict(Counter("<local-ran:" + c["fn"] + ">" for c in row["private_calls"]))
            and all(r["source"] == 31 for k in ("private_calls", "outputs", "variables", "missing")
                    for r in row[k])
            and all(r["source"] == 31 for r in row["receipts"][int(bool(start)):])
            and not (Counter(c.split("(", 1)[0] for c in row["calls"]) -
                     Counter(r["fn"] for r in row["receipts"] + row["private_calls"])), "unexpected_interaction")
    if quiet:
        require(len(row["trace"]) == start and len(row["receipts"]) == int(bool(start)) and
                not any(row[k] for k in ("private_calls", "outputs", "variables", "missing")), "control_not_muted")
    if not allowed:
        require(row["reason"] == "kredit 不足" and len(row["history"]) == row["actions"]
                and digest(state) == digest(row["after"]) and moves == row["moved"], "failed_play_changed_state")
        return None
    obj = _unit(state, 31)
    side = scene["owner"]
    is_order = data["definitions"][obj["name"]]["stats"]["kind"] == "order"
    location = 8 if is_order else side+4
    slot = 0 if is_order else 1 + sum(1 for u in state["units"] if u["id"] not in (1, 41)
                                      and u["zone"] == location)
    require(slot <= 4, "support_unavailable")
    moves.append(_move(31, side+2, location, slot, start))
    state["credits"] -= obj["cost"]
    state["played"].append(31)
    obj.update(zone=location, slot=slot, entered_play_on_turn=7)
    w, = row["windows"]
    event = "ZActionPlayOrderCardFromHand" if is_order else "ZActionPlayCardFromHand"
    expected = [dict(actor=side, name="XActionPlayCardFromHand", parts=[], turn=7),
                dict(actor=side, name="SubAction", parts=[event], turn=7)]
    require(w["start"] == start and w["end"] == len(row["trace"]) and
            digest(w["before"]) == digest(state) and digest(w["after"]) == digest(row["after"])
            and row["history"][row["actions"]:row["actions"]+2] == expected
            and moves == row["moved"][:len(moves)], "wrong_payment_or_placement")
    if quiet:
        require(digest(state) == digest(row["after"]) and moves == row["moved"]
                and len(row["history"]) == row["actions"]+2, "control_changed")
    return state, row["moved"][len(moves):]
