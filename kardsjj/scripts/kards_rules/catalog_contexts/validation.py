"""Independent checks of the precise runtime path, draw, implicit output and settlement."""
from copy import deepcopy

from .. import pool_choices, pool_trials
from ..bytecode import require
from ..pool_choices.validation import _same, _template
from ..storage import digest
from .filters import HAND, RANDOM, draw


def implicit(record, step, created, helpers):
    """Compare the installed VM's unmodified implicit integer output with the new card."""
    hand = (helpers or {}).get("spawn", {})
    require(hand.get("hand_arity") == 10 and type(hand.get("hand_routine")) is int,
            "missing_spawn_evidence")
    require(step["op"] == "call" and step["fn"] == HAND and len(step["args"]) == 10
            and step.get("outs") == [] and step["args"][-1].get("scope") == "local"
            and bool(step["args"][-1].get("var")), "no_implicit_destination")
    require(type(created["id"]) is int and created["id"] > 0 and created["zone"] == "HandLeft"
            and created["owner"] == 1, "not_in_receiving_hand")
    expected = dict(source=31, fn=HAND, index=step["i"], slot=step["args"][-1]["var"],
                    arity=10, implicit_out=True, written=True, actual=created["id"],
                    returned=created["id"], name=created["name"], owner=1, destination="HandLeft")
    require(_same(record, expected), "wrong_spawn_frame_value")


def _path(row, case, program, seed, pool, scopes):
    name, event, option = case["id"], case["event"], case["option"]
    require(_same((row["id"], row["event"], row["seed"], row["option"]), (name, event, seed, option)),
            "wrong_trial")
    require(row["count"] == len(pool["definitions"]) and not row["other"]
            and row["entries"] == [dict(name=event, source=31)] and row["prelude"] == [-1000000, -999999]
            and row["steps"] == case["steps"] and row["trace_sha256"] == case["trace_sha256"],
            "instruction_path_mismatch")
    require(row["requested_target"] is False and row["last_pick"] is None, "unexpected_target")
    if event == "OnPlayedFromHand":
        require(row["can"] is True and row["played"] is True and not row["triggers"], "play_failure")
    else:
        require(event == "OnDestroyed" and row["can"] is None and row["played"] is None
                and row["triggers"] == [f"OnDestroyed → {name}#31（eventCard={name}#31）"],
                "destroy_not_dispatched")
    read, = row["evidence"]["reads"]
    require(pool_trials._binding(name, pool["definitions"][name]["reserved"], program["steps"],
                                 row["evidence"]["flags"], read), "unbound_read")
    require(read["special"] is case["special"] and read["reserve"] is case["reserve"]
            and read["ids"] == scopes[case["special"], case["reserve"]], "wrong_static_pool")
    return dict(count=len(read["ids"]), ordered_sha256=digest(read["ids"]), index=read["index"],
                slot=read["slot"], reserve=read["reserve"], special=read["special"])


def _draw(row, case, program, seed):
    expected = draw(seed, case["candidates"])
    trace, = row["draws"]
    require(trace["input"] == trace["actual"] == case["candidates"] and trace["skip"] is True,
            "wrong_filtered_pool")
    require(_same(row["ranges"], expected["ranges"]) and trace["before"] == seed & 0xffffffff
            and trace["after"] == expected["end"] and trace["cursor"] == 0
            and trace["consumed"] == len(row["ranges"]) and trace["index"] == expected["index"]
            and trace["selected"] == expected["selected"], "wrong_rng")
    writes = []
    if case["option"] is not None:
        step, = [s for s in program["steps"] if s.get("fn") == "WhichChooseOne"]
        require(_same(row["chosen"], case["option"]), "wrong_branch")
        writes.append(dict(fn="WhichChooseOne", source=31, index=step["i"], slot=pool_trials._out(step, 0),
                           written=True, value=case["option"]))
    writes.append(dict(fn=RANDOM, source=31, index=case["pick_pc"], slot=case["pick_slot"],
                       written=True, value=expected["selected"]))
    require(_same(row["writes"], writes), "unverified_choice_write")
    return expected


def _settlement(row, case, chosen, pool, program, helpers):
    name = case["id"]
    hand = case["event"] == "OnPlayedFromHand"
    before = row["before"]
    require([c["id"] for c in before["cards"]] == [1, 31, 41] and before["slots"] == [12, 12]
            and before["left"] == pool["definitions"][name]["cost"] and before["right"] == 0
            and before["cursor"] == 0 and before["seed"] == chosen["seed"] & 0xffffffff
            and before["effects"] == before["restrictions"] == 0, "wrong_initial_scene")
    source = before["cards"][1]
    _template(source, pool)
    origin = "HandLeft" if hand else "BoardHqLeft"
    require(source["name"] == name and source["owner"] == 1 and source["zone"] == origin
            and source["slot"] == int(not hand) and source["cost"] == before["left"]
            and (hand or "Destruction" in source["keywords"]), "wrong_source")
    created, = row["creations"]
    require(created["name"] == chosen["selected"] and created["id"] not in (1, 31, 41)
            and created["slot"] == 0 and created["is_gold"] is False and created["custom_ability"] is None
            and created["pinned_turns"] == 0, "wrong_created_card")
    _template(created, pool)
    follow = dict(name=HAND, source=31,
                  args=[1, chosen["selected"], 31, False, False, False, "", None, 0, None], output=created["id"])
    require(_same(row["followups"], [follow]), "unexpected_followup")
    receipt, = row["spawns"]
    call, = [s for s in program["steps"] if s.get("fn") == HAND]
    implicit(receipt, call, created, helpers)
    expected = deepcopy(before)
    expected["cards"][1]["zone"] = "Discard"
    if hand:
        expected["left"] = 0
    expected["cards"].append(created)
    expected["cards"].sort(key=lambda c: c["id"])
    expected.update(seed=chosen["end"], cursor=len(chosen["ranges"]))
    require(_same(row["moves"], [{"id": 31, "from": origin, "to": "Discard"}])
            and _same(expected, row["after"]), "unexpected_board_delta")


def assess(row, repeated, case, seed, pool, scopes, program, dependencies, helpers):
    """Retain the observations even if the candidate or its dependencies cannot be confirmed."""
    result = {k: row.get(k) for k in ("id", "event", "option", "seed", "steps", "trace_sha256", "entries",
              "triggers", "before", "after", "moves", "can", "played", "creations", "followups", "spawns",
              "ranges", "writes", "waiting", "other")}
    diagnostics = {k: row[k] for k in ("faults", "warnings", "diagnostics", "unresolved", "unsupported", "error")
                   if row.get(k)}
    relevant = {row["id"], *(c["name"] for c in row["creations"])}
    missing = {name: dependencies.get(name, ["unbound_dependency"]) for name in sorted(relevant)
               if dependencies.get(name, ["unbound_dependency"])}
    result.update(accepted=False, grade="red", eligible=False, card_verified=False, experimental=True,
                  issues=[], missing=missing, diagnostics=diagnostics, repeatable=_same(row, repeated),
                  raw_sha256=digest(row), replay_sha256=digest(repeated), read_matched=False,
                  draw_matched=False, settlement_matched=False)
    if missing:
        result["issues"].append("unresolved_dependencies")
    if diagnostics:
        result["issues"].append("incomplete_dispatch")
    try:
        require(result["repeatable"] and row["waiting"] is False, "pending_or_not_repeated")
        read = _path(row, case, program, seed, pool, scopes)
        result.update(read=read, read_matched=True)
        chosen = _draw(row, case, program, seed)
        result.update(draw_matched=True, selected=chosen["selected"], selected_index=chosen["index"],
                      candidate_count=len(case["candidates"]), candidate_sha256=digest(case["candidates"]))
        _settlement(row, case, chosen, pool, program, helpers)
        result["settlement_matched"] = True
        if not result["issues"]:
            result.update(accepted=True, grade="yellow")
    except (TypeError, ValueError, KeyError, IndexError, AttributeError) as exc:
        result["issues"].append(str(exc) if type(exc) is ValueError else "incomplete_evidence")
    return result
