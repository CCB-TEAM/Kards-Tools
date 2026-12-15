"""Measure a single subscription at a time and pair each case only within its own entry."""
from collections import defaultdict

from ..bytecode import require
from ..reveal_contexts.evidence import _changes, _normalized, _record
from ..reveal_contexts.state import check
from ..storage import digest
from .declarations import ATTEMPT, DISCARD, DRAW, ERRORS, SPAWN, SUCCESS
from .operations import Model

PHYSICAL = {"zone", "cost", "cipher", "created", "words", "defense", "attack", "seen"}


def _windows(row, scene):
    return [w for w in row["events"] if w["source"] == 31 and w["entry"] == scene["event"]]


def _isolate(receipt, row, disabled):
    scene, target = receipt["scene"], receipt["target"]
    active, skipped = _windows(row, scene), _windows(disabled, scene)
    check(row["before"], disabled["before"], "different_start")
    require(len(active) == len(skipped) <= (2 if scene["parent"] and scene["event"] == SPAWN else 1),
            "incorrect_delivery_count")
    target.update(reached=bool(active), subject=active[0]["actor"] if active else None, steps=[], calls=[],
                  stores=[], deliveries=[])
    if not active:
        check(row, dict(disabled, scene=scene), "unreached_entry_changed_result")
        return False
    target.update(args=active[0]["args"], named=active[0]["named"],
                  cursor=[active[0]["before"]["cursor"], active[-1]["after"]["cursor"]])
    check(active[0]["before"], skipped[0]["before"], "wrong_control_window")
    for w, off in zip(active, skipped, strict=True):
        require(not w["muted"] and off["muted"] and w["end"] > w["start"] and off["start"] == off["end"]
                and off["finish"] == off["begin"] and not off["outputs"], "entry_not_isolated")
        check(off["before"], off["after"], "skipped_window_changed")
        identity = ("actor", "args", "named", "controller", "inputs", "wanted")
        check([w[k] for k in identity], [off[k] for k in identity], "recipient_or_payload_changed")
        record = {k: w[k] for k in (*identity, "outputs", "start", "end", "begin", "finish")}
        record.update(before_sha256=digest(w["before"]), after_sha256=digest(w["after"]),
                      changes=_changes(w["before"], w["after"]))
        target["deliveries"].append(record)
        for step in row["trace"][w["start"]:w["end"]]:
            require(step["source"] == 31, "unexpected_nested_source")
            target["steps"].append(step["pc"] if step["entry"] == scene["event"]
                                   else [step["entry"], step["pc"]])
        target["calls"].extend({k: c[k] for k in ("entry", "pc", "fn", "receiver", "inputs", "result")}
                               for c in row["calls"][w["begin"]:w["finish"]])
    related = {scene["event"]} | {c["entry"] for c in target["calls"]}
    target["stores"] = [s for s in row["stores"] if s["entry"] in related]
    return True


def _changed(before, after):
    return [c for c in _changes(before, after) if set(c["values"]) & PHYSICAL]


def _legacy(prepared, scene, seed, row, disabled, legacy):
    active, skipped = legacy
    require(len(active) == len(skipped) == 2 and digest(active[0]) == digest(active[1])
            and digest(skipped[0]) == digest(skipped[1]), "unstable_legacy")
    raw = active[0]
    Model(prepared, scene, seed, "native").evaluate(raw)
    Model(prepared, dict(scene, muted=True), seed, "native").evaluate(skipped[0])
    check(row["before"], raw["before"], "legacy_start_changed")
    check(skipped[0], dict(disabled, mode="native"), "changed_legacy_control")
    require(not _changed(skipped[0]["after"], raw["after"]), "legacy_already_effective")
    observed = raw["exile"]
    require(len(observed) == len(row["exile"]) and all(not e["prior"] and not e["actual"] for e in observed),
            "legacy_predicate_changed")
    for old, new in zip(observed, row["exile"], strict=True):
        check(new, dict(old, use_field=True, actual=bool(old["exile_code"])), "wrong_exile_binding")
    if not any(e["actual"] for e in row["exile"]):
        check(raw, dict(row, mode="native", exile=observed), "untouched_predicate_changed_path")
    return dict(reads=observed, active_sha256=digest(raw), muted_sha256=digest(skipped[0]),
                initial=_record(raw), control=_record(skipped[0]), checked=True, matched_effect=False)


def _settlement(prepared, receipt, row, disabled, model):
    scene, target = receipt["scene"], receipt["target"]
    event = scene["event"]
    desc = prepared["tested"][scene["name"]]["events"][event]
    before, after, off = row["before"], row["after"], disabled["after"]
    side = scene["actor"]-1
    delta = _changed(off, after)
    receipt["transition_observed"] = bool(delta)
    touched = [d for w in target["deliveries"] for d in w["changes"] if set(d["values"]) & PHYSICAL]
    require(bool(touched) == bool(delta), "no_persistent_contrast")
    for change in delta:
        require(any(d["id"] == change["id"] for d in touched), "delta_outside_target")
    incoming = [c for c in row["calls"] if c["source"] == 51]
    deps = []
    if scene["parent"]:
        deps.append(scene["parent"])
    if model.playing:
        require(after["played"] == off["played"] == [51] and after["kredits"] == off["kredits"]
                and before["kredits"][side]-after["kredits"][side] == model.state.cards[51]["cost"],
                "play_not_paid_once")
    if event in (DRAW, SPAWN):
        if scene["parent"] and event == SPAWN:
            deps.extend(desc["parent"]["children"])
            instance_ids = list(range(9001, 9001+len(desc["parent"]["children"])))
        else:
            deps.append(scene["child"])
            instance_ids = [(6 if scene["actor"] == scene["owner"] else 46) if event == DRAW else 9001]
        delivered = [item["actor"] for item in target["deliveries"]]
        if delivered:
            check(delivered, instance_ids, "wrong_hand_instances")
        if event == DRAW and scene["full"]:
            require(not delivered and not delta and row["result"] is None, "overflow_granted_draw_effect")
        require(all(c["id"] in set(instance_ids) | {31} for c in delta), "unrelated_hand_delta")
    else:
        instance_ids = [31 if event != DISCARD else (3 if scene["target_side"] == scene["owner"] else 43)]
        if event == ATTEMPT and target["deliveries"]:
            cancel = target["deliveries"][0]["outputs"]["cancelDiscard"]
            require(row["result"] is (not cancel) and disabled["result"] is True, "discard_result_mismatch")
            if cancel:
                require(model.state.cards[31]["zone"] == scene["owner"]+4 and not after["played"]
                        and before["kredits"] == after["kredits"], "direct_play_not_confirmed")
    if desc["exile"]:
        require(bool(delta) == any(e["actual"] for e in row["exile"]), "exile_without_contrast")
    receipt["settlement"] = dict(
        changes=delta, created=[c["id"] for c in delta if "created" in c["values"]],
        incoming=incoming, subjects=instance_ids, dependencies=deps,
        categories={k: prepared["categories"][k] for k in deps}, hq=[before["hq"], after["hq"]],
        credits=[before["kredits"][side], after["kredits"][side]],
        paid=before["kredits"][side]-after["kredits"][side], played=after["played"],
        decks=after["decks"], cursor=after["cursor"], random=[], visible=[],
        hands=[[c["id"] for c in model.state.hand(team)] for team in (1, 2)],
        active_result=row["result"], muted_result=disabled["result"],
        after_control_sha256=digest(off), internal_changes_only=not delta and after != off)
    if delta and scene["suppressed"]:
        receipt["issues"].append("suppression_semantics_unbound")
        return
    receipt.update(checked=bool(delta), negative_verified=not delta,
                   mirror_sha256=digest([_normalized(s) for s in (before, after, off)]
                                        + [row["trace"], disabled["trace"], instance_ids]))


def assess(prepared, scene, active, control, variants, seed, legacy=None):
    desc = prepared["tested"][scene["name"]]["events"][scene["event"]]
    row, disabled = active[0], control[0]
    experiment = dict(active=[digest(x) for x in active], muted=[digest(x) for x in control],
                      scalar=[digest(x) for x in variants], matched=False, registration_inferred=True,
                      disabled_entry_only=True, live_verified=False, experimental_exile=desc["exile"])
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
        touched = _isolate(receipt, row, disabled)
        version = "current" if desc["exile"] else "native"
        baseline = Model(prepared, scene, seed, version)
        baseline.evaluate(row)
        Model(prepared, dict(scene, muted=True), seed, version).evaluate(disabled)
        if desc["exile"]:
            require(legacy is not None, "missing_legacy_control")
            experiment["legacy"] = _legacy(prepared, scene, seed, row, disabled, legacy)
            experiment["exile_reads"] = row["exile"]
        for mode, trial in zip(("spawn0", "spawn1"), variants):
            Model(prepared, scene, seed, mode).evaluate(trial)
            for field in ("before", "after", "trace", "events", "exile"):
                check(row[field], trial[field], "output_affects_" + field)
        experiment.update(matched=True, assumptions=sorted(baseline.assumptions),
                          native_unimplemented=row["unimplemented_calls"], opaque_field_reads=row["custom"],
                          alternative_outputs=variants[0]["effects"], high_outputs=variants[1]["effects"],
                          control_touched=touched)
        _settlement(prepared, receipt, row, disabled, baseline)
    except ERRORS as exc:
        receipt["issues"].append(str(exc) if isinstance(exc, ValueError) else "incomplete_observation")
    return receipt


def negatives(desc, scene):
    ev = desc["event"]
    if ev == ATTEMPT:
        return ["hostile_force", "other_zone"] + (["friendly"] if not scene["deck"] else [])
    if ev == SUCCESS:
        return ["excluded", "suppressed"]
    if ev == DISCARD:
        return ["friendly", "hostile_hand", "hostile_other", "hostile_suppressed"]
    hostile = scene["actor"] != scene["owner"]
    prefix = "hostile_" if hostile else ""
    needs = [prefix + "suppressed"]
    if scene["case"].endswith("hand"):
        needs.extend(["hand" if hostile else "hostile_hand"])
    else:
        needs.append("support" if hostile else "hostile")
    if desc["target_filter"]:
        needs.append(prefix + "different")
    if desc["costs"]:
        needs.append("cost4")
    if desc["salvage"]:
        needs.append("ordinary")
    if desc["flags"]:
        needs.extend([prefix + "disabled", prefix + "absent"])
    if "AddToBattleLog" in desc["scope"]["functions"]:
        needs.append("hostile_expired")
        if ev == DRAW:
            needs.append("hostile_opening")
    if ev == DRAW:
        needs.append(prefix + "full")
    if scene["parent"]:
        needs.append(("play" if hostile else "play_hostile") + ("_hand" if scene["case"].endswith("hand") else ""))
    return needs


def pair(group):
    cases = defaultdict(list)
    for sample in group["samples"]:
        sample.update(accepted=False, grade="red")
        cases[sample["scene"]["event"], sample["scene"]["case"]].append(sample)

    def mirrored(rows):
        return (len(rows) == 2 and {x["scene"]["owner"] for x in rows} == {1, 2}
                and all(not x["issues"] and x.get("mirror_sha256") and x["experiment"]["matched"] for x in rows)
                and rows[0]["mirror_sha256"] == rows[1]["mirror_sha256"])

    for (entry, _), rows in cases.items():
        if not any(r["checked"] for r in rows):
            continue
        required = negatives(group["source"]["events"][entry], rows[0]["scene"])
        controls = [cases.get((entry, case), []) for case in required]
        reason = None
        if not (mirrored(rows) and all(r["checked"] for r in rows)):
            reason = "missing_or_divergent_mirror"
        elif not all(mirrored(c) and all(s["negative_verified"] for s in c) for c in controls):
            reason = "incomplete_negative"
        for sample in rows:
            sample["experiment"]["required_negatives"] = required
            if reason:
                sample["issues"].append(reason)
            else:
                sample.update(accepted=True, grade="yellow")
    passed = [s for s in group["samples"] if s["accepted"]]
    if passed:
        entry = passed[0]["target"]["event"]
        group["source"].update(group["source"]["events"][entry])
    group.update(accepted=bool(passed), accepted_count=len(passed), counterOnly=False,
                 accepted_events=sorted({s["target"]["event"] for s in passed}),
                 checked_count=sum(s["checked"] for s in group["samples"]),
                 observed=sum(s["transition_observed"] for s in group["samples"]))
