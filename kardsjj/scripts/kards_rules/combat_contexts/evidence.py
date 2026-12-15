"""Require causal changes, successful mirror pairs and rejected/neutral controls for each event."""
from collections import defaultdict
from copy import deepcopy

from ..bytecode import require
from ..reveal_contexts.evidence import _changes, _record
from ..reveal_contexts.state import check, ref
from ..storage import digest
from .declarations import AFTER, ALIVE, BEFORE, ERRORS, INTERRUPT, OTHER, SURVIVE
from .operations import Model, STRIKE_FIELDS


def _normalize(scene, data):
    result = deepcopy(data)
    if scene["owner"] == 2:
        for side in ("kredits", "maximum", "decks", "hq"):
            result[side].reverse()
        result["combat"]["teams"].reverse()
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
    for key in ("before", "actor", "fn", "args", "targets", "commands", "result", "declined", "rejected_by_range"):
        check(row[key], disabled[key], "changed_stimulus:" + key)
    def selected(e):
        return e["entry"] == scene["event"] and e["source"] == 31 and e["actor"] == scene["trigger"]

    events = [w for w in row["events"] if selected(w)]
    target.update(reached=bool(events), steps=[], calls=[], stores=[], deliveries=[])
    if not events:
        check(row, dict(disabled, scene=scene), "unreached_entry_changed_result")
        return False
    active, = events
    control, = (w for w in disabled["events"] if selected(w))
    fields = ("entry", "args", "actor", "source", "controller", "named", "inputs", "wanted", "before")
    check([active[k] for k in fields], [control[k] for k in fields], "wrong_muted_callback")
    # Both allies and enemies can survive the same engagement. Preserve
    # every other delivery including the second invocation of this entry.
    require(not any(w["muted"] for w in row["events"])
            and sum(w["muted"] for w in disabled["events"]) == 1
            and active["end"] > active["start"] == control["start"] == control["end"]
            and control["muted"] and control["begin"] == control["finish"] == active["begin"]
            and control["first_store"] == control["last_store"] == active["first_store"]
            and not control["outputs"] and control["after"] == control["before"], "not_isolated")
    for key, pos in (("trace", "start"), ("calls", "begin"), ("stores", "first_store")):
        check(row[key][:active[pos]], disabled[key][:active[pos]], "different_prefix:" + key)
    target.update(args=active["args"], named=active["named"], inputs=active["inputs"], subject=active["actor"],
                  outputs=active["outputs"], deliveries=[dict(before_sha256=digest(active["before"]),
                  after_sha256=digest(active["after"]), changes=_visible(active["before"], active["after"]),
                  spent=active["before"]["spent"], before_strike=not next(
                      c["hit"] for c in active["before"]["cards"] if c["id"] == scene["defender"]))])
    for x in row["trace"][active["start"]:active["end"]]:
        require(x["source"] == scene["subject"], "unexpected_nested_subject")
        target["steps"].append(x["pc"] if x["entry"] == scene["event"] else [x["entry"], x["pc"]])
    target["calls"] = [{k: c[k] for k in ("source", "entry", "pc", "receiver", "fn", "inputs", "result")}
                       for c in row["calls"][active["begin"]:active["finish"]]]
    target["stores"] = row["stores"][active["first_store"]:active["last_store"]]
    return True


def _classify(scene, desc, target, after, off):
    delta = _visible(off, after)
    for key in ("active", "spent", "played", "kredits", "turn", "maximum", "auto", "seed", "cursor", "hq"):
        check(off[key], after[key], "unexpected_shared_state_change:" + key)
    if not delta:
        for key in ("decks", "combat", "front"):
            check(after[key], off[key], "unattributed_outcome:" + key)
        return [], "neutral"
    require(target["reached"] and target["steps"][0] == desc["entry"], "no_callback")
    kind = desc["kind"]
    changes = {d["id"]: d["values"] for d in delta}
    delivered = {d["id"]: d["values"] for d in target["deliveries"][0]["changes"]}
    old, now = ({c["id"]: c for c in state["cards"]} for state in (off, after))
    a, t = scene["actor"], scene["defender"]
    c = now[31]
    if kind == "decrease":
        require(set(changes) == {a, 31} and c["attack"] == old[31]["attack"]-1
                and now[a]["defense"] == old[a]["defense"]+1, "wrong_counter_damage")
        direct = 31
    elif kind == "strip":
        require(set(changes) == {t} and now[t]["extra"] == 0 and now[t]["attack"] == old[t]["attack"]-1,
                "expected_template_attack")
        direct = t
    elif kind == "respond":
        require(delivered[a]["defense"][0]-delivered[a]["defense"][1] == 3
                and now[a]["defense"] == old[a]["defense"]-3
                and (a in after["combat"]["all"]) == target["outputs"]["AttackedAndStopped"],
                "reaction_not_applied")
        direct = a
    elif kind == "withdraw":
        require(t == 31 and old[t]["zone"] == scene["owner"]+4 and c["zone"] == scene["owner"]+2
                and c["seen"] and not c["hit"] and now[a]["attacked"], "unconfirmed_retreat")
        direct = 31
    elif kind in ("generate", "reinforce"):
        direct = 9001
        child = now[direct]
        dest = scene["owner"]+4 if kind == "reinforce" else 8 if scene["full"] else scene["owner"]+2
        require(child["zone"] == dest and child["owner"] == scene["owner"] and child["name"] == desc["child"]
                and direct not in old and delivered[direct]["created"] == child, "wrong_spawn")
        if kind == "reinforce":
            require(child["slot"] in (1, 2) and child["words"] == ["Guard"] and child["entered"] == after["turn"],
                    "missing_support_creation")
    elif kind == "tag_draw":
        side = scene["owner"]
        require(scene["prior_tag"] == desc["tag"] and set(changes) == {6}
                and old[6]["zone"] == side and now[6]["zone"] == (8 if scene["full"] else side+2)
                and off["decks"][side-1] == [6, 7] and after["decks"][side-1] == [7], "unknown_tag_effect")
        direct = 6
    elif kind == "remove":
        require(set(changes) == {t} and now[t]["zone"] == 8 and now[t]["defense"] == old[t]["defense"] > 0
                and now[t]["pinned"] and after["combat"]["all"] == [t], "not_removed_after_attack")
        direct = t
    elif kind == "refresh":
        require(set(changes) == {a} and c["attacks"] == 0 and c["remaining"] == 1 and c["ever"]
                and not c["moved"] and not c["attacked"] and after["combat"]["all"] == [t]
                and old[a]["remaining"] == 0, "unconfirmed_refresh")
        direct = a
    elif kind == "rally":
        require(set(changes) == {31} and c["attack"] == old[31]["attack"]+1 and c["buffs"][0]["temporary"]
                and after["combat"]["expires"] == {"0": [31]}, "wrong_temporary_buff")
        direct = 31
    elif kind == "armor":
        direct = scene["trigger"]
        require(set(changes) == {direct} and now[direct]["armor"] > 0 and now[direct]["owner"] == scene["owner"]
                and all(now[direct][k] == old[direct][k]+1 for k in ("attack", "defense", "max")),
                "missing_survival_reward")
    else:
        raise ValueError("unexpected_effect")
    require(delivered[direct] and changes[direct], "no_direct_change")
    if scene["full"]:
        require(kind in ("generate", "tag_draw"), "unknown_overflow")
        return delta, "overflow"
    if scene["suppressed"]:
        require(scene["event"] == SURVIVE, "unexpected_suppression")
        return delta, "suppressed_survival"
    return delta, "effect"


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
        require(before == after and not row["moves"] and not row["events"] and not delta
                and not row["commands"] and not row["strikes"], "rejected_attack_mutated_state")
    else:
        require(cost == first["operation"] == after["spent"] and scene["defender"] in row["targets"]
                and len(row["commands"]) == 1, "unverified_attack")
    deps = sorted(set(desc["required"]) | {x["name"] for x in scene["layout"]})
    def events(item):
        return [{k: e[k] for k in ("source", "entry", "actor", "muted", "start", "end")} for e in item["events"]]

    receipt["settlement"] = dict(
        kind=desc["kind"], result=kind, changes=delta, blocked=model.blocked, paid=cost, quoted_cost=first["operation"],
        actor=actor, defender=scene["defender"], targets=row["targets"], owner=first["owner"], commands=row["commands"],
        strikes=row["strikes"], control_strikes=muted["strikes"], front=[before["front"], after["front"]],
        interrupted=not model.blocked and not row["strikes"], events=events(row), control_events=events(muted),
        deaths=after["combat"]["all"], control_deaths=off["combat"]["all"], expires=after["combat"]["expires"],
        remaining=[first["remaining"], last["remaining"]], spent=[before["spent"], after["spent"]],
        credits=[before["kredits"][side], after["kredits"][side]], decks=after["decks"],
        created=[d["id"] for d in delta if "created" in d["values"]],
        dependencies=deps, categories={k: prepared["categories"][k] for k in deps},
        moves=row["moves"], control_moves=muted["moves"], after_control_sha256=digest(off),
        internal_changes_only=not delta and bool(_changes(off, after)))
    receipt["experiment"]["contrast_sha256"] = _contrast_digest(receipt)
    receipt.update(checked=kind=="effect", negative_verified=kind=="neutral",
                   overflow_only=kind=="overflow", suppression_only=kind=="suppressed_survival",
                   transition_observed=bool(delta), mirror_sha256=digest(
                       [_normalize(scene, x) for x in (before, after, off)]
                       + [row["trace"], muted["trace"], row["strikes"], muted["strikes"]]))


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
            for field in ("before", "after", "trace", "moves", "strikes", "commands", "targets"):
                check(row[field], trial[field], "output_affects_" + field)
            def windows(r):
                return [{k: v for k, v in w.items() if k not in ("first_store", "last_store")} for w in r["events"]]
            check(windows(row), windows(trial), "output_affects_events")
        exp.update(matched=True, assumptions=sorted(model.assumptions), control_touched=touched,
                   native_unimplemented=row["unimplemented_calls"], alternative_outputs=variants[0]["effects"],
                   high_outputs=variants[1]["effects"])
        _settle(prepared, receipt, row, off, model)
    except ERRORS as e:
        receipt["issues"].append(str(e) if isinstance(e, ValueError) else "incomplete_combat")
    return receipt


def _contrast_digest(sample):
    return digest([sample[k] for k in ("scene", "target", "active", "control", "settlement")])


def validate(sample, row):
    """Check the retained intervention and exact settlement after serialization."""
    scene, target, exp = sample["scene"], sample["target"], sample["experiment"]
    main, control, result = sample["active"], sample["control"], sample["settlement"]
    a, t, event = scene["actor"], scene["defender"], scene["event"]
    entries = row["local_events"] if event == INTERRUPT else row["entries"]
    require(sample["accepted"] and sample["checked"] and sample["grade"] == "yellow" and not sample["issues"]
            and not sample["overflow_only"] and not scene["muted"] and not scene["full"]
            and not scene["suppressed"] and not sample["suppression_only"] and not sample["counterOnly"]
            and row["id"] == scene["name"] and target["local"] is (event == INTERRUPT)
            and target["event"] == event and target["entry"] == entries[event] == target["steps"][0]
            and target["source"] == scene["subject"] == 31 and target["program_sha256"] == row["program_sha256"]
            and target["subject"] == scene["trigger"] and main["actor"] == control["actor"] == result["actor"] == a
            and scene["name"] in result["dependencies"], "combat_source_changed")
    require(exp["matched"] and exp["control_touched"] and exp["disabled_entry_only"] and exp["required_negatives"]
            and exp["contrast_sha256"] == _contrast_digest(sample)
            and main["before_sha256"] == control["before_sha256"]
            and main["after_sha256"] != result["after_control_sha256"] == control["after_sha256"]
            and main["trace_sha256"] != control["trace_sha256"]
            and event in main["entries"] and event in control["entries"]
            and main["fn"] == control["fn"] == "Attack" and main["args"] == control["args"] == [a, t]
            and main["result"] is True and control["result"] is True and len(target["deliveries"]) == 1
            and result["changes"] and result["result"] == "effect" and not result["blocked"],
            "combat_contrast_changed")
    side, cost = result["owner"], result["paid"]
    require(side == scene["active"] and cost == result["quoted_cost"] == result["credits"][0]-result["credits"][1]
            and result["spent"] == [0, cost] and t == result["defender"] and t in result["targets"] and a != t
            and result["commands"] == [dict(owner=side, turn=9, attacker=a, defender=t)]
            and len(result["control_strikes"]) == 1 and len(result["strikes"]) == 1-int(result["interrupted"]),
            "combat_settlement_changed")
    for strike in result["strikes"] + result["control_strikes"]:
        require(tuple(x["field"] for x in strike) == STRIKE_FIELDS and [x["amount"] for x in strike[:2]] == [a, t]
                and min(x["amount"] for x in strike[2:5]) >= 0, "wrong_combat_pair")
    delivery, = target["deliveries"]
    require(delivery["spent"] == (0 if event == INTERRUPT else cost)
            and delivery["before_strike"] is (event in (INTERRUPT, BEFORE))
            and delivery["before_sha256"] != delivery["after_sha256"] and delivery["changes"]
            and any(d["id"] == x["id"] for d in delivery["changes"] for x in result["changes"]),
            "wrong_event_position")
    wanted = (event, 31, scene["trigger"])
    for arm, summary, muted in (("events", main, False), ("control_events", control, True)):
        events = result[arm]
        require([e["entry"] for e in events] == summary["entries"] and sum(e["muted"] for e in events) == int(muted),
                "wrong_emissions")
        win, = (e for e in events if (e["entry"], e["source"], e["actor"]) == wanted)
        require(win["muted"] is muted and win["end"] - win["start"] == (0 if muted else len(target["steps"])),
                "wrong_trigger_instance")
    if event == INTERRUPT:
        require(target["subject"] == a and not target["args"] and target["inputs"] ==
                dict(cardAttacking=ref(a), defenderCard=ref(t)) and target["outputs"] ==
                dict(stopAttack=False, AttackedAndStopped=result["interrupted"]), "wrong_local_response")
        if result["kind"] == "tag_draw":
            require(scene["prior_tag"] and "explicit_subtype_not_verified_card_attribute" in exp["assumptions"],
                    "missing_subtype_assumption")
        return
    require(not result["interrupted"] and not target["outputs"], "lost_strike")
    if event == OTHER:
        expected = [ref(t), ref(a), result["strikes"][0][2]["amount"], cost]
        require(target["subject"] == a and a != 31, "wrong_attack_observer")
    elif event in (BEFORE, AFTER):
        expected = [ref(t)] + ([False, cost] if event == AFTER else [])
        require(a == 31 and target["subject"] == t, "wrong_attacker")
    else:
        living = target["subject"]
        require(event in (ALIVE, SURVIVE) and living in (a, t) and living not in result["deaths"]
                and (living == 31) == (event == SURVIVE), "wrong_survivor")
        expected = ([ref(living)] if event == ALIVE else []) + [ref(a if living == t else t)]
    require(target["args"] == expected, "wrong_event_arguments")


def negatives(desc):
    allowed = {"normal"}
    if desc["event"] in (SURVIVE, ALIVE):
        allowed.add("defending")
    if desc["kind"] == "respond":
        allowed.add("alternate")
    return [name for name in desc["variants"] if name not in allowed]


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
                        and x["experiment"].get("contrast_sha256") == _contrast_digest(x)
                        and desc["sha256"] == x["target"]["program_sha256"]
                        and desc["entry"] == x["target"]["entry"] and desc["local"] == x["target"]["local"]
                        for x in cases) and cases[0]["mirror_sha256"] == cases[1]["mirror_sha256"])

    def neutral(x):
        if x["checked"] or x["accepted"]:
            return False
        result = x["settlement"].get("result")
        if result == "overflow":
            return x["overflow_only"] and x["scene"]["full"] and x["scene"]["case"] == "full_hand"
        if result == "suppressed_survival":
            return x["suppression_only"] and x["scene"]["event"] == SURVIVE and x["scene"]["suppressed"]
        return result == "neutral" and x["negative_verified"] and not x["transition_observed"]

    for (event, case), pair_rows in pairs.items():
        if not any(r["checked"] for r in pair_rows):
            continue
        desc = group["source"]["events"][event]
        required = negatives(desc)
        reason = None
        if not (case not in required and mirrored(pair_rows, desc) and all(
                x["checked"] and x["transition_observed"] and not x["negative_verified"] and not x["overflow_only"]
                and x["settlement"]["result"] == "effect" for x in pair_rows)):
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
