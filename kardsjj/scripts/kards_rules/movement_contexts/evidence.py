"""Require causal changes, successful mirror pairs and rejected/neutral controls for each event."""
from collections import defaultdict
from copy import deepcopy

from ..bytecode import require
from ..reveal_contexts.evidence import _changes, _record
from ..reveal_contexts.state import check, ref
from ..storage import digest
from .declarations import ADVANCE, BACK, CONTROL, ERRORS, FRONT, MOVE, PLAY, RETREAT, SPAWN, WATCH
from .operations import Model


def _normalize(scene, data):
    result = deepcopy(data)
    if scene["owner"] == 2:
        for side in ("kredits", "maximum", "decks", "hq"):
            result[side].reverse()
        for field in ("front", "active"):
            if result[field]:
                result[field] = 3-result[field]
        for card in result["cards"]:
            card["owner"] = 3-card["owner"]
            if 1 <= card["zone"] <= 6:
                card["zone"] += 1 if card["zone"] % 2 else -1
    return digest(result)


def _visible(old, new):
    # Ignore scratch variables, even when a branch writes one together with an attack change.
    delta = _changes(old, new)
    for item in delta:
        item["values"].pop("variables", None)
    return [d for d in delta if d["values"]]


def _isolate(receipt, row, disabled):
    scene, target = receipt["scene"], receipt["target"]
    for key in ("before", "actor", "fn", "args", "handled", "result", "declined", "retry"):
        check(row[key], disabled[key], "changed_stimulus:" + key)
    events = [w for w in row["events"] if w["source"] == 31 and w["entry"] == scene["event"]]
    target.update(reached=bool(events), steps=[], calls=[], stores=[], nested=[], deliveries=[])
    if not events:
        check(row, dict(disabled, scene=scene), "unreached_entry_changed_result")
        return False
    active, = events
    control, = disabled["events"]
    fields = ("entry", "args", "actor", "source", "controller", "named", "inputs", "wanted", "before")
    check([active[k] for k in fields], [control[k] for k in fields], "wrong_muted_callback")
    require(not active["muted"] and active["end"] > active["start"] == 0 and active["actor"] == scene["actor"]
            and control["muted"] and control["start"] == control["end"] == 0
            and control["begin"] == control["finish"] and control["first_store"] == control["last_store"]
            and not control["outputs"] and control["after"] == control["before"], "not_isolated")
    for e in row["events"]:
        if e is active:
            continue
        require(scene["event"] == FRONT and e["entry"] == MOVE and e["source"] == e["actor"] == 9001
                and not e["muted"] and active["start"] < e["start"] < e["end"] <= active["end"],
                "recursive_or_unknown_callback")
        target["nested"].append({k: e[k] for k in ("entry", "args", "actor", "source", "start", "end")})
    # This operation has no unrelated before/after program. Missing events or
    # re-entering the same callback are grounds to isolate the entire sample.
    require(len(target["nested"]) <= 1 and active["end"] == len(row["trace"]), "unbound_trace_tail")
    target.update(args=active["args"], named=active["named"], subject=active["actor"], outputs=active["outputs"],
                  deliveries=[dict(before_sha256=digest(active["before"]), after_sha256=digest(active["after"]),
                                   changes=_visible(active["before"], active["after"]))])
    for x in row["trace"]:
        target["steps"].append(x["pc"] if x["source"] == 31 and x["entry"] == scene["event"]
                               else [x["entry"], x["pc"]])
    target["calls"] = [{k: c[k] for k in ("source", "entry", "pc", "receiver", "fn", "inputs", "result")}
                       for c in row["calls"]]
    target["stores"] = row["stores"]
    return True


def _classify(scene, desc, target, after, off):
    delta = _visible(off, after)
    for key in ("active", "front", "spent", "played", "kredits", "turn", "maximum", "auto", "seed", "cursor", "hq"):
        check(off[key], after[key], "unexpected_shared_state_change:" + key)
    if not delta:
        check(after["decks"], off["decks"], "unaccounted_draw")
        return [], "neutral"
    require(target["reached"] and target["steps"][0] == desc["entry"], "no_callback")
    check(delta, target["deliveries"][0]["changes"], "no_persistent_contrast")
    kind = desc["kind"]
    changes = {d["id"]: d["values"] for d in delta}
    old, now = ({c["id"]: c for c in state["cards"]} for state in (off, after))
    c = now[31]
    if kind == "advance":
        require(changes[31]["attack"][1] == old[31]["attack"]+1 and c["zone"] == 7, "missing_advance_buff")
    elif kind in ("line_count", "adjacent_faction", "adjacent_guard"):
        require(set(changes) == {31} and c["attack"] == old[31]["attack"]+(2 if kind == "adjacent_guard" else 1)
                and c["buffs"][0]["id"] == 31, "unattributed_attack")
        if kind == "adjacent_guard":
            require(c["guarded"], "no_guard_adjacent")
    elif kind == "adjacent_attack":
        neighbor = 52 if scene["event"] == MOVE else 51
        if scene["case"] == "different":
            require(set(changes) == {31} and set(changes[31]) == {"fields"}
                    and c["fields"][scene["prior_list"]] == dict(type=5, value=""), "unexpected_neighbor")
        else:
            require(set(changes) == {31, neighbor} and now[neighbor]["attack"] == old[neighbor]["attack"]+2
                    and now[neighbor]["buffs"][0]["id"] == 31
                    and c["fields"][scene["prior_list"]] == dict(type=5, value=str(neighbor)),
                    "wrong_neighbor")
    elif kind == "opposing":
        require(now[51]["owner"] != scene["owner"] and set(changes) == {31}
                and all(c[k] == old[31][k]+1 for k in ("defense", "max", "attack")),
                "wrong_friendly_modification")
    elif kind == "support":
        require(set(changes) == {1, 31} and c["words"] == ["Ambush", "Guard"]
                and c["abilities"].get("guard") == [31] and now[1]["guarded"] and not old[1]["guarded"],
                "missing_protection")
    elif kind == "covert":
        require(set(changes) == {31} and set(changes[31]) == {"fields"} and not c["revealed"]
                and list(c["fields"].values()) == [dict(type=3, value=str(after["turn"]))],
                "wrong_arrival_field")
    elif kind == "next":
        call, = (x for x in target["calls"] if x["fn"] == SPAWN)
        child = now[9001]
        require(set(changes) == {9001} and call["result"] == 9001 and len(target["nested"]) == 1
                and child["name"] == desc["child"] and child["owner"] == c["owner"]
                and child["zone"] == c["zone"] == 7 and child["slot"] == c["slot"]+1
                and child["buffs"][0]["id"] == 9001 and child["buffs"][0]["attack"] == 1,
                "unconfirmed_created_unit")
    elif kind == "take":
        require(set(changes) == {31} and old[31]["zone"] == scene["owner"]+2 and c["zone"] == 7
                and c["slot"] == 1 and target["args"] == [51, 0, c["owner"]] and after["front"] == c["owner"]
                and not after["played"], "unknown_free_play")
    elif kind == "retreat":
        side = scene["owner"]
        require(set(changes) == {6} and old[6]["zone"] == side and now[6]["zone"] == (8 if scene["full"] else side+2)
                and off["decks"][side-1] == [6, 7] and after["decks"][side-1] == [7]
                and target["outputs"] == {"stopAction": False} and now[51]["zone"] == now[51]["owner"]+4,
                "unconfirmed_retreat_draw")
        if scene["full"]:
            return delta, "overflow"
    else:
        raise ValueError("unexpected_effect")
    if any("fields" in x and kind != "take" for x in changes.values()):
        calls = target["calls"]
        pos, = (i for i, x in enumerate(calls) if x["fn"] in ("JSON_SetInt", "JSON_SetIntArray"))
        require(any(x["fn"] == "PersistCustomFields" and x["inputs"] == [31, False] for x in calls[pos+1:]),
                "field_not_persisted")
    if kind == "adjacent_attack" and scene["case"] == "different":
        return delta, "history_only"
    return delta, "field" if kind == "covert" else "effect"


def _settle(prepared, receipt, row, muted, model):
    scene, desc = receipt["scene"], model.desc
    before, after, off = row["before"], row["after"], muted["after"]
    delta, kind = _classify(scene, desc, receipt["target"], after, off)
    actor = scene["actor"]
    first = next(x for x in before["cards"] if x["id"] == actor)
    last = next(x for x in after["cards"] if x["id"] == actor)
    side = first["owner"]-1
    cost = before["kredits"][side] - after["kredits"][side]
    if model.blocked:
        require(before == after and not row["moves"] and not row["events"] and not delta,
                "rejected_action_mutated_state")
    elif scene["action"] == ADVANCE:
        require(cost == first["operation"] == after["spent"] and row["retry"] is False
                and last["moved"] and last["zone"] == 7 and last["slot"] == scene["slot"],
                "unverified_advance")
    elif scene["action"] == PLAY:
        require(cost == first["cost"] and after["played"] == [actor], "unverified_payment")
    else:
        require(cost == 0 and first["zone"] == 7 and last["zone"] == first["owner"]+4, "unverified_retreat")
    deps = sorted(set(desc["required"]) | {x["name"] for x in scene["layout"]})
    receipt["settlement"] = dict(
        kind=desc["kind"], result=kind, changes=delta, blocked=model.blocked, paid=cost,
        quoted_cost=first["cost"] if scene["action"] == PLAY else first["operation"] if scene["action"] == ADVANCE else 0,
        actor=actor, owner=first["owner"], retry=row["retry"], front=[before["front"], after["front"]],
        slots=[first["slot"], last["slot"]], zones=[first["zone"], last["zone"]],
        remaining=[first["remaining"], last["remaining"]], spent=[before["spent"], after["spent"]],
        credits=[before["kredits"][side], after["kredits"][side]], played=after["played"],
        created=[d["id"] for d in delta if "created" in d["values"]], decks=after["decks"],
        subjects=[actor], dependencies=deps, categories={k: prepared["categories"][k] for k in deps},
        moves=row["moves"], control_moves=muted["moves"], after_control_sha256=digest(off),
        internal_changes_only=not delta and bool(_changes(off, after)))
    receipt["experiment"]["contrast_sha256"] = _contrast_digest(receipt)
    receipt.update(checked=kind in ("field", "effect"), negative_verified=kind=="neutral",
                   overflow_only=kind=="overflow", counterOnly=kind=="field", transition_observed=bool(delta),
                   mirror_sha256=digest([_normalize(scene, x) for x in (before, after, off)] +
                                        [row["trace"], muted["trace"]]))


def assess(prepared, scene, active, control, variants, seed):
    desc = prepared["tested"][scene["name"]]["events"][scene["event"]]
    row, off = active[0], control[0]
    exp = dict(active=[digest(r) for r in active], muted=[digest(r) for r in control],
               scalar=[digest(r) for r in variants], matched=False, disabled_entry_only=True,
               registration_inferred=True, live_verified=False, observed_events=len(row.get("events", [])))
    receipt = dict(scene=scene, target=dict(event=scene["event"], entry=desc["entry"], source=scene["subject"],
                                          program_sha256=desc["sha256"],
                                          local=desc["local"]), active=_record(row), control=_record(off),
                   experiment=exp, issues=[], checked=False, accepted=False, transition_observed=False,
                   negative_verified=False, counterOnly=False, grade="red", settlement={}, eligible=False, ok=False,
                   effect_verified=False, output_verified=False, live_verified=False)
    try:
        require(len(active) == len(control) == 2 and len(variants) == 3
                and exp["active"][0] == exp["active"][1] and exp["muted"][0] == exp["muted"][1]
                and exp["scalar"][0] == exp["scalar"][2], "unstable_observation")
        model = Model(prepared, scene, seed, "native")
        model.evaluate(row)
        Model(prepared, dict(scene, muted=True), seed, "native").evaluate(off)
        touched = _isolate(receipt, row, off)
        for mode, trial in zip(("spawn0", "spawn1"), variants):
            Model(prepared, scene, seed, mode).evaluate(trial)
            for field in ("before", "after", "trace", "moves"):
                check(row[field], trial[field], "output_affects_" + field)
            def windows(r):
                return [{k: v for k, v in w.items() if k not in ("first_store", "last_store")} for w in r["events"]]
            check(windows(row), windows(trial), "output_affects_events")
        exp.update(matched=True, assumptions=sorted(model.assumptions), control_touched=touched,
                   native_unimplemented=row["unimplemented_calls"], alternative_outputs=variants[0]["effects"],
                   high_outputs=variants[1]["effects"])
        _settle(prepared, receipt, row, off, model)
    except ERRORS as e:
        receipt["issues"].append(str(e) if isinstance(e, ValueError) else "incomplete_movement")
    return receipt


def _contrast_digest(sample):
    return digest([sample[k] for k in ("scene", "target", "active", "control", "settlement")])


def validate(sample, row):
    """Recheck a positive after deserializing, in addition to event_checks._broadcast."""
    scene, target, exp = sample["scene"], sample["target"], sample["experiment"]
    main, control, result = sample["active"], sample["control"], sample["settlement"]
    actor, event, action = scene["actor"], scene["event"], scene["action"]
    entries = row["local_events"] if event == BACK else row["entries"]
    require(sample["accepted"] and sample["checked"] and sample["grade"] == "yellow" and not sample["issues"]
            and not sample["overflow_only"] and not scene["muted"] and not scene["full"]
            and row["id"] == scene["name"] and target["local"] is (event == BACK)
            and target["event"] == event and target["entry"] == entries[event] == target["steps"][0]
            and target["source"] == scene["subject"] == 31 and target["program_sha256"] == row["program_sha256"]
            and target["subject"] == main["actor"] == control["actor"] == actor == result["actor"]
            and scene["name"] in result["dependencies"], "movement_source_changed")
    require(exp["matched"] and exp["control_touched"] and exp["disabled_entry_only"] and exp["required_negatives"]
            and exp["contrast_sha256"] == _contrast_digest(sample)
            and main["before_sha256"] == control["before_sha256"]
            and main["after_sha256"] != result["after_control_sha256"] == control["after_sha256"]
            and main["trace_sha256"] != control["trace_sha256"] == digest([])
            and event in main["entries"] and control["entries"] == [event]
            and action == main["fn"] == control["fn"] and main["args"] == control["args"]
            and main["result"] == control["result"] and len(target["deliveries"]) == 1
            and result["changes"] == target["deliveries"][0]["changes"] and result["changes"]
            and result["result"] in ("effect", "field") and sample["counterOnly"] == (result["result"] == "field")
            and not result["blocked"], "movement_contrast_changed")
    side, cost = result["owner"], result["paid"]
    require(side == scene["active"] and cost == result["quoted_cost"] == result["credits"][0]-result["credits"][1]
            and result["moves"][-1] == result["control_moves"][-1] and result["moves"][-1]["id"] == actor
            and result["moves"][-1]["to"] == result["zones"][1] and not result["moves"][-1]["change_owner"],
            "movement_settlement_changed")
    if action == ADVANCE:
        require(main["result"] is True and result["retry"] is False and main["args"] == [actor, scene["slot"]]
                and result["zones"] == [side+4, 7] and result["spent"] == [0, cost]
                and result["front"][1] == side and result["slots"][1] == scene["slot"] < 5
                and result["moves"][-1]["reason"] == "AdvancePlayerMove", "unverified_advance")
    elif action == PLAY:
        require(main["result"] is True and result["played"] == [actor] and result["zones"] == [side+2, side+4]
                and result["moves"][-1]["reason"] == "PlayCardPlayerMove", "unverified_play")
    else:
        require(action == RETREAT and main["result"] is None and not cost and result["zones"] == [7, side+4]
                and result["moves"][-1]["reason"] == "Retreat", "unverified_retreat")
    if event == FRONT:
        require(target["args"] == [False, cost] and result["created"] == [9001]
                and len(target["nested"]) == 1 and target["nested"][0]["source"] == 9001,
                "missing_generated_movement")
    elif event == CONTROL:
        require(target["args"] == [actor, 0, side] and result["front"] == [0, side]
                and [x["id"] for x in result["moves"]] == [31, actor]
                and result["moves"][0]["reason"] == "PlayCardForce", "missing_ownership_change")
    elif event == BACK:
        require(target["args"] == [ref(actor)] and target["outputs"] == {"stopAction": False}
                and [x["id"] for x in result["changes"]] == [6], "wrong_retreat_outcome")
    else:
        require(event in (MOVE, WATCH) and target["args"][:-2] ==
                ([ref(actor)] if event == WATCH else []) + result["zones"], "wrong_location_parameters")


def negatives(desc):
    kind = desc["kind"]
    if kind == "retreat":
        return ["air", "off_board", "suppressed", "full_hand"]
    if kind == "support":
        return ["unfunded_play", "suppressed_retreat"]
    cases = ["wrong_side", "occupied", "moved", "suppressed"]
    if desc["positive_cost"]:
        cases.append("unfunded")
    if kind in ("advance", "next"):
        cases.append("full_line")
    if kind == "advance":
        cases.append("new")
    if kind == "covert":
        cases.append("revealed")
    if kind == "take":
        cases.extend(("other_side", "retained"))
    if kind.startswith("adjacent_"):
        cases.append("unchanged" if kind == "adjacent_faction" else "different")
    if kind == "opposing" or kind == "line_count" and desc["event"] != MOVE:
        cases.append("other_side")
    return cases


def pair(group):
    pairs = defaultdict(list)
    for sample in group["samples"]:
        sample.update(accepted=False, grade="red")
        pairs[sample["scene"]["event"], sample["scene"]["case"]].append(sample)

    def mirrored(cases, desc):
        return (len(cases) == 2 and {x["scene"]["owner"] for x in cases} == {1, 2}
                and all(not x["issues"] and x.get("mirror_sha256") and x["experiment"]["matched"]
                        and x["scene"]["name"] == group["name"] and x["scene"]["subject"] == x["target"]["source"]
                        and x["scene"]["event"] == x["target"]["event"] == desc["event"]
                        and desc["entry"] == x["target"]["entry"] and desc["local"] == x["target"]["local"]
                        for x in cases) and cases[0]["mirror_sha256"] == cases[1]["mirror_sha256"])

    def neutral(x):
        if x["checked"] or x["accepted"]:
            return False
        result = x["settlement"].get("result")
        if result == "overflow":
            return x["overflow_only"] and x["scene"]["full"] and x["scene"]["case"] == "full_hand"
        if result == "history_only":
            return x["scene"]["case"] == "different" and x["settlement"]["kind"] == "adjacent_attack"
        return result == "neutral" and x["negative_verified"] and not x["transition_observed"]

    for (event, case), pair_rows in pairs.items():
        if not any(r["checked"] for r in pair_rows):
            continue
        desc = group["source"]["events"][event]
        required = negatives(desc)
        reason = None
        if not (case not in required and mirrored(pair_rows, desc) and all(
                x["checked"] and x["transition_observed"] and not x["negative_verified"] and not x["overflow_only"]
                and x["settlement"]["result"] in ("field", "effect") for x in pair_rows)):
            reason = "missing_or_divergent_mirror"
        elif not all(mirrored(pairs.get((event, name), []), desc) and all(neutral(x) for x in pairs[event, name])
                     for name in required):
            reason = "incomplete_negative"
        for r in pair_rows:
            r["experiment"]["required_negatives"] = required
            if reason:
                if reason not in r["issues"]:
                    r["issues"].append(reason)
            else:
                r.update(accepted=True, grade="yellow")
    passed = [s for s in group["samples"] if s["accepted"]]
    if passed:
        group["source"].update(group["source"]["events"][passed[0]["scene"]["event"]])
    group.update(accepted=bool(passed), accepted_count=len(passed), counterOnly=bool(passed) and
                 all(x["counterOnly"] for x in passed), accepted_events=sorted({x["scene"]["event"] for x in passed}),
                 checked_count=sum(x["checked"] for x in group["samples"]),
                 observed=sum(x["transition_observed"] for x in group["samples"]))
