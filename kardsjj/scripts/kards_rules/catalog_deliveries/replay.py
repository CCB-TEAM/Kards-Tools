"""Match legal actions to menu, reply queue, identity, destination and complete state."""
from copy import deepcopy

from ..bytecode import require
from ..hand_catalog import check
from ..selection_contexts import receipts as book
from ..selection_contexts.queries import equal
from ..storage import digest
from .fixtures import ANSWER, PLAY, arms
from .program import Frame, ref


def _initial(scene, run, pool):
    if scene["mode"] != "last_slot":
        return book.initial(scene, run, pool)
    before = deepcopy(run["before"])
    card = before["cards"][2]["card"]
    equal(card["slot"], 8, "overlapping_hand")
    card["slot"] = 0
    state = book.initial(scene, dict(run, before=before), pool)
    state["cards"][2]["card"]["slot"] = 8
    return state


def _snapshot(vm):
    counts = [sum(r["location"] == hand for r in vm.state["cards"]) for hand in (3, 4)]
    return dict(state=vm.state, variables=vm.variables, hq=vm.hq, counts=counts, auto=[])


def _decline(scene, shape, run, pool, queries):
    book._assignments(scene, shape, run)
    offer, = run["offers"]
    require(not run["developed"] and not run["replies"] and run["last_pick"] is None
            and len(queries) == 1, "declined_order_generated_card")
    equal(offer, dict(options=offer["options"], source=31, index=-1, selected=None, selected_id=None),
          "decline_changed_index")
    equal([dict(name=c["name"], id=c["id"]) for c in offer["options"]], queries[0]["offered"], "decline_wrong_cards")
    for card in offer["options"]:
        book._bound(card, pool, card["name"], scene["owner"], 0, 0, 0)


def _trace(vm, run, choices, picks, incoming):
    scene, state, meta = vm.scene, vm.state, vm.meta
    n = scene["id"]
    actor = dict(id=31, name=n, bound=True)
    require(len(run["menus"]) == len(choices) and len(run["completions"]) == len(incoming)
            and len(run["windows"]) == len(run["triggers"]) == (len(incoming) if meta["flag"] else 0),
            "wrong_delivery_count")
    state["pending"] = meta["wait"] and bool(choices)
    for i, query in enumerate(choices):
        equal(run["choices"][i]["entered"]["state"], state, "unexplained_query_state")
        vm.run(PLAY, query)
        state.update(cursor=query["end_cursor"], seed=query["end_seed"])
        options = [dict(c, bound=False) for c in query["offered"]]
        equal(run["menus"][i], dict(source=actor, index=picks[i], choices=options, before=_snapshot(vm)),
              "unbound_menu")
        if picks[i] < 0:
            break
        entry = incoming[i]
        require(entry["card"]["id"] == 7001+i and entry["location"] == scene["owner"]+2,
                "not_received_in_hand")
        state["cards"].append(entry)
        if meta["flag"]:
            window = run["windows"][i]
            equal(window["before"], state, "wrong_reply_start")
            require(window["start"] == vm.offset, "misplaced_reply")
            if scene["enabled"]:
                vm.run(ANSWER)
            equal(window["after"], state, "wrong_reply_end")
            require(window["end"] == vm.offset, "unbounded_reply")
        equal(run["completions"][i], dict(source=actor, created=ref(entry["card"]),
              completion="OnOtherCardDeveloped", after=_snapshot(vm)), "wrong_completion")
        state["pending"] = False
        if state["queue"]:
            require(state["queue"] == [31] and (i+1 < len(choices) or scene["mode"] == "last_slot"),
                    "unexplained_replay")
            state["queue"] = []
            if scene["mode"] == "last_slot":
                require(_snapshot(vm)["counts"][scene["owner"]-1] == 9, "full_control_has_space")
                vm.run(PLAY)
        else:
            require(i+1 == len(choices), "extra_choice_without_request")
    equal(run["final"], _snapshot(vm), "wrong_delivery_state")
    equal(run["after"], state, "unaccounted_change")
    for k in ("events", "addresses", "writes"):
        equal(run[k], getattr(vm, k), "changed_delivery_"+k)
    require(vm.offset == run["steps"] and run["programs_executed"] ==
            len(choices)+len(run["assignments"])+int(scene["enabled"])*len(run["windows"]),
            "unexpected_program_count")


def verify(trial, run, data, side):
    name = trial["id"]
    is_alt = bool(trial["extra"])
    replay = data["replays"][side][name if is_alt else None]
    meta, shape, pg = data["predicates"][name], data["shapes"][name], data["programs"][name]
    require(not any(run[k] for k in ("error", "stop_further_actions", "step_limit_hits", "faults", "unsupported",
                                     "unresolved", "diagnostics", "seen", "patches", "pins")),
            "incomplete_delivery")
    state = _initial(trial, run, replay.pool)
    vm = Frame(pg, trial, meta, state, replay.labels["labels"])
    equal(run["initial"], _snapshot(vm), "unknown_source_properties")
    payment, moves = book.play(trial, run, replay.pool, state)
    equal(run["moves"], moves, "unexpected_move")
    if not run["played"]:
        require(trial["mode"] == "insufficient" and run["reason"] == "kredit 不足", "unexpected_refusal")
    else:
        require(not run["reason"], "unexpected_play_reason")
    hand = deepcopy(state)
    choices = replay.audit(trial, shape, run, hand)
    menus = meta[("altered_" if is_alt else "") + ("official", "client")[side]]
    expected = menus[:len(trial["picks"])]
    equal([[c["name"] for c in q["offered"]] for q in choices], expected, "unexpected_offer")
    require(all(len(q["offered"]) == 3 and not q["marked"] and not q["null_list"] and
                not q["draws"] and all(c["id"] == 0 for c in q["offered"]) for q in choices),
            "unknown_delivery_source")
    changed = [dict(name=k, tag=trial["label"], native=False) for q in choices
               for k in q["unconfirmed_tags"] if k in trial["extra"]]
    equal(sorted(run["altered"], key=lambda t: t["name"]), sorted(changed, key=lambda t: t["name"]),
          "unexpected_tag_override")
    size = len(hand["cards"])
    if trial["picks"] == [-1]:
        _decline(trial, shape, run, replay.pool, choices)
        records = []
    else:
        records = book.selected(trial, shape, run, replay.pool, choices, hand)
    book.callbacks(trial, shape, pg, run, records, hand)
    made = hand["cards"][size:]
    equal(run["creations"], [item["card"] for item in made], "excess_delivery")
    _trace(vm, run, choices, trial["picks"], made)
    used = {name} | {m["name"] for m in trial["markers"]} | {r["name"] for r in records}
    gaps = {n: data["issues"][n] for n in sorted(used) if data["issues"][n]}
    return dict(selected=records, gaps=gaps, payment=payment, choices=choices, pending=state["pending"],
                hq=vm.hq[trial["owner"]-1], flags=state["cards"][2]["flags"], variables=vm.variables,
                played=run["played"], altered=run["altered"], steps=vm.offset, programs=run["programs_executed"],
                assignments=len(run["assignments"]), queued=[r["queue"] for r in run["replies"]],
                before_sha256=digest(run["initial"]), after_sha256=digest(run["final"]),
                menu_sha256=digest([s["before"] for s in run["menus"][:1]]),
                trace_sha256=digest(vm.addresses), pins_sha256=digest(vm.writes), raw_sha256=digest(run))


def receipts(scene, runs, data, side, helpers):
    records = {}
    for arm, trial in arms(scene, data["predicates"][scene["id"]]):
        if arm.endswith("typed"):
            continue
        run = runs[arm]
        result = verify(trial, run, data, side)
        changed = runs.get("altered_typed" if arm == "altered" else "typed") if arm in ("native", "altered") else None
        if changed:
            name = scene["id"]
            patches = check._patches(run, changed, None, data["programs"][name],
                                     data["signatures"].get(name, []), helpers)
            require(len(patches) == 1 and patches[0]["basis"] == "typed_counter_readback", "missing_flag_control")
            result.update(patches=patches, typed_sha256=digest(changed))
        else:
            require(not run["missing"], "unknown_output")
        records[arm] = result
    return records
