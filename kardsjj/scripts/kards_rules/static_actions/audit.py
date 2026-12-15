"""Independent state checks. A complete action trial is still only local evidence."""
from collections import Counter, defaultdict

from ..bytecode import require
from ..storage import digest
from . import oracle


# An empty Kismet library should yield only the exact missing card diagnostics
# plus the named rules that deliberately reject an impossible target.
CLEAN = dict(vm_missing={}, unsupported_ops={}, faults=0, programs_executed=0,
             pending=False, remaining=0, is_finished=False, error=None)
STIMULI = {"suppress", "pin", "retreat"}
CORE = ("played", "accepted", "rejected", "legal", "strikes", "dead", "source", "hq", "fatigue",
        "credits", "spent", "hands", "seen", "copy", "cursor")
NO_RULE = dict(eligible=False, executable=False, live_verified=False,
               effect_verified=False, execution_verified=False)


def _equal(a, b, code):
    # Canonical JSON distinguishes false, 0, 0.0. No approximate comparisons.
    require(digest(a) == digest(b), code)


def check(trial, profiles, actual, replay):
    """Prove every before/after snapshot and transaction in two real KLink runs."""
    _equal(actual, replay, "repeat_mismatch")
    require(not actual.get("error"), "engine_error")
    _equal(actual["scene"], trial, "scene_substituted")
    _equal({k: actual[k] for k in CLEAN}, CLEAN, "unexpected_execution")
    require(set(actual) == set(CLEAN) | {"scene", "declared", "definition", "before", "log",
                                       "legacy_bond", "spawned", "unresolved"}, "unexpected_receipt")
    model = oracle.Expected(trial, profiles)
    _equal(actual["definition"], model.definition, "wrong_definition")
    _equal(actual["declared"], model.declared, "wrong_original_attributes")
    require(actual["legacy_bond"] is trial["legacy_bond"], "unexpected_legacy_tag")
    _equal(actual["before"], model.state, "wrong_preconditions")
    rows = iter(actual["log"])
    for index, op in enumerate(trial["steps"]):
        result = model.execute(op)
        if result is not None:
            _equal(next(rows, None), dict(result, after=model.state), f"transition_{index}_{op}")
    require(not list(rows) and all(isinstance(r, dict) for r in actual["log"]), "extra_action")
    _equal(actual["spawned"], model.spawned, "unexpected_generation")
    _equal(actual["unresolved"], dict(model.messages), "unexpected_program_dependency")


def _location(card):
    return {3: "hand", 4: "hand", 5: "support", 6: "support", 7: "front", 8: "discard"}[card["at"]]


def _outcome(actual):
    log = actual["log"]
    state = log[-1]["after"]
    units = state["units"]
    subject = units[0]
    copy = None
    if actual["spawned"]:
        created = actual["spawned"][0]
        final = next(c for c in units if c["id"] == created["id"])
        copy = dict(original=created["original"], name=created["name"], new_id=created["id"],
                    faction=created["salvage_faction"], cost=created["cost"], attack=created["attack"],
                    defense=created["defense"], at=_location(final))
    strikes = []
    for row in log:
        for hit in row["strikes"]:
            target = "hq" if row["op"] == "guard" else hit["defenderCardID"]
            dead = {c["id"] for c in row["after"]["units"] if c["at"] == 8}
            strikes.append(dict(by=hit["attackerCardID"], target=target,
                                damage=hit["damageDefender"], counter=hit["damageAttacker"],
                                mutual_loss=hit["attackerCardID"] in dead and target in dead,
                                remaining=hit["defenderDefense"]))
    return dict(played=next(r["accepted"] for r in log if r["op"] == "play"),
                accepted=[r["op"] for r in log if r["accepted"]],
                rejected=[r["op"] for r in log if not r["accepted"]],
                legal=[r["op"] for r in log if r["legal"]],
                guarded=[r["op"] for r in log if r["guarded"]],
                strikes=strikes, dead=[c["id"] for c in units if c["at"] == 8],
                source=dict(at=_location(subject), slot=subject["slot"], attack=subject["attack"],
                            defense=subject["defense"], max=subject["max"]),
                hq=state["hq"], fatigue=state["fatigue"], credits=state["credits"], spent=state["spent"],
                hands=[len(hand) for hand in state["hands"]], seen=state["seen"],
                cursor=state["cursor"], copy=copy,
                events=[name.removeprefix("ZAction") for r in log for name in r["effects"]],
                unresolved=actual["unresolved"])


def path(trial, profiles, actual, replay):
    result = dict(owner=trial["owner"], test=trial["test"], omit=trial["omit"], foe=trial["foe"],
                  case_sha256=digest(trial), trace_sha256=digest(actual),
                  source="native_stimulus" if trial["test"] in STIMULI else
                  "legacy_tag_control" if trial["test"].startswith("bond_") else "engine_actions",
                  matched=False, mirrored=False, issues=[])
    try:
        check(trial, profiles, actual, replay)
        result["outcome"] = _outcome(actual)
        result["matched"] = True
    except (KeyError, ValueError, TypeError, StopIteration, IndexError) as exc:
        result["issues"].append(str(exc) if isinstance(exc, ValueError) else "malformed_receipt")
    return result


def _delta(enabled, disabled):
    changed = [k for k in CORE if enabled[k] != disabled[k]]
    # Masking an attribute alone is never evidence of behavior. Keep e.g.
    # smoke removal separate when it did not alter the outcome of the attack.
    if changed:
        return "outcome", changed
    if enabled["events"] != disabled["events"]:
        return "event_only", ["events"]
    if enabled["guarded"] != disabled["guarded"]:
        return "guard_marker_only", ["guarded"]
    return "unchanged", []


def pair(tests, paths):
    """Pair mirrored owners first, then identical scenes with a single masked property."""
    index = {}
    for t, path_row in zip(tests, paths, strict=True):
        key = (t["id"], t["test"], t["owner"], t["omit"])
        require(key not in index and t["owner"] in (1, 2) and path_row["case_sha256"] == digest(t),
                "duplicate_or_unbound_trial")
        index[key] = t, path_row
    for (name, test, side, omit), (t, left) in index.items():
        require((name, test, 3-side, omit) in index, "no_mirror")
        if side != 1:
            continue
        rev, right = index[name, test, 2, omit]
        _equal(rev, dict(t, owner=2), "different_mirror_context")
        if (left["matched"] and right["matched"]
                and digest(left["outcome"]) == digest(right["outcome"])):
            left["mirrored"] = right["mirrored"] = True
        else:
            for v in (left, right):
                v["issues"].append("mirror_unconfirmed")
    for (name, test, side, omit), (t, masked) in index.items():
        if omit is None:
            continue
        require((name, test, side, None) in index, "missing_enabled_trial")
        src, original = index[name, test, side, None]
        _equal(t, dict(src, omit=omit), "not_single_change")
        if original["mirrored"] and masked["mirrored"]:
            verdict, fields = _delta(original["outcome"], masked["outcome"])
        else:
            verdict, fields = "incomplete", []
        masked["comparison"] = dict(delta=verdict, fields=fields)


def totals(groups):
    groups = list(groups.values())
    selected = [g for g in groups if g["paths"]]
    rows = [r for g in groups for r in g["paths"]]
    exact = [r for r in rows if r["matched"] and r["mirrored"]]
    originals = [r for r in exact if r["omit"] is None]
    compared = [r for r in rows if r["omit"] is not None]
    tests = defaultdict(Counter)
    mechanisms = defaultdict(Counter)
    distinct = defaultdict(set)
    impacted = defaultdict(set)
    for g in selected:
        for r in g["paths"]:
            if r["omit"] is not None:
                word = r["omit"]
                distinct[word].add(g["id"])
                delta = r["comparison"]["delta"]
                mechanisms[word][delta] += 1
                if delta == "outcome":
                    impacted[word].add(g["id"])
            if not (r["matched"] and r["mirrored"]) or r["owner"] != 1 or r["omit"] is not None:
                continue
            value, totals = r["outcome"], tests[r["test"]]
            totals["subjects"] += 1
            totals["played"] += int(value["played"])
            totals["moved"] += int("advance" in value["accepted"])
            totals["attacked"] += int(bool(value["strikes"]))
            totals["strikes"] += len(value["strikes"])
            totals["counterdamage"] += int(any(a["counter"] > 0 for a in value["strikes"]))
            totals["deaths"] += len(value["dead"])
            totals["candidate_rejected"] += int(bool(set(value["rejected"]) & set(value["legal"])))
            totals["generated"] += int(value["copy"] is not None)
            totals["replayed"] += int("copy" in value["accepted"])
    return dict(subjects=len(groups), direct_native=sum(g["direct_parent"] for g in groups),
                data_only=sum(g["data_only"] for g in groups), selected=len(selected),
                blocked=len(groups)-len(selected),
                reasons=dict(Counter(s for g in groups for s in g["blocked_by"])),
                prior_placement=sum(g["prior"]["deployment"] for g in groups),
                prior_innate=sum(g["prior"]["innate"] for g in groups),
                prior_without_trial=sum(not g["prior"]["deployment"] and not g["prior"]["innate"]
                                        for g in selected),
                current_only=sum(not g["reference"] for g in selected),
                variants=sum("variant" in g["limitations"] for g in selected),
                custom_names=sum("custom" in g["limitations"] for g in selected),
                legacy_tags=sum(bool(g["legacy_tags"]) for g in selected),
                tag_slots=sum(bool(g["local_tag_slots"]) for g in selected),
                mismatched_tag_count=sum(not g["same_tag_count"] for g in selected),
                legacy_bond=sum("ability.bond" in g["legacy_tags"] for g in selected),
                opaque_slots=sum(bool(g["contextual_slots"]) for g in selected),
                cases=len(rows), matched=len(exact), mirror_pairs=len(exact)//2,
                failures=len(rows)-len(exact), issues=dict(Counter(i for r in rows for i in r["issues"])),
                control_pairs=len(compared), changes=dict(Counter(r["comparison"]["delta"] for r in compared)),
                subjects_with_control=len(set().union(*distinct.values())),
                subjects_with_outcome_change=len(set().union(*impacted.values())),
                mechanisms={k: dict(subjects=len(distinct[k]), changed_subjects=len(impacted[k]), **counts)
                            for k, counts in sorted(mechanisms.items())},
                by_test={k: dict(v) for k, v in sorted(tests.items())},
                enabled_cases=len(originals),
                by_source=dict(Counter(r["source"] for r in exact)),
                accepted_strikes=sum(len(r["outcome"]["strikes"]) for r in exact),
                deaths=sum(len(r["outcome"]["dead"]) for r in exact),
                simultaneous_losses=sum(a["mutual_loss"] for r in exact for a in r["outcome"]["strikes"]),
                unresolved_plays=sum(sum(n for name, n in r["outcome"]["unresolved"].items()
                                         if name.startswith("<card:")) for r in exact),
                applicable_cards=0, activated=0, **NO_RULE)
