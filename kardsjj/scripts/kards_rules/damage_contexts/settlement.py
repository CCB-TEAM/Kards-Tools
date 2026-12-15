"""Independent reconstruction of direct damage, responses and supported nested settlements."""
from copy import deepcopy

from ..bytecode import require
from ..catalog_contexts.filters import draw
from ..conversion_contexts.settlement import unit as _snapshot
from ..storage import digest
from ..veteran_contexts.verification import _template, _unit
from ..veteran_trials.evidence import _expected
from . import fixtures as fx, receipts


def _piece(profile, uid, owner, zone, slot, turn=-1, salvaged=False):
    result = _snapshot(profile, uid, owner, zone, slot, turn)
    result.pop("tags")
    if result["heavy_armor"] > 0:
        result["words"] = sorted(set(result["words"]) | {"HeavyArmor"})
    if salvaged:
        result["cost"] = min(3, result["cost"])
    return dict(result, fields={}, choose_one=0, is_salvaged=salvaged)


def _hq(uid, owner):
    return dict(id=uid, owner=owner, name="fixture_hq", zone=owner+4, slot=0, card_seen=False, fields={},
                choose_one=0, is_salvaged=False, attack=0, defense=20, max_defense=20, cost=0, operation=0,
                heavy_armor=0, effect_type=0, entered_play_on_turn=-1, has_moved_this_turn=False,
                attacks_this_turn=0, words=[], flag=False, abilities={})


def _promotion(row, data, card, board):
    case = row["scene"]
    setup = row["preparation"]
    require(digest(setup["before"]) == digest(card) and setup["top"] == 55, "wrong_pre_promotion")
    top = _piece(data["definitions"]["fixture_order"], 55, case["owner"], case["owner"], 0)
    tagged, promoted = case["zone"] != "veteran_plain", case["zone"] != "base_navy"
    require(setup["navy"] is tagged and row["setup"] == int(promoted), "unconfirmed_top")
    if tagged:
        top["fields"] = {"__customGameplayTags": "subtype.navy"}
    board.append(top)
    expected_actions = []
    if promoted:
        ref = data["veterans"][case["name"]]
        variant = data["profiles"][ref["variant"]]
        expected = _expected(variant, True)
        for k, action in (("attack", "ZActionGainAttack"), ("defense", "ZActionGainDefense")):
            if expected[k] > card[k]:
                expected_actions.append(action)
        expected_actions.append("ZActionMakeVeteran")
        card.update(expected, flag=True, fields={"veteran": "1"})
        require(digest(row["trace"][0]) == digest(dict(kind="upgrade", source=31, variant=variant["id"],
                template=_template(variant), unit=card)), "wrong_promoted_definition")
    require(setup["actions"] == expected_actions and digest(setup["after"]) == digest(card),
            "unconfirmed_top_setup")


def initial(row, data, seed):
    case = row["scene"]
    owner, mode, zone = case["owner"], case["mode"], case["zone"]
    side = lambda index: owner if index == 1 else 3-owner
    profiles = data["definitions"]
    source = profiles[case["name"]]
    order = source["stats"]["kind"] == "order"
    active = side(case["dealer"]) if mode != "counter" else 3-side(case["dealer"])
    age = 7 if zone == "current" or case["choice"] >= 0 else 4 if zone == "old" else -1 if zone == "hand" else 6
    place = owner+2 if zone == "hand" else 8 if order else 7 if zone == "front" else owner+4
    slot = 0 if order or zone in ("front", "hand") else 2 if case["adjacent"] == 2 else 1
    card = _piece(source, 31, owner, place, slot, age, zone == "salvage")
    card["fields"].update(data.get("opaque", {}).get(case["name"], {}))
    front = owner if zone == "front" else 0
    board = [_hq(1, owner), _hq(41, 3-owner), card]
    if zone == "stock":
        board.extend(_piece(profiles["fixture_"+kind], 50+i, 3-owner, 5-owner, i)
                     for i, kind in enumerate(("tank", "infantry", "fighter")))
    for i in range(case["adjacent"]):
        board.append(_piece(profiles["fixture_infantry"], 11+i, owner, owner+4,
                            2 if case["adjacent"] == 1 else 1+2*i, 6))
    credits = case["slots"]
    if zone in ("veteran_navy", "veteran_plain", "base_navy"):
        _promotion(row, data, card, board)
    elif case["choice"] >= 0:
        require(case["choice"] < len(source["choice_targets"]) and active == owner and row["setup"] > 0
                and any(f["body"] == "OnPlayedFromHand" and f["source"] == 31 and f["end"] == row["setup"]
                        for f in row["output_frames"]), "invalid_setup_choice")
        credits -= card["cost"]
        card.update(choose_one=case["choice"], abilities={"custom": [31]})
    else:
        require(row["setup"] == 0 and row["preparation"] is None, "unexpected_setup")
    for role, index, uid, slot_name in (("dealing", "dealer", 32, "dealer"),
                                        ("receiving", "receiver", 42, "target")):
        name, actor = case[role], side(case[index])
        if name in ("self", "hq"):
            expected = 31 if name == "self" else 1 if actor == owner else 41
            require(row[slot_name] == expected and (name != "self" or actor == owner), "wrong_actor")
            continue
        profile = profiles[name]
        order = profile["stats"]["kind"] == "order"
        line = 8 if order else 7 if zone == "front_target" and role == "receiving" else actor+4
        if line == 7:
            front = actor
        position = 0 if line in (7, 8) else sum(c["zone"] == line for c in board)
        board.append(_piece(profile, uid, actor, line, position, 7 if order else 6))
        require(row[slot_name] == uid, "unbound_fixture")
    require(row["template"] == _template(source) and digest(row["before"]) == digest(dict(
            active=active, turn=7, front=front, credits=credits, max=case["slots"], opposing=case["slots"],
            opponent_max=case["slots"], hq=[20, 20], cursor=0, seed=seed & 0xFFFFFFFF,
            units=sorted(board, key=lambda c: c["id"]), restrictions=0, effects=0,
            is_finished=False, winner=0, winner_reason="")), "wrong_initial_state")


def _hit(state, hit, source, target, amount, combat, counter, redirect):
    card = _unit(state, target)
    require((hit["source"], hit["target"]) == (source, target)
            and hit["amount"] == hit["value"] == amount and hit["combat"] is combat
            and hit["counter"] is counter and hit["redirected"] is redirect
            and hit["before"] == card["defense"] and hit["after"] == card["defense"]-amount
            and hit["destroyed"] is (amount > 0 and hit["after"] <= 0), "applied_damage_mismatch")
    card["defense"] = hit["after"]
    if target in (1, 41):
        state["hq"][int(target == 41)] = hit["after"]
        if hit["destroyed"]:
            state.update(is_finished=True, winner=3-card["owner"], winner_reason="Victory_DestroyHQ")


def _draw(state, pool):
    expected = draw(state["seed"], pool)
    state["cursor"] += len(expected["ranges"])
    state["seed"] = expected["end"]
    return expected["selected"]


def _birth(state, record, definition, owner, zone, slot, salvaged=False):
    uid = record["card"]["id"]
    require(type(uid) is int and uid > 0 and all(c["id"] != uid for c in state["units"])
            and record["template"] == _template(definition)
            and record["card"] == _piece(definition, uid, owner, zone, slot, salvaged=salvaged),
            "unverified_spawn")
    card = dict(record["card"])
    state["units"].append(card)
    return card


def _mutate(state, row, data, main):
    case = row["scene"]
    owner = case["owner"]
    deck, destroy, extra = [], [], []
    born, profiles = iter(row["created"]), data["profiles"]
    for event in row["mutations"]:
        fn, args = event["fn"], event["values"]
        step = row["trace"][event["start"]-1]
        require(0 < event["start"] <= event["end"] <= len(row["trace"]) and step["fn"] == fn
                and step["source"] == event["source"] == 31, "mutation_outside_callback")
        if fn == "DamageCard":
            extra.append(event)
        elif fn == "JSON_SetInt":
            if args[1] == "damageDealt":
                require(args == [31, "damageDealt", main, None] and row["dealer"] == 31
                        and 0 < main <= 3 and any(o["fn"] == "JSON_GetInt" for o in row["outputs"])
                        and any(o["fn"] == "AddNumberToText" for o in row["missing"]), "unconfirmed_damage_counter")
            else:
                require(args == [31, "affectedCardID", row["dealer"], None] and row["dealer"] != 31,
                        "unknown_json_counter")
            require("ZActionPersistCustomFields" in row["actions"], "unpersisted_json_counter")
            _unit(state, 31)["fields"][args[1]] = str(args[2])
        elif fn == "ChangeKreditCost":
            card = _unit(state, 31)
            require(row["target"] == 1 and card["zone"] == owner+2 and args[:2] == [31, 31]
                    and args[4:] == [False, None], "wrong_cost_effect")
            delta, kind = args[2:4]
            if kind == 1:
                require(delta == -2, "wrong_additive_cost")
            else:
                health = _unit(state, 1)["defense"]-main
                costs = [o["value"] for o in row["outputs"] if o["fn"] == "getTotalKreditCost"]
                require([o["value"] for o in row["outputs"] if o["fn"] == "getTotalDefense"] == [health]
                        and ((kind == 0 and health <= 10 and costs == [card["cost"]]*2 and delta == 4-card["cost"])
                             or (kind == 4 and health > 10 and not costs and delta == 0)), "wrong_set_cost")
            require(delta == 0 or "ZActionSetKreditCost" in row["actions"], "unlogged_cost")
            card["cost"] += delta
        elif fn == "ChangeDefense":
            require(args == [1, 31, main, 1, False, None] and row["target"] == 31
                    and "ZActionGainDefense" in row["actions"], "wrong_defense_effect")
            _unit(state, 1)["defense"] += main
            _unit(state, 1)["max_defense"] += main
            state["hq"][0] += main
        elif fn == "DestroyCard":
            require(args == [row["target"], 31] and "ZActionDestroyUnit" in row["actions"],
                    "wrong_destroyed_card")
            destroy.append(args[0])
            if case["zone"] == "salvage":
                base = _unit(state, args[0])
                require(base["name"] == data["witness"] and _unit(state, 31)["is_salvaged"]
                        and "Salvage" in _unit(state, 31)["words"], "unverified_salvage")
                _birth(state, next(born), profiles[base["name"]], owner, owner+2, 0, True)
        elif fn == "SpawnCardInHandBySide":
            target = args[1]
            require(args == [owner, target, 31, True, False, False, "", None, 0, None]
                    and "ZActionSpawnCard" in row["actions"], "unsupported_hand_spawn")
            slot = sum(c["zone"] == owner+2 for c in state["units"])
            card = _birth(state, next(born), profiles[target], owner, owner+2, slot)
            require(card["id"] == event["result"], "wrong_hand_instance")
            card.update(card_seen=True)
        elif fn == "SpawnCardInDeckBySide":
            target = args[1]
            count = main - _unit(state, row["target"])["defense"]
            require(args == [3-owner, target, 31, count, 0, False, False, False, False, True, None]
                    and count > 0 and not deck and "ZActionNewDeck" in row["actions"], "unsupported_deck_spawn")
            ids = []
            for _ in range(count):
                card = _birth(state, next(born), profiles[target], 3-owner, 3-owner, 0)
                position = _draw(state, list(range(len(deck)+2)))
                deck.insert(min(position, len(deck)), card)
                ids.append(card["id"])
            require(event["result"] == ids, "wrong_deck_instances")
            for i, unit in enumerate(deck):
                unit["slot"] = i
        elif fn == "DiscardRandomCardFromHand":
            pool = [u["id"] for u in state["units"] if u["zone"] == 5-owner]
            require(pool == [50, 51, 52] and args == [3-owner, 31, None] and "ZActionDiscardCard" in row["actions"],
                    "unbound_discard_pool")
            selected = _draw(state, pool)
            require(selected == event["result"], "wrong_random_discard")
            _unit(state, selected)["zone"] = 8
            for i, uid in enumerate(x for x in pool if x != selected):
                _unit(state, uid)["slot"] = i
        else:
            raise ValueError("unsupported_mutation")
        if event["result"] is not None:
            require(any(x["fn"] == fn and x["pc"] == step["pc"] and x["value"] == event["result"]
                        for x in row["outputs"]), "missing_mutation_output")
    require(next(born, None) is None, "unexpected_new_card")
    return destroy, extra


def _resolve(row, state, data, amount, consumed):
    case, phases = row["scene"], row["phases"]
    dealer, target = row["dealer"], row["target"]
    combat, counter = case["mode"] in ("combat", "counter"), case["mode"] == "counter"
    destroy, extras = _mutate(state, row, data, amount)
    require(len(extras) <= 1 and len(row["applied"]) == 1+len(extras)
            and row["actions"].count("ZActionDamageCard") == len(row["applied"]), "extra_damage")
    more = []
    if extras:
        nested = extras[0]
        dest, value, sender, redirect, *tail = nested["values"]
        require(tail == [False, False, None] and type(redirect) is bool and type(value) is int and value > 0,
                "invalid_nested_damage")
        if redirect:
            require((dest == 31 and sender == dealer and value == case["amount"] and amount == 0)
                    or (dest == 41 and sender == 31 and value == amount), "unconfirmed_redirect")
        else:
            require(dest == 41 and sender == 31, "unconfirmed_additional_hit")
            value, more = receipts.consume(row, sender, dest, value, False, False, False, first=2)
        is_first = dest == 31
        other = row["applied"][0 if is_first else 1]
        require(nested["start"] <= other["pos"] <= nested["end"], "nested_damage_timing")
        _hit(state, other, sender, dest, value, False, False, redirect)
    else:
        is_first = redirect = False
    require(len(phases) == (4 if extras and not redirect else 2) and consumed + more == row["related"],
            "unbound_calculation")
    primary = row["applied"][int(is_first)]
    require(phases[1]["end"] <= primary["pos"] <= len(row["trace"]), "early_application")
    _hit(state, primary, dealer, target, amount, combat, counter, False)
    destroy += [hit["target"] for hit in row["applied"] if hit["destroyed"] and hit["target"] not in (1, 41)]
    require(len(destroy) == len(set(destroy)) == len(row["moved"]), "unexpected_removal")
    for uid, move in zip(destroy, row["moved"], strict=True):
        card = _unit(state, uid)
        zone = card["zone"]
        require(move == {"id": uid, "from": zone, "to": 8, "slot": card["slot"], "reason": "Destroyed"},
                "wrong_removal")
        card["zone"] = 8
        for u in state["units"]:
            if u["zone"] == zone and u["slot"] > card["slot"]:
                u["slot"] -= 1
    require(digest(state) == digest(row["after"]), "unconfirmed_final_state")


def verify(row, data):
    state = deepcopy(row["before"])
    case = row["scene"]
    require(len(row["phases"]) >= 2 and row["phases"][0]["start"] == row["setup"], "no_damage_window")
    amount, consumed = receipts.consume(row, row["dealer"], row["target"], case["amount"],
                                      case["mode"] in ("combat", "counter"), case["mode"] == "counter",
                                      case["mode"] == "fight")
    _resolve(row, state, data, amount, consumed)
    return dict(input=case["amount"], calculated=row["phases"][0]["result"], settled=amount,
                dealer=row["dealer"], target=row["target"], applied=row["applied"], hq=state["hq"],
                reactions=[m["fn"] for m in row["mutations"]], moves=row["moved"], cursor=state["cursor"],
                finished=state["is_finished"], final_sha256=digest(state))
