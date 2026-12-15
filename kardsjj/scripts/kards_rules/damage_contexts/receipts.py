"""Authenticate callback assignments, return dictionaries and each native consumption stage."""
from collections import Counter

from .. import display_evidence as display
from ..bytecode import require
from ..outputs import SCALARS, _uses
from ..storage import digest
from ..veteran_contexts.verification import _frames, _slot_signature
from . import fixtures as fx


WRITERS = {"ChangeDefense", "ChangeKreditCost"}
NESTED = "_onCardDefenseChanged"
REDUCE = "GetReducedDamage"
HQ_COUNTER = "GetHQ_DamagedAmountThisTurnBySide"
REPAIRS = WRITERS | {"JSON_SetInt", "DamageCard", display.NAME}
KNOWN = {
    "getTotalDefense", "GetOppositeSide", "SpawnCardInDeckBySide", "IsUnit", "GetTurnNumber",
    "AddToBattleLog", "IsOrder", "JSON_GetInt", "JSON_SetInt", "PersistCustomFields", "IsLocatedOnBoard",
    "getHasAmbush", "CustomAbilityAdd", "HasCustomAbility", "IsTank", "IsAirUnit", "IsInfantry",
    "getTotalHeavyArmor", "GetMaxKreditsBySide", "getHasBlitz", "IsLocatedInHand", "IsLocation",
    "getAndDecryptKredit", "ChangeKreditCost", "GetLocationCardBySide", "ChangeDefense",
    "GetDefenseBuffFromAdjacentUnits", "GetAdjacentCards", "Array_Get", "DiscardRandomCardFromHand",
    "DamageCard", "DestroyCard", "SpawnCardInHandBySide", "getTotalAttack", "IsGroundUnit", "IsSideActive",
    "getTotalKreditCost", "IsVeteran", "IsTopDeckNavy", NESTED, display.NAME, REDUCE, HQ_COUNTER,
}


def _unknown_slot(line, pg, proofs, helpers):
    """A slot name may be reused by unrelated local frames. Verify all of them."""
    fn, slot, pc = line["fn"], line["slot"], line["pc"]
    sig = helpers["helpers"][fn]
    if fn == display.NAME:
        label = helpers["display_output"]
        require(label["body_sha256"] == display.BODY and label["display_only"] and label["assumed_false"]
                and label["writes_result"] is False and label["routine"] == sig["routine"] == 10
                and sig["structural_unassigned_return"] and not sig["write_pcs"], "unconfirmed_label")
        signature, kind, param = display.SIGNATURE, "num", 3
    else:
        signature, kind, param = SCALARS[fn], "bool", 5
    require(sig["signature"] == signature.split() and sig["output_type"] == kind
            and sig["output_slot"] == line["param"] == param, "unconfirmed_output_signature")
    uses = Counter(_uses(pg))
    for key in ("local_inputs", "local_outputs"):
        for fields in pg.get(key, {}).values():
            uses.update(fields)
    uses.update(pg.get("instance_defaults", {}).keys())
    sites = [p for p in proofs if p["slot"] == slot]
    require(len(sites) == uses[slot] and all(p["fn"] == fn and p["type"] == kind and p["arity"] == param+1
            and p["param"] == param and p["callee"] == sig["routine"] for p in sites)
            and len({p["index"] for p in sites}) == len(sites) and any(p["index"] == pc for p in sites),
            "unproved_scalar_or_alias")
    writes = [step for body in (pg["steps"], *pg.get("locals", {}).values()) for step in body
              if step.get("fn") == fn and step.get("outs") == [{"slot": slot, "param": param}]
              and step["args"][param] == {"var": slot, "scope": "local"} and step["i"] == step["bo"]]
    require(sorted(s["i"] for s in writes) == sorted(p["index"] for p in sites), "unbound_scalar")


def interventions(row, trials, data, helpers):
    warnings = row["missing"]
    require(not row["evidence"] and row["diagnostics"] == [
        f"[!] {m['fn']} 返回 null，输出槽未写入" for m in warnings], "unexplained_warning")
    if not warnings:
        require(all(digest(t) == digest(row) for t in trials), "repair_changed_ordinary_execution")
        return []
    require(set(w["fn"] for w in warnings) <= REPAIRS and len(trials) == 3
            and digest(trials[0]) == digest(trials[2]), "unproved_return")
    name = row["scene"]["name"]
    for line in warnings:
        fn = line["fn"]
        require(line["source"] == 31 and any(s.get("fn") == fn and s.get("pc") == line["pc"]
                and s.get("source") == 31 for s in row["trace"]), "unbound_warning")
        if fn in WRITERS or fn == display.NAME:
            _unknown_slot(line, data["programs"][name], data["proofs"][name], helpers)
        elif fn == "DamageCard":
            require(helpers["damage"]["routine"] == 51 and helpers["damage"]["result_pc"] == 386
                    and helpers["damage"]["output_slot"] == line["param"] == 6, "unbound_damage_return")
        else:
            require(helpers["counter_outputs"] is True and line["param"] == 3, "unbound_json_output")
    missing = {_slot_signature(w) for w in warnings}
    for value, trial in zip((False, True), trials[:2], strict=True):
        require(not trial["missing"] and not trial["diagnostics"], "perturbation_warning")
        ordinary = [o for o in trial["outputs"] if _slot_signature(o) not in missing]
        added = [o for o in trial["outputs"] if _slot_signature(o) in missing]
        comparable = dict(trial, outputs=ordinary, diagnostics=row["diagnostics"], missing=warnings, evidence=[])
        require(digest(comparable) == digest(row), "result_depends_on_repair")
        for line, change, result in zip(warnings, trial["evidence"], added, strict=True):
            fn = line["fn"]
            require(fn == change["fn"] and _slot_signature(result) == _slot_signature(line), "wrong_output_site")
            if fn in WRITERS:
                require(change["original_null"] and change["forced"] is value and change["source"] == 31,
                        "wrong_perturbation")
                expected = value
            elif fn == display.NAME:
                entry = dict(change, originalNull=change["original_null"])
                require(display.verify(dict(evidence=[entry]), 1, value)
                        and change["style"] == 0 and change["input"] == str(row["applied"][0]["amount"])
                        and len(added) == 2 and added[0]["fn"] == "JSON_SetInt", "unconfirmed_display")
                expected = int(value)
            elif fn == "DamageCard":
                target, = [hit for hit in row["applied"] if hit["target"] == change["target"]]
                require(change["on_board"] and change["before"] == target["before"]
                        and change["after"] == target["after"] and change["destroyed"] is (change["after"] <= 0),
                        "unconfirmed_damage_return")
                expected = change["destroyed"]
            else:
                write, = [m for m in row["mutations"] if m["fn"] == fn]
                require(change["typed"] and change["written"] and change["target"] == 31
                        and change["value"] == write["values"][2], "unconfirmed_json_write")
                expected = True
            require(all(type(result[k]) is type(expected) and result[k] == expected
                        for k in ("result", "value")), "slot_not_written")
    return [dict(fn=line["fn"], pc=line["pc"], param=line["param"], slot=line["slot"],
                 basis="unread_display" if line["fn"] == display.NAME else
                 "unread_dual" if line["fn"] in WRITERS else "inferred_helper") for line in warnings]


def _adjacent(row, pg):
    fn = "GetDefenseBuffFromAdjacentUnits"
    calls = row["private_calls"]
    local = {fn, NESTED, REDUCE}
    frames = [f for f in row["output_frames"] if f["body"] in local]
    names = [c["fn"] for c in calls]
    require(names == [f["body"] for f in frames] == [n for c in row["calls"]
            if (n := c.partition("(")[0]) in local] and
            row["state_issues"] == dict(Counter(f"<local-ran:{n}>" for n in names)),
            "unconfirmed_private_call")
    for frame, entry in zip(frames, calls, strict=True):
        marker = row["trace"][frame["start"]-1]
        require(entry["source"] == marker["source"] == 31 and entry["pc"] == marker["pc"]
                and entry["pos"] == frame["end"] and marker["fn"] == entry["fn"]
                and frame["local"] and list(entry["inputs"]) == pg["local_inputs"][entry["fn"]]
                and list(entry["outputs"]) == pg["local_outputs"][entry["fn"]], "unbound_private_call")
        if entry["fn"] == NESTED:
            require(entry["inputs"] == {"_cardChanged": row["target"]} and not entry["outputs"],
                    "wrong_local_subject")
        elif entry["fn"] == fn:
            require(not entry["inputs"] and entry["outputs"] == {"amount": 2*row["scene"]["adjacent"]},
                    "wrong_local_adjacency")
        else:
            require(entry["inputs"].keys() == {"Damage"} and entry["outputs"].keys() == {"DamageReduction"}
                    and type(entry["outputs"]["DamageReduction"]) is int, "unknown_reduction_signature")
    if REDUCE in names:
        nested = [h for h in row["related"] if h["fn"] == fx.ADD]
        slots = [o for o in row["outputs"] if o["fn"] == REDUCE]
        require(len(calls) == len(nested) == len(slots) == 2 and row["target"] == 1, "missing_damage_rerun")
        for child, parent, slot in zip(calls, nested, slots, strict=True):
            require(slot["pc"] == child["pc"] and slot["param"] == 1 and child["pos"] < parent["pos"]
                    and child["inputs"]["Damage"] == parent["inputs"]["damage"]
                    and child["outputs"]["DamageReduction"] == slot["value"] == parent["outputs"]["damageToAdd"]
                    and parent["outputs"]["reRunAtEnd"] is True, "unconfirmed_damage_rerun")
        queries = [o for o in row["outputs"] if o["fn"] == HQ_COUNTER]
        require(len(queries) >= len(calls) and all(o["value"] == 0 for o in queries), "unknown_hq_damage_history")
        return
    nested = [f for f in row["output_frames"] if f["body"] == NESTED]
    if nested:
        require(pg["local_inputs"][NESTED] == ["_cardChanged"] and pg["local_outputs"][NESTED] == []
                and row["state_issues"] == {f"<local-ran:{NESTED}>": len(nested)}
                and len(nested) == sum(c.partition("(")[0] == NESTED for c in row["calls"]),
                "unconfirmed_defense_listener")
        for frame in nested:
            caller = row["trace"][frame["start"]-1]
            require(frame["local"] and caller["fn"] == NESTED and caller["source"] == frame["source"] == 31
                    and any(f["start"] < frame["start"] and frame["end"] <= f["end"]
                            and f["body"] in (fx.RECEIVE, fx.OBSERVE) and f["subject"] == frame["subject"]
                            for f in row["output_frames"])
                    and not any(frame["start"] < m["start"] <= frame["end"] for m in row["mutations"]),
                    "unbound_defense_listener")
        return
    frames = [f for f in row["output_frames"] if f["body"] == fn]
    if not row["state_issues"] and not frames:
        return
    returns = [o for o in row["outputs"] if o["fn"] == fn]
    require(row["state_issues"] == {f"<local-ran:{fn}>": 1} and len(frames) == len(returns) == 1
            and pg["local_inputs"][fn] == [] and pg["local_outputs"][fn] == ["amount"]
            and frames[0]["local"] and returns[0]["param"] == 0
            and returns[0]["value"] == 2 * row["scene"]["adjacent"], "unresolved_local_callback")
    query, = [o for o in row["outputs"] if o["fn"] == "GetAdjacentCards"]
    count = row["scene"]["adjacent"]
    require(query["result"] == ([1] if count < 2 else []) + [11+i for i in range(count)],
            "wrong_adjacent_line")


def _slot_sites(row, pg):
    """Bind scalar and tuple receipts to actual executed call sites, including nested locals."""
    expected = Counter()
    for pos, marker in enumerate(row["trace"]):
        if marker["kind"] != "step" or not marker.get("fn"):
            continue
        frame = min((f for f in row["output_frames"] if f["start"] <= pos < f["end"]),
                    key=lambda f: f["end"]-f["start"])
        body = pg["locals"][frame["body"]] if frame["local"] else pg["steps"]
        step, = [s for s in body if s["i"] == s["bo"] == marker["pc"] and s.get("fn") == marker["fn"]]
        if step["op"] != "call":
            continue
        for out in step.get("outs", []):
            expected[marker["source"], marker["pc"], marker["fn"], out["slot"], out["param"]] += 1
    require(Counter(_slot_signature(o) for o in row["outputs"] + row["missing"]) == expected,
            "incomplete_slot_receipts")


def _multi(row, pg):
    """Check both ordered results and their actual locals, including the unset JSON key."""
    expected = [(i+1, step) for i, step in enumerate(row["trace"])
                if step.get("fn") in ("GetLocationCardBySide", "JSON_GetInt")]
    observed = [o for o in row["outputs"] if "index" in o]
    require(len(observed) == 2*len(expected), "missing_pair_assignment")
    for i, (pos, marker) in enumerate(expected):
        frame = min((f for f in row["output_frames"] if f["start"] < pos <= f["end"]),
                    key=lambda f: f["end"]-f["start"])
        body = pg["locals"][frame["body"]] if frame["local"] else pg["steps"]
        step, = [s for s in body if s["i"] == s["bo"] == marker["pc"] and s.get("fn") == marker["fn"]]
        if step["fn"] == "JSON_GetInt":
            require(step["args"][0] == {"self": True} and step["args"][1].get("str")
                    and not any(m["fn"] == "JSON_SetInt" and m["start"] <= pos for m in row["mutations"]),
                    "unbound_initial_counter")
            first, values = 2, [0, False]
        else:
            target = 1 if step["args"][2] == {"var": "side", "scope": "instance"} else 41
            if target == 41:
                require(any(o["fn"] == "GetOppositeSide" and o["slot"] == step["args"][2]["var"]
                            and o["value"] == 3-row["scene"]["owner"] for o in row["outputs"]),
                        "unbound_location_side")
            first, values = 0, [target, target]
        for j, out in enumerate(observed[2*i:2*i+2]):
            param = first+j
            require(out["count"] == 2 and out["index"] == j and out["pos"] == pos and out["source"] == 31
                    and out["param"] == param and out["fn"] == step["fn"] and out["pc"] == step["i"]
                    and step["outs"][j] == dict(slot=out["slot"], param=param)
                    and step["args"][param] == dict(var=out["slot"], scope="local")
                    and digest(values[j]) == digest(out["value"]), "mismatched_pair_output")


def clean(row, scene, data):
    require(row["scene"] == scene and row["acted"] and not any(row[k] for k in (
        "error", "truncated", "variant_fallbacks", "waiting", "faults", "unimplemented_calls",
        "unsupported_ops", "requested", "stop_further_actions")), "incomplete_engine")
    require(all(c.partition("(")[0] in KNOWN for c in row["calls"]), "unbound_call")
    require(all(o["result"] is not None and digest(o["result"]) == digest(o["value"])
                for o in row["outputs"]), "wrong_slot_value")
    _frames(row, data["staged"])
    pg = data["staged"][scene["name"]]
    _slot_sites(row, pg)
    _adjacent(row, pg)
    _multi(row, pg)
    for slot in row["outputs"]:
        if slot["fn"] == "IsVeteran":
            require(slot["source"] == 31 and slot["value"] is scene["zone"].startswith("veteran_") and
                    "Veteran" not in data["definitions"][scene["name"]]["keywords"], "unconfirmed_veteran")
        if slot["fn"] == "IsTopDeckNavy":
            require(slot["source"] == 31 and row["preparation"] and slot["value"] is row["preparation"]["navy"],
                    "unconfirmed_top_tag")
    for frame in row["output_frames"]:
        require(frame["name"] == scene["name"] and frame["body"] in set(fx.EVENTS) |
                {"OnPlayedFromHand", "OnOtherCardDestroyed", "GetDefenseBuffFromAdjacentUnits", NESTED, REDUCE},
                "unbound_callback")
        if frame["body"] in (fx.ADD, fx.AFTER, fx.OBSERVE, fx.RECEIVE, "OnOtherCardDestroyed"):
            require(frame["body"] in data["tags"][scene["name"]], "unbound_registration")
        if frame["body"] == "OnOtherCardDestroyed":
            require(len(row["created"]) == 1 and frame["source"] == row["created"][0]["card"]["id"]
                    and frame["subject"] == 31 and frame["start"] >= row["applied"][0]["pos"], "unbound_child")
        else:
            require(frame["source"] == 31, "foreign_callback")
    for assignment in row["assigned"]:
        pos = assignment["pos"]-1
        step = row["trace"][pos]
        require(assignment["scope"] == "local" and assignment["source"] == step["source"] == 31
                and step["pc"] == assignment["pc"] and digest(assignment["result"]) == digest(assignment["value"]),
                "invalid_assignment")
        frame = min((f for f in row["output_frames"] if f["start"] <= pos < f["end"]),
                    key=lambda f: f["end"]-f["start"])
        body = pg["locals"][frame["body"]] if frame["local"] else pg["steps"]
        require(any(s["op"] == "set" and s.get("dst") == assignment["slot"] and s["i"] == assignment["pc"]
                    for s in body), "unbound_assignment")
    expected = [f for f in row["output_frames"] if f["body"] in fx.CALCULATIONS]
    require(len(expected) == len(row["related"]), "untracked_numeric_invocation")
    for frame, hit in zip(expected, row["related"], strict=True):
        event = frame["body"]
        fx.signature(pg, event)
        require(hit["pos"] == frame["end"] and hit["fn"] == event and hit["source"] == 31
                and frame["local"], "wrong_callback_window")
        written = [a for a in row["assigned"] if frame["start"] < a["pos"] <= frame["end"]]
        names = pg["local_outputs"][event]
        require(len(written) == len(names) and set(names) == set(hit["outputs"])
                and {w["slot"] for w in written} == set(names), "unassigned_output")
        for w in written:
            typed = bool if w["slot"] in ("reRunAtEnd", "stopAdding") else int
            require(type(w["value"]) is typed and type(hit["outputs"][w["slot"]]) is typed
                    and w["value"] == hit["outputs"][w["slot"]], "wrong_return_dictionary")


def _inputs(event, dealer, target, amount, combat, counter, fight):
    if event == fx.OWN:
        return dict(toCard=target, damage=amount, fromAttack=combat, fromFight=fight)
    if event == fx.ADD:
        return dict(cardDealingDamage=dealer, toCard=target, damage=amount,
                    fromAttack=combat, isDefenderDamage=counter)
    return dict(damageDealer=dealer, cardDealingDamage=dealer, toCard=target, damageAmount=amount, damage=amount,
                Damage=amount, tmpDamage=amount, isCombatDamage=combat, isAttackingDamage=combat and not counter,
                fromAttack=combat, isAttacker=combat and not counter, isRedirected=False)


def consume(row, dealer, target, amount, combat, counter, fight, first=0):
    """Recompute the engine's two accumulators from the actual typed writes."""
    before, after = row["phases"][first:first+2]
    require(before["end"] == after["start"], "noncontiguous_calculation")
    consumed = []
    for phase, title, flags in ((before, "modify", [combat, fight, counter]),
                                (after, "after", [combat, combat and not counter, False])):
        require(phase["source"] == dealer and phase["target"] == target and phase["phase"] == title
                and phase["flags"] == flags and phase["input"] == amount
                and 0 <= phase["start"] <= phase["end"] <= len(row["trace"]), "wrong_calculation_input")
        hits = [h for h in row["related"] if phase["start"] < h["pos"] <= phase["end"]]
        sequence, rerun = [], False
        for idx, hit in enumerate(hits):
            event, result = hit["fn"], hit["outputs"]
            require(digest(hit["inputs"]) == digest(_inputs(event, dealer, target, amount, combat, counter, fight)),
                    "wrong_damage_arguments")
            if event == fx.OWN:
                require(not sequence and dealer == 31 and title == "modify", "out_of_order_own")
                amount = result["newDamage"]
            elif event == fx.ADD:
                require(title == "modify" and (event not in sequence or rerun and sequence.count(event) == 1),
                        "unexpected_rerun")
                amount += result["damageToAdd"]
                if event not in sequence:
                    rerun = result["reRunAtEnd"]
            else:
                require(title == "after" and event not in sequence and
                        (event == fx.AFTER or event == fx.SELF_AFTER and not sequence and dealer == 31),
                        "out_of_order_final")
                amount = max(0, amount + result["damageToAdd"])
                require(not result.get("stopAdding") or idx == len(hits)-1, "stop_not_honored")
            sequence.append(event)
            consumed.append(hit)
        require(sequence.count(fx.ADD) == (2 if rerun else int(fx.ADD in sequence)), "missing_second_pass")
        if title == "modify":
            amount = min(99, max(0, amount))
        require(amount == phase["result"], "numeric_output_not_consumed")
    return amount, consumed
