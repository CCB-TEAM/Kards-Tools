"""Check the active and deliberately incomplete-template arms independently."""
from collections import Counter

from .. import veteran_profiles as vp
from ..bytecode import require
from ..outputs import MUTATORS, _uses
from ..reaction_evidence import _certificate
from ..storage import digest
from ..veteran_trials import evidence as core
from .fixtures import HAND, SPAWN


SOURCE, OTHER = 31, 32
ERRORS = (TypeError, KeyError, ValueError, IndexError, StopIteration, AttributeError)
CAUSES = {
    "order": {"OnPlayedFromHand"}, "play": {"OnPlayedFromHand", "OnEnterPlay"},
    "start": {"OnStartOfTurn", "OnBeforeStartOfTurn"}, "move": {vp.MOVE},
    "destroy": {"OnDestroyed"}, "destroy_enemy": {"OnOtherCardDestroyed", "OnBeforeOtherCardDestroyed"},
    "heal": {"OnFullyRepaired"}, "attack": {"OnSurvivedCombat", "OnAfterAttack"},
    "attack_hq": {"OnAfterAttack"}, "observe": {"OnOtherCardPlayedFromHand", "OnOtherCardEnterPlay"},
}
METHODS = {vp.MAKE, "ChangeAttack", "ChangeDefense", "GiveShock", "GiveKreditsBySide",
           "MakeCardsFight", "JSON_SetBool", "RemoveBlitz"}


def _unit(board, uid):
    found = [c for c in board["units"] if c["id"] == uid]
    require(len(found) == 1, "instance_not_unique")
    return found[0]


def _effects(row):
    return [x for x in row["trace"] if x["kind"] == "upgrade"]


def _baseline(data):
    return {k: v for k, v in data.items() if k not in ("missing", "diagnostics", "outputs", "evidence")}


def _slot_signature(line):
    return tuple(line[k] for k in ("source", "pc", "fn", "slot", "param"))


def _proof(line, name, programs, proofs, helpers):
    fn, param = line["fn"], line["param"]
    pg = programs[name]
    uses = Counter(_uses(pg))
    for key in ("local_inputs", "local_outputs"):
        for values in pg.get(key, {}).values():
            uses.update(values)
    uses.update(pg.get("instance_defaults", {}).keys())
    item = _certificate(fn, line["slot"], line["pc"], proofs[name], helpers, pg, uses)
    require(item["param"] == param, "wrong_output_position")
    return dict(item, source=line["source"])


def _outputs(arms, programs, proofs, helpers):
    """Null is recorded in the baseline. Only previously certified unread outputs may be perturbed."""
    raw, repeat, low, high, again = arms
    require(digest(raw) == digest(repeat) and digest(low) == digest(again), "repeat_changed")
    require(digest(_baseline(raw)) == digest(_baseline(low)) == digest(_baseline(high)),
            "execution_depends_on_output")
    scene = raw["scene"]
    warnings = raw["missing"]
    require(raw["diagnostics"] == [f"[!] {x['fn']} 返回 null，输出槽未写入" for x in warnings]
            and all(x["fn"] in METHODS for x in warnings), "unresolved_output")
    require(all(x["fn"] in {SPAWN, HAND} for x in raw["evidence"]), "unexpected_baseline_substitution")
    confirmed = []
    for record in warnings:
        source = record["source"]
        role = scene["name"] if source == SOURCE else scene.get("witness") if source == OTHER else None
        require(role in programs and any(x["kind"] == "step" and x["source"] == source
                and x["pc"] == record["pc"] and x["fn"] == record["fn"] for x in raw["trace"]),
                "unbound_output_source")
        if record["fn"] in MUTATORS:
            confirmed.append(_proof(record, role, programs, proofs, helpers))
        else:
            require(record["fn"] == "JSON_SetBool" and helpers["counter_outputs"] is True and record["param"] == 3,
                    "unconfirmed_writer_output")
    for trial, upper in ((low, False), (high, True)):
        require(not trial["missing"] and not trial["diagnostics"], "unresolved_trial_output")
        evidence = [x for x in trial["evidence"] if x["fn"] not in (SPAWN, HAND)]
        require([x for x in trial["evidence"] if x["fn"] in (SPAWN, HAND)] == raw["evidence"],
                "creation_depends_on_output")
        slots = {_slot_signature(w) for w in warnings}
        require([x for x in trial["outputs"] if _slot_signature(x) not in slots] == raw["outputs"],
                "ordinary_output_changed")
        filled = [x for x in trial["outputs"] if _slot_signature(x) in slots]
        for original, event, output in zip(warnings, evidence, filled, strict=True):
            fn = original["fn"]
            require(event["fn"] == fn and _slot_signature(original) == _slot_signature(output),
                    "wrong_output_order_or_slot")
            if fn in MUTATORS:
                expected = int(upper) if helpers["helpers"][fn]["output_type"] == "num" else upper
                require(event["original_null"] and event["during_play"] and event["source"] == original["source"]
                        and type(event["forced"]) is type(expected) and event["forced"] == expected,
                        "wrong_output_substitution")
            else:
                expected = True
                require(event["written"] and event["typed"] and event["target"] == original["source"]
                        and type(event["value"]) is bool, "typed_writer_not_confirmed")
            require(all(type(output[k]) is type(expected) and output[k] == expected for k in ("result", "value")),
                    "output_readback_mismatch")
    return confirmed


def _frames(obs, programs):
    frames = obs["output_frames"]
    require(len(frames) == obs["programs_executed"], "untracked_vm_invocation")
    trace = obs["trace"]
    for frame in frames:
        name, body = frame["name"], frame["body"]
        require(name in programs and body and 0 <= frame["start"] < frame["end"] <= len(trace), "unbound_event")
        pg = programs[name]
        entry = pg["locals"][body][0]["i"] if frame["local"] else pg["entrypoints"][body]
        step = trace[frame["start"]]
        require(step["kind"] == "step" and step["source"] == frame["source"] and step["pc"] == entry,
                "entry_address_mismatch")
        if frame["local"]:
            require(frame["entry"] == entry, "invalid_local_entry")


def _clean(obs, scene, seed, programs):
    require(obs["scene"] == scene and not obs["error"] and obs["acted"], "action_not_accepted")
    require(not any(obs[k] for k in ("waiting", "faults", "truncated", "variant_fallbacks",
                                      "unimplemented_calls", "unsupported_ops")), "incomplete_kernel")
    require(not any("Random" in c or "Shuffle" in c or "GetAllActiveStaticCards" in c for c in obs["calls"]),
            "external_pool_or_random")
    require(obs["before"]["seed"] == obs["after"]["seed"] == seed & 0xFFFFFFFF
            and obs["before"]["cursor"] == obs["after"]["cursor"] == 0, "random_stream_changed")
    _frames(obs, programs)


def _template(profile):
    return dict(profile["stats"], **{k: profile[k] for k in
                ("id", "heavy_armor", "effect_type", "cipher", "target_tax", "keywords", "innate_abilities")})


def _check_action(obs, profiles, programs):
    scene, before, after = obs["scene"], obs["before"], obs["after"]
    name, side, action = scene["name"], scene["owner"], scene["mode"]
    source = _unit(before, SOURCE)
    expected = core._expected(profiles[name], False)
    if scene["zone"] == "wounded":
        expected["defense"] -= 1
    hand = action in ("order", "play")
    ground = profiles[name]["stats"]["kind"] in ("tank", "infantry")
    front = ground and (scene["zone"] == "front" or action in ("attack", "attack_hq"))
    zone = 2 + side if hand else 7 if front else 4 + side
    core._check(source, dict(expected, id=SOURCE, owner=side, name=name, zone=zone,
                             slot=0 if front or hand else 1, flag=False), "source_definition_or_location")
    actor = 3 - side if action in ("start", "destroy_enemy") else side
    require(before["credits"] == before["opposing"] == after["opposing"] == 12 and before["active"] == actor
            and before["turn"] == 7 and after["turn"] == 7 + int(action == "start")
            and after["active"] == (side if action == "start" else actor)
            and not any(t[k] for t in (before, after) for k in ("restrictions", "effects")), "turn_or_external_effect")
    effect = _unit(after, SOURCE)
    require(effect["owner"] == side and effect["name"] == name and effect["cost"] == source["cost"],
            "source_replaced")
    paid = 0
    if action in ("attack", "attack_hq", "move"):
        paid = source["operation"]
        if action == "move":
            require(effect["zone"] == 7 and after["front"] == side and effect["has_moved_this_turn"],
                    "move_not_committed")
        else:
            require(effect["attacks_this_turn"] == 1 and effect["zone"] == source["zone"], "attack_not_committed")
    elif hand:
        paid = source["cost"]
        require(effect["zone"] == (8 if action == "order" else 4 + side) and effect["entered_play_on_turn"] == 7,
                "play_not_committed")
        if action == "order":
            target = scene["witness"]
            core._check(_unit(before, OTHER), dict(core._expected(profiles[target], False), name=target,
                        owner=side, zone=4 + side, slot=1, entered_play_on_turn=6, flag=False), "initial_order_target")
    elif action == "observe":
        actor = _unit(before, OTHER)
        played = _unit(after, OTHER)
        tag = scene["zone"].startswith("subtype.")
        paid = actor["cost"]
        require(actor["owner"] == side and actor["zone"] == 2 + side and played["owner"] == side
                and actor["name"] == played["name"] == "fixture_" + ("order" if tag else scene["zone"])
                and played["zone"] == (8 if tag else 4 + side), "observer_stimulus")
    elif action in ("destroy", "destroy_enemy"):
        require(_unit(after, SOURCE if action == "destroy" else 42)["zone"] == 8, "destruction_not_committed")
    gain = core._credit_gain(programs[name], obs["trace"])
    if action == "order":
        extra = [dict(x, source=SOURCE) for x in obs["trace"] if x.get("source") == OTHER]
        gain += core._credit_gain(programs[scene["witness"]], extra)
    require(after["credits"] == before["credits"] - paid + gain, "credit_delta")
    return dict(paid=paid, gain=gain, initial=before["credits"], final=after["credits"])


def _target(obs, control, identity, profiles, programs):
    scene, trace = obs["scene"], obs["trace"]
    source = scene["name"]
    key = scene["witness"] or source
    require(identity["identity"] and identity["id"] == key and identity["legacy_fields_match"]
            and not identity["legacy_differences"], "unchecked_relation")
    variant = identity["variant"]
    require(identity["records_sha256"] == [profiles[key]["sha256"], profiles[variant]["sha256"]], "stale_template")
    require(len(obs["dispatch"]) == 1 and len(_effects(obs)) == 1
            and obs["actions"].count("ZActionMakeVeteran") == 1, "no_single_upgrade")
    call, = obs["dispatch"]
    upgrade, = _effects(obs)
    old, new = call["before"], upgrade["unit"]
    uid = old["id"]
    require(call["signature"] and call["source"] == SOURCE and call["original_null"] is True
            and call["candidate"] == upgrade["variant"] == variant and upgrade["source"] == uid
            and digest(upgrade["template"]) == digest(_template(profiles[variant])), "wrong_upgrade_template")
    require(old["owner"] == scene["owner"] and old["name"] == key and old["zone"] in (5, 6, 7)
            and old["defense"] > 0 and not old["flag"] and "Veteran" not in old["words"]
            and uid == (OTHER if scene["mode"] == "order" else obs["created"][0]["id"]
                        if scene["mode"] == "destroy" else SOURCE), "wrong_upgrade_target")
    pos = call["start"] - 1
    require(0 <= pos < call["end"] <= len(trace) and trace[pos]["fn"] == vp.MAKE
            and trace[pos]["kind"] == "step" and trace[pos]["source"] == SOURCE
            and trace[call["start"]:call["end"]].count(upgrade) == 1
            and len([x for x in obs["missing"] if x["fn"] == vp.MAKE and x["pc"] == trace[pos]["pc"]
                     and x["source"] == SOURCE and x["param"] == 1]) == 1, "unbound_make_site")
    callers = [f for f in obs["output_frames"] if f["source"] == SOURCE and f["name"] == source
               and f["body"] in CAUSES[scene["mode"]] and f["start"] <= pos < f["end"]]
    require(len(callers) == 1 and callers[0]["start"] >= obs["setup"], "missing_parent_event")
    expected = [vp.SELF] if vp.SELF in programs[key]["entrypoints"] else []
    child = [f for f in obs["output_frames"] if f["source"] == uid and f["body"] == vp.SELF]
    require([f["body"] for f in child] == expected and all(call["start"] < f["start"] < f["end"] <= call["end"]
            and f["subject"] == uid and f["name"] == key for f in child), "unconfirmed_self_callback")
    core._check(new, {k: old[k] for k in (*core.IMMUTABLE, *core.LOCATION)}, "upgrade_moved_instance")
    issues = set()
    core._core(new, profiles[variant], issues)
    if call["after"] != new:
        issues.add("additional_self_callback_effect")
    if obs["state_issues"] or control["state_issues"]:
        issues.add("unconfirmed_local_diagnostics")
    if obs["setup"] or control["setup"]:
        issues.add("prior_setup_callbacks")
    require(control["before"] == obs["before"] and not _effects(control)
            and "ZActionMakeVeteran" not in control["actions"], "control_also_upgraded")
    if scene["mode"] == "order":
        require(not control["dispatch"] and old == _unit(obs["before"], OTHER), "wrong_order_target")
    else:
        blocked, = control["dispatch"]
        require(blocked["signature"] and blocked["original_null"] is True and blocked["candidate"] is None
                and blocked["source"] == SOURCE and blocked["before"] == old == blocked["after"]
                and blocked["start"] == blocked["end"] and control["trace"][:call["start"]] == trace[:call["start"]],
                "missing_template_guard")
        require([x for x in control["missing"] if x["fn"] == vp.MAKE]
                == [x for x in obs["missing"] if x["fn"] == vp.MAKE], "control_output_not_observed")
    return dict(id=uid, name=key, variant=variant, pc=trace[pos]["pc"], slot=old["slot"], zone=old["zone"],
                event=callers[0]["body"], entry=programs[source]["entrypoints"][callers[0]["body"]],
                before=old, applied=new, after_callback=call["after"], self_event=bool(child)), issues


def _order(row, program, enabled, target):
    """The component probe assigns the order ID 32. Here the caller is always 31."""
    trace = []
    for action in row["trace"]:
        item = dict(action)
        for key in ("source", "receiver", "target"):
            if item.get(key) in (SOURCE, OTHER):
                item[key] = SOURCE + OTHER - item[key]
        trace.append(item)
    observed = core._query(trace, program, enabled, "order")
    power, change_a = core._amount(program, trace, "ChangeAttack")
    health, change_d = core._amount(program, trace, "ChangeDefense")
    require(change_a < change_d and (not enabled or row["dispatch"][0]["end"] <= change_a), "buff_before_upgrade")
    start = target["after_callback"] if enabled else _unit(row["before"], OTHER)
    final = _unit(row["after"], OTHER)
    expected = dict(start, attack=start["attack"] + power, defense=start["defense"] + health,
                    max_defense=start["max_defense"] + health)
    core._check(final, expected, "order_modified_other_fields")
    return dict(query=observed, attack=power, defense=health, final=final)


def _birth(row, profiles, programs, helpers):
    require(len(row["requested"]) == len(row["created"]) == len(row["evidence"]) <= 1, "unverified_creation_count")
    if not row["created"]:
        require(not any(x["fn"] in (HAND, SPAWN) for x in row["outputs"]), "missing_created_instance")
        return {}
    born, = row["created"]
    evidence, = row["evidence"]
    fn, key, uid = evidence["fn"], born["name"], born["id"]
    actor = OTHER if row["scene"]["mode"] == "order" else SOURCE
    require(key in profiles and row["requested"] == [key] and evidence["spawner"] == actor and uid > 42
            and born["owner"] == row["scene"]["owner"] and not born["flag"], "unverified_created_card")
    core._check(born, core._expected(profiles[key], False), "created_definition")
    records = [x for x in row["outputs"] if x["fn"] == fn]
    require(len(records) == 1 and records[0]["source"] == actor
            and records[0]["value"] == records[0]["result"] == uid, "created_output_id")
    write, = records
    pg = programs[row["scene"]["witness"] or row["scene"]["name"]]
    sites = [s for s in pg["steps"] if s["i"] == write["pc"] and s.get("fn") == fn]
    require(len(sites) == 1 and write["slot"] and sites[0]["args"][write["param"]].get("var") == write["slot"],
            "created_output_site")
    args = sites[0]["args"]
    require(args[2 if fn == SPAWN else 1] == {"name": key}, "dynamic_child_unconfirmed")
    if fn == SPAWN:
        descriptor = helpers["spawn"]["wrappers"][fn]
        require(len(args) == 12 and descriptor["output_slot"] == write["param"] == 10
                and descriptor["added_bool_slot"] == 11 and args[11].get("bool") is evidence["flag"]
                and type(evidence["flag"]) is bool and born["zone"] == born["owner"] + 4
                and helpers["spawn"]["methods"][str(evidence["flag"]).lower()] == evidence["method"]
                and evidence["spawned"] == uid and not evidence["trace"], "board_spawn_entry")
        links = [x for x in row["outputs"] if x["fn"] == "GetCardFromID"]
        require(len(links) == 1 and links[0]["value"] == links[0]["result"] == uid
                and links[0]["source"] == SOURCE, "spawned_id_not_read")
    else:
        require(fn == HAND and helpers["spawn"]["hand_arity"] == len(args) == 10 and write["param"] == 9
                and evidence["count"] == 1 and evidence["key"] == key and evidence["ids"] == [uid]
                and evidence["zone"] == "hands" and evidence["side"] == born["owner"]
                and born["zone"] == born["owner"] + 2 and _unit(row["after"], uid) == born
                and not profiles[key]["trigger_count"] and not profiles[key]["custom_name_indices"]
                and (key in programs or not profiles[key]["has_local_functions"]), "hand_spawn_unconfirmed")
    return dict(id=uid, name=key, source_sha256=profiles[key]["sha256"], slot=write["slot"], fn=fn)


def _settlement(obs, control, target, profiles, programs, helpers):
    key = obs["scene"]["name"]
    mode = obs["scene"]["mode"]
    uid = target["id"]
    after = _unit(obs["after"], uid)
    idle = _unit(control["after"], uid)
    require(after["flag"] and "Veteran" in after["words"] and not idle["flag"] and "Veteran" not in idle["words"]
            and all(after[k] == idle[k] for k in ("id", "name", "owner", "cost", "slot", "zone")),
            "final_identity_or_marker")
    born = _birth(obs, profiles, programs, helpers)
    other = _birth(control, profiles, programs, helpers)
    order = None
    if mode == "destroy":
        require(born and born == other and born["id"] == uid and born["fn"] == SPAWN
                and obs["created"] == control["created"], "recreated_target_not_bound")
    else:
        require(not other and (not born or born["fn"] == HAND), "unexpected_control_or_board_birth")
    if mode == "order":
        order = [_order(row, programs[key], active, target) for row, active in ((obs, True), (control, False))]
    else:
        core._check(after, target["after_callback"], "post_upgrade_changed")
        core._check(idle, target["before"], "control_changed")
    return dict(armed=after, control=idle, order=order, created=born)


def _record(row):
    return {k: row.get(k) for k in ("acted", "error", "setup", "actions", "missing", "diagnostics",
            "unimplemented_calls", "unsupported_ops", "state_issues", "waiting", "variant_fallbacks",
            "truncated", "faults", "dispatch", "requested")}


def assess(scene, active, inactive, audit, profiles, programs, staged, proofs, helpers, seed):
    """One fully paired action. Repeating both sides is a separate gate in the caller."""
    evidence = dict(armed=[digest(item) for item in active], control=[digest(item) for item in inactive],
                    matched=False)
    out = dict(scene=scene, checked=False, accepted=False, ok=False, grade="red", eligible=False,
               output_verified=False, effect_verified=False, transition_observed=False, negative_verified=False,
               target={}, settlement={}, experiment=evidence, issues=[])
    try:
        current, idle = active[0], inactive[0]
        out.update(baseline=_record(current), control=_record(idle))
        require(scene["enabled"] is True and scene["owner"] in (1, 2), "missing_enabled_arm")
        for arms, flag, label in ((active, True, "active"), (inactive, False, "idle")):
            raw = arms[0]
            _clean(raw, dict(scene, enabled=flag), seed, staged)
            evidence[label + "_proofs"] = _outputs(arms, programs, proofs, helpers)
            evidence[label + "_credits"] = _check_action(raw, profiles, programs)
        evidence["matched"] = True
        require(current["before"] == idle["before"], "different_initial_boards")
        if scene["witness"] == audit["control"]:
            require(scene["mode"] == "order" and not current["dispatch"] and not idle["dispatch"]
                    and not _effects(current) and not _effects(idle) and current["after"] == idle["after"]
                    and not current["state_issues"] and not idle["state_issues"], "negative_unit_changed")
            for row in (current, idle):
                _order(row, programs[scene["name"]], False, {})
            out.update(negative_verified=True)
            return out
        identity = audit["results"][scene["witness"] or scene["name"]]
        target, issues = _target(current, idle, identity, profiles, programs)
        out.update(target=target, transition_observed=True, issues=sorted(issues))
        out["settlement"] = _settlement(current, idle, target, profiles, programs, helpers)
        out["checked"] = not issues
    except ERRORS as exc:
        out["issues"].append(str(exc) if isinstance(exc, ValueError) and str(exc) else "incomplete_evidence")
    return out
