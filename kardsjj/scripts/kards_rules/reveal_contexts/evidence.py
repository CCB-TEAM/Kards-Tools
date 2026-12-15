"""Strict event windows and controls. Preserve failed or counter-only observations."""
from collections import defaultdict
from copy import deepcopy

from ..bytecode import require
from ..storage import digest
from .declarations import ERRORS, INTEL, REVEAL, SHUFFLE
from .operations import Model
from .state import check


def _normalized(state):
    # Fixture identities and creation order are always owner-relative.
    view = deepcopy(state)
    if next(c for c in view["cards"] if c["id"] == 31)["owner"] == 2:
        for k in ("kredits", "maximum", "hq", "decks"):
            view[k].reverse()
        view["active"] = 3-view["active"]
        if view["front"]:
            view["front"] = 3-view["front"]
        for c in view["cards"]:
            c["owner"] = 3-c["owner"]
            if 1 <= c["zone"] <= 6:
                c["zone"] += 1 if c["zone"] % 2 else -1
    return digest(view)


def _target(scene, row):
    matches = [e for e in row.get("events", ()) if e.get("source") == 31 and e.get("entry") == scene["event"]]
    require(len(matches) <= 1, "duplicate_delivery")
    return matches[0] if matches else None


def _changes(before, after):
    initial = {c["id"]: c for c in before["cards"]}
    changes = []
    for card in after["cards"]:
        old = initial.get(card["id"])
        if old == card:
            continue
        values = {k: [old[k], v] for k, v in card.items() if v != old[k]} if old else {"created": card}
        changes.append(dict(id=card["id"], owner=card["owner"], zone=card["zone"], values=values))
    require(set(initial) <= {c["id"] for c in after["cards"]}, "unaccounted_instance_loss")
    return changes


def _classify(delta, after, muted, calls):
    physical = any(set(d["values"]) & {"attack", "defense", "max", "operation", "cost", "created"}
                   for d in delta)
    written = [(change["id"], change["values"]["fields"]) for change in delta if "fields" in change["values"]]
    if written:
        current = {c["id"]: c for c in after["cards"]}
        disabled = {c["id"]: c for c in muted["cards"]}
        for uid, (old, new) in written:
            check(disabled[uid]["fields"], old, "control_field_changed")
            check(current[uid]["fields"], new, "field_not_retained")
            mutations = [i for i, c in enumerate(calls) if c["fn"] == "JSON_SetBool"
                         and c["inputs"][0] == {"id": uid} and c["inputs"][1] not in old
                         and new[c["inputs"][1]] == {"type": 4, "value": "1"} and c["inputs"][2] is True]
            require(len(mutations) == 1 and any(c["fn"] == "PersistCustomFields" and c["inputs"] == [uid, False]
                    for c in calls[mutations[0]+1:]), "typed_field_change_missing")
    return physical, bool(written) and not physical


def _record(row):
    return dict(fn=row.get("fn"), actor=row.get("actor"), args=row.get("args"), result=row.get("result"),
                entries=[e["entry"] for e in row.get("events", ())],
                diagnostics=row.get("diagnostics"), before_sha256=digest(row.get("before")),
                after_sha256=digest(row.get("after")), trace_sha256=digest(row.get("trace")))


def _missing(scene, desc):
    # Subjects are excluded from OnOther... broadcasts. A registration with
    # no program is neither an empty method nor an observed guard rejection.
    reachable = set()
    if scene["case"] == "other":
        reachable.update(("OnOtherCardRevealed", "OnOtherCardEnterPlay"))
    if scene["parent"]:
        reachable.update(("OnBeforeOtherCardPlayedFromHand", "OnOtherCardPlayedFromHand", "OnOtherCardEnterPlay"))
    return sorted(reachable.intersection(desc["unbound_subscriptions"]))


def _trace(row, event):
    if event is None:
        return dict(steps=[], calls=[], stores=[])
    key = event["entry"]
    steps = [s["pc"] if s["entry"] == key else [s["entry"], s["pc"]]
             for s in row["trace"][event["start"]:event["end"]]]
    calls = []
    for c in row["calls"][event["begin"]:event["finish"]]:
        call = {k: c[k] for k in ("pc", "fn", "receiver", "inputs", "result")}
        if c["entry"] != key:
            call["entry"] = c["entry"]
        calls.append(call)
    return dict(steps=steps, calls=calls, stores=[s for s in row["stores"] if s["entry"] == key])


def assess(prepared, scene, active, control, variants, seed):
    """No measured output is supplied to the independent replay as an expected value."""
    n = scene["name"]
    desc = prepared["tested"][n]
    row, disabled = active[0], control[0]
    experiment = dict(active=[digest(x) for x in active], muted=[digest(x) for x in control],
                      scalar=[digest(x) for x in variants], registration_inferred=True,
                      matched=False, live_verified=False, disabled_entry_only=True)
    receipt = dict(scene=scene, target=dict(event=scene["event"], entry=desc["entry"], source=31),
                   active=_record(row), control=_record(disabled), experiment=experiment, issues=[],
                   checked=False, accepted=False, transition_observed=False, negative_verified=False,
                   counterOnly=False, grade="red", settlement={}, eligible=False, ok=False,
                   effect_verified=False, output_verified=False, live_verified=False)
    try:
        require(len(active) == len(control) == 2 and len(variants) == 3
                and experiment["active"][0] == experiment["active"][1]
                and experiment["muted"][0] == experiment["muted"][1]
                and experiment["scalar"][0] == experiment["scalar"][2], "unstable_observation")
        event, skipped = _target(scene, row), _target(scene, disabled)
        receipt["target"].update(reached=bool(event), subject=event["actor"] if event else None,
                                 **_trace(row, event))
        equal_start = digest(row["before"]) == digest(disabled["before"])
        require(equal_start and bool(event) == bool(skipped), "control_delivery_changed")
        if event:
            check(event["before"], skipped["before"], "control_window_changed")
            check(skipped["before"], skipped["after"], "disabled_event_had_effect")
            require(not event["muted"] and skipped["muted"] and skipped["begin"] == skipped["finish"]
                    and skipped["start"] == skipped["end"] and event["end"] > event["start"],
                    "incorrect_event_isolation")
            receipt["target"].update(args=event["args"], named=event["named"],
                cursor=[event["before"]["cursor"], event["after"]["cursor"]])
            receipt["transition_observed"] = event["after"] != skipped["after"]
        else:
            check(dict(disabled, scene=scene), row, "untouched_path_changed")
        baseline = Model(prepared, scene, seed, "native")
        baseline.evaluate(row)
        Model(prepared, dict(scene, muted=True), seed, "native").evaluate(disabled)
        for mode, trial in zip(("spawn0", "spawn1"), variants):
            other = Model(prepared, scene, seed, mode)
            other.evaluate(trial)
            for field in ("before", "after", "trace", "events"):
                check(row[field], trial[field], "output_affects_" + field)
        experiment.update(matched=True, assumptions=sorted(baseline.assumptions),
                          native_unimplemented=row["unimplemented_calls"],
                          alternative_outputs=variants[0]["effects"], high_outputs=variants[1]["effects"],
                          control_touched=bool(skipped))
        delta = _changes(event["before"], event["after"]) if event else []
        physical, only = _classify(delta, row["after"], disabled["after"], receipt["target"]["calls"])
        require(not (physical or only) or row["after"] != disabled["after"], "no_control_contrast")
        before, after = row["before"], row["after"]
        side = scene["actor"]-1
        parent = prepared["parents"].get(scene["event"]) if scene["parent"] else None
        required = list(desc["required"]) + [x for x in (scene["parent"], parent and parent["child"]) if x]
        receipt["settlement"] = dict(
            changes=delta, created=[c["id"] for c in delta if "created" in c["values"]],
            dependencies=required, hq=[before["hq"], after["hq"]],
            credits=[before["kredits"][side], after["kredits"][side]],
            paid=before["kredits"][side]-after["kredits"][side], played=after["played"],
            visible=getattr(baseline, "visible", []), decks=after["decks"], random=baseline.state.random,
            cursor=after["cursor"], after_control_sha256=digest(disabled["after"]),
            incoming=[c for c in row["calls"] if c["source"] == 51])
        absent = _missing(scene, desc)
        if absent:
            receipt["issues"].extend("unbound_subscription:" + key for key in absent)
            return receipt
        receipt.update(checked=physical or only, counterOnly=only,
                       negative_verified=not (physical or only),
                       mirror_sha256=digest([_normalized(s) for s in (before, after, disabled["after"])]
                                            + [row["trace"], baseline.state.random]))
    except ERRORS as exc:
        receipt["issues"].append(str(exc) if isinstance(exc, ValueError) else "incomplete_observation")
    return receipt


def pair(group):
    cases = defaultdict(list)
    for sample in group["samples"]:
        sample.update(accepted=False, grade="red")
        cases[sample["scene"]["case"]].append(sample)

    def mirrored(rows):
        return len(rows) == 2 and {x["scene"]["owner"] for x in rows} == {1, 2} and (
            all(not x["issues"] and x.get("mirror_sha256") for x in rows)
            and rows[0]["mirror_sha256"] == rows[1]["mirror_sha256"])

    for rows in cases.values():
        if not any(x["checked"] for x in rows):
            continue
        event = rows[0]["target"]["event"]
        required = {REVEAL: ("other", "suppressed"), INTEL: ("hostile", "hand"),
                    SHUFFLE: ("hostile", "empty")}[event]
        if event == REVEAL and "OnOtherCardRevealed" in group["source"]["unbound_subscriptions"]:
            required = ("inactive", "suppressed")
        controls = [cases.get(k, []) for k in required]
        problem = None
        if not (mirrored(rows) and all(x["checked"] for x in rows)):
            problem = "missing_or_divergent_mirror"
        elif not all(mirrored(c) and all(s["negative_verified"] for s in c) for c in controls):
            problem = "incomplete_negative"
        for sample in rows:
            if problem:
                sample["issues"].append(problem)
            else:
                sample.update(accepted=True, grade="yellow")
    passed = [s for s in group["samples"] if s["accepted"]]
    group.update(accepted=bool(passed), accepted_count=len(passed),
                 counterOnly=bool(passed) and all(s["counterOnly"] for s in passed),
                 checked_count=sum(s["checked"] for s in group["samples"]),
                 observed=sum(s["transition_observed"] for s in group["samples"]))
