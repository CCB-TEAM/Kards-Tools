"""Isolate only the selected card and entry. Distinguish nested removals, overflow and no-effect calls."""
from collections import defaultdict
from copy import deepcopy

from ..bytecode import require
from ..reveal_contexts.evidence import _changes, _record
from ..reveal_contexts.state import check, ref
from ..storage import digest
from .declarations import COST, DEATH, ERRORS, LEAVE, OTHER, REAPPLY, RESET
from .operations import Model


def _normalize(scene, state):
    view = deepcopy(state)
    if scene["owner"] == 2:
        for key in ("decks", "kredits", "maximum", "hq"):
            view[key].reverse()
        view["active"] = 3-view["active"]
        for card in view["cards"]:
            card["owner"] = 3-card["owner"]
            if 1 <= card["zone"] <= 6:
                card["zone"] += 1 if card["zone"] % 2 else -1
        for key in ("teams", "lost", "restricted"):
            view["exits"][key].reverse()
        for item in view["exits"]["restrictions"]:
            item["owner"] = 3-item["owner"]
    return digest(view)


def _differences(old, new):
    delta = [d for d in _changes(old, new) if set(d["values"]) != {"variables"}]
    limits = {k: [old["exits"][k], new["exits"][k]]
              for k in ("capacity", "limiters", "restrictions", "restricted") if old["exits"][k] != new["exits"][k]}
    if limits:
        c = next(c for c in new["cards"] if c["id"] == 31)
        delta.append(dict(id=31, owner=c["owner"], zone=c["zone"], scope="game_state", values=limits))
    return delta


def _isolate(receipt, row, disabled):
    scene, target = receipt["scene"], receipt["target"]
    def windows(r):
        return sorted((w for w in r["events"] if w["source"] == 31 and w["entry"] == scene["event"]),
                      key=lambda w: w["start"])
    active, skipped = windows(row), windows(disabled)
    for key in ("before", "ready", "fn", "actor", "args", "result"):
        check(row[key], disabled[key], "changed_stimulus:" + key)
    target.update(reached=bool(active), subject=active[0]["actor"] if active else None,
                  steps=[], calls=[], stores=[], deliveries=[], nested=[])
    if not active:
        check(row, dict(disabled, scene=scene), "unreached_entry_changed_result")
        return False
    require(len(skipped) == 1 and len(active) in (1, 2), "unverified_delivery_count")
    w, off = active[0], skipped[0]
    check(w["before"], off["before"], "wrong_control_window")
    require(not w["muted"] and off["muted"] and w["end"] > w["start"] and off["start"] == off["end"]
            and off["finish"] == off["begin"] and off["first_store"] == off["last_store"]
            and not off["outputs"], "entry_not_isolated")
    check(off["before"], off["after"], "skipped_window_changed")
    keys = ("actor", "args", "named", "controller", "inputs", "wanted", "source")
    check([w[k] for k in keys], [off[k] for k in keys], "wrong_recipient")
    target.update(args=w["args"], named=w["named"], cursor=[w["before"]["cursor"], w["after"]["cursor"]])
    for x in row["events"]:
        if x is w or w["start"] >= x["start"] or x["start"] >= w["end"]:
            continue
        require(x["end"] <= w["end"] and not x["muted"] and x["entry"] in (DEATH, OTHER),
                "unbound_recursive_callback")
        target["nested"].append({k: x[k] for k in (*keys, "entry", "start", "end", "begin", "finish")})
    require(len(target["nested"]) <= 1 and len(active) <= 1+len(target["nested"]), "unmeasured_nested_effect")
    record = {k: w[k] for k in (*keys, "outputs", "start", "end", "begin", "finish", "first_store", "last_store")}
    record.update(before_sha256=digest(w["before"]), after_sha256=digest(w["after"]),
                  changes=_differences(w["before"], w["after"]))
    target["deliveries"].append(record)
    for step in row["trace"][w["start"]:w["end"]]:
        target["steps"].append(step["pc"] if step["entry"] == scene["event"] and step["source"] == 31
                               else [step["entry"], step["pc"]])
    target["calls"].extend({k: c[k] for k in ("entry", "pc", "source", "fn", "receiver", "inputs", "result")}
                           for c in row["calls"][w["begin"]:w["finish"]])
    target["stores"] = row["stores"][w["first_store"]:w["last_store"]]
    return True


def _contrast(scene, desc, row, disabled, target):
    old, after, ready = disabled["after"], row["after"], row["ready"]
    delta = _differences(old, after)
    if not delta:
        for key in ("exits", "decks", "hq", "kredits", "played", "cursor", "seed"):
            check(old[key], after[key], "unexplained_difference:" + key)
        return [], False
    require(target["reached"] and target["steps"][0] == desc["entry"], "missing_entry")
    delivered = target["deliveries"][0]["changes"]
    kind = desc["kind"]
    if scene["event"] == LEAVE:
        # The callback is before the physical move. In both arms the source
        # must subsequently reach the same discard zone without changing the effect.
        require(scene["victim"] == 31 and scene["action"] == "Destroy"
                and all(next(c for c in s["cards"] if c["id"] == 31)["zone"] == 8 for s in (old, after))
                and all(c["zone"] == scene["owner"]+4 for c in delivered if c["id"] == 31), "wrong_leave_order")
        delivered = [dict(c, zone=8) if c["id"] == 31 else c for c in delivered]
    if kind == "unbuff":
        # Suppression also clears the source's own fields without a callback.
        # Only the independently retained change on the adjacent unit counts.
        require([d["id"] for d in delivered] == [2, 31] and all(
                not next(c for c in state["cards"] if c["id"] == 31)["fields"] for state in (old, after)),
                "suppression_cleanup_not_shared")
        delivered = [delivered[0]]
    check(delta, delivered, "no_persistent_contrast")
    was = {c["id"]: c for c in old["cards"]}
    now = {c["id"]: c for c in after["cards"]}
    side = scene["owner"]-1
    changed = {d["id"] for d in delta}
    if kind == "purge":
        key = desc["field"]["key"]
        require(scene["event"] == RESET and scene["case"] == "primed" and changed == {31}
                and set(delta[0]["values"]) == {"fields"} and key in was[31]["fields"]
                and key not in now[31]["fields"], "wrong_cleared_key")
        calls = target["calls"]
        pos, = (i for i, c in enumerate(calls) if c["fn"] == "JSON_Clear" and c["inputs"] == [ref(31), key]
                and c["result"] is True)
        require(any(c["fn"] == "PersistCustomFields" and c["inputs"] == [31, False] for c in calls[pos+1:]),
                "field_clear_not_persisted")
    elif kind == "unbuff":
        require(changed == {2} and was[2]["attack"]-now[2]["attack"] == 2 and not now[2]["buffs"]
                and was[2]["buffs"][0]["id"] == 31, "unconfirmed_adjacent_removal")
    elif kind == "reapply":
        require(scene["event"] == REAPPLY and target["subject"] == 51 and target["args"] == [ref(51), 51]
                and changed == {51} and now[51]["zone"] == scene["owner"]+2,
                "unexpected_reset_target")
        if now[51]["cipher"] != was[51]["cipher"]:
            require(now[51]["cipher"] == was[51]["cipher"]+1 and not now[51]["buffs"], "unexpected_reset_cipher")
        else:
            buff, = now[51]["buffs"]
            call, = (c for c in target["calls"] if c["fn"] == COST)
            # A fixed-cost effect may lower or raise the cost. Require the full
            # adjustment on the reset instance and the unchanged-cost control.
            require(buff["id"] == 31 and call["inputs"][:3] == [ref(51), 31, buff["cost"]]
                    and now[51]["cost"] == max(0, was[51]["cost"] + buff["cost"])
                    and (now[51]["cost"] == 4 != was[51]["cost"] if desc["binding"]["costs"]
                         else now[51]["cost"] < was[51]["cost"]), "unexpected_reset_cost")
    elif kind in ("counter", "history"):
        require(changed == {31} and set(delta[0]["values"]) == {"fields"}, "unexpected_counter_effect")
        calls = target["calls"]
        setter = "JSON_AddToIntArray" if kind == "history" else "JSON_SetInt"
        pos, = (i for i, c in enumerate(calls) if c["fn"] == setter)
        args = calls[pos]["inputs"]
        require(args[0] == ref(31) and args[1] not in was[31]["fields"]
                and any(c["fn"] == "PersistCustomFields" and c["inputs"] == [31, False] for c in calls[pos+1:]),
                "counter_not_persisted")
        expected = dict(type=5, value="51") if kind == "history" else dict(type=3, value="1")
        check(now[31]["fields"][args[1]], expected, "wrong_persisted_counter")
    elif kind in ("capacity", "restriction"):
        key = "capacity" if kind == "capacity" else "restricted"
        check(old["exits"][key], ready["exits"][key], "control_removed_restriction")
        check(after["exits"][key], row["before"]["exits"][key], "restriction_not_removed")
        require(ready["played"] == [31] and ready["exits"][key] != after["exits"][key],
                "unverified_restriction_lifecycle")
    elif kind in ("cascade", "retaliation"):
        other = 51 if kind == "cascade" else 42
        require(len(target["nested"]) == 1 and after["exits"]["all"] == [scene["victim"], other]
                and old["exits"]["all"] == [scene["victim"]] and now[other]["zone"] == 8
                and was[other]["zone"] in (5, 6), "recursive_exit_missing")
    elif kind in ("copies", "faction"):
        require(len(changed) == 1, "unknown_random_result")
        uid, = changed
        expected = [6] if scene["case"] == "single" else [6, 8]
        selection, = (x for x in target["calls"] if x["fn"] == "GetRandomCard")
        check(selection["inputs"], [[ref(key) for key in expected], False], "incomplete_candidates")
        require(selection["result"] == ref(uid) and uid in expected and now[uid]["zone"] == scene["owner"]+2
                and was[uid]["zone"] == scene["owner"] and after["cursor"] > old["cursor"],
                "not_selected_instance")
    elif kind in ("seen", "covert", "killer_draw", "copy", "generate"):
        uid = 9001 if kind in ("copy", "generate") else 6
        require(changed == {uid} and now[uid]["zone"] == (8 if scene["full"] else scene["owner"]+2),
                "wrong_hand_result")
    elif kind == "discount":
        require(changed == {4, 8} and all(now[i]["cost"] == was[i]["cost"]-1 for i in changed),
                "wrong_discount_targets")
    elif kind == "killer_spawn":
        require(changed == {2, 31, 9001} and now[9001]["name"] == desc["child"] and now[9001]["slot"] == 2
                and now[31]["guarded"] and now[2]["guarded"], "unexpected_placement")
    elif kind == "untag":
        require(ready["played"] == [31] and changed == {6, 31} and "__customGameplayTags" not in now[6]["fields"]
                and "__customGameplayTags" in was[6]["fields"], "missing_deck_tag")
    elif kind in ("lost", "move", "killer_defense"):
        expected = list(old["hq"])
        if kind in ("move", "killer_defense"):
            expected[side] += 2
        if kind in ("move", "lost"):
            expected[1-side] -= 2 if kind == "move" else scene["loss"]
        check(after["hq"], expected, "wrong_hq_contrast")
    elif kind == "immune":
        require(changed == {1, 31} and "Immune" in was[1]["words"] and "Immune" not in now[1]["words"],
                "missing_immunity")
    else:
        raise ValueError("unbound_contrast")
    return delta, kind in ("counter", "history", "purge")


def _settlement(prepared, receipt, row, disabled, model):
    scene, target = receipt["scene"], receipt["target"]
    desc = prepared["tested"][scene["name"]]["events"][scene["event"]]
    side = scene["owner"]-1
    before, ready, after, off = row["before"], row["ready"], row["after"], disabled["after"]
    if scene["parent"]:
        require(ready["played"] == [31] and before["kredits"][side]-ready["kredits"][side]
                == model.state.cards[31]["cost"] > 0 and not before["played"], "unconfirmed_paid_setup")
    check(ready["kredits"], after["kredits"], "unexpected_payment")
    delta, field_only = _contrast(scene, desc, row, disabled, target)
    deps = sorted(set(desc["required"] + scene["deck"] + scene["hand"] + [scene["witness"]]))
    receipt["settlement"] = dict(
        changes=delta, created=[d["id"] for d in delta if "created" in d["values"]], incoming=[],
        subjects=[scene["victim"]], dependencies=deps, categories={k: prepared["categories"][k] for k in deps},
        hq=[before["hq"], after["hq"]], credits=[before["kredits"][side], after["kredits"][side]],
        paid=before["kredits"][side]-after["kredits"][side], played=after["played"],
        decks=after["decks"], cursor=after["cursor"], random=model.state.random, visible=[],
        hands=[[c["id"] for c in model.state.hand(team)] for team in (1, 2)],
        active_result=row["result"], muted_result=disabled["result"], ready_sha256=digest(ready),
        after_control_sha256=digest(off), kind=desc["kind"], moves=row["moves"], control_moves=disabled["moves"],
        initial=ready["exits"], resolved=after["exits"], muted=off["exits"],
        internal_changes_only=not delta and bool(_changes(off, after)))
    receipt["transition_observed"] = bool(delta)
    if any(x["custom"] for x in (row, disabled)):
        receipt["issues"].append("opaque_name_read")
        return
    overflow = scene["full"] and bool(delta)
    receipt.update(checked=bool(delta) and not overflow, negative_verified=not delta, overflow_only=overflow,
                   counterOnly=field_only,
                   mirror_sha256=digest([_normalize(scene, s) for s in (before, ready, after, off)] +
                                        [row["trace"], disabled["trace"]]))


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
            for field in ("before", "ready", "after", "trace", "moves"):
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
    if desc["kind"] in ("purge", "unbuff"):
        return (["unprimed", "unrelated", "bystander"]
                + (["away"] if "IsSideActive" in desc["scope"]["functions"] else []))
    if desc["kind"] == "reapply":
        return (["enemy", "off_board", "suppressed"]
                + (["different"] if desc["binding"]["target_filter"] else [])
                + (["cost4"] if desc["binding"]["costs"] else []))
    return {
        "seen": ["unseen", "full", "suppressed"], "covert": ["concealed", "revealed_full", "revealed_suppressed"],
        "copies": ["empty", "suppressed"], "faction": ["empty", "suppressed"], "discount": ["wrong", "suppressed"],
        "copy": ["home", "away_full", "away_suppressed"], "generate": ["full", "suppressed"],
        "lost": ["none", "suppressed"], "cascade": ["different", "suppressed"],
        "history": ["enemy", "different"], "counter": ["different"],
        "killer_draw": ["unrelated", "suppressed", "full"], "killer_defense": ["unrelated", "suppressed"],
        "killer_spawn": ["unrelated", "suppressed"], "retaliation": ["different", "enemy", "suppressed"],
        "move": ["destroy", "suppressed", "off_board"],
        "capacity": ["unprimed", "bystander"], "restriction": ["unprimed", "bystander"],
        "immune": ["unprimed", "bystander"], "untag": ["unprimed", "bystander"],
    }[desc["kind"]]


def pair(group):
    cases = defaultdict(list)
    for sample in group["samples"]:
        sample.update(accepted=False, grade="red")
        cases[sample["scene"]["event"], sample["scene"]["case"]].append(sample)

    def mirrored(rows):
        return (len(rows) == 2 and {x["scene"]["owner"] for x in rows} == {1, 2}
                and all(not x["issues"] and x.get("mirror_sha256") and x["experiment"]["matched"]
                        and x["scene"]["name"] == group["name"] and x["target"]["source"] == x["scene"]["subject"]
                        and x["target"]["event"] == x["scene"]["event"]
                        and x["target"]["entry"] == group["source"]["events"][x["scene"]["event"]]["entry"]
                        for x in rows)
                and rows[0]["mirror_sha256"] == rows[1]["mirror_sha256"])

    def control(sample):
        overflow = sample.get("overflow_only")
        return not sample["checked"] and (
            sample["negative_verified"] and not sample["transition_observed"] and not overflow
            or overflow and sample["transition_observed"] and sample["scene"]["full"]
            and sample["scene"]["case"].endswith("full") and not sample["negative_verified"])

    for (entry, _), rows in cases.items():
        if not any(r["checked"] for r in rows):
            continue
        required = negatives(group["source"]["events"][entry])
        controls = [cases.get((entry, case), []) for case in required]
        reason = None
        if not (mirrored(rows) and all(r["checked"] and r["transition_observed"] and not r["negative_verified"]
                                      and not r["scene"]["full"] and not r.get("overflow_only") for r in rows)):
            reason = "missing_or_divergent_mirror"
        elif not all(mirrored(c) and all(control(s) for s in c) for c in controls):
            reason = "incomplete_negative"
        for sample in rows:
            sample["experiment"]["required_negatives"] = required
            if reason:
                if reason not in sample["issues"]:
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
