"""Check current instruction addresses, nested calls and experimental return slots."""
from collections import Counter

from ..bytecode import require
from ..damage_contexts.receipts import _slot_sites
from ..outputs import SCALARS, _uses
from ..storage import digest
from ..veteran_contexts.verification import _frames, _slot_signature
from . import bindings, fixtures


WRITES = {
    "ChangeAttack", "ChangeDefense", "ChangeKreditCost", "AddGameplayRestriction", "GiveKreditsBySide",
    "DrawCardsFromDeckBySide", "GiveImmune", "RemoveImmune", "MakeVeteran", "JSON_SetBool", "JSON_SetInt",
    "JSON_Clear", "GiveFury", "RemoveFury", "PlayCardDirectlyFromHand", "GetRandomCard",
    "DrawSpecificCardFromDeckBySide", "DamageCard", "GiveShock", "SpawnCardInHandBySide", "ConvertCard",
    "AddAttackUntilEndOfTurn", "selectTargetFromHand", "MoveCardToTopOfOwnersDeck",
    "PinUnit", "RemovePin", "JSON_AddToIntArray",
}
PURE = {
    "IsSideActive", "IsLocatedOnBoard", "IsLocatedInHand", "IsUnit", "IsOrder", "IsTank", "getHasGameplayTag",
    "Array_Length", "Array_Get", "Array_IsEmpty", "Array_IsNotEmpty", "Array_Clear", "Array_Add",
    "GetCardsOnBoardBySide", "GetAllCardsOnBoard", "GetAllCards", "GetCardsInSupportLineBySide",
    "GetCardFromID", "GetOppositeSide", "GetMaxKreditsBySide", "GetKreditsBySide", "GetLocationCardBySide",
    "getTotalKreditCost", "GetDeckByside", "getAndDecryptKredit", "GetTurnNumber", "getAttackTempBuffAmount",
    "isBuffedByCard", "JSON_GetBool", "JSON_GetInt", "IsVeteran", "IsGotcha", "AddToBattleLog",
    "PersistCustomFields", "IsSameSideUnit", "GetCardsPlayedFromHandLastTurn", "EnumCompareFaction",
    "IsInfantry", "WasLeftMostCardWhenPlayedFromHand", "GetAllUnitsOnBoard", "HasCustomAbilityFromCard",
    "ShowNotification", "GetCardsInHandBySide",
    "WhichChooseOne", "GetTargetedCard", "IsAirUnit",
    "JSON_GetIntArray", "IsPinned", "MoveUnitFromBoardToOwnersHand",
}
PRIVATE = {"_checkAndSetBuff", "EnableDoubleCostAbility", "ApplyTheBuff", "didPlayBritishInfantryLastTurn",
           "checkAndUpdateBuff"}


def _static(line, pg, proofs, helpers):
    fn, slot, pc = line["fn"], line["slot"], line["pc"]
    declaration = helpers["helpers"][fn]
    pins = SCALARS[fn].split()
    param = next(i for i, p in enumerate(pins) if p.startswith("out:"))
    kind = pins[param].split(":")[1]
    require(declaration["signature"] == pins and declaration["output_type"] == kind
            and declaration["output_slot"] == param == line["param"], "unconfirmed_scalar")
    occurrences = Counter(_uses(pg))
    for key in ("local_inputs", "local_outputs"):
        for fields in pg.get(key, {}).values():
            occurrences.update(fields)
    occurrences.update(pg.get("instance_defaults", {}).keys())
    sites = [s for s in proofs if s["slot"] == slot]
    require(len(sites) == occurrences[slot] and all(s["fn"] == fn and s["type"] == kind and s["param"] == param
            and s["arity"] == len(pins) and s["callee"] == declaration["routine"] for s in sites)
            and len({s["index"] for s in sites}) == len(sites) and any(s["index"] == pc for s in sites),
            "unconfirmed_unread_slot")
    writes = [s["i"] for body in [pg["steps"], *pg.get("locals", {}).values()] for s in body if
              s.get("fn") == fn and s["i"] == s["bo"] and s["outs"] == [{"param": param, "slot": slot}]
              and s["args"][param] == dict(var=slot, scope="local")]
    require(sorted(writes) == sorted(s["index"] for s in sites), "unbound_scalar_write")
    return kind


def repair(row, trials, data, helpers):
    name = row["scene"]["name"]
    missing = row["missing"]
    require(not row["evidence"] and row["diagnostics"] == [
        f"[!] {x['fn']} 返回 null，输出槽未写入" for x in missing], "unknown_warning")
    if not missing:
        require(all(digest(t) == digest(row) for t in trials), "ordinary_path_changed")
        return []
    require(len(trials) == 3 and digest(trials[0]) == digest(trials[2]), "missing_return_trials")
    sites = {_slot_signature(m) for m in missing}
    proof = []
    for value, trial in zip((False, True), trials[:2], strict=True):
        require(not trial["diagnostics"] and not trial["missing"], "unresolved_trial")
        new = [o for o in trial["outputs"] if _slot_signature(o) in sites]
        old = [o for o in trial["outputs"] if _slot_signature(o) not in sites]
        patched = dict(trial, outputs=old, evidence=[], missing=missing, diagnostics=row["diagnostics"])
        require(digest(patched) == digest(row), "output_changes_execution")
        for m, event, out in zip(missing, trial["evidence"], new, strict=True):
            fn = m["fn"]
            require(event["fn"] == fn and m["source"] == 31 and _slot_signature(out) == _slot_signature(m),
                    "wrong_missing_output")
            if fn in SCALARS:
                kind = _static(m, data["programs"][name], data["proofs"][name], helpers)
                expected = int(value) if kind == "num" else value
                require(event["original_null"] and event["source"] == 31
                        and digest(event["forced"]) == digest(expected), "wrong_forced_output")
            elif fn == "selectTargetFromHand":
                reply, = row["options"]
                require(helpers["selection_output"] and event["instigator"] == reply["source"] == 31
                        and event["queue_before"] == 0 and event["queue_after"] == 1 and event["original_null"]
                        and type(event["value"]) is int and event["value"] == 0 and m["param"] == 1,
                        "unconfirmed_deferred_result")
                expected = 0
            elif fn in ("JSON_SetBool", "JSON_SetInt"):
                matches = [r for r in row["receipts"] if r["fn"] == fn and
                           row["trace"][r["start"]-1]["pc"] == m["pc"]]
                require(helpers["counter_outputs"] and m["param"] == 3 and event["typed"]
                        and event["written"] and event["target"] == 31 and matches
                        and all(digest(r["inputs"][2]) == digest(event["value"]) for r in matches),
                        "unconfirmed_counter_write")
                expected = True
            elif fn == "JSON_AddToIntArray":
                matches = [r for r in row["receipts"] if r["fn"] == fn]
                require(len(matches) == 1 and row["trace"][matches[0]["start"]-1]["pc"] == m["pc"]
                        and matches[0]["inputs"] == [31, event["key"], 22, None]
                        and helpers["array_outputs"] is True and m["param"] == 3 and event["typed"]
                        and event["written"] and event["target"] == 31 and event["original_null"]
                        and event["returned"] is True and event["before"] == []
                        and event["input"] == event["value"] == [22], "unconfirmed_array_append")
                expected = True
            elif fn == "DamageCard":
                hit, = row["applied"]
                require(helpers["damage"]["routine"] == 51 and helpers["damage"]["result_pc"] == 386
                        and helpers["damage"]["output_slot"] == m["param"] == 6 and event["on_board"]
                        and hit["target"] == event["target"] and hit["before"] == event["before"]
                        and hit["after"] == event["after"] and event["destroyed"] is (hit["after"] <= 0),
                        "unconfirmed_damage_result")
                expected = event["destroyed"]
            else:
                raise ValueError("unsupported_return_"+fn)
            require(digest(out["result"]) == digest(out["value"]) == digest(expected), "missing_slot_readback")
            if not value:
                proof.append(dict(slot=m["slot"], fn=fn, pc=m["pc"], param=m["param"],
                                  basis="unread_dual" if fn in SCALARS else "inferred_helper"))
    return proof


def _targets(row, pg, frames):
    queries = row["target_queries"]
    case = row["scene"]
    if case["stimulus"] != "play_target":
        require(not queries and not frames, "unexpected_target_query")
        return
    order = [32, 1, 41, 32, 1, 41, 32]
    require([q["target"] for q in queries] == order and len(frames) == len(queries)
            and not row["options"], "incomplete_target_check")
    for i, (q, frame) in enumerate(zip(queries, frames, strict=True)):
        target = order[i]
        accepted = target == 32
        out = q["outputs"]
        require(q["source"] == 31 and q["required"] and q["direct"] is (i == 0) and q["pos"] == frame["end"]
                and frame["end"] <= row["setup"] and list(out) == pg["local_outputs"]["CanPlayFromHand"]
                and out["canIt"] is accepted and out["targetedCard"] == target
                and all(type(out[k]) is str for k in ("reason", "reasonParam1", "reasonParam2"))
                and bool(out["reason"]) is not accepted, "wrong_target_check")
        reads = [r for r in row["receipts"] if frame["start"] < r["start"] <= frame["end"]]
        require([r["fn"] for r in reads] == ["WhichChooseOne", "GetTargetedCard", "IsAirUnit"]
                and type(reads[0]["result"]) is int and reads[0]["result"] == case["choice"]
                and reads[1]["inputs"] == [31, None, None] and reads[1]["result"] == [True, target]
                and reads[2]["subject"] == target and reads[2]["result"] is accepted, "target_gate_mismatch")
    choices = [r for r in row["receipts"] if r["fn"] == "WhichChooseOne"]
    require(len(choices) == 8 and choices[-1]["result"] == case["choice"]
            and choices[-1]["start"] > frames[-1]["end"], "different_choice_played")
    prep = [r for r in row["receipts"] if r["fn"] in WRITES and r["start"] <= row["setup"]]
    if case["choice"] == 1:
        require([r["fn"] for r in prep] == ["GiveImmune", "JSON_SetInt"]
                and prep[1]["inputs"][2] == 32, "missing_temporary_immunity")
    else:
        require(case["choice"] == 0 and [r["fn"] for r in prep] == ["ChangeAttack", "ChangeDefense"]
                and all(r["inputs"][0] == 32 for r in prep), "missing_alternative_buff")


def _nested(row, pg):
    calls = row["private_calls"]
    local = [f for f in row["output_frames"] if f["local"]]
    _targets(row, pg, [f for f in local if f["body"] == "CanPlayFromHand"])
    frames = [f for f in local if f["body"] != "CanPlayFromHand"]
    require(row["state_issues"] == dict(Counter(f"<local-ran:{c['fn']}>" for c in calls))
            and len(frames) == len(calls), "unresolved_call")
    for call, frame in zip(calls, frames, strict=True):
        name = call["fn"]
        marker = row["trace"][frame["start"]-1]
        require(name in PRIVATE and name == marker["fn"] == frame["body"] and call["source"] == 31
                and call["pc"] == marker["pc"] and call["pos"] == frame["end"]
                and list(call["inputs"]) == pg["local_inputs"][name]
                and list(call["outputs"]) == pg["local_outputs"][name]
                and all(v is not None for v in (*call["inputs"].values(), *call["outputs"].values())),
                "unconfirmed_private_call")
        slots = [o for o in row["outputs"] if o["fn"] == name and o["pc"] == call["pc"]]
        for value in call["outputs"].values():
            require(any(digest(o["value"]) == digest(value) for o in slots), "unread_private_return")


def inspect(row, scene, data, *, legacy=False):
    require(row["scene"] == scene and row["acted"] and not any(row[k] for k in (
        "error", "waiting", "stop_further_actions", "faults", "unimplemented_calls", "unsupported_ops",
        "variant_fallbacks", "requested", "truncated")), "incomplete_engine")
    programs = data["unbound"] if legacy else data["staged"]
    pg = programs[scene["name"]]
    _frames(row, programs)
    require(all(f["source"] == 31 and f["name"] == scene["name"] for f in row["output_frames"]),
            "foreign_or_unbound_program")
    _slot_sites(row, pg)
    _nested(row, pg)
    calls = Counter(r.split("(", 1)[0] for r in row["calls"])
    seen = Counter(r["fn"] for r in row["receipts"]+row["private_calls"])
    require(not (calls-seen), "untracked_vm_call")
    for frame in row["output_frames"]:
        if frame["body"].startswith("OnOther") or frame["body"] in (
                *fixtures.EVENTS, "OnBeforeStartOfTurn", "OnBeforeOtherCardPlayedFromHand"):
            require(frame["body"] in data["tags"][scene["name"]], "unknown_trigger")
    for record in row["receipts"]:
        name = record["fn"]
        require(name in PURE | WRITES and record["source"] == 31, "unbound_call_"+name)
        require(not record["consumed"] or name == "GetRandomCard", "unexpected_random_call")
        if name == "MoveUnitFromBoardToOwnersHand":
            require(scene["stimulus"] == "return" and record["inputs"] == [22, 31] and record["start"] == 0
                    and record["end"] == row["setup"] and row["trace"][0] == dict(
                        kind="event", source=31, target=22, name="OnOtherCardLeaveBoardOrOwner", args=[22, 0, 3])
                    and row["moved"] == [dict(pos=record["end"], id=22, to=5-scene["owner"], slot=0,
                        reason="BoardToHand", **{"from": 7-scene["owner"]})], "unconfirmed_return_to_hand")
        elif name != "ConvertCard":
            require(0 < record["start"] <= record["end"] <= len(row["trace"]), "unbound_dispatch")
            marker = row["trace"][record["start"]-1]
            require(marker["source"] == 31, "unbound_dispatch")
            if not marker["fn"] and name.startswith("Array_"):
                frame = min((f for f in row["output_frames"] if f["start"] < record["start"] <= f["end"]),
                            key=lambda f: f["end"]-f["start"])
                body = pg["locals"][frame["body"]] if frame["local"] else pg["steps"]
                require(any(s["i"] == marker["pc"] and s.get("src", {}).get("call") == name for s in body),
                        "unbound_array_call")
                continue
            require(marker["fn"] == name, "unbound_dispatch")
    for out in row["outputs"]:
        require(out["result"] is not None and digest(out["result"]) == digest(out["value"]),
                "unconfirmed_output")
    for v in row["variables"]:
        marker = row["trace"][v["pos"]-1]
        require(v["source"] == 31 and marker["pc"] == v["pc"] and digest(v["result"]) == digest(v["value"])
                and any(s["op"] == "set" and s["i"] == v["pc"] and s.get("dst") == v["slot"]
                        and s.get("dst_scope") == "instance" for b in (pg["steps"], *pg.get("locals", {}).values())
                        for s in b), "invalid_member_assignment")


def window(row, case, data):
    event = case["event"]
    require(len(row["windows"]) == 1, "unresolved_window_count")
    w, = row["windows"]
    start, end = w["start"], w["end"]
    owner = case["owner"]
    closing = owner if case["ending"] == 1 else 3-owner
    turn = 7+case["warmup"]
    require(0 <= row["setup"] < start <= end <= len(row["trace"])
            and row["trace"][start-1] == dict(kind="event", source=31, target=None,
                name=event, args=[turn] if event == fixtures.END else []), "wrong_turn_signal")
    require(row["before"]["turn"] == turn and row["before"]["active"] == closing
            and row["after"]["turn"] == turn+1 and row["after"]["active"] == 3-closing
            and not row["after"]["is_finished"], "wrong_turn_progression")
    actions = [(e["name"], e["actor"], e["turn"]) for e in row["history"][row["actions"]:]
               if e["name"] in ("XActionStartOfTurn", "XActionEndOfTurn")]
    require(actions == [("XActionEndOfTurn", closing, turn), ("XActionStartOfTurn", 3-closing, turn+1)],
            "wrong_scheduler_history")
    frames = [f for f in row["output_frames"] if f["body"] == event and f["start"] >= row["setup"]]
    if case["enabled"]:
        require(len(frames) == 1, "unresolved_entry_count")
        frame, = frames
        require(frame["start"] == start and frame["end"] == end and frame["subject"] is None
                and row["trace"][start]["pc"] == data["staged"][case["name"]]["entrypoints"][event],
                "wrong_turn_entry")
    else:
        require(start == end and not frames and digest(w["before"]) == digest(w["after"]),
                "control_not_withheld")
    return w
