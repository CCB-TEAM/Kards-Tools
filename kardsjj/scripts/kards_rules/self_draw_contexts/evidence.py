"""Compare exact instance windows, post-action query results and mirrored controls."""
from collections import defaultdict
from copy import deepcopy

from ..bytecode import require
from ..reveal_contexts.evidence import _changes, _classify, _record
from ..reveal_contexts.state import check
from ..storage import digest
from .declarations import ADD, BLOCK, CREATE, DECK, DRAW, ERRORS, REMOVE, SPAWN
from .operations import Model


def _windows(row, scene):
    return [w for w in row["events"] if w["source"] == scene["subject"] and w["entry"] == scene["event"]]


def _normalize(scene, state):
    view = deepcopy(state)
    if scene["owner"] == 2:
        for key in ("decks", "kredits", "maximum", "hq"):
            view[key].reverse()
        view["active"] = 3-view["active"]
        for c in view["cards"]:
            c["owner"] = 3-c["owner"]
            if 1 <= c["zone"] <= 6:
                c["zone"] += 1 if c["zone"] % 2 else -1
    return digest(view)


def _isolate(receipt, row, disabled):
    scene, target = receipt["scene"], receipt["target"]
    active, skipped = _windows(row, scene), _windows(disabled, scene)
    for key in ("before", "ready", "fn", "actor", "args", "result"):
        check(row[key], disabled[key], "changed_stimulus:" + key)
    count = 0 if scene["full"] and scene["event"] == DRAW else scene["count"]
    require(len(active) == len(skipped) == count, "incorrect_delivery_count")
    target.update(reached=bool(active), subject=active[0]["actor"] if active else None,
                  steps=[], calls=[], stores=[], deliveries=[])
    if not active:
        check(row, dict(disabled, scene=scene), "unreached_entry_changed_result")
        return False
    target.update(args=active[0]["args"], named=active[0]["named"],
                  cursor=[active[0]["before"]["cursor"], active[-1]["after"]["cursor"]])
    check(active[0]["before"], skipped[0]["before"], "wrong_control_window")
    for w, off in zip(active, skipped, strict=True):
        require(not w["muted"] and off["muted"] and w["end"] > w["start"] and off["start"] == off["end"]
                and off["finish"] == off["begin"] and off["first_store"] == off["last_store"]
                and not off["outputs"], "entry_not_isolated")
        check(off["before"], off["after"], "skipped_window_changed")
        keys = ("actor", "args", "named", "controller", "inputs", "wanted", "source")
        check([w[k] for k in keys], [off[k] for k in keys], "wrong_recipient")
        record = {k: w[k] for k in (*keys, "outputs", "start", "end", "begin", "finish", "first_store", "last_store")}
        record.update(before_sha256=digest(w["before"]), after_sha256=digest(w["after"]),
                      changes=_changes(w["before"], w["after"]))
        target["deliveries"].append(record)
        for step in row["trace"][w["start"]:w["end"]]:
            require(step["source"] == scene["subject"], "unexpected_nested_source")
            target["steps"].append(step["pc"] if step["entry"] == scene["event"]
                                   else [step["entry"], step["pc"]])
        target["calls"].extend({k: c[k] for k in ("entry", "pc", "fn", "receiver", "inputs", "result")}
                               for c in row["calls"][w["begin"]:w["finish"]])
        target["stores"].extend(row["stores"][w["first_store"]:w["last_store"]])
    return True


def _contrast(scene, kind, row, disabled, target, delta):
    uid = scene["subject"]
    observed = bool(delta)
    affected = {d["id"] for delivery in target["deliveries"] for d in delivery["changes"]}
    require({d["id"] for d in delta} <= affected, "post_effect_not_in_entry")
    if kind == "copy" and observed and not any("fields" in d["values"] for d in delta):
        # Writing False into the VM's private scratch variable is not a persisted change.
        require(len(delta) == 1 and delta[0]["id"] == uid, "wrong_copy_scratch")
        check(delta[0]["values"], {"variables": [{}, {"dragonSlayerPlayed": False}]}, "unknown_copy_scratch")
        require(row["legality"] == disabled["legality"], "scratch_changed_legality")
        return False
    if not observed:
        for key in ("after", "legality", "readings"):
            check(row[key], disabled[key], "unexplained_contrast")
        return False
    if kind in ("cost", "guard"):
        require([d["id"] for d in delta] == [uid], "changed_other_instance")
        on, off = row["legality"], disabled["legality"]
        require(on and off and on["id"] == off["id"] == uid, "missing_native_can_play")
        if kind == "cost":
            require(on["can_play"] and not off["can_play"] and on["cost"]+3 == off["cost"]
                    and set(delta[0]["values"]) == {"cost", "base_cost", "buffs"}, "cost_is_not_decisive")
        else:
            require(not on["can_play"] and off["can_play"] and on["reason"] == "must_be_first_unit_deployed"
                    and off["reason"] == "" and set(delta[0]["values"]) == {"variables"}
                    and row["ready"]["played"] == [51], "unconfirmed_play_block")
            for raw in (row, disabled):
                query, = (w for w in raw["events"] if w["entry"] == BLOCK and w["source"] == uid)
                require(query["outputs"]["blocked"] is not raw["legality"]["can_play"]
                        and query["outputs"]["reason"] == raw["legality"]["reason"], "wrong_block_output")
    elif kind == "copy":
        require(scene["event"] == CREATE and [d["id"] for d in delta] == [uid], "creation_already_wrote_field")
        physical, fields = _classify(delta, row["after"], disabled["after"], target["calls"])
        require(fields and not physical, "copy_marker_not_persisted")
    else:
        require(kind == "tag" and scene["event"] == DECK and scene["actor"] == scene["owner"]
                and len(row["readings"]) == scene["count"], "unverified_tag_route")
        for i, (on, off) in enumerate(zip(row["readings"], disabled["readings"], strict=True)):
            top = i+7
            check(on, dict(top=top, tagged=[top]), "tag_missing_on_new_top")
            check(off, dict(top=top, tagged=[6] if scene["prime"] else []), "incorrect_untagged_control")
        tag_calls = [(c["fn"], c["inputs"][1]) for c in target["calls"] if c["fn"] in (ADD, REMOVE)]
        sequence = ([(REMOVE, 6)] if scene["prime"] else []) + [(ADD, 7)]
        check(tag_calls, sequence + ([(REMOVE, 7), (ADD, 8)] if scene["count"] == 2 else []),
              "incorrect_tag_transfer")
    return True


def _settlement(prepared, receipt, row, disabled, model):
    scene = receipt["scene"]
    desc = prepared["tested"][scene["name"]]["events"][scene["event"]]
    side = scene["owner"]-1
    before, ready, after, off = row["before"], row["ready"], row["after"], disabled["after"]
    delta = _changes(off, after)
    deps = scene["deck"] or ([scene["witness"]] if scene["witness"] else [])
    if scene["parent"]:
        require(ready["played"] == [51] and before["kredits"][side]-ready["kredits"][side]
                == model.state.cards[51]["cost"] > 0 and not before["played"], "unconfirmed_history")
    check(ready["kredits"], after["kredits"], "extra_payment")
    observed = _contrast(scene, desc["kind"], row, disabled, receipt["target"], delta)
    if scene["full"] and scene["event"] in (DRAW, SPAWN):
        require(not observed and not row["legality"] and model.state.cards[scene["subject"]]["zone"] == 8,
                "overflow_still_playable")
    receipt["settlement"] = dict(
        changes=delta, created=[], incoming=[c for c in row["calls"] if c["source"] == 51],
        subjects=[scene["subject"]], dependencies=deps, categories={k: prepared["categories"][k] for k in deps},
        hq=[before["hq"], after["hq"]], credits=[before["kredits"][side], after["kredits"][side]],
        paid=before["kredits"][side]-after["kredits"][side], played=after["played"],
        decks=after["decks"], cursor=after["cursor"], random=model.state.random, visible=[],
        hands=[[c["id"] for c in model.state.hand(team)] for team in (1, 2)],
        active_result=row["result"], muted_result=disabled["result"], ready_sha256=digest(ready),
        after_control_sha256=digest(off), legality=row["legality"], control_legality=disabled["legality"],
        queries=[dict(source=w["source"], entry=BLOCK, outputs=w["outputs"]) for w in row["events"]
                 if w["entry"] == BLOCK],
        tag_reads=row["readings"], control_tag_reads=disabled["readings"], kind=desc["kind"],
        internal_changes_only=not observed and bool(delta))
    receipt.update(checked=observed, transition_observed=observed, negative_verified=not observed,
                   counterOnly=observed and desc["kind"] == "copy",
                   mirror_sha256=digest([_normalize(scene, s) for s in (before, ready, after, off)] +
                                        [row["trace"], disabled["trace"], row["legality"], disabled["legality"],
                                         row["readings"], disabled["readings"]]))


def assess(prepared, scene, active, control, variants, seed):
    desc = prepared["tested"][scene["name"]]["events"][scene["event"]]
    row, disabled = active[0], control[0]
    experiment = dict(active=[digest(x) for x in active], muted=[digest(x) for x in control],
                      scalar=[digest(x) for x in variants], matched=False, registration_inferred=True,
                      disabled_entry_only=True, live_verified=False)
    receipt = dict(scene=scene, target=dict(event=scene["event"], entry=desc["entry"], source=scene["subject"]),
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
        baseline = Model(prepared, scene, seed, "native")
        baseline.evaluate(row)
        Model(prepared, dict(scene, muted=True), seed, "native").evaluate(disabled)
        for mode, trial in zip(("spawn0", "spawn1"), variants):
            Model(prepared, scene, seed, mode).evaluate(trial)
            for field in ("before", "ready", "after", "trace", "legality", "readings"):
                check(row[field], trial[field], "output_affects_" + field)
            # Extra output stores alter only the per-window store offsets. The independent
            # replay has already matched every offset, binding and value for each mode.
            def windows(r):
                return [{k: v for k, v in w.items() if k not in ("first_store", "last_store")} for w in r["events"]]
            check(windows(row), windows(trial), "output_affects_events")
        experiment.update(matched=True, assumptions=sorted(baseline.assumptions),
                          native_unimplemented=row["unimplemented_calls"], opaque_field_reads=row["custom"],
                          alternative_outputs=variants[0]["effects"], high_outputs=variants[1]["effects"],
                          control_touched=touched)
        _settlement(prepared, receipt, row, disabled, baseline)
    except ERRORS as exc:
        receipt["issues"].append(str(exc) if isinstance(exc, ValueError) else "incomplete_observation")
    return receipt


def negatives(desc):
    if desc["kind"] == "cost":
        return ["below", "opponent", "empty", "full"]
    if desc["kind"] == "guard":
        return ["empty", "full"]
    if desc["kind"] == "copy":
        return ["unmarked", "opponent", "none"]
    return ["opponent", "hand" if "IsLocatedOnBoard" in desc["scope"]["functions"] else "expired"]


def pair(group):
    cases = defaultdict(list)
    for sample in group["samples"]:
        sample.update(accepted=False, grade="red")
        cases[sample["scene"]["event"], sample["scene"]["case"]].append(sample)

    def mirrored(rows):
        return (len(rows) == 2 and {x["scene"]["owner"] for x in rows} == {1, 2}
                and all(not x["issues"] and x.get("mirror_sha256") and x["experiment"]["matched"]
                        and x["scene"]["name"] == group["name"] and x["target"]["source"] == x["scene"]["subject"]
                        and x["target"]["event"] == x["scene"]["event"] for x in rows)
                and rows[0]["mirror_sha256"] == rows[1]["mirror_sha256"])

    for (entry, _), rows in cases.items():
        if not any(r["checked"] for r in rows):
            continue
        required = negatives(group["source"]["events"][entry])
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
    group.update(accepted=bool(passed), accepted_count=len(passed),
                 counterOnly=bool(passed) and all(s["counterOnly"] for s in passed),
                 accepted_events=sorted({s["target"]["event"] for s in passed}),
                 checked_count=sum(s["checked"] for s in group["samples"]),
                 observed=sum(s["transition_observed"] for s in group["samples"]))
