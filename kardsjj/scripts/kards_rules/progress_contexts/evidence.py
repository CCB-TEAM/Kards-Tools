"""Check intervention timing, actual input changes and persisted physical differences on both sides."""
from collections import defaultdict
from copy import deepcopy

from ..bytecode import require
from ..movement_contexts.evidence import _normalize, _visible
from ..reveal_contexts.evidence import _changes, _record
from ..reveal_contexts.state import check, ref
from ..storage import digest
from .declarations import ACTIONS, ATTACK, BEFORE, DEFENSE, ERRORS, LOCAL, PREVENT, SLOT, VETERAN, variants
from .operations import Model


def _card(data, uid):
    result, = (x for x in data["cards"] if x["id"] == uid)
    return result


def _metric(scene, state):
    event = scene["event"]
    if event == SLOT:
        return state["maximum"][scene["team"]-1]
    c = _card(state, scene["target"])
    if event == VETERAN:
        return "Veteran" in c["words"]
    return c["attack" if event == ATTACK else "defense"]


def _isolate(receipt, row, disabled):
    scene, target = receipt["scene"], receipt["target"]
    for key in ("before", "prepared", "actor", "fn", "args", "result"):
        check(row[key], disabled[key], "changed_stimulus:" + key)

    def selected(e):
        if e["entry"] != scene["event"] or e["source"] != 31 or e["actor"] != scene["target"]:
            return False
        if e["entry"] == ATTACK:
            return e["named"]["changedAmount"] == scene["amount"] and e["named"]["instigatorID"] == scene["actor"]
        return True

    matches = [w for w in row["events"] if selected(w)]
    target.update(reached=bool(matches), steps=[], calls=[], stores=[], deliveries=[])
    if not matches:
        check(row, dict(disabled, scene=scene), "unreached_entry_changed_result")
        return False
    active, = matches
    control, = (w for w in disabled["events"] if selected(w))
    fields = ("entry", "args", "actor", "source", "controller", "named", "inputs", "wanted", "before")
    check([active[k] for k in fields], [control[k] for k in fields], "wrong_muted_callback")
    require(not any(w["muted"] for w in row["events"]) and sum(w["muted"] for w in disabled["events"]) == 1
            and active["end"] > active["start"] == control["start"] == control["end"]
            and control["muted"] and control["begin"] == control["finish"] == active["begin"]
            and control["first_store"] == control["last_store"] == active["first_store"]
            and not control["outputs"] and control["after"] == control["before"], "not_isolated")
    for key, pos in (("trace", "start"), ("calls", "begin"), ("stores", "first_store")):
        check(row[key][:active[pos]], disabled[key][:active[pos]], "different_prefix:" + key)
    for arm in (row, disabled):
        # A prior grant in the attack reversal must be identical on both sides.
        if scene["prior_blitz"]:
            prior, = (w for w in arm["events"] if w["start"] == 0)
            require(not prior["muted"] and prior["after"] == arm["prepared"] and prior["end"] == active["start"]
                    and _card(arm["prepared"], 31)["blitz"], "changed_prior_grant")
    target.update(args=active["args"], named=active["named"], inputs=active["inputs"], subject=active["actor"],
                  outputs=active["outputs"], deliveries=[dict(before_sha256=digest(active["before"]),
                  after_sha256=digest(active["after"]), changes=_visible(active["before"], active["after"]),
                  value=_metric(scene, active["before"]))])
    for x in row["trace"][active["start"]:active["end"]]:
        require(x["source"] == 31 and x["entry"] == scene["event"], "unexpected_nested_subject")
        target["steps"].append(x["pc"])
    target["calls"] = [{k: c[k] for k in ("source", "entry", "pc", "receiver", "fn", "inputs", "result")}
                       for c in row["calls"][active["begin"]:active["finish"]]]
    target["stores"] = row["stores"][active["first_store"]:active["last_store"]]
    return True


def _classify(scene, desc, target, initial, after, off, random):
    delta = _visible(off, after)
    for key in ("active", "front", "spent", "played", "kredits", "turn", "maximum", "auto", "destroyed", "stop"):
        check(off[key], after[key], "unexpected_shared_change:" + key)
    if not delta:
        for key in ("decks", "hq", "seed", "cursor", "expires"):
            check(off[key], after[key], "unattributed_outcome:" + key)
        return [], "neutral"
    kind, event = desc["kind"], scene["event"]
    require(target["reached"] and target["steps"][0] == desc["entry"], "unattributed_change")
    delivery, = target["deliveries"]
    actual, nominal = _metric(scene, after), _metric(scene, off)
    before = _metric(scene, initial)
    amt, tid, team = scene["amount"], scene["target"], scene["owner"]
    if event in LOCAL:
        require(delivery["value"] == before and amt > 0 and before+amt == nominal,
                "invalid_pre_effect")
    else:
        check(delivery["value"], nominal, "not_post_effect")
        check(delta, delivery["changes"], "not_persistent")
    if event == SLOT and before == nominal:
        require(scene["case"] in ("floor", "low_zero"), "zero_or_clamped_slot")
        return delta, "unchanged_slot"
    require(nominal != before, "unchanged_parent")
    changes = {d["id"]: d["values"] for d in delta}
    old, now = ({c["id"]: c for c in state["cards"]} for state in (off, after))
    c = now[31]
    if event == VETERAN:
        child = now[tid]
        require(before is False and actual is nominal is True and child["name"] == desc["base"]
                and child["fields"].get("veteran") == dict(type=4, value="1") and child["zone"] == scene["team"]+4,
                "missing_actual_upgrade")
    if kind == "draw":
        require(set(changes) == {6} and old[6]["zone"] == team
                and now[6]["zone"] == (8 if scene["full"] else team+2)
                and off["decks"][team-1] == [6, 7] and after["decks"][team-1] == [7], "wrong_draw")
        if scene["full"]:
            return delta, "overflow"
    elif kind == "damage":
        require(set(changes) == {tid} and child["owner"] != team
                and child["defense"] == old[tid]["defense"]-2 > 0, "wrong_upgraded_enemy")
    elif kind == "reward":
        i, = changes
        require(i in (31, tid) and child["owner"] == team and now[i]["attack"] == old[i]["attack"]+2
                and now[i]["defense"] == old[i]["defense"]+(2 if i == 31 else 1), "wrong_reward")
    elif kind == "copy":
        require(set(changes) == {9001} and now[9001]["zone"] == team+4 and now[9001]["name"] == scene["name"]
                and now[9001]["abilities"] == c["abilities"] and now[9001]["slot"] == 3, "unknown_copy")
        return delta, "different_child_entry"
    elif kind == "team":
        require(set(changes) == {31, 61} and all(now[i]["owner"] == team
                and all(now[i][k] == old[i][k]+1 for k in ("attack", "defense", "max")) for i in changes)
                and now[52] == old[52] and now[52]["owner"] != team, "team_scope_changed")
    elif kind == "discount":
        require(set(changes) == {31}, "wrong_recipient")
        if c["zone"] == team+2:
            require(c["base_cost"] == c["cost"] == old[31]["cost"]-2, "wrong_hand_discount")
        else:
            require(c["zone"] == team+4 and c["defense"] == old[31]["defense"]+1
                    and c["attack"] == old[31]["attack"]+2, "wrong_board_reward")
    elif kind == "promote":
        require(set(changes) == {31} and nominal < 5 and "Veteran" in c["words"]
                and "Veteran" not in old[31]["words"] and c["fields"]["veteran"] == dict(type=4, value="1"),
                "missing_self_upgrade")
    elif kind == "strengthen":
        require(set(changes) == {31} and nominal == before+amt and amt > 0 and tid in (1, 41),
                "not_a_positive_hq_gain")
        if tid == 41:
            require(c["attack"] == old[31]["attack"]+amt, "wrong_hostile_gain")
        else:
            require(c["attack"] == old[31]["attack"]+1 and c["defense"] == old[31]["defense"]+1,
                    "wrong_allied_gain")
    elif kind in ("retaliation", "heal"):
        draw, = random
        i = draw["selected"]["id"]
        require(tid == 1 and amt > 0 and set(changes) == {i} and draw["selected"] in draw["pool"]
                and after["cursor"] == off["cursor"]+draw["count"], "wrong_random_instance")
        if kind == "heal":
            require(now[i]["owner"] == team and now[i]["defense"] == old[i]["max"] == old[i]["defense"]+1,
                    "invalid_heal")
        else:
            require(now[i]["owner"] != team and now[i]["defense"] == old[i]["defense"]-1,
                    "invalid_random_damage")
    elif kind in ("amend", "reverse"):
        require(set(changes) == {tid} and tid in (1, 41) and after["hq"][scene["team"]-1] == actual,
                "no_hq_contrast")
        outputs = target["outputs"]
        if kind == "reverse":
            require(outputs["stopAction"] and actual == before-amt and delivery["changes"]
                    and delivery["changes"][0]["id"] == tid
                    and delivery["changes"][0]["values"]["defense"] == [before, actual], "invalid_reversal")
        elif outputs["stopAction"]:
            require(outputs["newDefenseToAdd"] == 0 and actual == before and not delivery["changes"], "missing_denial")
        else:
            require(tid == 1 and outputs["newDefenseToAdd"] == amt+1 and actual == nominal+1
                    and not delivery["changes"], "wrong_pre_gain")
    elif kind == "temporary":
        require(set(changes) == {31} and actual == nominal+1 and after["expires"] == {"0": [31]}
                and c["buffs"][-1]["temporary"] and c["buffs"][-1]["id"] == 31,
                "unexpected_extra_attack")
    elif kind == "blitz":
        expected = not scene["prior_blitz"]
        require(set(changes) == {31} and c["blitz"] is expected and old[31]["blitz"] is not expected
                and c["abilities"]["blitz"] == ([31] if expected else []), "not_granted_or_revoked")
    else:
        raise ValueError("unsupported_reward")
    if scene["suppressed"]:
        require(event == ATTACK, "unexpected_suppression")
        return delta, "suppressed_self"
    return delta, "effect"


def _settle(prepared, receipt, row, muted, model):
    scene, desc = receipt["scene"], model.desc
    before, after, off = row["before"], row["after"], muted["after"]
    initial = row["prepared"] if scene["prior_blitz"] else before
    delta, kind = _classify(scene, desc, receipt["target"], initial, after, off, model.state.random)
    deps = sorted(set(desc["required"]) | {x["name"] for x in scene["layout"]})
    def events(item):
        return [{k: e[k] for k in ("source", "entry", "actor", "muted", "start", "end")} for e in item["events"]]

    receipt["settlement"] = dict(
        kind=desc["kind"], result=kind, changes=delta, actor=scene["actor"], target=scene["target"],
        team=scene["team"], amount=scene["amount"], action=scene["action"], events=events(row),
        control_events=events(muted), requested_before=_metric(scene, initial), actual=_metric(scene, after),
        nominal=_metric(scene, off), prior=_metric(scene, before), prepared_sha256=digest(initial),
        variant=desc["variant"], dependencies=deps, categories={k: prepared["categories"][k] for k in deps},
        maximum=[before["maximum"], after["maximum"]], hq=[before["hq"], after["hq"]],
        credits=[before["kredits"], after["kredits"]], expires=after["expires"], decks=after["decks"],
        random=model.state.random, cursor=[before["cursor"], after["cursor"]], seed=[before["seed"], after["seed"]],
        created=[d["id"] for d in delta if "created" in d["values"]], after_control_sha256=digest(off),
        internal_changes_only=not delta and bool(_changes(off, after)))
    receipt["experiment"]["contrast_sha256"] = _contrast_digest(receipt)
    receipt.update(checked=kind=="effect", negative_verified=kind=="neutral", overflow_only=kind=="overflow",
                   transition_observed=bool(delta), mirror_sha256=digest(
                       [_normalize(scene, x) for x in (before, initial, after, off)] + [row["trace"], muted["trace"]]))


def _child_difference(row, trial):
    child = _card(row["after"], 9001)
    newer = _card(trial["after"], 9001)
    source = _card(row["after"], 31)
    require(not child["variables"] and newer["variables"] == source["variables"] == {"count": 2}
            and len(row["events"]) == 1 and len(trial["events"]) == 2, "unresolved_child_state")
    sibling, parent = trial["events"]
    require(sibling["entry"] == "OnEnterPlay" and sibling["source"] == sibling["actor"] == 9001
            and sibling["args"] == [6] and parent["entry"] == row["events"][0]["entry"],
            "unresolved_creation_event")
    result = deepcopy(trial["after"])
    _card(result, 9001)["variables"] = {}
    check(result, row["after"], "additional_creation_difference")
    check([x for x in trial["trace"] if x["source"] == 31], row["trace"], "changed_parent")
    return dict(source=9001, event=sibling["entry"], args=sibling["args"], variables=newer["variables"],
                original=digest(row["after"]), altered=digest(trial["after"]))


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
            if desc["kind"] == "copy" and len(trial["events"]) > len(row["events"]):
                special = _child_difference(row, trial)
                require(exp.setdefault("different_child_entry", special) == special, "different_creations")
                continue
            for field in ("before", "prepared", "after", "trace"):
                check(row[field], trial[field], "output_affects_" + field)
            def windows(r):
                return [{k: v for k, v in w.items() if k not in ("first_store", "last_store")} for w in r["events"]]
            check(windows(row), windows(trial), "output_affects_events")
        exp.update(matched=True, assumptions=sorted(model.assumptions), control_touched=touched,
                   native_unimplemented=row["unimplemented_calls"], alternative_outputs=variants[0]["effects"],
                   high_outputs=variants[1]["effects"])
        _settle(prepared, receipt, row, off, model)
    except ERRORS as e:
        receipt["issues"].append(str(e) if isinstance(e, ValueError) else "incomplete_progress")
    return receipt


def _contrast_digest(sample):
    return digest([sample[k] for k in ("scene", "target", "active", "control", "settlement")])


def validate(sample, row):
    """Recheck a retained positive alongside event_checks._broadcast after serialization."""
    scene, target, exp = sample["scene"], sample["target"], sample["experiment"]
    main, control, result = sample["active"], sample["control"], sample["settlement"]
    a, tid, event = scene["actor"], scene["target"], scene["event"]
    entries = row["local_events"] if event in LOCAL else row["entries"]
    require(sample["accepted"] and sample["checked"] and sample["grade"] == "yellow" and not sample["issues"]
            and not sample["overflow_only"] and not scene["muted"] and not scene["full"]
            and not scene["suppressed"] and not scene["target_suppressed"] and not sample["counterOnly"]
            and row["id"] == scene["name"] and target["local"] is (event in LOCAL)
            and target["event"] == event and target["entry"] == entries[event] == target["steps"][0]
            and target["source"] == scene["subject"] == 31 and target["program_sha256"] == row["program_sha256"]
            and target["subject"] == tid == result["target"] and main["actor"] == control["actor"] == result["actor"] == a
            and scene["name"] in result["dependencies"], "progress_source_changed")
    require(exp["matched"] and exp["control_touched"] and exp["disabled_entry_only"] and exp["required_negatives"]
            and "different_child_entry" not in exp and exp["contrast_sha256"] == _contrast_digest(sample)
            and main["before_sha256"] == control["before_sha256"]
            and main["after_sha256"] != result["after_control_sha256"] == control["after_sha256"]
            and main["trace_sha256"] != control["trace_sha256"]
            and event in main["entries"] and event in control["entries"]
            and main["fn"] == control["fn"] == ACTIONS[event] == result["action"]
            and main["result"] is None and control["result"] is None and len(target["deliveries"]) == 1
            and result["changes"] and result["result"] == "effect" and result["credits"][0] == result["credits"][1],
            "progress_contrast_changed")
    for arm, summary, muted in (("events", main, False), ("control_events", control, True)):
        events = result[arm]
        require([e["entry"] for e in events] == summary["entries"] and sum(e["muted"] for e in events) == int(muted),
                "wrong_emissions")
        chosen = events[-1]
        require(chosen["entry"] == event and chosen["source"] == 31 and chosen["actor"] == tid
                and chosen["muted"] is muted and chosen["end"]-chosen["start"] == (0 if muted else len(target["steps"])),
                "wrong_action_observer")
    delivery, = target["deliveries"]
    side, amount = scene["team"], scene["amount"]
    expected = [tid] if event == VETERAN else [side if event == SLOT else tid, amount, a]
    before, nominal, actual = result["requested_before"], result["nominal"], result["actual"]
    require(result["team"] == side and amount == result["amount"] and main["args"] == control["args"] == expected
            and nominal != before and delivery["value"] == (before if event in LOCAL else nominal), "no_parent_change")
    if event == VETERAN:
        require(before is False and nominal is actual is True and amount == 0 and tid == 51
                and target["args"] == [ref(tid)] and result["variant"] in result["dependencies"],
                "unconfirmed_promotion")
    else:
        require(nominal == before+amount and amount, "clamped_or_unapplied_change")
    if event in LOCAL:
        outputs = target["outputs"]
        require(not target["args"] and target["inputs"] == dict(zip(LOCAL[event][0], [ref(tid), amount], strict=True))
                and tid in (1, 41) and amount > 0 and outputs.keys() == set(LOCAL[event][1])
                and result["hq"][1][side-1] == actual, "invalid_local_request")
        if event == PREVENT:
            require(outputs["stopAction"] is True and actual == before-amount and delivery["changes"],
                    "missing_reverse_damage")
        else:
            require(not delivery["changes"] and ((outputs["stopAction"] is True
                    and outputs["newDefenseToAdd"] == 0 and actual == before) or (outputs["stopAction"] is False
                    and outputs["newDefenseToAdd"] == amount+1 and actual == nominal+1)), "no_amendment")
        return
    require(result["changes"] == delivery["changes"] and not target["outputs"], "wrong_attribution")
    if event == SLOT:
        require(target["args"] == [ref(a), side, amount < 0] and nominal == actual and
                [x[side-1] for x in result["maximum"]] == [before, nominal], "unaccounted_slot")
    if event == DEFENSE:
        require(target["args"] == [ref(tid), amount] and nominal == actual and
                [x[side-1] for x in result["hq"]] == [before, nominal], "missing_hq_gain")
    if event == ATTACK:
        require(target["args"] == [ref(tid), amount, a], "wrong_attack_instigator")
        if scene["prior_blitz"]:
            require(result["prior"]+1 == before and amount == -1 and result["prior"] == actual
                    and len(result["control_events"]) == 2 and not result["control_events"][0]["muted"]
                    and result["changes"][0]["values"]["blitz"] == [True, False], "no_real_revocation")
    if result["random"]:
        from ..catalog_contexts.filters import draw
        pick, = result["random"]
        replay = draw(result["seed"][0], pick["pool"])
        require(replay["end"] == result["seed"][1] and replay["selected"] == pick["selected"]
                and len(replay["ranges"]) == pick["count"] == result["cursor"][1]-result["cursor"][0]
                and [x["id"] for x in result["changes"]] == [pick["selected"]["id"]], "random_outcome_changed")


def negatives(desc):
    kind = desc["kind"]
    positive = {
        "draw": {"ally", "enemy"}, "damage": {"enemy"}, "reward": {"ally"},
        "discount": {"lose", "threshold", "off_board"}, "promote": {"lose", "low_gain"},
        "team": {"lose", "threshold"}, "copy": set(), "reverse": {"ally", "enemy", "twice"},
        "retaliation": {"single", "pool"}, "heal": {"ally", "twice", "pool"}, "temporary": {"gain"},
        "blitz": {"gain", "own", "revoke"},
        "strengthen": {"enemy" if "GetOppositeSide" in desc["scope"]["functions"] else "ally", "twice"},
        "amend": {"ally", "twice"} if "GetLocationCardBySide" in desc["scope"]["functions"]
                 else {"ally", "enemy", "twice"}}[kind]
    return [case for case in variants(desc) if case not in positive]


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
        if result == "suppressed_self":
            return x["scene"]["event"] == ATTACK and x["scene"]["suppressed"]
        if result == "unchanged_slot":
            return x["scene"]["event"] == SLOT and x["scene"]["case"] in ("floor", "low_zero")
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
