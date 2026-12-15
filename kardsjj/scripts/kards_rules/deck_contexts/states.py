"""Reconstruct initial cards, resource charges, movement and specific draws without the VM."""
from ..bytecode import require
from ..damage_contexts.settlement import _hq
from ..storage import digest
from ..turn_contexts.states import piece, zone, _promote
from ..veteran_contexts.verification import _template, _unit
from . import fixtures as fx, receipts


def initial(row, data, seed):
    case = row["scene"]
    owner = case["owner"]
    other = 3-owner
    cards = [dict(_hq(k, side), is_revealed=False, pinned_turns=0, variables={}) for k, side in ((1, owner), (41, other))]
    templates = {}
    for e in case["entities"]:
        profile = data["definitions"][e["name"]]
        templates[e["name"]] = _template(profile)
        actor = owner if e["player"] == 1 else other
        place = {"hand": actor+2, "support": actor+4, "deck": actor}[e["zone"]]
        card = piece(profile, e["id"], actor, place, e["slot"], 5 if e["zone"] == "support" else -1)
        card["fields"] = dict(data.get("opaque", {}).get(e["name"], {}))
        cards.append(card)
    require(row["templates"] == [templates[n] for n in sorted(templates)], "foreign_physical_profile")
    state = dict(active=other if case["ending"] == 2 else owner, front=0, turn=7, credits=case["slots"],
                 opposing=10, max=12, opponent_max=12, hq=[20, 20], cursor=0, seed=seed & 0xFFFFFFFF,
                 units=sorted(cards, key=lambda c: c["id"]), battle=[c["id"] for c in cards],
                 effects=0, is_finished=False, winner=0, winner_reason="")
    for loc in range(1, 7):
        require([c["slot"] for c in zone(state, loc)] == list(range(len(zone(state, loc)))), "ambiguous_slot")
    state.update(deck=[c["id"] for c in zone(state, owner)], enemy_deck=[c["id"] for c in zone(state, other)])
    require(digest(state) == digest(row["initial"]) and len(set(state["battle"])) == len(cards)
            and all(len(zone(state, i)) <= 9 for i in (3, 4)), "initial_deck_mismatch")
    return state


def _prepare(state, row, data, actions):
    case = row["scene"]
    owner, event = case["owner"], case["event"]
    source = _unit(state, 31)
    require(source["owner"] == owner and source["name"] == case["name"], "wrong_source")
    parts = [k for action in row["history"] for k in action["parts"]]
    if event == fx.PLAY:
        profile = data["definitions"][source["name"]]
        order = profile["stats"]["kind"] == "order"
        require(state["active"] == owner and source["zone"] == owner+2 and source["cost"] == state["credits"]
                and source["slot"] == len(zone(state, owner+2))-1
                and row["history"][0] == dict(name="XActionPlayCardFromHand", actor=owner, turn=7, parts=[]),
                "unconfirmed_payment")
        state["credits"] -= source["cost"]
        source.update(zone=8 if order else owner+4, slot=0 if order else len(zone(state, owner+4)),
                      entered_play_on_turn=7)
        require(row["moved"] == [dict(pos=row["setup"], id=31, to=source["zone"], slot=source["slot"],
                                    reason="PlayCardPlayerMove", **{"from": owner+2})], "unconfirmed_play_move")
        actions.append(receipts.movement("ZActionPlayOrderCardFromHand" if order else "ZActionPlayCardFromHand",
                                         instigatorID=31, targetCardID=0, playedDirectly=1))
    elif event == fx.DESTROY:
        require(source["zone"] == owner+4 and _unit(state, 42)["owner"] != owner
                and row["moved"] == [dict(pos=0, id=31, to=8, slot=1, reason="Destroyed", **{"from": owner+4})]
                and parts.count("ZActionDestroyUnit") == 1, "missing_destruction")
        source["zone"] = 8
    elif event == fx.DISCARD:
        victim = _unit(state, 22)
        require(victim["zone"] == owner+2 and _unit(state, 42)["owner"] == state["active"]
                and parts.count("ZActionDiscardCard") == 1 and not row["moved"], "missing_discard")
        victim["zone"] = 8
        for i, card in enumerate(zone(state, owner+2)):
            card["slot"] = i
    elif event == fx.UPGRADE:
        require(parts.count("ZActionMakeVeteran") == 1 and not row["moved"], "missing_promotion")
        _promote(state, 22, row, data)
    else:
        require(event == fx.END and state["active"] == owner and not row["moved"], "unexpected_event")


def _draw(state, row, actor, uid, actions, *, selected, seen, position):
    card = _unit(state, uid) if uid is not None else None
    source = 31 if selected else 0
    deck = state["deck" if actor == row["scene"]["owner"] else "enemy_deck"]

    def snapshot():
        return dict(deck=deck[:], hand=[c["id"] for c in zone(state, actor+2)],
                    location=card["zone"] if card else None, slot=card["slot"] if card else None,
                    visible=card["card_seen"] if card else None)

    before = snapshot()
    quantity = len(before["hand"])
    if card:
        require(uid in deck and card["owner"] == actor and card["zone"] == actor and not card["card_seen"],
                "nonmember_draw")
        deck.remove(uid)
        card.update(zone=8 if quantity == 9 else actor+2, slot=card["slot"] if quantity == 9 else quantity,
                    card_seen=seen)
        actions.append(receipts.draw_movement(actor, uid, card["name"], source, quantity))
    check = dict(start=position, end=position, side=actor, requested=(uid or 0) if selected else None,
                 actual=uid, cause=source, auto=not selected, seen=seen, opposite=False,
                 before=before, after=snapshot(), same=card is not None)
    return check, uid if card and quantity < 9 else None


def _spawn(state, row, data, operation, picked):
    owner = row["scene"]["owner"]
    name = _unit(state, picked)["name"]
    definition = data["definitions"][name]
    require(operation["inputs"] == [owner, name, 31, False, False, False, "", None, 0, None]
            and operation["result"] == 7001 and 7001 not in state["battle"]
            and name in data["programs"] and not data["tags"][name]
            and not {"OnCardSpawnedInHand", "OnDrawnFromDeck"} & data["programs"][name]["entrypoints"].keys(),
            "unbound_spawn_copy")
    quantity = len(zone(state, owner+2))
    card = piece(definition, 7001, owner, owner+2, quantity)
    require(row["created"] == [dict(pos=operation["start"], unit=card, template=_template(definition))],
            "unknown_spawn_definition")
    if quantity == 9:
        card["zone"] = 8
    state["battle"].append(7001)
    state["units"].append(card)
    state["units"].sort(key=lambda c: c["id"])


def _write(state, row, data, operation, picked, step):
    fn, args = operation["fn"], operation["inputs"]
    require(picked is not None and operation["subject"] == 31, "secondary_effect_before_draw")
    if fn == "SpawnCardInHandBySide":
        _spawn(state, row, data, operation, picked)
        return
    if fn == "GiveBlitz":
        source = _unit(state, 31)
        require(args == [31, 31] and not source["abilities"] and "Blitz" not in source["words"], "unbound_blitz")
        source["abilities"] = {"blitz": [31]}
        return
    uid, cause, amount, duration, skip, output = args
    require(cause == 31 and duration == 1 and skip is False and output is None and type(amount) is int,
            "unbound_stat_arguments")
    c = _unit(state, uid)
    if fn == "ChangeDefense" and uid == 1:
        require(amount == _unit(state, picked)["cost"] > 0
                and data["predicates"][row["scene"]["name"]]["affects_hq"], "wrong_hq_health")
        state["hq"][0] += amount
    else:
        require(step["args"][2] == {"int": amount}, "unbound_stat_delta")
    if fn == "ChangeAttack":
        require(uid == 31 and amount > 0, "wrong_attack_recipient")
        c["attack"] += amount
    elif fn == "ChangeDefense":
        require(uid in (1, 31) and amount > 0, "wrong_defense_recipient")
        c["defense"] += amount
        c["max_defense"] += amount
    elif fn == "ChangeKreditCost":
        require(uid == picked and amount < 0 and c["zone"] in (3, 4, 8), "wrong_cost_recipient")
        c["cost"] = max(0, c["cost"]+amount)
    else:
        raise ValueError("untracked_write")


def _actual(row, state, data, calls, draw_records, actions):
    """Only the independent selector is allowed to supply a target to each engine draw."""
    case = row["scene"]
    owner = case["owner"]
    desc = data["predicates"][case["name"]]
    source = _unit(state, 31)
    steps = {s["i"]: s for s in data["staged"][case["name"]]["steps"]}
    details, effects = [], []
    picked = None
    for entry in calls:
        name, start = entry["fn"], entry["start"]
        step = steps[row["trace"][start-1]["pc"]]
        args, result = entry["inputs"], entry["result"]
        if name == fx.DRAW:
            expected = draw_records[len(details)]
            picked = expected["id"]
            require(start == expected["position"] and step["i"] == desc["pc"]
                    and digest(args) == digest([31, picked, owner, desc["seen"]]), "wrong_selected_argument")
            check, expected_result = _draw(state, row, owner, picked, actions, selected=True,
                                           seen=desc["seen"], position=start)
            require(digest(result) == digest(expected_result), "unconfirmed_draw_return")
            details.append(check)
        elif name == "GetRandomCard":
            obj = draw_records[len(details)]["rng"]
            require(entry["cursor"] == state["cursor"] and state["seed"] == obj["seed"], "random_order_changed")
            state["seed"] = obj["end"]
            state["cursor"] += len(obj["ranges"])
        elif name in receipts.WRITES:
            _write(state, row, data, entry, picked, step)
            effects.append(dict(fn=name, inputs=args, result=result))
        elif name in {"Array_Clear", "Array_Add", "Array_RemoveItem"}:
            arg = (step if step.get("fn") == name else step["src"])["args"][0]
            require(arg["scope"] == "instance" and arg["element_type"] == "Object", "unconfirmed_array_target")
            values = source["variables"].setdefault(arg["var"], [])
            require(args[0] == values, "unconfirmed_array_order")
            if name == "Array_Clear":
                values.clear()
            elif name == "Array_Add":
                require(result == len(values), "unconfirmed_append")
                values.append(args[1])
            else:
                require(args[1] == picked and values.count(picked) == 1, "wrong_removed_identity")
                values.remove(picked)
    for variable in row["variables"]:
        source["variables"][variable["slot"]] = variable["value"]
    require(len(details) == len(draw_records) and len(row["created"]) == sum(
            e["fn"] == "SpawnCardInHandBySide" for e in effects), "missing_draw_or_extra_creation")
    return details, effects


def settle(row, w, data, seed, plans):
    state = initial(row, data, seed)
    case = row["scene"]
    if w is None:
        require(case["pack"] == "short" and state["credits"]+1 == _unit(state, 31)["cost"],
                "wrong_denied_cost")
        return dict(cost=0, physical=[], effects=[], controls=[], draws=[])
    actions = []
    _prepare(state, row, data, actions)
    require(digest(state) == digest(w["before"]), "wrong_pre_draw_state")
    calls = [c for c in row["receipts"] if w["start"] < c["start"] <= w["end"]]
    details, effects = _actual(row, state, data, calls, plans, actions)
    require(digest(state) == digest(w["after"]), "wrong_draw_settlement")
    controls = []
    if case["event"] == fx.END:
        actor = 3-case["owner"]
        require(state["enemy_deck"] == [71], "missing_regular_draw")
        state.update(turn=8, active=actor, opposing=12)
        automatic, _ = _draw(state, row, actor, 71, actions, selected=False, seen=False, position=w["end"])
        controls.append(automatic)
    require(digest(state) == digest(row["after"]), "unexpected_later_effect")
    require(digest(row["draw_checks"]) == digest(details+controls), "wrong_physical_entity_or_zone")
    require(digest(actions) == digest(row["movements"]), "incorrect_draw_receipt")
    require(sum(a["parts"].count("ZActionDrawCardFromDeck") for a in row["history"]) ==
            sum(c["actual"] is not None for c in details+controls), "incomplete_draw_log")
    return dict(cost=row["initial"]["credits"]-w["before"]["credits"], physical=details, effects=effects,
                controls=controls, draws=plans)
