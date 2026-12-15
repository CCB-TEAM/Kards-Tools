"""Rebuild every stage from payment to two ordinary owner turns."""
from copy import deepcopy

from ..bytecode import require
from ..selection_contexts import receipts as book
from ..selection_contexts.queries import equal
from ..storage import digest
from .chain import Chain
from .fixtures import ANSWER, END, START


def _decline(scene, shape, run, pool, choices):
    book._assignments(scene, shape, run)
    require(not run["developed"] and not run["replies"] and run["last_pick"] is None
            and scene["picks"] == [-1, -1] and len(run["offers"]) == 2, "decline_became_choice")
    for q, offer in zip(choices, run["offers"], strict=True):
        equal(offer, dict(options=offer["options"], source=31, index=-1, selected=None, selected_id=None),
              "unexpected_selection")
        equal([dict(name=c["name"], id=c["id"]) for c in offer["options"]], q["offered"], "wrong_decline_menu")
        for card in offer["options"]:
            book._bound(card, pool, card["name"], scene["owner"], 0, 0, 0)


def _initial(scene, run, pool):
    if scene["mode"] != "full":
        return book.initial(scene, run, pool)
    before = deepcopy(run["before"])
    card = before["cards"][2]["card"]
    equal(card["slot"], 8, "source_overlaps_marker")
    card["slot"] = 0
    checked = book.initial(scene, dict(run, before=before), pool)
    checked["cards"][2]["card"]["slot"] = 8
    return checked


def _requests(scene, shape, state, run, replay, facts):
    start = deepcopy(state)
    queries = replay.audit(scene, shape, run, state)
    first = queries[0]
    read, = first["template_reads"]
    require(read["pc"] == facts["selector"] and read["special"] is read["reserve"] is True
            and read["count"] == len(replay.pool["definitions"]) and len(first["draws"]) == 3
            and sorted(c["name"] for c in first["offered"]) == facts["dependencies"]
            and all(c["id"] == 0 for c in first["offered"]) and len(first["aliases"]) == 1
            and set(first["tag_calls"]) == set(facts["labels"])
            and first["unconfirmed_tags"] == facts["uncertainty"]["unresolved"], "unconfirmed_menu")
    events = []
    for i, q in enumerate(queries):
        entered = run["choices"][i]["entered"]["state"]
        equal(entered, dict(start, queued=i, pending=bool(i)), "query_queue_or_state")
        require(q["count"] == 3 and q["kept"] and not q["marked"] and not q["null_list"]
                and first["ordered_sha256"] == q["ordered_sha256"] and first["aliases"] == q["aliases"],
                "changed_menu")
        if i:
            require(q["cached_arrays"] == first["aliases"] and not q["template_reads"] and not q["draws"]
                    and not q["tag_calls"] and q["cursor"] == q["end_cursor"], "lost_cached_menu")
        start.update(cursor=q["end_cursor"], seed=q["end_seed"])
        events.extend(dict(method="RandomIntFromRangeWithStream", source=31,
                           args=[d["low"], d["high"], None], output=d["value"]) for d in q["draws"])
    return queries, events


def verify(scene, run, data, side):
    key, owner = scene["id"], scene["owner"]
    replay = data["replays"][side]
    pool, facts, shape = replay.pool, data["facts"][key], data["shapes"][key]
    require(not any(run[k] for k in ("error", "reason", "missing", "faults", "unsupported", "unresolved",
                                     "diagnostics", "step_limit_hits", "seen"))
            and run["preludes"] == 1 and len(run["turns"]) == 5, "incomplete_turn_execution")
    state = _initial(scene, run, pool)
    payment, moves = book.play(scene, dict(run, after=run["turns"][0]["state"]), pool, state)
    equal(payment, dict(cost=0, paid=0, available=0, remaining=0), "unexpected_order_cost")
    equal(run["moves"], moves, "wrong_discard")
    choices, events = _requests(scene, shape, state, run, replay, facts)
    handoff = deepcopy(state)
    if scene["mode"] == "decline":
        _decline(scene, shape, run, pool, choices)
        records = []
    else:
        records = book.selected(scene, shape, run, pool, choices, handoff)
    book.callbacks(scene, shape, data["programs"][key], run, records, handoff)
    chain = Chain(data, scene, state, run["shuffles"][-1]["arrays"], events)
    chain.resolve(handoff["cards"][len(state["cards"]):])
    for field in ("addresses", "pins", "triggers", "lookups", "events", "creations", "windows", "turns"):
        equal(run[field], getattr(chain, field), "changed_"+field)
    equal(run["after"], state, "unexpected_final_state")
    require(run["steps"] == len(chain.addresses)+sum(c["steps"] for c in choices)
            and run["programs_executed"] == 2*len(choices)+sum(not w["muted"] for w in chain.windows),
            "unverified_turn_execution")

    def held(t):
        return t["state"]["cards"][2]["references"].get(facts["field"])

    return dict(variant=scene["variant"], payment=payment, requests=len(choices), selected=records,
                choices=choices, saved=[held(w["after"]) for w in chain.windows if w["name"] == ANSWER],
                held=[held(t) for t in chain.turns], deliveries=chain.deliveries, draws=chain.draws,
                end_guards=sum(w["name"] == END for w in chain.windows),
                active_turns=[w["before"]["state"]["turn"] for w in chain.windows
                              if w["name"] == START and not w["muted"] and w["before"]["state"]["active"] == owner],
                programs=run["programs_executed"], steps=run["steps"], pc_sha256=digest(chain.addresses),
                pins_sha256=digest(chain.pins), windows_sha256=digest(chain.windows), turns_sha256=digest(chain.turns),
                raw_sha256=digest(run))
