"""Account for payments, request ordering, replies and created instances separately."""
from copy import deepcopy

from ..bytecode import require
from ..choice_sources.evaluator import HQ
from ..pool_choices.validation import _template
from .queries import equal, flags


ZONES = ("NotAvailable", "DeckLeft", "DeckRight", "HandLeft", "HandRight",
         "BoardHqLeft", "BoardHqRight", "BoardFrontline", "Discard")
REPLY = "OnHandTargetSelected"
DENIED = ("insufficient", "direct_empty", "empty_guard", "no_target")


def row(card, location):
    return dict(card=card, location=location, flags=[], references={})


def by_id(state):
    return {r["card"]["id"]: r for r in state["cards"]}


def assign(card, location, slot):
    card["location"] = location
    card["card"].update(zone=ZONES[location], slot=slot)


def _hq(number, owner):
    return row(dict(id=number, name=HQ, owner=owner, zone=ZONES[owner + 4], slot=0,
                    cost=0, attack=0, defense=20, max_defense=20, operation=0, heavy_armor=0,
                    cipher=0, pinned_turns=0, custom_ability=None, is_gold=False, keywords=[]), owner + 4)


def _bound(card, pool, name, owner, num, location, slot):
    _template(card, pool)
    # CardInstance.CustomAbility exposes the last key in the initialized
    # giver table. The JSON driver sends the keys in canonical sorted order.
    innate = pool["selection_profiles"].get(name, {}).get("innate", {})
    ability = sorted(innate)[-1] if innate else None
    expected = dict(id=num, owner=owner, zone=ZONES[location], slot=slot, name=name,
                    cost=pool["definitions"][name]["cost"], pinned_turns=0, is_gold=False, custom_ability=ability)
    equal({k: card[k] for k in expected}, expected, "unexpected_card_template")


def initial(trial, run, pool):
    equal(run["scene"], trial, "scene_identity")
    require(not run["error"] and run["count"] == len(pool["definitions"]), "incomplete_play")
    key, owner = trial["id"], trial["owner"]
    state = run["before"]
    balance = [0, 0]
    balance[owner - 1] = trial["credits"]
    check = dict(turn=7, active=owner, left=balance[0], right=balance[1], slots=[12, 12],
                 restrictions=0, effects=0, seed=trial["seed"] & 0xffffffff, cursor=0,
                 queued=0, pending=False, queue=[])
    equal({k: v for k, v in state.items() if k != "cards"}, check, "initial_balance_mismatch")
    equal(state["cards"][:2], [_hq(1, 1), _hq(41, 2)], "unexpected_headquarters")
    source = dict(name=key, owner=owner, id=31, location=owner+2, slot=0)
    markers = [source] + trial["markers"]
    require(len(by_id(state)) == len(state["cards"]) == len(markers) + 2, "unexpected_board")
    for m, item in zip(markers, state["cards"][2:], strict=True):
        _bound(item["card"], pool, m["name"], m["owner"], m["id"], m["location"], m["slot"])
        equal(item, dict(row(item["card"], m["location"]), flags=flags(trial["flag"] if m["id"] == 31 else None)),
              "unexpected_initial_flags")
    return deepcopy(state)


def play(trial, run, pool, expected):
    owner = trial["owner"]
    shape = pool["definitions"][trial["id"]]
    cost = shape["cost"]
    mode = trial["mode"]
    insufficient = mode == "insufficient"
    bypass = mode in ("direct_empty", "empty_guard", "no_target")
    require(insufficient == (trial["credits"] < cost) and 0 <= trial["credits"] <= 12, "invalid_payment_control")
    if trial["local"]:
        require(type(run["local"]) is bool, "local_check_missing")
        if not (insufficient and trial["target"] is not None):
            require(run["local"] is (not bypass), "unexpected_local_check")
    else:
        require(run["local"] is None, "unplanned_local_check")
    require(run["can"] is (not insufficient and mode != "no_target")
            and run["attempted"] is (run["local"] is not False)
            and run["played"] is (mode not in DENIED), "unexpected_engine_play")
    require(run["direct"] is None if mode != "direct_empty" else
            type(run["direct"]) is int and run["direct"] == 0, "unexpected_direct_reply")
    payer = "left" if owner == 1 else "right"
    paid = cost if run["played"] else 0
    expected[payer] -= paid
    equal([run["after"][k] for k in ("left", "right")], [expected["left"], expected["right"]],
          "payment_mismatch")
    moves = []
    if run["played"]:
        dest = owner + 4 if shape["is_unit"] else 8
        assign(expected["cards"][2], dest, int(shape["is_unit"]))
        moves.append({"id": 31, "from": ZONES[owner + 2], "to": ZONES[dest]})
    return dict(cost=cost, paid=paid, available=trial["credits"], remaining=expected[payer]), moves


def _slot(state, owner):
    return 1 + max((r["card"]["slot"] for r in state["cards"] if r["location"] == owner+2), default=-1)


def _assignments(trial, shape, run):
    expected = []
    indices = trial["picks"]
    if indices:
        require(shape.call and run["played"], "unauthorized_selector")
        for position in range(len(indices) + int(trial["mode"] == "last_slot")):
            queued = (position + 1 if shape.effect else 1) if position < len(indices) else 0
            expected.append(dict(index=shape.call["i"], source=31, args=4, id=31, deck=False,
                                 effect=shape.effect, queued=queued, written=True, immediate=0))
    equal(run["assignments"], expected, "unexpected_selection_writes")


def selected(trial, shape, run, pool, queries, expected):
    _assignments(trial, shape, run)
    owner = trial["owner"]
    require(len(trial["picks"]) == len(run["offers"]) == len(run["developed"]) == len(run["replies"]),
            "missing_answer")
    records = []
    pick = None
    for i, index in enumerate(trial["picks"]):
        offer, result = run["offers"][i], run["developed"][i]
        require(len(offer["options"]) == 3 and type(index) is int and 0 <= index < 3,
                "bad_option_count")
        equal([dict(name=c["name"], id=c["id"]) for c in offer["options"]], queries[i]["offered"], "wrong_options")
        for card in offer["options"]:
            if card["id"] == 0:
                _bound(card, pool, card["name"], owner, 0, 0, 0)
            else:
                equal(card, by_id(expected)[card["id"]]["card"], "wrong_live_option")
        option = offer["options"][index]
        name = option["name"]
        equal(offer, dict(options=offer["options"], source=31, index=index,
                          selected=name, selected_id=option["id"]), "wrong_selected_option")
        pick = dict(selecting_card_id=31, index=index, code=pool["definitions"][name]["import_id"], chosen_name=name)
        equal(result["pick"], pick, "wrong_pick_record")
        require(result["source"] == 31 and result["effect"] is shape.effect, "wrong_effect_mode")
        actual = result["card"]
        number = actual["id"]
        require(type(number) is int and number > 0 and number not in by_id(expected), "reused_id")
        dest = 8 if shape.effect else owner+2
        slot = 0 if shape.effect else _slot(expected, owner)
        _bound(actual, pool, name, owner, number, dest, slot)
        equal(actual, dict(option, owner=owner, id=number, zone=ZONES[dest], slot=slot), "wrong_handoff")
        equal(run["creations"][i], actual, "wrong_creation_trace")
        expected["cards"].append(row(deepcopy(actual), dest))
        records.append(dict(index=index, name=name, original_id=option["id"], created_id=number,
                            location=dest, slot=slot, base_cost=actual["cost"], base_operation=actual["operation"]))
    equal(run["last_pick"], pick, "last_pick_mismatch")
    return records


def callbacks(trial, shape, program, run, records, expected):
    available = any(REPLY in program.get(k, {}) for k in ("entrypoints", "locals"))
    found = [c for c in run["triggers"] if c["name"] == REPLY]
    wanted = [dict(name=REPLY, source=31, target=r["created_id"], selected=r["created_id"], instigator=31)
              for r in records] if available else []
    equal(found, wanted, "wrong_callback_target")
    repeat = bool(shape.loop and (len(records) == 2 or trial["mode"] == "last_slot"))
    if repeat:
        expected["cards"][2]["flags"] = flags(shape.loop)
    for i, result in enumerate(run["replies"]):
        number = records[i]["created_id"]
        card = by_id(expected)[number]["card"]
        equal(result, dict(source=31, card=card, flags=expected["cards"][2]["flags"],
                           queue=[31] if repeat and i == 0 else []), "reply_snapshot_changed")
        records[i].update(callback=available, final_location=by_id(expected)[number]["location"],
                          final_cost=card["cost"], final_operation=card["operation"])
    return len(found)
