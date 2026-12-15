"""Independent state deltas for the supported fixtures, including post-conversion work."""
from copy import deepcopy

from ..bytecode import require
from ..catalog_contexts.filters import draw
from ..random_trials.audit import roll
from ..storage import digest
from ..veteran_contexts.verification import _template, _unit
from .declarations import TAG


def unit(profile, uid, owner, zone, slot, entered=-1):
    stats = profile["stats"]
    return dict(id=uid, name=profile["id"], owner=owner, zone=zone, slot=slot,
                attack=stats["attack"], defense=stats["defense"], max_defense=stats["defense"],
                cost=stats["cost"], operation=stats["operation_cost"], heavy_armor=profile["heavy_armor"],
                effect_type=profile["effect_type"], entered_play_on_turn=entered, has_moved_this_turn=False,
                attacks_this_turn=0, words=sorted(profile["keywords"]), flag=False, abilities={}, tags=[],
                card_seen=False)


def initial(obs, profiles, options, seed):
    scene, before = obs["scene"], obs["before"]
    owner, mode, zone = scene["owner"], scene["mode"], scene["zone"]
    hand = mode in {"target", "order", "deck", "return", "choose"}
    source = profiles[scene["name"]]
    expected = [unit(source, 31, owner, owner+2 if hand else owner+4, 0 if hand else 1, -1 if hand else 6)]
    active = 3-owner if zone == "opposing" else owner
    front = 0
    deck = 0
    if mode in ("order", "target"):
        side = owner if zone.startswith("ally") else 3-owner
        if zone.endswith("front"):
            front = side
        middle = "fighter" if "air" in zone else "tank" if zone.endswith("high") else "infantry"
        for pos, kind in enumerate(("infantry", middle, "tank")):
            expected.append(unit(profiles["fixture_" + kind], 42+pos, side, 7 if front else side+4,
                                 pos if front else pos+1, 6))
            if pos == 1 and zone.endswith("hurt"):
                expected[-1]["defense"] -= 1
        expected.append(unit(profiles["fixture_infantry"], 45, 3-side, 7-side, 1, 6))
        deck = 3
    elif mode in ("combat", "choose"):
        expected.extend(unit(profiles[key], 50+i, 3-owner, 5-owner, i) for i, key in enumerate(options))
        if mode == "combat":
            front = owner
            expected.extend((unit(profiles["fixture_tank"], 32, owner, 7, 0, 6),
                             unit(profiles["fixture_infantry"], 42, 3-owner, 7-owner, 1, 6)))
    elif mode == "observe":
        expected.append(unit(profiles[scene["witness"]], 32, active, active+2, 0))
    elif mode in ("return", "end", "deck"):
        deck = int(zone) if mode == "deck" else 3
    deck_owner = 3-active if mode == "end" else owner
    expected.extend(unit(profiles["fixture_infantry"], 10+i, deck_owner, deck_owner, i) for i in range(deck))
    require(obs["template"] == _template(source) and before == dict(
        active=active, turn=7, front=front, credits=12, opposing=12, max=12, opponent_max=12, hq=[20, 20],
        seed=seed & 0xFFFFFFFF, cursor=0, restrictions=0, effects=0,
        units=sorted(expected, key=lambda c: c["id"]), battle=[c["id"] for c in expected]), "invalid_fixture")


def _related(obs, fn):
    return [r for r in obs["related"] if r["fn"] == fn and r["start"] >= obs["setup"]]


def _single(obs, fn, params, result):
    row, = _related(obs, fn)
    require(row["source"] == 31 and digest(row["values"]) == digest(params)
            and digest(row["result"]) == digest(result), "unverified_" + fn)
    return row


def _random(state, pool):
    result = draw(state["seed"], pool)
    state["seed"] = result["end"]
    state["cursor"] += len(result["ranges"])
    return result


def _add(state, born, profile, owner, zone, slot):
    uid = born["unit"]["id"]
    require(type(uid) is int and uid > 0 and uid not in state["battle"]
            and born["template"] == _template(profile) and born["unit"] == unit(profile, uid, owner, zone, slot),
            "invalid_generated_instance")
    card = dict(born["unit"])
    state["units"].append(card)
    state["battle"].append(uid)
    return card


def _choice(obs, state, profiles):
    """The native selection creates a temporary copy, then locates the original by name."""
    owner = obs["scene"]["owner"]
    ids = [50, 51, 52]
    _single(obs, "selectCardToDraw", [31, False, False, None], 0)
    for uid in ids:
        _unit(state, uid)["card_seen"] = True
    for pos in range(len(ids)):
        state["seed"], selected, span = roll(state["seed"], pos, len(ids)-1)
        state["cursor"] += span
        ids[pos], ids[selected] = ids[selected], ids[pos]
    index = int(obs["scene"]["zone"])
    chosen = ids[index]
    require(obs["choices"] == [dict(source=31, index=index, picked=chosen,
                                    options=[_unit(state, uid) for uid in ids])], "unverified_hand_choice")
    original = _unit(state, chosen)
    copy = _add(state, obs["created"][0], profiles[original["name"]], owner, owner+2, 0)
    require(all(c["result"] == [50, 51, 52] and c["values"] == [3-owner, None]
                for c in _related(obs, "GetCardsInHandBySide"))
            and len(_related(obs, "GetCardsInHandBySide")) == 2, "wrong_hand_candidates")
    reads = _related(obs, "GetCardFromID")
    require(len(reads) == original["slot"] + 1 and all(c["values"] == [copy["id"], None]
            and c["result"] == copy["id"] for c in reads), "wrong_matching_card")
    return [copy["id"], chosen]


def before_call(obs, state, profiles, pg, moves):
    scene = obs["scene"]
    owner, mode, zone = scene["owner"], scene["mode"], scene["zone"]
    old = _unit(state, 31)
    calls = {s.get("fn") for s in pg["steps"]}
    if mode in ("order", "target", "choose", "deck", "observe"):
        card = _unit(state, 32 if mode == "observe" else 31)
        side = card["owner"]
        state["credits" if side == owner else "opposing"] -= card["cost"]
        order = profiles[card["name"]]["stats"]["kind"] == "order"
        slot = 0 if order else 1 + sum(c["zone"] == side+4 for c in state["units"])
        card.update(zone=8 if order else side+4, slot=slot, entered_play_on_turn=7)
        moves.append({"id": card["id"], "from": side+2, "to": card["zone"], "slot": slot,
                      "reason": "PlayCardPlayerMove"})
    if mode == "target":
        focus = _unit(state, obs["focus"])
        if "TriggerDestruction" in calls:
            dest = _single(obs, "TriggerDestruction", [focus["id"], 31, False, False, None], 0)
            require(dest["end"] < obs["dispatch"][0]["start"]
                    and obs["actions"].count("ZActionTriggerDestruction") == 1, "destruction_order")
        nearby = []
        if "GetAdjacentCards" in calls:
            nearby = [uid for uid in state["battle"] if (c := _unit(state, uid))["zone"] == focus["zone"]
                      and abs(c["slot"] - focus["slot"]) == 1]
            _single(obs, "GetAdjacentCards", [focus["id"], False, None], nearby)
        return nearby + [focus["id"]]
    if mode == "order":
        board = [uid for uid in state["battle"] if _unit(state, uid)["zone"] in (5, 6, 7)]
        _single(obs, "GetAllUnitsOnBoard", [False, None], board)
        return [uid for uid in board if _unit(state, uid)["owner"] != owner]
    if mode == "return":
        slot = int(zone)
        for card in state["units"]:
            if card["zone"] == owner and card["slot"] >= slot:
                card["slot"] += 1
        old.update(zone=owner, slot=slot)
        moves.append({"id": 31, "from": owner+2, "to": owner, "slot": 3, "reason": "ToTopOfDeck"})
        return [31]
    if mode == "choose":
        return _choice(obs, state, profiles)
    if mode == "combat":
        attacker, victim = _unit(state, 32), _unit(state, 42)
        state["credits"] -= attacker["operation"]
        attacker["attacks_this_turn"] = 1
        attacker["defense"] -= victim["attack"]
        victim.update(zone=8, defense=victim["defense"]-attacker["attack"])
        moves.append({"id": 42, "from": 7-owner, "to": 8, "slot": 1, "reason": "Destroyed"})
        require(obs["actor"] == 32 and obs["focus"] == 42 and victim["defense"] <= 0
                and "ZActionDestroyUnit" in obs["actions"], "combat_not_resolved")
        pool = [uid for uid in state["battle"] if _unit(state, uid)["zone"] == 5-owner]
        _single(obs, "GetCardsInHandBySide", [3-owner, None], pool)
        chosen = _random(state, pool)["selected"]
        _single(obs, "GetRandomCard", [pool, False, None], chosen)
        return [chosen]
    if mode == "deck":
        deck = [uid for uid in state["battle"] if _unit(state, uid)["zone"] == owner]
        _single(obs, "GetDeckByside", [owner, None], deck)
        pool = deck[:8]
        draws = _related(obs, "RandomIntFromRangeWithStream")
        require(len(draws) == min(4, len(pool)), "random_count")
        chosen = []
        for item in draws:
            result = _random(state, pool)
            require(item["values"] == [0, len(pool)-1, None] and item["result"] == result["index"],
                    "wrong_random_index")
            chosen.append(pool.pop(result["index"]))
        return chosen
    require(mode in ("observe", "end"), "unknown_context")
    return [31]


def convert(obs, state, profiles, selected, moves):
    call, = obs["dispatch"]
    mode, dest = obs["scene"]["mode"], obs["scene"]["witness"]
    require(state == call["before"] and selected and len(set(selected)) == len(selected), "before_conversion")
    require(call["source"] == 31 and call["input_ids"] and call["output_ids"]
            and digest(call["values"]) == digest([selected, 31, dest, 32 if mode == "observe" else 0, False, None]),
            "conversion_arguments")
    born = obs["created"][1 if mode == "choose" else 0:]
    ids, entries = [], []
    for uid, new in zip(selected, born, strict=True):
        old = _unit(state, uid)
        zone, owner, slot = old["zone"], old["owner"], old["slot"]
        require(zone in (owner, owner+2, owner+4, 7), "invalid_source_zone")
        old["zone"] = 8
        new = _add(state, new, profiles[dest], owner, zone, slot)
        ids.append(new["id"])
        if zone in (5, 6, 7):
            moves.append({"id": uid, "from": zone, "to": 8, "slot": slot, "reason": "Convert"})
            new["entered_play_on_turn"] = state["turn"]
            entries.append(dict(kind="enter_play", method=5, source=new["id"]))
        if zone == owner+2:
            new["card_seen"] = True
    require(call["result"] == ids and call["after"] == state, "conversion_settlement")
    require(obs["trace"][call["start"]:call["end"]] == entries, "conversion_entry_method")
    return ids


def _draw(obs, state, owner, count):
    require(obs["actions"].count("ZActionDrawCardFromDeck") == count, "draw_count")
    for i in range(count):
        card = _unit(state, 10+i)
        require(card["zone"] == owner and card["slot"] == i, "draw_position")
        card.update(zone=owner+2)


def settle(obs, state, program, selected, result, moves):
    mode = obs["scene"]["mode"]
    owner = obs["scene"]["owner"]
    calls = {s.get("fn") for s in program["steps"]}
    first = _unit(state, result[0])
    side, zone, slot = first["owner"], first["zone"], first["slot"]
    if mode == "end":
        state.update(active=3-state["active"], turn=8)
        _draw(obs, state, state["active"], 1)
    elif mode == "choose":
        _single(obs, "SetCardSeen", [selected[0], 31, None], 0)
        _unit(state, selected[0])["card_seen"] = True
    elif mode == "observe":
        ability = _single(obs, "CustomAbilityAdd", ["custom", first["id"], 31, False, False, False, None], False)
        require(ability["start"] > obs["dispatch"][0]["end"], "ability_order")
        first["abilities"] = {"custom": [31]}
    elif mode == "deck":
        tags = [s for s in program["steps"] if s.get("fn") == TAG]
        tag = tags[0]["args"][0]["array"][0]["name"]
        require(len(tags) == 1, "unbound_tag")
        for uid, call in zip(result, _related(obs, TAG), strict=True):
            require(call["values"] == [[tag], uid, 31, None] and call["previous"] == [False]
                    and call["changed"] == [True] and call["result"] is None, "tag_not_applied")
            _unit(state, uid)["tags"] = [tag]
    if "MakeCardRetreat" in calls:
        _single(obs, "GetCardFromID", [first["id"], None], first["id"])
        retreat = _single(obs, "MakeCardRetreat", [[first["id"]], 31], None)
        require(retreat["start"] > obs["dispatch"][0]["end"], "retreat_order")
        for card in state["units"]:
            if card["zone"] == zone and card["slot"] > slot:
                card["slot"] -= 1
        if zone == 7:
            first.update(zone=side+4, slot=1, has_moved_this_turn=True)
        else:
            first.update(zone=side+2, slot=0, card_seen=True)
        moves.append({"id": first["id"], "from": zone, "to": first["zone"], "slot": first["slot"],
                      "reason": "Retreat" if zone == 7 else "BoardToHand"})
    if "DrawCardsFromDeckBySide" in calls and side == owner:
        draw_call = _related(obs, "DrawCardsFromDeckBySide")
        require(len(draw_call) == 1 and draw_call[0]["values"][:6] == [31, side, 2, False, False, None]
                and draw_call[0]["result"] == [10, 11] and draw_call[0]["start"] > obs["dispatch"][0]["end"],
                "draw_not_attributed")
        _draw(obs, state, owner, 2)
    else:
        require(not _related(obs, "DrawCardsFromDeckBySide"), "unexpected_draw")
    require(digest(state) == digest(obs["after"]) and moves == obs["moved"], "unexpected_final_state")


def verify(obs, profiles, program):
    state, moves = deepcopy(obs["before"]), []
    selected = before_call(obs, state, profiles, program, moves)
    result = convert(obs, state, profiles, selected, moves)
    settle(obs, state, program, selected, result, moves)
    return dict(selected=selected, created=result, template=obs["scene"]["witness"],
                cursor=state["cursor"], credits=state["credits"],
                receipts=[_unit(state, uid) for uid in result], moved=moves)
