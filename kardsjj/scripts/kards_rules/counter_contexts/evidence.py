"""Separate observer-side changes from extra resolutions consumed by KLink."""
from collections import defaultdict

from ..bytecode import require
from ..reveal_contexts.evidence import _changes, _normalized, _record
from ..reveal_contexts.state import check
from ..storage import digest
from .declarations import COUNTER, DEATH, DEPLOY, DRAW, ERRORS
from .replay import Model


def _windows(row, event):
    return [w for w in row["events"] if w["entry"] == event and w["source"] == 31]


def _evidence(receipt, row, disabled, scene):
    target, entry = receipt["target"], scene["event"]
    active = _windows(row, entry)
    control = _windows(disabled, entry)
    check(row["before"], disabled["before"], "control_start_changed")
    require(len(active) <= (2 if entry == DEATH else 1) and len(control) == int(bool(active)),
            "unexpected_deliveries")
    target.update(reached=bool(active), subject=active[0]["actor"] if active else None,
                  steps=[s["pc"] for s in row["trace"] if s["entry"] == entry],
                  calls=[{k: c[k] for k in ("pc", "fn", "receiver", "inputs", "result")}
                         for c in row["calls"] if c["entry"] == entry],
                  stores=[s for s in row["stores"] if s["entry"] == entry], deliveries=[])
    if not active:
        check(dict(disabled, scene=scene), row, "untouched_path_changed")
        return False
    skipped = control[0]
    check(active[0]["before"], skipped["before"], "control_window_changed")
    check(skipped["before"], skipped["after"], "disabled_window_changed")
    require(skipped["muted"] and skipped["start"] == skipped["end"] and skipped["begin"] == skipped["finish"]
            and not skipped["outputs"] and all(not w["muted"] and w["end"] > w["start"] for w in active),
            "incorrect_event_isolation")
    target.update(args=active[0]["args"], named=active[0]["named"],
                  cursor=[active[0]["before"]["cursor"], active[-1]["after"]["cursor"]])
    for w in active:
        info = {k: w[k] for k in ("controller", "actor", "args", "named", "inputs", "wanted", "outputs",
                                   "start", "end", "begin", "finish")}
        info.update(before_sha256=digest(w["before"]), after_sha256=digest(w["after"]),
                    changes=_changes(w["before"], w["after"]))
        target["deliveries"].append(info)
    receipt["transition_observed"] = row["after"] != disabled["after"]
    return True


def _activation(prepared, scene, row, disabled):
    """Attribute any second draw to its actual source, not to the observer."""
    before, after = row["before"], row["after"]
    trigger = scene["subject"]
    order_side = scene["actor"]-1
    counter_side = 1-order_side
    costs = prepared["parents"][COUNTER]
    charges = [before["kredits"][counter_side], *(s["after"]["kredits"][counter_side] for s in row["setup"])]
    armed = len(charges) == 2
    require(row["setup"] == disabled["setup"] and all(s["played"] and not s["pending"] for s in row["setup"])
            and len(charges) in (2, 3) and charges[0]-charges[1] == costs["countermeasure"]["cost"]
            and (armed or charges[-1] == charges[0])
            and before["kredits"][order_side]-after["kredits"][order_side] == costs["order"]["cost"]
            and after["kredits"] == disabled["after"]["kredits"], "activation_or_payment")
    draws = [[dict(source=c["source"], ids=c["result"]) for c in branch["calls"] if c["fn"] == DRAW]
             for branch in (row, disabled)]
    for branch in (row, disabled):
        readiness = [c["result"] for c in branch["calls"] if c["source"] == trigger and c["fn"] == "ShouldGotchaTrigger"]
        check(readiness, [armed], "counter_readiness")
        check([branch["after"]["played"], branch["after"]["stop"]], [[], True] if armed else [[51], False],
              "counter_did_not_block")
    source = trigger if armed else 51
    top = before["decks"][counter_side if armed else order_side]
    check(draws[1], [dict(source=source, ids=top[:1 if armed else 2])], "unexpected_control_draw")
    nested = draws[0] != draws[1]
    if nested:
        require(armed and scene["owner"] != scene["actor"], "unexpected_nested_draw")
        check(draws[0], [dict(source=31, ids=top[:1]), dict(source=trigger, ids=top[1:2])],
              "draw_order_changed")
    return dict(instance=trigger, armed=armed, credits=charges, ordered=[s["ordered"] for s in row["setup"]],
                intercepted=after["stop"], draws=draws[0], control_draws=draws[1], nested=nested,
                turn_boundary_simulated=False)


def _settlement(prepared, receipt, row, disabled, baseline):
    scene, target = receipt["scene"], receipt["target"]
    desc = prepared["tested"][scene["name"]]
    before, after, off = row["before"], row["after"], disabled["after"]
    event = scene["event"]
    index = scene["actor"] - 1
    delta = _changes(off, after)
    actor = scene["subject"]
    incoming = [c for c in row["calls"] if c["source"] != 31]
    activation = _activation(prepared, scene, row, disabled) if scene["counter"] else None
    extra = resolved = 0
    if event in (DEPLOY, DEATH):
        witness = prepared["parents"][event]
        amount = witness["amount"]
        delivered = target["deliveries"]
        extra = delivered[0]["outputs"]["TriggerMultiple"] if delivered else 0
        resolved = sum(c["fn"] == "DamageCard" for c in incoming)
        control = [c for c in disabled["calls"] if c["source"] == actor and c["fn"] == "DamageCard"]
        require(resolved == 1 + extra and len(control) == 1 and before["hq"][index] - off["hq"][index] == amount,
                "missing_source_resolution")
        if extra:
            require(len(delivered) == (2 if event == DEATH else 1)
                    and off["hq"][index]-after["hq"][index] == amount and
                    all(not d["changes"] for d in delivered), "unconfirmed_repeat")
        if event == DEPLOY:
            require(after["played"] == off["played"] == [actor]
                    and before["kredits"][index]-after["kredits"][index] == baseline.state.cards[actor]["cost"]
                    and after["kredits"] == off["kredits"], "deployment_not_paid_once")
        else:
            require(after["destroyed"] == off["destroyed"] == [actor], "destruction_not_recorded_once")
    physical = any(set(ch["values"]) & {"attack", "defense", "cost", "created", "zone", "words"}
                   for ch in delta)
    require(physical == receipt["transition_observed"] and (not physical or target["reached"]),
            "missing_control_contrast")
    if physical and not extra:
        effect = target["deliveries"][0]["changes"]
        if activation and activation["nested"]:
            check([c["id"] for c in effect], activation["draws"][0]["ids"], "wrong_observer_draw")
            check([c["id"] for c in delta], activation["draws"][1]["ids"], "wrong_deck_delta")
        else:
            check(delta, effect, "change_outside_callback")
    receipt["settlement"] = dict(
        changes=delta, created=[c["id"] for c in delta if "created" in c["values"]],
        dependencies=desc["required"] + [k for k in (scene["parent"], scene["counter"]) if k],
        activation=activation, synthetic_counter=event == COUNTER and not scene["counter"],
        hq=[before["hq"], after["hq"]], muted_hq=off["hq"],
        credits=[before["kredits"][index], after["kredits"][index]],
        paid=before["kredits"][index] - after["kredits"][index], played=after["played"],
        destroyed=after["destroyed"], resolutions=resolved, extra=extra, incoming=incoming,
        visible=[], decks=after["decks"], random=baseline.state.random, cursor=after["cursor"],
        after_control_sha256=digest(off))
    receipt.update(checked=physical, negative_verified=not physical,
                   mirror_sha256=digest([_normalized(s) for s in (before, after, off)]
                                      + [row["trace"], disabled["trace"], extra, resolved]))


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
        touched = _evidence(receipt, row, disabled, scene)
        baseline = Model(prepared, scene, seed, "native")
        baseline.evaluate(row)
        Model(prepared, dict(scene, muted=True), seed, "native").evaluate(disabled)
        for mode, trial in zip(("spawn0", "spawn1"), variants):
            other = Model(prepared, scene, seed, mode)
            other.evaluate(trial)
            for field in ("before", "after", "trace", "events", "setup"):
                check(row[field], trial[field], "output_affects_" + field)
        experiment.update(matched=True, assumptions=sorted(baseline.assumptions),
                          native_unimplemented=row["unimplemented_calls"],
                          alternative_outputs=variants[0]["effects"], high_outputs=variants[1]["effects"],
                          control_touched=touched)
        _settlement(prepared, receipt, row, disabled, baseline)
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
        required = group["source"]["negatives"]
        if rows[0]["scene"]["counter"]:
            label = rows[0]["scene"]["case"]
            required = ["play_suppressed", label.replace("play", "play_unarmed")]
            required += ["play_" + k for k in group["source"]["negatives"] if k in ("ordinary", "hidden")]
            required.append(label.removesuffix("_hand") if label.endswith("_hand") else label + "_hand")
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
