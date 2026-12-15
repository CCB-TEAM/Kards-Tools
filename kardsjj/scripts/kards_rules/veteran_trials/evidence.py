"""Independent assertions on observable fields. No game rules or old IR are executed here."""
from .. import veteran_profiles as vp
from ..bytecode import require
from ..storage import digest


CORE = ("attack", "defense", "max_defense", "cost", "operation", "heavy_armor", "effect_type")
WORDS = ("words", "abilities")
IMMUTABLE = ("owner", "id", "name", "cost", "attacks_this_turn")
LOCATION = ("zone", "slot", "entered_play_on_turn", "has_moved_this_turn")


def _expected(profile, veteran):
    stats = profile["stats"]
    words = list(profile["keywords"])
    if profile["heavy_armor"]:
        words.append("HeavyArmor")
    if veteran:
        words.append("Veteran")
    return dict(attack=stats["attack"], defense=stats["defense"], max_defense=stats["defense"],
                cost=stats["cost"], operation=stats["operation_cost"], heavy_armor=profile["heavy_armor"],
                effect_type=profile["effect_type"], words=sorted(words), abilities=profile["innate_abilities"])


def _check(actual, expected, reason):
    require(all(k in actual and type(actual[k]) is type(v) and actual[k] == v for k, v in expected.items()), reason)


def _core(unit, profile, issues):
    expected = _expected(profile, True)
    _check(unit, {k: expected[k] for k in CORE} | {"flag": True}, "upgrade_values")
    require("Veteran" in unit["words"], "upgrade_marker")
    for field in WORDS:
        if unit[field] != expected[field]:
            issues.add("variant_" + field)


def _entry(trace, event, source, target, program):
    positions = [i for i, t in enumerate(trace) if t["kind"] == "event" and t["source"] == source
                 and t["name"] == event]
    require(len(positions) == 1, "callback_count")
    index = positions[0]
    require(trace[index]["target"] == target and index + 1 < len(trace), "callback_subject")
    first = trace[index + 1]
    _check(first, dict(kind="step", source=source, pc=program["entrypoints"][event]), "callback_address")
    return index


def _query(trace, program, has, mode):
    matches = [i for i, t in enumerate(trace) if t["kind"] == "result" and t["fn"] == vp.QUERY]
    require(len(matches) == 1, "query_count")
    pos = matches[0]
    result = trace[pos]
    _check(result, dict(source=32, receiver=31, value=has, slot=has), "query_receiver_or_slot")
    require(pos > 0 and any(step["i"] == result["pc"] and step.get("fn") == vp.QUERY
                            for step in program["steps"]), "query_program")
    _check(trace[pos - 1], dict(kind="step", source=32, fn=vp.QUERY, pc=result["pc"]), "query_position")
    if mode == "order":
        entry = program["entrypoints"]["OnPlayedFromHand"]
        require(any(t["kind"] == "step" and t["source"] == 32 and t["pc"] == entry
                    for t in trace[:pos]), "order_entry")
    calls = [i for i, t in enumerate(trace) if t["kind"] == "step" and t["source"] == 32 and t["fn"] == vp.MAKE]
    require(len(calls) == int(has) and (not calls or pos < calls[0]), "query_branch")
    return result["slot"]


def _amount(program, trace, name):
    calls = [step for step in program["steps"] if step.get("fn") == name]
    require(len(calls) == 1 and len(calls[0]["args"]) == 6, "amount_shape")
    call = calls[0]
    args = call["args"]
    require(args[3] == {"int": 1} and args[4] == {"bool": False} and type(args[2].get("int")) is int,
            "amount_mode")
    matches = [i for i, t in enumerate(trace) if t["kind"] == "step" and t["source"] == 32
               and t["fn"] == name and t["pc"] == call["i"]]
    require(len(matches) == 1, "amount_call")
    return args[2]["int"], matches[0]


def _credit_gain(program, trace):
    """Only statically bound friendly-side literals can offset the order cost."""
    total = 0
    for step in trace:
        if step["kind"] != "step" or step["source"] != 31 or step["fn"] != "GiveKreditsBySide":
            continue
        calls = [s for s in program["steps"] if s.get("fn") == step["fn"] and s["i"] == step["pc"]]
        require(len(calls) == 1, "credit_origin")
        args = calls[0]["args"]
        require(len(args) == 4 and args[0] == {"var": "side", "scope": "instance"}
                and args[2] == {"var": "cardID", "scope": "instance"} and type(args[1].get("int")) is int
                and 0 < args[1]["int"] < 100, "credit_mode")
        total += args[1]["int"]
    return total


def _component(out, obs, issues, profiles, has, variant):
    mode, name = out["mode"], out["name"]
    before, after, trace = obs["before"], obs["after"], obs["trace"]
    require(not obs["programs_executed"] and not obs["moved"] and not obs["created"]
            and not obs["acted"] and not obs["setup"], "component_not_isolated")
    if mode == "lookup":
        require(before == after and not trace and not obs["actions"], "lookup_mutated")
        # KLink strips a suffix in ResolveBaseName. This result is not evidence
        # that an already veteran form can itself upgrade to another form.
        if before["has"] and before["lookup"] == name:
            issues.add("variant_self_lookup")
        out["lookup"] = before["lookup"]
        return
    require(obs["second"] == after and obs["span"] == len(trace), "repeat_upgrade")
    should_upgrade = has and mode == "direct" and out["zone"] != "hand"
    if not should_upgrade:
        require(before == after and not trace and not obs["actions"], "guard_modified")
        return
    require(len(trace) == 1 and obs["actions"].count("ZActionMakeVeteran") == 1
            and obs["actions"][-1] == "ZActionMakeVeteran", "direct_trigger")
    _check(trace[0], dict(kind="upgrade", source=31, variant=variant, unit=after["target"]), "direct_record")
    _core(after["target"], profiles[variant], issues)
    _check(after["target"], {k: before["target"][k] for k in LOCATION}, "direct_position")
    _check(after, {k: before[k] for k in before if k not in ("target", "veteran", "actions")}, "direct_extra")
    require(after["veteran"] is True and len(obs["actions"]) == after["actions"], "direct_flag")
    out["upgraded"] = True


def _moved(out, obs, programs, profiles, issues):
    c, t = obs["before"], obs["after"]
    trace = obs["trace"]
    mode, name = out["mode"], out["name"]
    target, final = c["target"], t["target"]
    if not out["enabled"]:
        require(not obs["acted"] and c == t and not obs["moved"] and not obs["created"] and not trace
                and c["credits"] + 1 == target["operation"], "short_move")
        return
    require(obs["acted"] and t["front"] == out["owner"] and c["credits"] - t["credits"] == target["operation"]
            and obs["moved"] == [{"card_id": 31, "from": target["zone"], "destination": 7, "slot": 0}],
            "move_commit")
    _check(final, dict(zone=7, slot=0, has_moved_this_turn=True, entered_play_on_turn=6), "move_destination")
    pos = _entry(trace, vp.MOVE, 31, 31, programs[name])
    out["entered"] = True
    calls = [i for i, t in enumerate(trace) if t["kind"] == "step" and t["source"] == 31 and t["fn"] == vp.MAKE]
    own = [i for i, t in enumerate(trace) if t["kind"] == "upgrade" and t["source"] == 31]
    if own:
        require(mode == "move" and len(calls) == len(own) == 1 and pos < calls[0] < own[0],
                "move_upgrade_sequence")
        require(obs["actions"].count("ZActionMakeVeteran") == 1 and final == trace[own[0]]["unit"],
                "move_upgrade_final")
    else:
        _check(final, {k: target[k] for k in (*CORE, *WORDS, "flag")}, "move_unit_changed")
    if obs["created"]:
        require(mode == "advanced_move" and len(obs["created"]) == 1, "unexpected_spawn")
        created = obs["created"][0]
        shape = [s for s in programs[name]["steps"] if s.get("fn") == "SpawnNextToCard"]
        require(len(shape) == 1 and shape[0]["args"][0] == {"name": name}
                and any(x["kind"] == "step" and x["source"] == 31 and x["fn"] == "SpawnNextToCard"
                        and x["pc"] == shape[0]["i"] for x in trace), "neighbor_call")
        _check(created, dict(name=name, owner=out["owner"], zone=7, slot=1, entered_play_on_turn=7),
               "neighbor_location")
        _core(created, profiles[name + "_vet"], issues)
        require(created["id"] not in c["cards"] and sorted(c["cards"] + [created["id"]]) == t["cards"]
                and len([x for x in trace if x["kind"] == "upgrade" and x["source"] == created["id"]
                         and x["variant"] == name + "_vet" and x["unit"] == created]) == 1,
                "neighbor_identity")
        out["neighbor"] = created["name"]
        issues.add("spawn_parameters_inferred")
    else:
        require(c["cards"] == t["cards"], "move_cards")


def _played(out, obs, programs, issues, has, own):
    mode, witness = out["mode"], out["witness"]
    p = programs[witness]
    c, t, trace = obs["before"], obs["after"], obs["trace"]
    acted, enabled = obs["acted"], out["enabled"]
    require(acted and c["front"] == t["front"] == 0, "play_action")
    if mode == "deploy":
        require(c["witness"]["flag"] and c["witness"] == t["witness"], "witness_not_veteran")
        if enabled:
            _entry(trace, "OnOtherCardPlayedFromHand", 32, 31, p)
            out["observer"] = True
        else:
            require(not trace and not own, "disabled_deployment")
        _check(t["target"], dict(zone=4 + out["owner"], slot=2, entered_play_on_turn=7), "deployment_position")
        require(t["credits"] == c["credits"] - c["target"]["cost"] and not obs["created"]
                and obs["moved"] == [dict(card_id=31, **{"from": c["target"]["zone"]},
                                         destination=t["target"]["zone"], slot=2)], "deployment_commit")
        basis = trace[own[0]]["unit"] if own else c["target"]
        _check(t["target"], {k: basis[k] for k in (*CORE, *WORDS, "flag")}, "deployment_end")
    else:
        gain = _credit_gain(programs[out["name"]], trace)
        if gain:
            out["callback_credits"] = gain
        require(obs["moved"] == [dict(card_id=32, **{"from": c["witness"]["zone"]}, destination=8, slot=0)]
                and t["witness"] == dict(c["witness"], zone=8, slot=0, entered_play_on_turn=7)
                and t["credits"] == c["credits"] - c["witness"]["cost"] + gain, "order_commit")
        _check(t["target"], {k: c["target"][k] for k in LOCATION}, "order_moved_target")
        attack, a = _amount(p, trace, "ChangeAttack")
        defense, d = _amount(p, trace, "ChangeDefense")
        require((not own or own[0] < a) and a < d, "order_stat_sequence")
        basis = trace[own[0]]["unit"] if own else c["target"]
        _check(t["target"], dict(attack=basis["attack"] + attack, defense=basis["defense"] + defense,
                                  max_defense=basis["max_defense"] + defense, operation=basis["operation"],
                                  heavy_armor=basis["heavy_armor"], flag=basis["flag"]), "order_stats")
        if obs["created"] or t["hq"] != c["hq"] or any(t["target"][k] != basis[k] for k in WORDS):
            issues.add("additional_callback_effect")
        out["delta"] = [attack, defense]
    if enabled:
        out["query"] = _query(trace, p, has, mode)
        out["entered"] = True
    require(bool(own) == (enabled and has), "unexpected_upgrade")


def _event(out, obs, issues, profiles, programs, has, variant):
    mode, name = out["mode"], out["name"]
    c, t = obs["before"], obs["after"]
    trace = obs["trace"]
    own = [i for i, x in enumerate(trace) if x["kind"] == "upgrade" and x["source"] == 31]
    require(len(own) <= 1 and obs["span"] == len(trace), "multiple_upgrades")
    if own:
        advanced = trace[own[0]]
        require(advanced["variant"] == variant and has, "wrong_variant")
        _core(advanced["unit"], profiles[variant], issues)
        _check(advanced["unit"], {k: t["target"][k] for k in (*IMMUTABLE, *LOCATION)}, "upgrade_location")
        require(t["veteran"] and t["target"]["flag"], "upgrade_flag")
        out["upgraded"] = True
    else:
        require(t["veteran"] == c["veteran"] and t["target"]["flag"] == c["target"]["flag"], "missing_upgrade")
    self_entry = None
    if own and vp.SELF in programs[name]["entrypoints"]:
        self_entry = _entry(trace, vp.SELF, 31, 31, programs[name])
        require(own[0] < self_entry, "self_before_upgrade")
        out["self_event"] = True
    else:
        require(not any(x["kind"] == "event" and x["name"] == vp.SELF and x["source"] == 31 for x in trace),
                "unexpected_self_call")
    if mode in ("move", "advanced_move"):
        _moved(out, obs, programs, profiles, issues)
    elif mode in ("order", "deploy"):
        _played(out, obs, programs, issues, has, own)
    else:
        require(not obs["acted"] and own and self_entry is not None and c["front"] == t["front"]
                and not obs["moved"], "callback_only")
        require(c["target"]["zone"] == t["target"]["zone"] and c["target"]["slot"] == t["target"]["slot"],
                "callback_location")
        if mode == "self":
            out["entered"] = True
        elif out["enabled"]:
            observer = _entry(trace, vp.OTHER, 32, 31, programs[out["witness"]])
            require(own[0] < observer < self_entry, "observer_order")
            out["entered"] = out["observer"] = True
        else:
            require(not any(x["kind"] == "event" and x["name"] == vp.OTHER for x in trace),
                    "masked_observer")
        if obs["created"] or t["hq"] != c["hq"] or t["target"] != trace[own[0]]["unit"] \
                or t["witness"] != c["witness"] or t["credits"] != c["credits"]:
            issues.add("additional_callback_effect")


def _check_case(out, obs, seed, profiles, programs, unused, issues):
    mode, name, owner = out["mode"], out["name"], out["owner"]
    variant = name + "_vet"
    has = variant in profiles and mode != "missing"
    c, t = obs["before"], obs["after"]
    require(not obs["faults"] and not obs["waiting"] and not obs["unimplemented_calls"]
            and not obs["unsupported_ops"] and not obs["variant_fallbacks"], "kernel_incomplete")
    if obs["state_issues"]:
        issues.add("diagnostic")
    for event in obs["trace"] + obs["setup"]:
        if event["kind"] == "unwritten":
            actor = {31: name, 32: out["witness"]}.get(event["source"])
            if not any(event["pc"] == p["index"] and event["fn"] == p["fn"] for p in unused.get(actor, ())):
                issues.add("unproved_output")
    front, hand = out["zone"] == "front", out["zone"] == "hand"
    loc = 7 if front else (2 if hand else 4) + owner
    _check(c["target"], dict(id=31, name=name, owner=owner, zone=loc, slot=0 if front or hand else 1,
                              entered_play_on_turn=-1 if hand else 6, has_moved_this_turn=False, attacks_this_turn=0),
           "target_initial")
    _check(t["target"], {k: c["target"][k] for k in IMMUTABLE}, "target_replaced")
    _check(c, dict(active=owner, seed=seed, front=owner if front else 0, enemy=12, hq=[20, 20],
                   cards=[1, 31, 32, 41] if out["witness"] else [1, 31, 41]), "initial_state")
    require(t["active"] == owner and t["seed"] == seed, "turn_changed")
    if mode == "advanced_move":
        _core(c["target"], profiles[variant], issues)
        require(c["veteran"] and sum(x["kind"] == "upgrade" and x["source"] == 31
                                     for x in obs["setup"]) == 1, "setup_upgrade")
    else:
        expected = _expected(profiles[name], False)
        if mode == "dead":
            expected["defense"] = 0
        _check(c["target"], expected | {"flag": False}, "initial_definition")
        require(c["veteran"] is False, "already_veteran")
    if out["witness"]:
        witness = out["witness"]
        if not profiles[witness]["reference_match"]:
            issues.add("witness_reference_differs")
        observer_owner = 3 - owner if mode == "opponent" else owner
        _check(c["witness"], dict(id=32, name=witness, owner=observer_owner,
                                  zone=observer_owner + (2 if mode == "order" else 4)), "witness_identity")
        if mode == "deploy":
            _core(c["witness"], profiles[witness + "_vet"], issues)
        else:
            _check(c["witness"], _expected(profiles[witness], False), "witness_definition")
    if mode != "lookup":
        require(c["has"] is has and t["has"] is has and c["lookup"] == t["lookup"] ==
                (variant if has else name), "template_lookup")
    if mode in ("direct", "missing", "dead", "lookup"):
        _component(out, obs, issues, profiles, has, variant)
    else:
        _event(out, obs, issues, profiles, programs, has, variant)


def assess(case, observed, repetition, seed, profiles, programs, unused):
    signature = digest(observed)
    out = dict(case, repeatable=signature == digest(repetition), sha256=signature, checked=False,
               reproduced=False, entered=False, self_event=False, observer=False, upgraded=False,
               eligible=False, effect_verified=False)
    issues = set()
    try:
        require(observed["scene"] == case and out["repeatable"], "repeat_or_identity")
        require(observed["error"] is None, "driver_error")
        _check_case(out, observed, seed, profiles, programs, unused, issues)
        out["reproduced"] = True
        out["checked"] = not issues
        after = observed["after"]
        out["final"] = [after["target"][key] for key in ("attack", "defense", "operation", "zone", "slot")]
        out["events"] = [x["name"] for x in observed["trace"] if x["kind"] == "event"]
        out["actions"] = observed["actions"]
    except (KeyError, IndexError, ValueError, TypeError) as exc:
        issues.add(str(exc) if isinstance(exc, ValueError) else "invalid_evidence")
    out["issues"] = sorted(issues)
    return out
