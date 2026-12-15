"""Control programs measure the lookup, never supply a missing card effect."""
from collections import Counter

from ..bytecode import require
from ..static_actions import audit as static, oracle, scenes
from ..storage import digest


HAND = "OnPlayedFromHand"
UNUSED = "OnIsolatedProbeNeverSent"
NEUTRAL = ("empty", "same_name_empty", "unrelated_event", "return_only")
FALLBACK = ("base_only", "base_with_empty_variant")
MODES = (*NEUTRAL, "change_attack", *FALLBACK)


def marker(name, *, change=True):
    # A synthetic +1 is an intentionally observable disturbance. It has no
    # card-specific inputs or target selection and is never shipped as IR.
    statements = []
    if change:
        statements.append(dict(i=1, op="call", fn="ChangeAttack",
                               recv=dict(var="cardFunction", scope="instance"),
                               args=[{"self": True}, dict(var="cardID", scope="instance"), {"int": 1},
                                     {"int": 1}, {"bool": False}, dict(var="ignored", scope="local")],
                               outs=[dict(param=5, slot="ignored")]))
    statements.append(dict(i=len(statements)+1, op="return"))
    return dict(entrypoints={name: 1}, steps=statements)


def library(mode, profiles, pairs):
    require(mode in MODES, "unknown_lookup_control")
    if mode == "empty":
        return {}
    if mode == "same_name_empty":
        return {k: {} for k in profiles}
    if mode in FALLBACK:
        result = {base: marker(HAND) for variant, base in pairs.items() if variant in profiles}
        require(result and not set(result).intersection(profiles), "invalid_base_probe")
        if mode == "base_with_empty_variant":
            result.update({key: {} for key in pairs if key in profiles})
        return result
    event = UNUSED if mode == "unrelated_event" else HAND
    return {k: marker(event, change=mode != "return_only") for k in profiles}


def plan(groups, seed):
    require(type(seed) is int and 0 <= seed < 2**64, "invalid_seed")
    profiles = {k: g["profile"] for k, g in groups.items() if not g["blocked_by"]}
    foes = scenes.fixtures(groups)
    tests = []
    for key, profile in sorted(profiles.items()):
        cases = scenes.cases(profile, foes, seed, legacy_tags=groups[key]["legacy_tags"], extra_placement=True)
        tests.extend(t for t in cases if t["omit"] is None
                     and t["test"] in ("duel", "immediate", "retaliation", "advance", "crowded"))
    require(len(tests) == len(profiles)*10 and tests
            and len({(t["id"], t["owner"], t["test"]) for t in tests}) == len(tests),
            "incomplete_controls")
    return profiles, foes, tests


def modes(trial, pairs):
    if trial["test"] not in ("duel", "crowded"):
        return NEUTRAL
    return MODES if trial["test"] == "duel" and trial["id"] in pairs else (*NEUTRAL, "change_attack")


def expected_lookup(mode, key, pairs):
    require(mode in MODES and (mode not in FALLBACK or key in pairs), "unbound_marker")
    base = pairs.get(key, key)
    own = mode not in ("empty", "base_only")
    visible = [] if mode in ("empty", "same_name_empty", "base_with_empty_variant") else [
        UNUSED if mode == "unrelated_event" else HAND]
    shared = [HAND] if mode in FALLBACK else visible if key == base else []
    return dict(name=key, legacy_base=base, resolved=key if own else base if mode in FALLBACK else None,
                direct=own, names=visible, hand=mode in ("return_only", "change_attack", *FALLBACK),
                available=shared, shared=shared, own_script=False)


def check(mode, trial, profiles, pairs, first, second, *, model_type=oracle.Expected):
    """Predict actual outcomes independently, including all synthetic mutations."""
    same = static._equal
    require(mode in modes(trial, pairs) and trial["omit"] is None, "unexpected_marker_scenario")
    same(first, second, "different_repetition")
    require(set(first) == {"lookup", "observation"}, "probe_failure")
    lookup = expected_lookup(mode, trial["id"], pairs)
    same(first["lookup"], lookup, "unexpected_dispatch")
    observation = first["observation"]
    same(observation["scene"], trial, "scene_changed")
    require(set(observation) == set(static.CLEAN) | {"scene", "declared", "definition", "before", "log",
                                                    "legacy_bond", "spawned", "unresolved"},
            "unexpected_observation")
    model = model_type(trial, profiles)
    same(observation["declared"], model.declared, "wrong_declaration")
    same(observation["definition"], model.definition, "wrong_definition")
    same(observation["before"], model.state, "changed_input")
    require(observation["legacy_bond"] is trial["legacy_bond"], "changed_legacy_tag")
    steps = observation["log"]
    require(len(steps) == len(trial["steps"]), "partial_trace")
    calls = 0
    missing = f'<card:{trial["id"]}>'
    for i, (op, actual) in enumerate(zip(trial["steps"], steps, strict=True)):
        predicted = model.execute(op)
        require(predicted is not None, "unexpected_skipped_step")
        if op == "play" and predicted["accepted"]:
            # This is the expectation only. The real missing diagnostic and all
            # other engine counters are read and compared without removing any.
            if lookup["hand"] or lookup["names"]:
                del model.messages[missing]
            if lookup["hand"]:
                calls += 1
                if mode != "return_only":
                    model.subject["attack"] += 1
                    predicted["effects"].append("ZActionGainAttack")
        same(actual, dict(predicted, after=model.state), f"transition_{i}_{op}")
    same(observation["spawned"], model.spawned, "unexpected_creation")
    same(observation["unresolved"], dict(model.messages), "unexpected_diagnostics")
    same({k: observation[k] for k in static.CLEAN}, dict(static.CLEAN, programs_executed=calls),
         "unexpected_program_execution")
    # Only execution count and diagnostics differ across neutral runs. All
    # other fields, including the unmodified action log, must be identical.
    physical = digest({k: v for k, v in observation.items() if k not in ("programs_executed", "unresolved")})
    outcome = static._outcome(observation)
    return dict(trace=digest(first), physical=physical, mirror=digest(outcome),
                calls=calls, missing=observation["unresolved"].get(missing, 0),
                played=outcome["played"], attack=outcome["source"]["attack"],
                rejected=outcome["rejected"], strikes=len(outcome["strikes"]),
                initiated=any(s["by"] == model.subject["id"] for s in outcome["strikes"]),
                diagnostics=outcome["unresolved"])


def observe(mode, trial, profiles, pairs, first, second):
    try:
        return check(mode, trial, profiles, pairs, first, second)
    except (KeyError, ValueError, TypeError, IndexError, StopIteration) as exc:
        return dict(issue=str(exc) if isinstance(exc, ValueError) else "malformed_receipt")


def compare(trial, pairs, current, mirror):
    """A warning disappears only with an event present; a positive program must run."""
    expected = modes(trial, pairs)
    require(tuple(current) == tuple(mirror) == expected, "incomplete_lookup_matrix")
    issues = sorted({rec["issue"] for row in (current, mirror) for rec in row.values() if "issue" in rec})
    info = dict(owner=trial["owner"], test=trial["test"], modes=len(expected), matched=False,
                input_sha256=digest(trial), issues=issues)
    if issues:
        return info
    try:
        require(all(current[k]["mirror"] == mirror[k]["mirror"] for k in expected), "side_changed_result")
        empty = current["empty"]
        require(len({current[k]["physical"] for k in NEUTRAL}) == 1, "neutral_state_difference")
        perturb = current.get("change_attack")
        changed = False
        if perturb is not None:
            changed = perturb["physical"] != empty["physical"]
            require(changed is empty["played"] and perturb["attack"] == empty["attack"]+int(changed),
                    "positive_control_failed")
            for mode in FALLBACK:
                if mode in current:
                    require(current[mode]["physical"] == perturb["physical"], "fallback_not_observed")
        info.update(matched=True, state_sha256=empty["physical"],
                    traces={k: v["trace"] for k, v in current.items()},
                    programs={k: v["calls"] for k, v in current.items()},
                    missing={k: v["missing"] for k, v in current.items()},
                    baseline_diagnostics=empty["diagnostics"], played=empty["played"],
                    rejected=empty["rejected"], strikes=empty["strikes"],
                    attack=empty["attack"], controlled_attack=perturb["attack"] if perturb else None,
                    observable_change=changed, base_control="base_only" in current)
    except ValueError as exc:
        info["issues"].append(str(exc))
    return info


def totals(groups):
    rows = list(groups.values())
    tests = [x for row in rows for x in row["paths"]]
    matched = [t for t in tests if t["matched"]]
    return dict(subjects=len(rows), selected=sum(bool(row["paths"]) for row in rows),
                blocked=sum(bool(row["blocked_by"]) for row in rows),
                tiers=dict(Counter(row["tier"] for row in rows)),
                minimal_inputs_matched=sum(row["minimal_inputs_matched"] for row in rows),
                isolated_agreement=sum(row["locally_matched"] for row in rows),
                trials=len(tests), paired=sum(t["owner"] == 1 for t in matched),
                cases=sum(t["modes"] for t in tests), matched=sum(t["modes"] for t in matched),
                failures=len(tests)-len(matched), issues=dict(Counter(c for t in tests for c in t["issues"])),
                played=sum(t["played"] for t in matched), denied=sum(not t["played"] for t in matched),
                positive_changes=sum(t["observable_change"] for t in matched),
                fallback_changes=sum(t["observable_change"] and t["base_control"] for t in matched),
                missing={k: sum(t["missing"].get(k, 0) for t in matched) for k in MODES},
                calls={k: sum(t["programs"].get(k, 0) for t in matched) for k in MODES},
                activated=0, **static.NO_RULE)
