"""Require typed outputs and independent, replayed counterfactuals for each conversion."""
from copy import deepcopy

from ..bytecode import require
from ..storage import digest
from ..veteran_contexts.verification import _frames, _unit
from . import fixtures, settlement
from .declarations import CONVERT, ERRORS, TAG


KNOWN = {
    "IsLocatedOnBoard", CONVERT, "GetTargetedCard", "IsUnit", "getAndDecryptKredit", "GetAllUnitsOnBoard",
    "GetOppositeSide", "Array_Get", "selectCardToDraw", "GetCardsInHandBySide", "GetCardFromID", "SetCardSeen",
    "IsSameSideUnit", "MakeCardRetreat", "IsSideActive", "GetRandomCard", "Array_Clear", "GetAdjacentCards",
    "DrawCardsFromDeckBySide", "IsDamaged", "IsAirUnit", "TriggerDestruction", "GetDeckByside",
    "RandomIntFromRangeWithStream", TAG, "CustomAbilityAdd", "Array_Resize",
}


def _record(row):
    return {k: row.get(k) for k in ("error", "acted", "offered", "legal", "focus", "reason", "actions",
            "waiting", "faults", "state_issues", "unimplemented_calls", "unsupported_ops", "truncated",
            "diagnostics", "missing", "variant_fallbacks", "programs_executed", "setup")}


def _check(row, scene, programs):
    require(row["scene"] == scene and not any(row[k] for k in ("error", "waiting", "faults", "state_issues",
            "unimplemented_calls", "unsupported_ops", "truncated", "variant_fallbacks")), "incomplete_kernel")
    require(all(item.split("(", 1)[0] in KNOWN for item in row["calls"]), "unexpected_call")
    require(row["diagnostics"] == [f"[!] {x['fn']} 返回 null，输出槽未写入" for x in row["missing"]],
            "unexplained_diagnostic")
    _frames(row, programs)
    require(all(f["name"] == scene["name"] and f["source"] == 31 and f["body"] in {
            "CanPlayFromHand", "GetChooseSpawnCards", "OnPlayedFromHand", "OnCardReset",
            fixtures.EVENTS[scene["mode"]]} for f in row["output_frames"]), "unbound_callback")
    require(all(x["source"] == 31 and x["result"] is not None and digest(x["result"]) == digest(x["value"])
                for x in row["outputs"]), "slot_readback_mismatch")


def _receipt(row, pins):
    call, = row["dispatch"]
    trace = row["trace"]
    step = trace[call["start"]-1]
    require(call["fn"] == CONVERT and step["kind"] == "step" and step["fn"] == CONVERT
            and step["source"] == 31 and row["setup"] < call["start"] <= call["end"] <= len(trace),
            "unbound_conversion")
    event = fixtures.EVENTS[row["scene"]["mode"]]
    frame, = [frame for frame in row["output_frames"] if frame["body"] == event]
    require(not frame["local"] and frame["start"] < call["start"] <= call["end"] < frame["end"],
            "wrong_event_window")
    slot = pins[step["pc"]]
    output, = [x for x in row["outputs"] if x["fn"] == CONVERT]
    require(slot["fn"] == CONVERT and slot["kind"] == "list" and slot["param"] == 5
            and all(slot[k] == output[k] for k in ("slot", "pc", "fn", "param"))
            and output["value"] == call["result"], "wrong_conversion_slot")
    return dict(event=event, pc=step["pc"], subject=frame["subject"], output=output,
                start=call["start"], end=call["end"])


def _tag(row, modes, pins, ids, programs):
    warnings = row["missing"]
    require(len(warnings) == len(ids) and len(modes) == 3
            and digest(modes[0]) == digest(modes[2]), "tag_repetition")
    for missing in warnings:
        slot = pins[missing["pc"]]
        require(slot["fn"] == TAG and slot["kind"] == "num" and slot["references"] == 1
                and missing == dict(fn=TAG, source=31, pc=slot["pc"], param=3, slot=slot["slot"]),
                "tag_slot_not_private")
    for value, trial in enumerate(modes[:2]):
        _check(trial, row["scene"], programs)
        expected = [dict(fn=TAG, cause=31, source=31, target=uid, value=value, original_null=True) for uid in ids]
        require(digest(trial["forced"]) == digest(expected) and not trial["missing"]
                and not trial["diagnostics"], "missing_tag_intervention")
        ordinary = [x for x in trial["outputs"] if x["fn"] != TAG]
        changed = [x for x in trial["outputs"] if x["fn"] == TAG]
        require(digest(changed) == digest([dict(w, result=value, value=value) for w in warnings]),
                "forced_output_not_written")
        # Reinsert the baseline diagnostics only for comparison. Keep both originals intact.
        comparable = dict(trial, forced=[], missing=warnings, diagnostics=row["diagnostics"], outputs=ordinary)
        require(digest(row) == digest(comparable), "effect_depends_on_scalar")
    return dict(status="unread_dual_intervention", values=[0, 1, 0], original_null=True,
                verified_value=False, count=len(ids))


def _no_effect(row, idle, scene, legal, profiles, program):
    if scene["mode"] == "target" and not legal:
        for record in (row, idle):
            require(not record["acted"] and record["before"] == record["after"] and not record["moved"]
                    and not record["actions"] and all(f["body"] == "CanPlayFromHand" for f in record["output_frames"])
                    and record["setup"] == len(record["trace"]), "illegal_target_mutated_board")
    elif scene["mode"] == "observe" and scene["zone"] == "opposing":
        for record in (row, idle):
            board, moves = deepcopy(record["before"]), []
            settlement.before_call(record, board, profiles, program, moves)
            require(record["acted"] and record["after"] == board and record["moved"] == moves,
                    "opponent_play_not_controlled")
        require(any(f["body"] == fixtures.EVENTS["observe"] for f in row["output_frames"])
                and not idle["output_frames"], "opponent_event_not_isolated")
    else:
        return False
    require(all(not v[k] for v in (row, idle) for k in ("dispatch", "created", "missing", "forced", "choices")),
            "negative_conversion")
    return True


def _counterfactual(row, idle, pins, outcome, program):
    scene = row["scene"]
    mode = scene["mode"]
    require(idle["acted"] and not idle["forced"] and idle["choices"] == row["choices"], "inactive_action")
    if mode == "observe":
        require(not idle["dispatch"] and not idle["created"] and not idle["missing"] and not idle["output_frames"]
                and idle["after"] == row["dispatch"][0]["before"] and idle["moved"] == row["moved"][:1],
                "observer_not_isolated")
        return "source_registration_withheld"
    _receipt(idle, pins)
    live, control = row["dispatch"][0], idle["dispatch"][0]
    require(control["values"] == live["values"] and live["before"] == control["before"] == control["after"]
            and control["source"] == live["source"] and not control["result"] and control["output_ids"]
            and idle["trace"][:control["start"]] == row["trace"][:live["start"]]
            and idle["created"] == (row["created"][:1] if mode == "choose" else []), "template_not_isolated")
    # Removing the only template deliberately makes an Array_Get at index zero invalid.
    # It is a failed lookup in a negative arm, never evidence of a working effect.
    if idle["missing"]:
        expected = [dict(fn=s["fn"], source=31, pc=s["i"], **s["outs"][0]) for s in program["steps"]
                    if s.get("fn") in {"Array_Get", "GetCardFromID"}]
        require([w["fn"] for w in idle["missing"]] == ["Array_Get", "GetCardFromID"]
                and idle["missing"] == expected and all(w["pc"] > row["trace"][live["start"]-1]["pc"]
                                                        for w in expected)
                and settlement._related(row, "MakeCardRetreat")
                and [e["fn"] for e in idle["related"]] == ["GetCardFromID", "MakeCardRetreat"]
                and idle["related"][-1]["values"] == [[None], 31] and len(outcome["selected"]) == 1
                and idle["after"] == control["after"], "unexpected_negative_warning")
    state = deepcopy(control["after"])
    if mode == "choose":
        _unit(state, outcome["selected"][0])["card_seen"] = True
    elif mode == "end":
        state.update(active=3-state["active"], turn=8)
        settlement._draw(idle, state, state["active"], 1)
    elif settlement._related(row, "DrawCardsFromDeckBySide"):
        settlement._draw(idle, state, scene["owner"], 2)
    require(idle["after"] == state and idle["moved"] == [m for m in row["moved"]
            if m["reason"] not in {"Convert", "Retreat", "BoardToHand"}], "unexpected_control_settlement")
    return "template_withheld"


def assess(scene, active, withheld, muted, interventions, prepared, seed):
    groups = dict(active=active, withheld=withheld, muted=muted, perturb=interventions)
    experiment = {k: [digest(x) for x in group] for k, group in groups.items()}
    output = dict(scene=scene, accepted=False, checked=False, ok=False, eligible=False, effect_verified=False,
                  grade="red", experiment=experiment, negative_verified=False, transition_observed=False,
                  output_verified=False, issues=[], target={}, settlement={})
    try:
        name, dest = scene["name"], scene["witness"]
        pins = prepared["bindings"][name]
        programs = prepared["programs"]
        profiles = {entry["id"]: entry for entry in prepared["definitions"]}
        row, idle = active[0], withheld[0]
        output.update(baseline=_record(row), control=_record(idle), transition_observed=any(
            d.get("result") for d in row.get("dispatch", [])))
        for key in ("active", "withheld", "muted"):
            require(len(experiment[key]) == 2 and len(set(experiment[key])) == 1, "repeat_changed")
        require(scene["enabled"] is True and scene["muted"] is False and scene["owner"] in (1, 2)
                and (prepared["targets"][name] == dest or (prepared["targets"][name] is None
                     and dest in prepared["options"] and scene["mode"] == "observe")), "wrong_template")
        require(muted[0]["scene"] == dict(scene, muted=True)
                and digest(dict(muted[0], scene=scene)) == digest(row), "registration_consumed")
        _check(row, scene, programs)
        _check(idle, dict(scene, enabled=False), programs)
        settlement.initial(row, profiles, prepared["options"], seed)
        require(row["before"] == idle["before"] and row["legal"] == idle["legal"] and not row["forced"]
                and row["focus"] == idle["focus"] and row["offered"] == idle["offered"], "setup_changed")
        program = programs[name]
        legal = scene["mode"] != "target" or fixtures.legal(row, program, profiles)
        if _no_effect(row, idle, scene, legal, profiles, program):
            output["negative_verified"] = True
            return output
        require(row["acted"] and (scene["mode"] in ("combat", "return", "end") or row["offered"]),
                "action_not_executed")
        receipt = _receipt(row, pins)
        require(receipt["subject"] == {"combat": 42, "observe": 32, "return": 31,
                "choose": row["created"][0]["unit"]["id"]}.get(scene["mode"]), "wrong_callback_subject")
        outcome = settlement.verify(row, profiles, program)
        contrast = _counterfactual(row, idle, pins, outcome, program)
        if scene["mode"] == "deck":
            experiment["scalar"] = _tag(row, interventions, pins, outcome["created"], programs)
        else:
            require(not row["missing"] and not interventions, "unexpected_warning")
        experiment.update(contrast=contrast, matched=True, target_registrations=prepared["observers"][dest],
                          registration_inferred=True, muted_equivalent=True, return_trigger=scene["mode"]=="return",
                          current_overrides=prepared["profiles"][name]["differing_fields"])
        output.update(checked=True, target=receipt, settlement=outcome)
    except ERRORS as exc:
        output["issues"].append(str(exc) or "missing_evidence")
    return output
