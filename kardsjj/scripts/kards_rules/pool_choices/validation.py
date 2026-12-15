"""Check the ordered offer, actual receipt, and exact isolated board delta separately."""
from copy import deepcopy

from .. import pool_trials as pools
from ..storage import digest
from . import SPAWN, _literal_spawns, _selector, _shuffle


def _require(ok, issue):
    if not ok:
        raise ValueError(issue)


def _same(a, b):
    # Python otherwise accepts booleans in place of integer outputs.
    return digest(a) == digest(b)


def _template(card, pool):
    source = pool["definitions"][card["name"]]
    unknown = pool["unknown"].get(card["name"], {})
    for attr, field in (("cost", "cost"), ("attack", "attack"), ("defense", "defense"),
                        ("max_defense", "defense"), ("operation", "operation_cost"),
                        ("heavy_armor", "heavy_armor"), ("cipher", "cipher")):
        if field not in unknown and field in source:
            _require(_same(card[attr], source[field]), "wrong_card_" + attr)
    if not {"keywords", "heavy_armor"} & unknown.keys():
        # CardInstance.RecalculateStats materializes this keyword from armor.
        expected = set(source["keywords"])
        if source["heavy_armor"] > 0:
            expected.add("HeavyArmor")
        _require(card["keywords"] == sorted(expected), "wrong_card_keywords")


def _offered(output, pool, scopes, match, program, seed, index):
    name = output["id"]
    reference = match["choice"]
    expected = reference["ids"]
    ordered, end = _shuffle(expected, seed, reference["keep"])
    draws = 0 if reference["keep"] else len(expected)
    original = match["reads"][0]
    e = output["evidence"]
    read, = e["reads"]
    _require(pools._binding(name, pool["definitions"][name]["reserved"], program["locals"][pools.CHOOSE],
                            e["flags"], read), "unbound_pool_read")
    _require(all(_same(read[k], original[k]) for k in ("index", "slot", "special", "reserve"))
             and read["ids"] == scopes[read["special"], read["reserve"]]
             and digest(read["ids"]) == original["ordered_sha256"], "wrong_roster")
    _require(_same(e["raw_choice"], reference), "filter_output_mismatch")
    _require(_same(output["pools"], [dict(reference, source=31, seed=seed & 0xffffffff, cursor=0)]),
             "wrong_before_shuffle")
    _require(_same(output["shuffles"], [dict(ids=ordered, seed=end, cursor=draws)]), "wrong_shuffle")
    call = _selector(program)
    _require(call and _same(output["assignments"], [dict(index=call["i"], source=31, args=4, id=31,
                                                         deck=False, effect=False, queued=1,
                                                         written=True, immediate=0)]), "selection_not_queued")
    offer, = output["offers"]
    options = offer["options"]
    _require(len(options) == 3 and [c["name"] for c in options] == ordered[:3]
             and len(set(ordered[:3])) == 3, "wrong_options")
    for card in options:
        _require(card["zone"] == "NotAvailable" and card["id"] == 0 and card["owner"] == 1
                 and card["slot"] == 0 and card["is_gold"] is False, "non_template_option")
        _template(card, pool)
    selected = ordered[index]
    _require(offer["source"] == 31 and offer["index"] == index and offer["selected"] == selected,
             "unconfirmed_reply")
    _require(_same(output["last_pick"], dict(selecting_card_id=31, index=index,
                                             code=pool["definitions"][selected]["import_id"],
                                             chosen_name=selected)), "wrong_pick_record")
    return options[index], draws, end


def _created(output, template):
    record, = output["developed"]
    card = record["card"]
    _require(record["source"] == 31 and record["effect"] is False and type(card["id"]) is int
             and card["id"] > 0 and card["id"] not in {c["id"] for c in output["before"]["cards"]},
             "not_a_new_card")
    expected = dict(template, id=card["id"], zone="HandLeft", slot=0)
    _require(_same(card, expected) and _same(output["creations"][0], expected), "wrong_handoff")
    return card


def _snapshot(output, pool, program, created, seed, draws, end):
    """Only exact-cost, initially empty battlefield/deck/hand scenarios."""
    name = output["id"]
    definitions = pool["definitions"]
    source = definitions[name]
    before = output["before"]
    _require([c["id"] for c in before["cards"]] == [1, 31, 41]
             and before["cursor"] == 0 and before["seed"] == seed & 0xffffffff
             and before["left"] == source["cost"] and before["right"] == 0
             and before["slots"] == [12, 12] and not before["effects"] and not before["restrictions"],
             "unexpected_initial_scene")
    origin = before["cards"][1]
    _template(origin, pool)
    _require(origin["owner"] == 1 and origin["zone"] == "HandLeft" and origin["slot"] == 0
             and origin["cost"] == source["cost"] and origin["name"] == name, "wrong_source")
    unit = source["is_unit"]
    destination = "BoardHqLeft" if unit else "Discard"
    expected = deepcopy(before)
    expected["left"] = 0
    expected["cards"][1].update(zone=destination, slot=int(unit))
    expected["cards"].append(dict(created))
    expected.update(cursor=draws, seed=end)
    moves = [{"id": 31, "from": "HandLeft", "to": destination}]
    reply = "OnHandTargetSelected"
    has_callback = any(reply in program.get(k, {}) for k in ("entrypoints", "locals"))
    target = created["id"]
    callback = dict(name=reply, source=31, target=target, selected=target, instigator=31)
    _require(_same(output["triggers"], [callback] if has_callback else []), "callback_mismatch")
    calls = output["followups"]
    declared = [s.get("fn") for s in program["steps"] if s["op"] == "call"]
    steps = [s["name"] for s in calls]
    _require(all(fn in declared for fn in steps), "undeclared_followup")
    generated = [created]
    if steps == [SPAWN]:
        literal, = _literal_spawns(program)
        extra = output["creations"][1]
        _require(has_callback and _same(calls[0], dict(name=SPAWN, source=31,
                 args=[1, literal, 31, True, False, False, "", None, 0, None], output=extra["id"])),
                 "unbound_extra_spawn")
        _require(extra["name"] == literal and extra["zone"] == "HandLeft" and extra["owner"] == 1
                 and extra["slot"] == 1 and extra["cost"] == definitions[literal]["cost"]
                 and extra["id"] not in {x["id"] for x in expected["cards"]}, "wrong_extra_card")
        _template(extra, pool)
        generated.append(extra)
        expected["cards"].append(extra)
    elif steps == ["MoveCardToTopOfOwnersDeck", "ChangeKreditCost"]:
        _require(has_callback and _same(calls, [
            dict(name=steps[0], source=31, args=[target, 31, 0, None], output=None),
            dict(name=steps[1], source=31, args=[target, 31, 0, 2, False, None], output=None)]),
            "unbound_redirect")
        expected["cards"][-1].update(zone="DeckLeft", slot=0, cost=0)
        moves.append({"id": target, "from": "HandLeft", "to": "DeckLeft"})
        # This control only checks the final deck and the selected ID. The
        # additional random calls and missing output writes remain unverified.
        expected.update(seed=output["after"]["seed"], cursor=output["after"]["cursor"])
    elif steps == ["CustomAbilityAdd"]:
        s, = [s for s in program["steps"] if s.get("fn") == steps[0]]
        value = s["args"][0]["str"]
        _require(value and calls[0]["source"] == 31
                 and _same(calls[0]["args"], [value, 1, 31, False, False, False, None]), "wrong_ability")
        expected["cards"][0]["custom_ability"] = value
    else:
        _require(not steps and not _literal_spawns(program), "unexplained_followup")
    _require(_same(generated, output["creations"]), "unexpected_creations")
    _require(_same(moves, output["moves"]), "unexpected_moves")
    expected["cards"].sort(key=lambda x: x["id"])
    _require(_same(output["after"], expected), "unexpected_board_delta")
    return steps


def assess(output, repeat, pool, scopes, match, program, dependencies, seed, index):
    """Return local evidence only. Even a clean path never grades a whole card."""
    same = _same(output, repeat)
    issues = []
    state = {k: output.get(k) for k in ("before", "after", "last_pick", "triggers", "moves", "creations",
                                         "followups", "assignments", "steps", "can", "played", "waiting")}
    diagnostics = {k: output[k] for k in ("unsupported", "unresolved", "diagnostics", "missing",
                                          "error", "faults") if output.get(k)}
    result = dict(state, index=index, repeatable=same, trace_sha256=digest(output), experimental=True,
                  offered=[], issues=issues, diagnostics=diagnostics, dependencies={}, eligible=False,
                  pick_matched=False, created_matched=False, delta_matched=False, settled=False)
    try:
        _require(same, "repeat_mismatch")
        _require(output["index"] == index and output["count"] == len(pool["definitions"])
                 and output["can"] is True and output["played"] is True and not output["error"]
                 and output["waiting"] is False, "play_not_completed")
        if not _selector(program):
            _require(not any(output[k] for k in ("offers", "last_pick", "assignments", "developed", "pools",
                                                 "creations")), "unexpected_choice")
            issues.append("no_natural_selector")
            return result
        _require(0 <= index < 3, "invalid_pick")
        card, draws, end = _offered(output, pool, scopes, match, program, seed, index)
        result.update(pick_matched=True, offered=[c["name"] for c in output["offers"][0]["options"]],
                      selected=card["name"], candidate_sha256=digest(match["choice"]["ids"]),
                      shuffled_sha256=digest(output["shuffles"][0]["ids"]), draws=draws, shuffled_seed=end)
        created = _created(output, card)
        result.update(created_matched=True, created_id=created["id"])
        names = {output["id"], *(x["name"] for x in output["creations"])}
        result["dependencies"] = {name: dependencies.get(name, ["unbound_creation"]) for name in sorted(names)
                                  if dependencies.get(name, ["unbound_creation"])}
        if result["dependencies"]:
            issues.append("unresolved_dependencies")
        if diagnostics:
            issues.append("incomplete_dispatch")
        followups = _snapshot(output, pool, program, created, seed, draws, end)
        result["delta_matched"] = True
        if "MoveCardToTopOfOwnersDeck" in followups:
            issues.append("additional_randomness")
        if SPAWN in followups:
            issues.append("extra_spawn_out_unverified")
        if "CustomAbilityAdd" in followups:
            issues.append("custom_ability_duration_unverified")
        result["settled"] = not issues
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
        issues.append(str(exc) if type(exc) is ValueError else "malformed_evidence")
    return result
