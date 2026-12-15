"""Compare actual and withheld scheduler callbacks without crediting routine turn maintenance."""
from collections import defaultdict
from copy import deepcopy

from ..bytecode import require
from ..storage import digest
from ..veteran_contexts.verification import _unit
from . import bindings, fixtures, receipts, states


def _receipt(r):
    return dict(sha256=digest(r), warnings=r.get("diagnostics"), missing=r.get("missing"), error=r.get("error"),
                issues=r.get("state_issues"), waiting=r.get("waiting"), stop=r.get("stop_further_actions"),
                counters=r.get("faults"), calls=r.get("unimplemented_calls"), actions=r.get("history"),
                before_sha256=digest(r.get("before")), after_sha256=digest(r.get("after")),
                trace_sha256=digest(r.get("trace")))


def _difference(previous, current):
    """Keep compact before/after pairs. A missing card differs from a present one with empty data."""
    def fields(left, right):
        return {k: [v, right[k]] for k, v in left.items() if k != "units" and digest(v) != digest(right[k])}

    require(previous.keys() == current.keys(), "inconsistent_snapshots")
    result = fields(previous, current)
    a, b = ({c["id"]: c for c in snapshot["units"]} for snapshot in (previous, current))
    units = {}
    for uid in sorted(a.keys() | b.keys()):
        if uid not in a or uid not in b:
            units[str(uid)] = dict(existence=[a.get(uid), b.get(uid)])
        elif a[uid] != b[uid] or digest(a[uid]) != digest(b[uid]):
            require(a[uid].keys() == b[uid].keys(), "inconsistent_card_fields")
            units[str(uid)] = fields(a[uid], b[uid])
    if units:
        result["units"] = units
    return result


def _names(pair, masks, values):
    """Opaque label values must be inert even through scheduler ordering and subsequent callbacks."""
    def projected(row, expected):
        row = deepcopy(row)
        w, = row["windows"]
        for state in (row["initial"], row["before"], row["after"], w["before"], w["after"]):
            fields = _unit(state, 31)["fields"]
            require({k: fields[k] for k in fields.keys() & values.keys()} == expected, "unexpected_label_change")
            for key in expected:
                del fields[key]
        return digest(row)
    require(len(masks) == 2, "missing_name_comparison")
    projection = [projected(r, values) for r in pair]
    for rows, replacements in zip(masks, ({}, dict.fromkeys(values, "turn_probe_opaque")), strict=True):
        require(replacements != values and projection == [projected(r, replacements) for r in rows],
                "label_dependent_turn")
    return dict(slots=sorted(values), controls=[digest(rows) for rows in masks], names_verified=False)


def _status(row, w, writes):
    """A temp variable, an initialized false flag, UI notification or RNG shift is insufficient."""
    def physical(s):
        return digest(dict(s, seed=0, cursor=0, units=[dict(u, fields={}, variables={}) for u in s["units"]]))
    changed = physical(w["before"]) != physical(w["after"])
    before, after = [_unit(w[k], 31) for k in ("before", "after")]
    flags = []
    for key in before["fields"].keys() | after["fields"].keys():
        if before["fields"].get(key) == after["fields"].get(key):
            continue
        operations = [r["fn"] for r in writes if r["fn"] in ("JSON_SetBool", "JSON_SetInt", "JSON_Clear")
                      and r["inputs"][1] == key]
        if operations:
            require("ZActionPersistCustomFields" in [s for a in row["history"] for s in a["parts"]],
                    "unlogged_counter")
            if key in before["fields"]:
                require(any(m["fn"] in ("JSON_SetBool", "JSON_SetInt", "JSON_AddToIntArray") and m["inputs"][1] == key
                            and m["start"] <= w["start"] for m in row["receipts"]), "unproved_preceding_flag")
            flags.append(dict(storage="json", field=key, before=before["fields"].get(key),
                              after=after["fields"].get(key)))
    for key, old in before["variables"].items():
        value = after["variables"].get(key)
        if old is True and value is False:
            require(any(v["slot"] == key and v["value"] is True and v["pos"] < w["start"]
                        for v in row["variables"])
                    and any(v["slot"] == key and v["value"] is False and w["start"] < v["pos"] <= w["end"]
                            for v in row["variables"]), "unconfirmed_reset")
            flags.append(dict(storage="instance", field=key, before=True, after=False))
    require(not changed or writes, "unattributed_change")
    return changed, sorted(flags, key=lambda e: e["field"])


def _prior(row, data, w):
    """Bind special setup paths to both their original receipts and a different, inactive setup."""
    case = row["scene"]
    mode = case["stimulus"]
    reads = row["receipts"]

    def events(fn):
        return [r for r in reads if r["fn"] == fn]

    def played(who):
        return [(item["turn"], item["actor"]) for item in row["history"]
                if item["name"] == "XActionPlayCardFromHand"] == [(7, who)]

    actor = case["owner"]
    if mode == "play_target":
        require(played(actor) and case["event"] == fixtures.END and case["ending"] == 1, "missing_order_play")
        return dict(kind="air_target", target=32, direct=row["target_queries"][0],
                    checked=[q["target"] for q in row["target_queries"]],
                    control=dict(choice=0) if case["choice"] == 1 else None)
    if mode == "veteran_play":
        source = _unit(w["before"], 31)
        pinned = _unit(w["before"], 22)
        actual = events("JSON_GetIntArray")
        require(played(3-actor) and source["flag"] and pinned["pinned_turns"] == 3 and case["ending"] == 2
                and len(actual) == 1 and actual[0]["result"] == [[22], True]
                and [r["fn"] for r in reads if r["fn"] in receipts.WRITES] ==
                    ["PinUnit", "JSON_AddToIntArray", "RemovePin", "JSON_Clear"]
                and events("IsPinned")[0]["subject"] == 22 and events("IsPinned")[0]["result"] is True
                and events("JSON_AddToIntArray")[0]["inputs"][1] == actual[0]["inputs"][1] ==
                    events("JSON_Clear")[0]["inputs"][1], "wrong_veteran_pin_path")
        proof = data["veterans"][case["name"]]
        return dict(kind="enemy_unit_played", veteran_form=proof["variant"], target=22,
                    array=actual[0], control=dict(stimulus="witness"))
    if mode == "return":
        require(len(events("MoveUnitFromBoardToOwnersHand")) == 1 and events("JSON_SetBool")
                and events("JSON_Clear"), "no_return_activation")
        return dict(kind="return_to_hand", target=22, move=row["moved"][0]["reason"], control=dict(stimulus="destroy"))
    calls = [c for c in row["private_calls"] if c["fn"] == "didPlayBritishInfantryLastTurn"]
    if calls and mode == "witness" and case["ending"] == 2 and not case["warmup"]:
        profile = data["definitions"][case["witness"]]
        british = profile["stats"]["faction"] == "Britain"
        require(played(3-actor) and profile["stats"]["kind"] == "infantry"
                and len(calls) == 1 and calls[0]["outputs"]["didSo"] is british
                and bool(events("AddAttackUntilEndOfTurn")) is british
                and len(events("GetCardsPlayedFromHandLastTurn")) >= 2
                and all(r["result"] == [22] for r in events("GetCardsPlayedFromHandLastTurn"))
                and [r["result"] for r in events("Array_Get")] == [22]
                and [r["result"] for r in events("GetCardFromID")] == [22]
                and events("IsInfantry")[0]["subject"] == 22 and events("IsInfantry")[0]["result"] is True,
                "unconfirmed_previous_turn")
        return dict(kind="previous_infantry", faction=profile["stats"]["faction"], card=22,
                    control=dict(witness=data["witnesses"]["infantry"]) if british else None)
    if (mode == "witness" and case["zone"] == "hand" and not case["warmup"]
            and case["ending"] == 1 and events("IsSameSideUnit")):
        require(played(actor) and events("IsSameSideUnit")[0]["subject"] == 22
                and events("IsSameSideUnit")[0]["result"] is True and events("IsLocatedInHand")[0]["result"] is True,
                "unconfirmed_hand_observer")
        return dict(kind="waiting_in_hand", played=22, control=dict(ending=2))
    return None


def _normalize(state, case):
    def side(i):
        return 3-i if case["owner"] == 2 and i in (1, 2) else i
    def zone(i):
        return {1: 2, 2: 1, 3: 4, 4: 3, 5: 6, 6: 5}.get(i, i) if case["owner"] == 2 else i
    def card(c):
        variables = {}
        for k, v in c["variables"].items():
            if case["owner"] == 2:
                k = {"timesPlayedLeft": "timesPlayedRight", "timesPlayedRight": "timesPlayedLeft"}.get(k, k)
            variables[k] = v
        return dict(c, owner=side(c["owner"]), zone=zone(c["zone"]), variables=variables)
    return digest(dict(state, active=side(state["active"]), winner=side(state["winner"]),
                       front=side(state["front"]), units=[card(c) for c in state["units"]],
                       restrictions=[dict(r, side=side(r["side"])) for r in state["restrictions"]]))


def _bindings(row, old, data, helpers, seed):
    case = row["scene"]
    sites = data.get("tag_sites", {}).get(case["name"], [])
    tag = bool(sites and case["stimulus"] == "witness")
    if not row["reveals"] and not tag:
        return None
    require(len(old) == 2 and digest(old[0]) == digest(old[1]), "unstable_unmodified_case")
    baseline = old[0]
    receipts.inspect(baseline, case, data, legacy=True)
    receipts.repair(baseline, [], data, helpers)
    original = receipts.window(baseline, case, data)
    states.settle(baseline, original, data, seed)
    require(digest(row["initial"]) == digest(baseline["initial"]), "different_original_fixture")
    result = dict(original=_receipt(baseline), original_repeated=True,
                  original_window_unchanged=digest(original["before"]) == digest(original["after"]))
    if tag:
        site, = sites
        tagged = case["tag"] == site["tag"]
        prior = bindings.validate_tag(baseline, site, 22, tagged, original=True)
        current = bindings.validate_tag(row, site, 22, tagged)
        require(current == prior and site["receiver"] == "K2Node_Event_cardPlayed"
                and row["trace"][:current["end"]+1] == baseline["trace"][:prior["end"]+1],
                "tag_intervention_changed_inputs")
        result.update(kind="tag", site=site, value=tagged)
    else:
        revealed = case["stimulus"] == "reveal"
        prior = bindings.validate_reveal(baseline, revealed, original=True)
        current = bindings.validate_reveal(row, revealed)
        require(current["pos"] == prior["pos"] and _unit(original["before"], 31)["is_revealed"] is revealed
                and row["trace"][:current["pos"]] == baseline["trace"][:prior["pos"]], "wrong_reveal_site")
        pos = current["pos"]
        pc = row["trace"][pos-1]["pc"]
        step, = [s for s in data["programs"][case["name"]]["steps"] if s["i"] == s["bo"] == pc]
        require(step["src"]["math"] == "BooleanAND" and {"var": "isRevealed", "scope": "instance"}
                in step["src"]["args"], "unbound_reveal_field")
        result.update(kind="is_revealed", site=pc, value=revealed)
    if result["value"]:
        require(result["original_window_unchanged"], "original_effect_present")
    return result


def assess(case, active, idle, trials, legacy, masks, data, helpers, seed):
    first, second = active[0], idle[0]
    issue = first.get("error") or second.get("error")
    report = dict(scene=case, checked=False, negative_verified=False, transition_observed=False,
                  accepted=False, grade="red", issues=[], ok=False, eligible=False, output_verified=False,
                  effect_verified=False, counter_only=False, experiment=dict(active=_receipt(first),
                    control=_receipt(second), repeats=[digest(active[1]), digest(idle[1])],
                    trials=[digest(t) for t in trials]))
    try:
        require(not issue, "scheduler_error")
        require(len(active) == len(idle) == 2 and digest(first) == digest(active[1])
                and digest(second) == digest(idle[1]), "unstable_replay")
        w = receipts.window(first, case, data)
        disabled = dict(case, enabled=False)
        control = receipts.window(second, disabled, data)
        report["transition_observed"] = digest(w["before"]) != digest(w["after"])
        require(digest(first["before"]) == digest(second["before"])
                and digest(first["initial"]) == digest(second["initial"])
                and w["start"] == control["start"] and digest(w["before"]) == digest(control["before"])
                and digest(first["trace"][:w["start"]]) == digest(second["trace"][:control["start"]]),
                "nonmatching_baseline")
        for i, (row, scene, sample) in enumerate(((first, case, w), (second, disabled, control))):
            receipts.inspect(row, scene, data)
            proof = receipts.repair(row, [t[i] for t in trials], data, helpers)
            report["experiment"]["disabled_returns" if i else "returns"] = proof
            immediate, later = states.settle(row, sample, data, seed)
            if not i:
                writes, following = immediate, later
            else:
                require(not immediate, "disabled_call_executed")
        if case["name"] in data.get("opaque", {}):
            report["experiment"]["name_check"] = _names((first, second), masks, data["opaque"][case["name"]])
        dependency = _bindings(first, legacy, data, helpers, seed)
        if dependency:
            report["experiment"]["binding"] = dependency
        prior = _prior(first, data, w)
        if prior:
            report["experiment"]["prior"] = prior
        direct, flags = _status(first, w, writes)
        positive = direct or bool(flags)
        if positive:
            report["difference"] = dict(in_window=_difference(w["before"], w["after"]),
                                        final_vs_control=_difference(second["after"], first["after"]))
            require(report["difference"]["in_window"], "no_window_difference")
            require(report["difference"]["final_vs_control"], "no_final_difference")
        if first["options"]:
            require(len(first["options"]) == 1 and not second["options"]
                    and [m["fn"] for m in following] == ["MoveCardToTopOfOwnersDeck"],
                    "incomplete_choice_path")
        tags = dict(event=case["event"], source=31, turn=w["before"]["turn"], active=w["before"]["active"],
                    start=w["start"], end=w["end"], entry=first["trace"][w["start"]]["pc"])
        report.update(checked=positive, negative_verified=not positive, counter_only=positive and not direct,
                      target=tags, settlement=dict(credits=[w[k]["credits"] for k in ("before", "after")],
                        flags=flags, writes=writes, followup=following, choices=first["options"],
                        cursor=first["after"]["cursor"], window_before=digest(w["before"]),
                        window_after=digest(w["after"]), final_sha256=digest(first["after"]),
                        withheld_sha256=digest(second["after"])),
                      mirror_basis=digest([_normalize(s, case) for s in (first["initial"], first["before"],
                        w["before"], w["after"], first["after"], second["after"])]))
    except fixtures.ERRORS as exc:
        report["issues"].append(str(exc) or "incomplete_turn")
    return report


def pair(group):
    index = defaultdict(list)
    for sample in group["samples"]:
        sample.update(accepted=False, grade="red")
        sample.pop("mirror_sha256", None)
        index[digest(dict(sample["scene"], owner=1))].append(sample)

    def mirror(rows, flag):
        require(len(rows) == 2 and {r["scene"]["owner"] for r in rows} == {1, 2}
                and all(r[flag] and not r["issues"] for r in rows), "missing_opposite_side")
        require(rows[0]["mirror_basis"] == rows[1]["mirror_basis"], "mirror_mismatch")

    for rows in index.values():
        if not any(r["checked"] for r in rows):
            continue
        try:
            mirror(rows, "checked")
            first = rows[0]
            case = dict(first["scene"], owner=1)
            candidate = first["experiment"].get("binding")
            setup = first["experiment"].get("prior")
            require(rows[1]["experiment"].get("prior") == setup, "different_setup_evidence")
            if setup and setup["control"]:
                inactive = dict(case, **setup["control"])
                require(inactive != case, "same_setup_control")
                mirror(index.get(digest(inactive), []), "negative_verified")
            if candidate:
                if candidate["kind"] == "tag":
                    negative = dict(case, tag=None)
                else:
                    negative = dict(case, stimulus="ordinary")
                mirror(index.get(digest(negative), []), "negative_verified")
            if first["settlement"]["choices"]:
                choices, = first["settlement"]["choices"]
                for i, card in enumerate(choices["cards"]):
                    options = index.get(digest(dict(case, choice=i)), [])
                    mirror(options, "checked")
                    require(all(x["settlement"]["choices"][0]["target"] == card for x in options),
                            "unconfirmed_offers")
            for s in rows:
                s.update(accepted=True, grade="yellow", mirror_sha256=s["mirror_basis"])
        except fixtures.ERRORS as exc:
            for s in rows:
                s["issues"].append(str(exc) or "missing_mirror")
    rows = group["samples"]
    accepted = [r for r in rows if r["accepted"]]
    group.update(accepted=bool(accepted), accepted_count=len(accepted), checked_count=sum(r["checked"] for r in rows),
                 counter_only=bool(accepted) and all(r["counter_only"] for r in accepted),
                 observed=sum(r["transition_observed"] for r in rows))
