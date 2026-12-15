"""Bounded independent predictions for follow-ups observed in the current selector corpus."""
from copy import deepcopy

from ..bytecode import require
from ..choice_sources.evaluator import FACTIONS
from ..pool_choices import _literal_spawns
from ..random_trials.audit import roll
from .plans import only
from .queries import equal
from .receipts import _bound, assign, by_id, row, ZONES


def ranged(seed, count):
    # Both endpoints inclusive, same stream padding as the isolated query.
    state, extra, first = roll(seed, 1, 10)
    for _ in range(extra):
        state = roll(state, 0, 1)[0]
    state, value, last = roll(state, 0, count)
    return state, value, first + extra + last


def _add(state, run, pool, owner, location, slot, name):
    index = len(state["cards"]) - len(run["before"]["cards"])
    card = deepcopy(run["creations"][index])
    require(type(card["id"]) is int and card["id"] > 0 and card["id"] not in by_id(state), "reused_effect_id")
    _bound(card, pool, name, owner, card["id"], location, slot)
    state["cards"].append(row(card, location))
    return card["id"]


def _target(steps, state, trial, emit):
    number = trial["target"]
    target = by_id(state)[number]["card"]
    variable, = [s["dst"] for s in steps if s.get("dst_scope") == "instance"
                 and s.get("src", {}).get("var") == "K2Node_Event_targetCard"]
    by_id(state)[31]["references"][variable] = number
    for fn, fields in (("ChangeAttack", ["attack"]), ("ChangeDefense", ["defense", "max_defense"])):
        step, = only(steps, fn)
        args = step["args"]
        require(args[0] == {"var": variable, "scope": "instance"}
                and args[3:5] == [{"int": 1}, {"bool": False}], "unexpected_boost")
        value = args[2]["int"]
        emit(fn, [dict(card=number), 31, value, 1, False, None])
        for key in fields:
            target[key] += value


def _discount(steps, selected, emit):
    for fn, field, extra in (("ChangeKreditCost", "cost", [False, None]),
                             ("ChangeOperationCost", "operation", [False, False, False])):
        step, = only(steps, fn)
        adjustment = step["args"][2]["int"]
        require(step["args"][3] == {"int": 1} and adjustment < 0, "unknown_discount")
        emit(fn, [dict(card=selected["id"]), 31, adjustment, 1, *extra])
        selected[field] = max(0, selected[field] + adjustment)


def _redirect(steps, selected, state, moves, emit):
    owner = selected["card"]["owner"]
    number = selected["card"]["id"]
    stack = [r for r in state["cards"] if r["location"] == owner]
    end, position, calls = ranged(state["seed"], len(stack))
    state.update(seed=end, cursor=state["cursor"] + calls)
    move, = only(steps, "MoveCardToTopOfOwnersDeck")
    rng, = only(steps, "RandomIntFromRangeWithStream")
    cost, = only(steps, "ChangeKreditCost")
    require(rng["args"][0] == {"int": 0} and move["args"][2] == rng["args"][2]
            and cost["args"][2:5] == [{"int": 0}, {"int": 2}, {"bool": False}], "wrong_redirect_pins")
    emit("RandomIntFromRangeWithStream", [0, len(stack), None], position)
    emit("MoveCardToTopOfOwnersDeck", [number, 31, position, None])
    emit("ChangeKreditCost", [dict(card=number), 31, 0, 2, False, None])
    for other in stack:
        if other["card"]["slot"] >= position:
            other["card"]["slot"] += 1
    moves.append({"id": number, "from": ZONES[owner+2], "to": ZONES[owner]})
    assign(selected, owner, position)
    selected["card"]["cost"] = 0
    return dict(upper=len(stack), position=position, consumed=calls)


def _hand_effect(steps, record, state, emit, run, pool, seen):
    # The selector copies the chosen definition first. The callback looks up
    # the first opposing card with that *name*, which need not have the offered ID.
    chosen = by_id(state)[record["created_id"]]
    source = chosen["card"]
    hand = 5 - source["owner"]
    matching = next(r for r in state["cards"] if r["location"] == hand and r["card"]["name"] == source["name"])
    opposite = matching["card"]
    target = opposite["id"]
    if only(steps, "ConvertCard"):
        convert, = only(steps, "ConvertCard")
        name = convert["args"][2]["name"]
        fresh = []
        for old in (chosen, matching):
            card = old["card"]
            fresh.append(_add(state, run, pool, card["owner"], old["location"], card["slot"], name))
            assign(old, 8, card["slot"])
        emit("ConvertCard", [[source["id"], target], 31, name, 0, False, None], fresh)
        seen.update(fresh)
    else:
        require(only(steps, "DiscardCardFromHand"), "missing_hand_followup")
        emit("DiscardCardFromHand", [target, 31, False, False, None], True)
        assign(matching, 8, opposite["slot"])
        for item in state["cards"]:
            if item["location"] == hand and item["card"]["slot"] > opposite["slot"]:
                item["card"]["slot"] -= 1
    emit("SetCardSeen", [source["id"], 31, None], 0)
    seen.add(source["id"])
    return dict(offered_id=record["original_id"], affected_id=target, duplicate=record["original_id"] != target)


def _special(shape, steps, trial, state, selected, emit, note):
    owner = trial["owner"]
    if shape.remaining is not None:
        balance = state["left" if owner == 1 else "right"]
        emit("GetKreditsBySide", [owner, None], balance)
        damage, = only(steps, "DamageMultipleCards")
        points = damage["args"][1]["int"]
        hit = []
        if balance >= shape.remaining:
            for marker in trial["markers"]:
                if marker["owner"] != owner and marker["location"] == marker["owner"] + 4:
                    obj = by_id(state)[marker["id"]]["card"]
                    require(obj["defense"] > points and not obj["heavy_armor"] and not obj["cipher"],
                            "uncontrolled_damage")
                    obj["defense"] -= points
                    hit.append(marker["id"])
            emit("DamageMultipleCards", [hit, points, 31, None])
        note.update(balance=balance, threshold=shape.remaining, damaged=hit, damage=points if hit else 0)
    if shape.effect:
        spawn, = only(steps, "SpawnCardInHandBySide")
        # Future turn not executed. Only verify the saved object reference.
        field = spawn["args"][1]["ctx"]["var"]
        by_id(state)[31]["references"][field] = selected["card"]["id"]
        note["last_effect_reference"] = selected["card"]["id"]
    if only(steps, "LoseKreditSlot"):
        emit("LoseKreditSlot", [owner])
        state["slots"][owner-1] -= 1
        note["remaining_slots"] = state["slots"][owner-1]
    if only(steps, "AddCustomGameplayTag"):
        stack = [r for r in state["cards"] if r["location"] == owner and r["card"]["slot"] == 0]
        if stack:
            top, = stack
            call, = only(steps, "AddCustomGameplayTag")
            name = call["args"][0]["array"][0]["name"]
            emit("AddCustomGameplayTag", [None, top["card"]["id"], 31, None])
            top["flags"] = [dict(key="__customGameplayTags", type="String", value=name)]
            note["tag_added"] = dict(card=top["card"]["id"], label=name, verified=False)


def predict(trial, shape, run, pool, program, queries, records, state, moves):
    owner, mode = trial["owner"], trial["mode"]
    steps = program["steps"]
    expected = []
    note = {}
    seen = {option["id"] for q in queries if q["marked"] for option in q["offered"]}

    def emit(method, args, output=None):
        expected.append(dict(method=method, source=31, args=args, output=output))

    for q in queries:
        for draw in q["draws"]:
            emit("RandomIntFromRangeWithStream", [draw["low"], draw["high"], None], draw["value"])
    if mode == "no_target":
        # HasPlayableOrderTarget leaves its final failed candidate in this
        # variable. A denied play is not evidence of a pristine VM frame.
        target = state["cards"][1]["card"]["id"]
        by_id(state)[31]["references"]["targetOverride"] = target
        note["retained_override"] = target
    if run["played"] and shape.target:
        _target(steps, state, trial, emit)
        note["target"] = by_id(state)[trial["target"]]["card"].copy()
    if shape.loop and (len(records) == 2 or mode == "last_slot"):
        emit("JSON_SetBool", [dict(card=31), shape.loop, True, None])
        emit("PersistCustomFields", [31, False])
        emit("AddToTriggerQueue", [dict(card=31)])
        note["requeued"] = shape.loop
    if run["played"] and only(steps, "CustomAbilityAdd") and (not shape.preflag or not trial["flag"]):
        assignment, = only(steps, "CustomAbilityAdd")
        label = assignment["args"][0]["str"]
        hq = state["cards"][owner-1]["card"]
        hq["custom_ability"] = label
        emit("CustomAbilityAdd", [label, hq["id"], 31, False, False, False, None], False)
        note["custom_ability"] = label
    if records:
        record = records[-1]
        selected = by_id(state)[record["created_id"]]
        if only(steps, "ChangeOperationCost"):
            _discount(steps, selected["card"], emit)
            note["discounted"] = True
        if only(steps, "MoveCardToTopOfOwnersDeck"):
            note["redirect"] = _redirect(steps, selected, state, moves, emit)
        if only(steps, "SetCardSeen"):
            note["hand"] = _hand_effect(steps, record, state, emit, run, pool, seen)
        if extras := _literal_spawns(program):
            name, = extras
            extra = _add(state, run, pool, owner, owner+2, selected["card"]["slot"] + 1, name)
            seen.add(extra)
            emit("SpawnCardInHandBySide", [owner, name, 31, True, False, False, "", None, 0, None], dict(card=extra))
            note["extra_created"] = name
        _special(shape, steps, trial, state, selected, emit, note)
    reads = []
    changes = []
    for event in run["events"]:
        if event["method"] == "JSON_GetBool":
            require(shape.preflag or shape.loop, "undeclared_choice_flag")
            equal(event, dict(method="JSON_GetBool", source=31,
                              args=[dict(card=31), shape.preflag or shape.loop, None, None], output=None),
                  "unexpected_flag_read")
        elif event["method"] == "GetMainNationForSide":
            reads.append(event)
        else:
            changes.append(event)
    n = sum(r["count"] for q in queries for r in q["template_reads"]) if shape.faction else 0
    equal(reads, [dict(method="GetMainNationForSide", source=31, args=[owner, None],
                       output=FACTIONS[trial["faction"]])] * n, "wrong_nation_reads")
    equal(changes, expected, "wrong_followup_calls")
    equal(run["seen"], sorted(seen), "unexplained_visibility")
    equal(run["moves"], moves, "unexplained_move")
    require(len(state["cards"]) == len(run["before"]["cards"]) + len(run["creations"]), "extra_creation")
    note.update(visible=sorted(seen), nation_reads=n, operations=[e["method"] for e in expected])
    return note
