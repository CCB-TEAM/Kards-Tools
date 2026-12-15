"""Independent initial board, scheduled changes, draw locations and immediate receipts."""
from ..bytecode import require
from ..catalog_contexts.filters import draw
from ..damage_contexts.settlement import _hq, _piece
from ..storage import digest
from ..veteran_contexts.verification import _unit, _template
from ..veteran_trials.evidence import _expected
from . import fixtures, receipts


def piece(profile, uid, owner, zone, slot, age=-1):
    return dict(_piece(profile, uid, owner, zone, slot, age), is_revealed=False, pinned_turns=0, variables={})


def zone(state, location):
    return sorted((c for c in state["units"] if c["zone"] == location), key=lambda c: c["slot"])


def initial(row, data, seed):
    case = row["scene"]
    owner = case["owner"]
    other = 3-owner
    source = data["definitions"][case["name"]]
    side = owner if case["ending"] == 1 else other
    active = side if not case["warmup"] else 3-side
    pack = case["pack"]
    stimulus = case["stimulus"]
    board = []

    def add(name, uid, who, place, age=-1):
        item = piece(data["definitions"][name], uid, who, place,
                     sum(c["zone"] == place for c in board), age)
        board.append(item)
        return item

    for actor, loc, start in ((owner, 1, 61), (other, 41, 71)):
        board.append(dict(_hq(loc, actor), is_revealed=False, pinned_turns=0, variables={}))
        for i, kind in enumerate(("odd" if pack == "odd" else "tank", "infantry", "fighter", "order")):
            c = add("fixture_"+kind, start+i, actor, actor)
            if actor == owner and i == 1 and pack == "navy":
                c["fields"] = {"__customGameplayTags": "subtype.navy"}
    hand = case["zone"] == "hand" or stimulus == "play"
    place = owner+2 if hand else 8 if source["stats"]["kind"] == "order" else 7 if case["zone"] == "front" else owner+4
    card = add(source["id"], 31, owner, place, -1 if hand else 7-case["amount"])
    card["fields"] = dict(data.get("opaque", {}).get(source["id"], {}))
    if pack in ("enemy", "mixed", "full"):
        add("fixture_infantry", 42, other, other+4, 5)
    if pack in ("mixed", "full"):
        add("fixture_tank", 32, owner, owner+4, 5)
    if pack == "air":
        add(case["witness"], 32, owner, owner+4, 5)
    if pack == "mixed":
        add("fixture_tank", 43, other, other+4, 5)
        add("fixture_tank", 33, owner, owner+4, 5)
    if pack == "full":
        for actor, first in ((owner, 32), (other, 42)):
            for i in range(sum(c["zone"] == actor+4 for c in board), 5):
                add("fixture_infantry", first+i, actor, actor+4, 5)
    if pack == "stock":
        for i, actor in enumerate((owner, other)):
            add("fixture_order", 51+2*i, actor, actor+2)
            add("fixture_tank", 52+2*i, actor, actor+2)
    if stimulus in ("witness", "veteran_play"):
        witness = add(case["witness"], 22, active, active+2)
        if case["tag"]:
            witness["fields"] = {"__customGameplayTags": case["tag"]}
    if stimulus in ("destroy", "convert", "return"):
        add("fixture_infantry", 22, other, other+4, 5)
    if stimulus == "other_veteran":
        add(case["witness"], 22, owner, owner+4, 5)
    state = dict(active=active, front=owner if place == 7 else 0, turn=7, credits=case["slots"],
                 opposing=case["opposing"], max=case["slots"], opponent_max=case["opposing"], hq=[20, 20],
                 cursor=0, seed=seed & 0xFFFFFFFF, units=sorted(board, key=lambda x: x["id"]),
                 restrictions=[], expiring={}, effects=0, is_finished=False, winner=0, winner_reason="")
    require(row["template"] == _template(source) and digest(state) == digest(row["initial"]), "wrong_initial")
    return state


def _draw(state, actor, requested=None):
    cards = zone(state, actor)
    top = cards[0] if requested is None else next(c for c in cards if c["id"] == requested)
    top.update(zone=actor+2, slot=len(zone(state, actor+2)))
    return top["id"]


def _advance(state, owner):
    require(not state["restrictions"] and not state["expiring"], "unconfirmed_end_cleanup")
    for unit in state["units"]:
        if unit["pinned_turns"]:
            require(unit["id"] == 22 and unit["pinned_turns"] == 3 and "Pinned" in unit["words"],
                    "unconfirmed_pin_countdown")
            unit["pinned_turns"] -= 1
    actor = state["active"] = 3-state["active"]
    state["turn"] += 1
    slots, credits = ("max", "credits") if actor == owner else ("opponent_max", "opposing")
    state[slots] += int(state[slots] < 12)
    state[credits] = state[slots]
    return _draw(state, actor)


def _promote(state, uid, row, data):
    card = _unit(state, uid)
    proof = data["veterans"][card["name"]]
    variant = data["profiles"][proof["variant"]]
    card.update(_expected(variant, True), flag=True)
    card["fields"]["veteran"] = "1"
    event, = [t for t in row["trace"] if t["kind"] == "upgrade" and t["source"] == uid]
    require(proof["identity"] and event["variant"] == variant["id"] and event["template"] == _template(variant)
            and digest(event["unit"]) == digest(card), "unconfirmed_promotion")


def _play(state, uid, data, *, forced=False):
    card = _unit(state, uid)
    who = card["owner"]
    order = data["definitions"][card["name"]]["stats"]["kind"] == "order"
    require(card["zone"] == who+2 and (forced or who == state["active"]), "unavailable_hand")
    if not forced:
        credits = "credits" if who == _unit(state, 31)["owner"] else "opposing"
        require(state[credits] >= card["cost"], "insufficient_credits")
        state[credits] -= card["cost"]
    else:
        require(len(zone(state, who+2)) == 1 and not order, "unsupported_force_play")
        card["fields"].update(WasLeftMostCardWhenPlayedFromHand="1", WasRightMostWhenPlayedFromHandKey="1")
    card.update(zone=8 if order else who+4, slot=0 if order else len(zone(state, who+4)),
                entered_play_on_turn=state["turn"])
    require(card["slot"] <= 4, "overfull_line")


def _stimulus(state, case, row, data):
    owner = case["owner"]
    card = _unit(state, 31)
    mode = case["stimulus"]
    if mode in ("play", "witness", "play_target"):
        if mode == "play_target":
            require(case["choice"] in (0, 1) and data["definitions"][case["name"]]["choice_targets"] == [True, True]
                    and _unit(state, 32)["name"] == "fixture_air_"+data["definitions"][case["name"]]["stats"]["faction"].lower(),
                    "unconfirmed_target_choice")
            card["choose_one"] = case["choice"]
            card["variables"]["targetOverride"] = None
        _play(state, 22 if mode == "witness" else 31, data)
    elif mode in ("veteran", "other_veteran"):
        _promote(state, 31 if mode == "veteran" else 22, row, data)
    elif mode == "veteran_play":
        _promote(state, 31, row, data)
        _play(state, 22, data)
    elif mode == "return":
        _unit(state, 22).update(zone=5-owner, slot=0, card_seen=True)
    elif mode in ("lose", "extra"):
        state["max"] += 1 if mode == "extra" else -1
    elif mode == "reveal":
        require("Covert" in card["words"] and not card["is_revealed"], "invalid_reveal")
        card["words"].remove("Covert")
        card["is_revealed"] = True
    elif mode in ("destroy", "convert"):
        _unit(state, 22)["zone"] = 8
    else:
        require(mode == "ordinary", "unconfirmed_setup_"+mode)
    if case["warmup"]:
        require(case["warmup"] == 1, "too_many_turns")
        _advance(state, owner)


def _apply(state, row, data, event):
    args, fn, result = event["inputs"], event["fn"], event["result"]
    case = row["scene"]
    owner = case["owner"]
    source = _unit(state, 31)
    if fn == "GiveKreditsBySide":
        require(args[0] == owner and args[2:] == [31, None] and type(args[1]) is int, "wrong_credits")
        state["credits"] = max(0, state["credits"]+args[1])
    elif fn == "AddGameplayRestriction":
        require(args == [owner, 2, 31, 1], "unknown_restriction")
        state["restrictions"].append(dict(side=owner, type=2, source_card_id=31, turns_remaining=1))
    elif fn == "DrawCardsFromDeckBySide":
        require(args[:2] == [31, owner] and args[2] in (1, 2) and args[3:] == [False, False, None, None],
                "unsupported_draw")
        require(result == [_draw(state, owner) for _ in range(args[2])], "wrong_draw")
    elif fn == "GetRandomCard":
        candidates = [c["id"] for c in zone(state, owner)
                      if c["fields"].get("__customGameplayTags") == "subtype.navy"]
        require(args == [candidates, False, None] and candidates == [62], "incomplete_pool")
        roll = draw(state["seed"], candidates)
        require(result == roll["selected"] and event["cursor"] == state["cursor"]
                and event["consumed"] == len(roll["ranges"]), "wrong_draw_stream")
        state.update(seed=roll["end"], cursor=state["cursor"]+len(roll["ranges"]))
    elif fn == "DrawSpecificCardFromDeckBySide":
        require(args == [31, 62, owner, False] and state["cursor"] > 0
                and result == _draw(state, owner, 62), "wrong_specific_draw")
    elif fn == "AddAttackUntilEndOfTurn":
        require(case["event"] == fixtures.START and case["ending"] == 2 and state["active"] == owner
                and args[:2] == [31, 31] and len(args) == 3 and type(args[2]) is int and args[2] > 0
                and not state["expiring"] and source["zone"] == owner+4
                and sum(a["parts"].count("ZActionGainAttack") for a in row["history"]) == 1,
                "unconfirmed_temporary_bonus")
        source["attack"] += args[2]
        state["expiring"] = {"0": [31]}
    elif fn in ("ChangeAttack", "ChangeDefense", "ChangeKreditCost"):
        target = _unit(state, args[0])
        require(len(args) == 6 and args[1] == 31 and args[3] in (0, 1) and args[4:] == [False, None]
                and type(args[2]) is int, "unsupported_stat_change")
        delta = args[2]
        if fn == "ChangeKreditCost":
            require(target["zone"] == target["owner"]+2, "cost_outside_hand")
            target["cost"] = max(0, target["cost"]+delta)
        elif fn == "ChangeAttack":
            require(target["zone"] in (5, 6, 7), "nonboard_attack")
            target["attack"] = max(0, target["attack"]+delta)
        else:
            require(target["zone"] in (5, 6, 7) and delta > 0, "unsupported_defense")
            target["defense"] += delta
            target["max_defense"] += delta
    elif fn == "PinUnit":
        target = _unit(state, 22)
        require(case["stimulus"] == "veteran_play" and source["flag"] and args == [22, 31]
                and target["owner"] == 3-owner and target["zone"] == 7-owner and not target["words"]
                and not target["abilities"] and target["pinned_turns"] == 0, "unconfirmed_pin")
        target.update(pinned_turns=3, words=["Pinned"], abilities={"pinned": [31]})
    elif fn == "RemovePin":
        target = _unit(state, 22)
        require(case["stimulus"] == "veteran_play" and args == [22, None]
                and target["words"] == ["Pinned"] and target["pinned_turns"] == 3
                and target["abilities"] == {"pinned": [31]}, "inactive_pin")
        # The local engine leaves the ability source in the list. Check the actual field too.
        target.update(pinned_turns=0, words=[])
    elif fn == "JSON_AddToIntArray":
        require(case["stimulus"] == "veteran_play" and args[0] == 31 and args[2:] == [22, None]
                and args[1] and args[1] not in source["fields"], "invalid_pin_source")
        source["fields"][args[1]] = "22"
    elif fn in ("JSON_SetBool", "JSON_SetInt"):
        require(args[0] == 31 and args[3] is None and args[1]
                and type(args[2]) is (bool if fn == "JSON_SetBool" else int), "counter_not_typed")
        source["fields"][args[1]] = str(int(args[2]))
    elif fn == "JSON_Clear":
        require(args[0] == 31 and args[2] is None and result is (args[1] in source["fields"]),
                "counter_clear_mismatch")
        source["fields"].pop(args[1], None)
    elif fn == "GiveImmune":
        uid = 32 if case["stimulus"] == "play_target" else 1
        require(args == [uid, 31, None] and not _unit(state, uid)["words"], "wrong_immunity")
        _unit(state, uid)["words"].append("Immune")
    elif fn == "RemoveImmune":
        uid = 32 if case["stimulus"] == "play_target" else 1
        require(args == [uid, 31, None, False] and _unit(state, uid)["words"] == ["Immune"], "inactive_immunity")
        _unit(state, uid)["words"].remove("Immune")
    elif fn == "MakeVeteran":
        require(args == [31, None], "foreign_upgrade")
        _promote(state, 31, row, data)
    elif fn == "GiveFury":
        require(args == [31, 31] and "fury" not in source["abilities"], "foreign_fury")
        source["abilities"]["fury"] = [31]
    elif fn == "RemoveFury":
        require(args == [31, 31, False], "wrong_fury_loss")
        if source["abilities"].get("fury"):
            require(source["abilities"]["fury"] == [31], "foreign_fury")
            source["abilities"]["fury"] = []
    elif fn == "PlayCardDirectlyFromHand":
        require(args == [31, False, 31, None, -1] and result is True, "invalid_forced_play")
        _play(state, 31, data, forced=True)
    elif fn == "DamageCard":
        hit, = row["applied"]
        require(args[0] == 41 and args[2:] == [31, False, False, False, None]
                and hit["source"] == 31 and hit["target"] == 41 and hit["amount"] == hit["value"] == args[1]
                and hit["before"] == state["hq"][1] and hit["after"] == hit["before"]-args[1] > 0
                and not hit["destroyed"], "wrong_setup_damage")
        state["hq"][1] = _unit(state, 41)["defense"] = hit["after"]
    elif fn == "ConvertCard":
        require(case["stimulus"] == "convert" and args == [[22], 31, "fixture_tank", 0, False, None]
                and result == [7001], "wrong_conversion")
        profile = data["definitions"][args[2]]
        card = piece(profile, 7001, 3-owner, 7-owner, 1)
        created, = row["created"]
        require(created["unit"] == card and created["template"] == _template(profile), "wrong_new_template")
        card["entered_play_on_turn"] = state["turn"]
        state["units"].append(card)
    elif fn == "GiveShock":
        require(args == [31, 31, None], "wrong_shock")
        source["words"] = sorted(source["words"]+["Shock"])
    elif fn == "SpawnCardInHandBySide":
        target = args[1]
        require(args == [owner, target, 31, True, False, False, "", None, 0, None]
                and target in data["programs"] and not data["tags"][target], "unbound_hand_spawn")
        profile = data["definitions"][target]
        created, = row["created"]
        card = piece(profile, result, owner, owner+2, len(zone(state, owner+2)))
        require(created["unit"] == card and created["template"] == _template(profile), "wrong_creation")
        card.update(card_seen=True)
        state["units"].append(card)
    elif fn == "selectTargetFromHand":
        reply, = row["options"]
        ids = [c["id"] for c in zone(state, owner+2)]
        require(args == [31, None] and result is None and reply["source"] == 31 and ids == reply["cards"]
                and 0 <= case["choice"] < len(ids) and reply["target"] == ids[case["choice"]],
                "unconfirmed_hand_selection")
    elif fn == "MoveCardToTopOfOwnersDeck":
        reply, = row["options"]
        target = reply["target"]
        require(args == [target, 31, 0, None] and _unit(state, target)["zone"] == owner+2
                and any(t["kind"] == "event" and t["name"] == "OnHandTargetSelected" and t["source"] == 31
                        and t["args"] == [target, 31] and t["target"] == target for t in row["trace"]),
                "unconfirmed_return_to_deck")
        deck = zone(state, owner)
        move, = row["moved"]
        require((move["id"], move["from"], move["to"], move["slot"], move["reason"]) ==
                (target, owner+2, owner, len(deck), "ToTopOfDeck") and move["pos"] > reply["pos"],
                "missing_top_deck_move")
        _unit(state, target).update(zone=owner, slot=0)
        for i, card in enumerate(deck, 1):
            card["slot"] = i
        # KLink preserves remaining hand locations on this operation.
    else:
        raise ValueError("unknown_write_"+fn)


def _phase(state, row, data, low, high):
    source = _unit(state, 31)
    calls = [e for e in row["receipts"] if low < e["start"] <= high]
    for entry in calls:
        name, args = entry["fn"], entry["inputs"]
        if name in receipts.WRITES:
            _apply(state, row, data, entry)
        elif name == "JSON_GetIntArray":
            require(len(args) == 4 and args[0] == 31 and args[2:] == [None, None], "unknown_array_read")
            raw = source["fields"].get(args[1])
            require(raw in (None, "22") and digest(entry["result"]) == digest([[22], True] if raw else [[], False]),
                    "bad_array_read")
        elif name in ("Array_Clear", "Array_Add"):
            marker = row["trace"][entry["start"]-1]
            pg = data["staged"][row["scene"]["name"]]
            step, = [s for s in pg["steps"] if s["i"] == marker["pc"]]
            target = (step if step.get("fn") == name else step["src"])["args"][0]
            require(target["scope"] == "instance", "unknown_array")
            if name == "Array_Clear":
                source["variables"][target["var"]] = []
            else:
                array = source["variables"][target["var"]]
                require(args[0] == array and entry["result"] == len(array), "wrong_array_position")
                array.append(args[1])
    for assignment in row["variables"]:
        if low < assignment["pos"] <= high:
            source["variables"][assignment["slot"]] = assignment["value"]
    return [e for e in calls if e["fn"] in receipts.WRITES]


def settle(row, w, data, seed):
    state = initial(row, data, seed)
    case = row["scene"]
    _stimulus(state, case, row, data)
    _phase(state, row, data, -1, row["setup"])
    require(digest(state) == digest(row["before"]), "unconfirmed_setup")
    if case["event"] == fixtures.START:
        _advance(state, case["owner"])
    _phase(state, row, data, row["setup"], w["start"])
    require(digest(state) == digest(w["before"]), "changed_before_turn_hook")
    motions = _phase(state, row, data, w["start"], w["end"])
    require(digest(state) == digest(w["after"]), "wrong_hook_settlement")
    if case["event"] == fixtures.END:
        _advance(state, case["owner"])
    later = _phase(state, row, data, w["end"], len(row["trace"]))
    require(digest(state) == digest(row["after"]), "wrong_followup_settlement")
    expected = sum(e["fn"] in {"ConvertCard", "SpawnCardInHandBySide"} for e in row["receipts"])
    require(len(row["created"]) == expected and len(row["applied"]) ==
            sum(e["fn"] == "DamageCard" for e in row["receipts"]), "untracked_creation_or_damage")
    return motions, later
