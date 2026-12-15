"""Check a positive offer, its rejected peer, and every returned physical card ID."""
from collections import Counter

from .. import selection, validation
from ..bytecode import require
from ..predicate_trials import audit
from ..storage import digest


def _trace(t):
    return {k: t[k] for k in ("before", "after", "name", "label", "seed", "atStart", "atEnd", "checkedInputs",
            "standaloneGuard", "guardCalls", "calls", "events", "steps", "played", "canPlay", "choicePending",
            "target", "answerEntries", "skipped", "entryReached", "entry", "lastHandTarget", "selectionEvents",
            "answerIndex", "selected", "offers", "replies", "counterOnly", "extraChange", "continuationPending")}


def _offers(t, ids, hand_index, name, entry, skipped):
    # Do not credit the common selection API's immediate zero as the chosen id.
    require(t["played"] and t["canPlay"] and not t["choicePending"] and not t["continuationPending"]
            and t["entryReached"] and t["waitForHandTarget"] and t["callbackExpected"]
            and t["answerEntries"] == 1 and t["skipped"] == int(skipped) and t["choiceIndex"] is None
            and t["answerIndex"] == hand_index and len(t["selectionEvents"]) == len(t["replies"]) == 1
            and t["calls"].count(f"selectTargetFromHand({name}#31)") == 1, "missing_reply")
    answer, evt = t["replies"][0], t["selectionEvents"][0]
    offered = t["offers"]
    require([a["id"] for a in offered] == ids and answer["sourceId"] == 31 and answer["kind"] == "hand"
            and answer["offers"] == offered and answer["index"] == hand_index
            and len(set(ids)) == len(ids) and hand_index < len(ids), "offer_order")
    inputs = {p["cardId"]: p for p in t["checkedInputs"] if p["location"] == 3}
    for j, opt in enumerate(offered):
        entry_id = ids[j]
        require(entry_id in inputs and opt["name"] == inputs[entry_id]["name"] and opt["index"] == j
                and opt["cost"] == inputs[entry_id]["totalKreditCost"] and opt["location"] == 3 and opt["owner"] == 1,
                "offer_location")
    selected = offered[hand_index]
    require(selected == t["selected"] == answer["selected"] and selected["name"] == evt["name"]
            and evt["instigator"] == 31 and t["lastHandTarget"] == selected["id"] == evt["chosenId"] == evt["subjectId"]
            and evt["entry"] == entry and evt["entryReached"] == (not skipped)
            and (not evt["steps"] if skipped else entry in evt["steps"]) and evt["changed"] == (not skipped),
            "reply_identity_or_effect")
    if skipped:
        require(t["choiceIssue"] == "callback_mismatch" and not t["choiceVerified"], "unexpected_control")
    else:
        require(not t["choiceIssue"] and t["choiceVerified"], "choice_incomplete")


def _delta(active, idle):
    require(all(active[k] == idle[k] for k in ("before", "atStart", "checkedInputs", "standaloneGuard",
                "guardCalls", "name", "label", "seed", "entry", "answerIndex", "selected", "offers", "replies", "target")),
            "unequal_prefix")
    b = idle["before"]
    require(idle["after"]["kredits"] == b["kredits"] - b["cost"] and 31 not in idle["after"]["hands"][0]
            and idle["after"]["zone"] in ("support", "discard") and not idle["extraChange"], "control_payment")
    on, off = ({p["id"]: p for p in arm["atEnd"]} for arm in (active, idle))
    require(on.keys() == off.keys() and len(on) == len(active["atEnd"]) == len(idle["atEnd"]), "unexpected_creation")
    changed = [key for key in sorted(on) if on[key] != off[key]]
    fields = sorted(k for k in active["after"] if k != "flags" and active["after"][k] != idle["after"][k])
    chosen = active["selected"]["id"]
    field_only = not (changed or fields)
    if field_only:
        require(active["counterOnly"] and idle["after"]["flags"].get(str(chosen)) !=
                active["after"]["flags"].get(str(chosen)) and any(
                    s["fn"] in validation.COUNTERS and s.get("written") and s.get("target") == chosen
                    for s in active["evidence"]), "no_selected_field_write")
    else:
        require(chosen in changed and not active["counterOnly"], "no_selected_change")
    return dict(ids=changed, fields=fields, counterOnly=field_only, paid=b["cost"])


def confirm(plan, row, scene, index, arms, helpers, sites):
    name = row["id"]
    raw, again, low, high, replay = arms
    require(digest(raw) == digest(again) and digest(low) == digest(replay), "non_repeatable")
    entry = row["entries"]["OnHandTargetSelected"]
    offers = scene["offered"]
    program = plan["programs"][name]
    for pair in arms:
        require(len(pair) == 2 and all(len(paths) == len(offers) for paths in pair), "reply_count")
        for side, paths in enumerate(pair):
            t = paths[index]
            audit.inputs(t, scene, row, plan["definitions"], plan["seed"])
            require(not validation.receiver_hits(program, t) and _trace(t) == _trace(raw[side][index])
                    and not t.get("error") and not t["truncated"] and not t["faults"]
                    and not t["dependencies"] and not t["requestedSpawns"] and not t["unsupportedOps"]
                    and not validation.unresolved_dependencies(t), "changed_or_incomplete_reply")
            guard = "CanPlayFromHand" in program.get("locals", {}) and not t["targetRequired"]
            require(t["standaloneGuard"] is (True if guard else None) and t["target"] == scene["preferred"],
                    "missing_board_guard")
            _offers(t, offers, index, name, entry, side == 1)
    base, control = raw[0][index], raw[1][index]
    require(validation.unknowns(control) == ["selectTargetFromHand"], "unconfirmed_control_return")
    variants = [x[0][index] for x in (low, high, replay)]
    require(selection.accept(base, variants, dict(refs=[], binary=False), helpers, sites), "unverified_replies")
    for pair in (low, high, replay):
        for t in (arm[index] for arm in pair):
            require(not validation.unknowns(t) and not t["warnings"] and not t["unimplemented"]
                    and selection._queued(t, 1) and
                    [x["target"] for x in t["evidence"] if x["fn"] == "selectTargetFromHand"] == [offers[index]],
                    "unverified_queue")
    active, idle = low[0][index], low[1][index]
    delta = _delta(active, idle)
    selected = offers[index]
    result = {k: active[k] for k in ("name", "seed", "entry", "target", "label", "before", "after",
                "calls", "guardCalls", "events", "steps", "standaloneGuard", "lastHandTarget", "selectionEvents",
                "answerIndex", "selected", "offers", "checkedInputs", "counterOnly", "evidence")}
    result.update(accepted=True, repeatable=True, grade="yellow", eligible=False, delta=delta, missing=[],
                  hand_id=selected, expected_ids=offers, label=scene["label"], scene=scene, raw_missing=audit.missing(base),
                  digests=[digest([p[0][index], p[1][index]]) for p in arms],
                  affected=[p for p in active["atEnd"] if p["id"] in delta["ids"]],
                  control=dict(skipped=idle["skipped"], after=idle["after"], answer=idle["lastHandTarget"],
                               affected=[p for p in idle["atEnd"] if p["id"] in delta["ids"]]),
                  name_check=active.get("name_check"))
    return result


def empty_case(plan, row, scene, runs):
    require(not scene["offered"] and digest(runs[0]) == digest(runs[1]) and digest(runs[2]) == digest(runs[-1]),
            "empty_unstable")
    for pair in runs:
        for arm in pair:
            require(len(arm) == 1, "empty_replies")
            path = arm[0]
            audit.inputs(path, scene, row, plan["definitions"], plan["seed"])
            require(not path["offers"] and not path["selected"] and not path["choicePending"], "unexpected_offer")
            if path["standaloneGuard"] is False:
                require(path["status"] == "predicate_rejected" and path["before"] == path["after"]
                        and path["atStart"] == path["atEnd"] and not path["played"] and not path["answerEntries"]
                        and not path["replies"] and not path["warnings"] and not validation.unknowns(path),
                        "negative_guard_changed")
            else:
                require(path["lastHandTarget"] == 0 and path["answerEntries"] == 1 and
                        path["selectionEvents"][0]["chosenId"] == 0, "unexpected_empty_id")
    # An unguarded, empty picker reporting zero may still execute arbitrary
    # callbacks. Never classify it as a legal play or an effect witness.
    return "guard_rejected" if runs[0][0][0]["standaloneGuard"] is False else "zero_ignored"


def summary(groups):
    samples = [s for g in groups.values() for s in g["samples"]]
    ok = [s for s in samples if s["accepted"]]
    return dict(tested=len(groups), attempts=len(samples), accepted=len(ok),
                cards=sum(g["accepted"] for g in groups.values()),
                empty=dict(Counter(g["empty"] for g in groups.values())),
                twins=sum(len(s["expected_ids"]) > 1 for s in ok),
                fields=sum(s["counterOnly"] for s in ok),
                issues=dict(Counter(s["issue"] for s in samples if not s["accepted"])))
