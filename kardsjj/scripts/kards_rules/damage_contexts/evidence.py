"""One exact callback withheld, same arguments, deterministic replay and side exchange."""
from collections import Counter
from copy import deepcopy

from ..bytecode import require
from ..storage import digest
from . import fixtures as fx, receipts, settlement


def _record(row):
    return dict(sha256=digest(row), error=row.get("error"), warnings=row.get("diagnostics"),
                missing=row.get("missing"), counters=row.get("state_issues"), skips=row.get("skips"),
                unimplemented=row.get("unimplemented_calls"), faults=row.get("faults"),
                waiting=row.get("waiting"), stop=row.get("stop_further_actions"),
                programs=row.get("programs_executed"), actions=row.get("actions"),
                trace_sha256=digest(row.get("trace")), before_sha256=digest(row.get("before")),
                after_sha256=digest(row.get("after")))


def _arm(scene, rows, trials, prepared, helpers, seed):
    require(len(rows) == 2 and digest(rows[0]) == digest(rows[1]), "unstable_repeat")
    row = rows[0]
    receipts.clean(row, scene, prepared)
    settlement.initial(row, prepared, seed)
    substitutions = receipts.interventions(row, trials, prepared, helpers)
    return settlement.verify(row, prepared), substitutions


def _target_frames(row, event):
    return sorted((f for f in row["output_frames"] if f["body"] == event and f["source"] == 31),
                  key=lambda f: f["start"])


def _notifications(row, event, frames, program):
    invocations = []
    expected = []
    for hit in row["applied"]:
        source, target, amount = hit["source"], hit["target"], hit["amount"]
        if amount <= 0:
            continue
        deal = [target, amount, hit["combat"], hit["counter"], hit["redirected"]]
        if event == fx.DEAL and source == 31:
            expected.append((hit, source, deal))
        if event == fx.OBSERVE and source != 31:
            expected.append((hit, source, [source, *deal]))
        if event == fx.RECEIVE and target != 31:
            expected.append((hit, target, [source, target, hit["combat"], amount]))
    require(len(expected) == len(frames), "notification_count")
    starts = []
    for frame, (hit, subject, arguments) in zip(frames, expected, strict=True):
        pos = frame["start"]-1
        require(row["setup"] <= pos and frame["subject"] == subject
                and digest(row["trace"][pos]) == digest(dict(kind="event", source=31, target=subject,
                                                             name=event, args=arguments)),
                "notification_arguments")
        require((frame["end"] <= hit["pos"] if event == fx.RECEIVE else pos >= hit["pos"]),
                "notification_timing")
        item = dict(entry=frame["entry"], first_pc=row["trace"][pos+1]["pc"], args=arguments,
                    start=frame["start"], end=frame["end"])
        if event == fx.DEAL:
            # The dispatch is a notification. Its return value is not consumed by the caller.
            writes = [a for a in row["assigned"] if a["slot"] == "qqq"
                      and frame["start"] < a["pos"] <= frame["end"]
                      and not any(frame["start"] < nested["start"] < a["pos"] <= nested["end"]
                                  for nested in frames)]
            if writes:
                require(len(writes) == 1 and type(writes[0]["value"]) is bool, "invalid_notification_output")
                item.update(write=writes[0], return_status="recorded_unconsumed")
            else:
                require(not any(s.get("dst") == "qqq" for s in program["locals"][event]),
                        "missing_notification_write")
                item.update(return_status="unassigned_unconsumed")
        invocations.append(item)
        starts.append(pos)
    require(starts == [i for i, step in enumerate(row["trace"]) if step["kind"] == "event"
                       and step["name"] == event and step["source"] == 31], "unbound_notification")
    return invocations


def _cause(case, row, idle, active_state, idle_state, data, changed):
    event = case["event"]
    program = data["staged"][case["name"]]
    fx.signature(program, event)
    frames = _target_frames(row, event)
    require(row["skips"] == 0 and idle["skips"] == 1 and not _target_frames(idle, event)
            and not any(o["fn"] == event for o in idle["related"]), "control_not_withheld")
    require(frames and all(f["start"] >= row["setup"] for f in frames), "callback_not_run")
    require(row["setup"] == idle["setup"] and digest(row["before"]) == digest(idle["before"])
            and digest(row["trace"][:row["setup"]]) == digest(idle["trace"][:idle["setup"]]),
            "different_initial_state")
    numeric = event in fx.CALCULATIONS
    if numeric:
        captured = [o for o in row["related"] if o["fn"] == event]
        require(len(captured) == len(frames) and all(o["pos"] == f["end"] and
                row["phases"][0]["start"] < o["pos"] <= row["phases"][1]["end"]
                for o, f in zip(captured, frames, strict=True)), "unbound_numeric_receipt")
        invocations = [dict(h, writes=[a for a in row["assigned"] if f["start"] < a["pos"] <= f["end"]])
                       for f, h in zip(frames, captured, strict=True)]
        require(changed == (active_state["settled"] != idle_state["settled"]), "noncausal_numeric_result")
        if case["zone"] == "veteran_navy":
            require(all(any(o["fn"] == fn and f["start"] <= i < f["end"]
                            for i, o in enumerate(row["trace"]) if o["kind"] == "step")
                    for f in frames for fn in ("IsVeteran", "IsTopDeckNavy")), "unread_veteran_or_tag")
    else:
        invocations = _notifications(row, event, frames, program)
        require(active_state["settled"] == idle_state["settled"]
                and digest(row["phases"][:2]) == digest(idle["phases"][:2]), "different_primary_damage")
        if changed:
            affected = [m for m in row["mutations"] if any(f["start"] < m["start"] <= m["end"] <= f["end"]
                                                           for f in frames)]
            require(affected and not idle["mutations"] and len(affected) == len(row["mutations"]),
                    "unattributed_mutation")
    return dict(event=event, numeric=numeric, source=31, calls=invocations,
                callback_sha256=digest(fx.signature(program, event)))


def _normalized(row):
    state = row["after"]
    owner = row["scene"]["owner"]
    def side(i):
        return 3-i if owner == 2 and i in (1, 2) else i
    def zone(i):
        return {1: 2, 2: 1, 3: 4, 4: 3, 5: 6, 6: 5}.get(i, i) if owner == 2 else i
    return digest(dict(state, active=side(state["active"]), winner=side(state["winner"]),
                       front=side(state["front"]),
                       units=[dict(u, owner=side(u["owner"]), zone=zone(u["zone"])) for u in state["units"]]))


def _mask(row, expected):
    copy = deepcopy(row)
    for key in ("before", "after"):
        card, = [c for c in copy[key]["units"] if c["id"] == 31]
        require(card["fields"] == expected and card["name"] == copy["scene"]["name"],
                "unbound_name_marker")
        card["fields"] = {}
    return digest(copy)


def _sensitivity(name, pair, compared, data):
    values = data.get("opaque", {}).get(name, {})
    if not values:
        require(not compared, "unexpected_name_override")
        return None
    require(len(compared) == 2 and all(len(arms) == 2 for arms in compared), "missing_name_control")
    alternate = {k: "damage_probe_opaque" for k in values}
    require(alternate != values, "invalid_alternate")
    baseline = [_mask(row, values) for row in pair]
    for expected, arms in zip(({}, alternate), compared, strict=True):
        require(baseline == [_mask(row, expected) for row in arms], "name_dependent_path")
    return dict(slots=sorted(values), reference_sha256=digest(values), erased_sha256=digest(compared[0]),
                alternate_sha256=digest(compared[1]), projections=baseline, names_verified=False)


def assess(case, active, idle, active_trials, idle_trials, prepared, helpers, seed, *, name_controls=None):
    row, control = active[0], idle[0]
    observed = bool(row.get("after") and control.get("after") and digest(row["after"]) != digest(control["after"]))
    result = dict(scene=case, issues=[], checked=False, negative_verified=False, transition_observed=observed,
                  ok=False, eligible=False, effect_verified=False, output_verified=False, accepted=False,
                  grade="red", experiment=dict(active=_record(row), control=_record(control),
                    repeats=[digest(r) for r in active[1:]+idle[1:]], trials=[digest(r) for r in active_trials+idle_trials]))
    try:
        outcome, restored = _arm(case, active, active_trials, prepared, helpers, seed)
        baseline, normal = _arm(dict(case, enabled=False), idle, idle_trials, prepared, helpers, seed)
        cause = _cause(case, row, control, outcome, baseline, prepared, observed)
        name_check = _sensitivity(case["name"], (row, control), name_controls, prepared)
        if name_check:
            result["experiment"]["opaque_name_check"] = name_check
        result["experiment"].update(withheld=baseline, active_substitutions=restored,
                                    control_substitutions=normal)
        result.update(target=cause, settlement=outcome, checked=observed, negative_verified=not observed,
                      phases=row["phases"], mutations=row["mutations"], private_calls=row["private_calls"],
                      mirror_basis=digest([cause, _normalized(row), _normalized(control), row["applied"],
                                           control["applied"], row["actions"], control["actions"],
                                           outcome["reactions"], baseline["reactions"]]))
        if row.get("preparation"):
            result["experiment"]["preparation"] = row["preparation"]
    except fx.ERRORS as exc:
        result["issues"].append(str(exc) or "incomplete_observation")
    return result


def pair(group):
    collected = {}
    for sample in group["samples"]:
        sample.update(grade="red", accepted=False)
        sample.pop("mirror_sha256", None)
        key = digest(dict(sample["scene"], owner=1))
        collected.setdefault(key, []).append(sample)
    for items in collected.values():
        if not any(s["checked"] for s in items):
            continue
        try:
            require(len(items) == 2 and {s["scene"]["owner"] for s in items} == {1, 2}
                    and all(s["checked"] and not s["issues"] for s in items), "missing_mirror")
            if items[0]["scene"]["zone"] == "veteran_navy":
                for zone in ("veteran_plain", "base_navy"):
                    controls = collected.get(digest(dict(items[0]["scene"], owner=1, zone=zone)), [])
                    require(len(controls) == 2 and {c["scene"]["owner"] for c in controls} == {1, 2}
                            and all(c["negative_verified"] and not c["issues"] for c in controls),
                            "incomplete_veteran_cross")
            require(items[0]["mirror_basis"] == items[1]["mirror_basis"], "asymmetric_settlement")
            for sample in items:
                sample.update(accepted=True, grade="yellow", mirror_sha256=sample["mirror_basis"])
        except fx.ERRORS as exc:
            for sample in items:
                sample["issues"].append(str(exc) or "mirror_rejected")
    samples = group["samples"]
    count = sum(s["accepted"] for s in samples)
    group.update(accepted=bool(count), accepted_count=count, checked_count=sum(s["checked"] for s in samples),
                 observed=sum(s["transition_observed"] for s in samples),
                 events=dict(Counter(s["target"]["event"] for s in samples if s["accepted"])))
