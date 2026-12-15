"""Build-bound shared functions, target declarations and per-caller output pins."""
from collections import Counter

from .. import alignment, analysis, extra_signatures, helper_evidence as he, inventory, more_helpers
from .. import pool_choices, static_evidence, veteran_trials as vt
from ..bytecode import calls, decode, require, walk
from ..outputs import _uses
from ..storage import digest


CONVERT = "ConvertCard"
TAG = "AddCustomGameplayTag"
ERRORS = (ValueError, KeyError, TypeError, IndexError, AttributeError, StopIteration)


def inspect_signatures(manifest=inventory.STEAM):
    """Correlate current shared instructions. No default for an unwritten integer."""
    body, source = he.reviewed_export(manifest)
    code = decode(body)
    convert = he._function(code, "list num name num bool out:list")
    ids, cause, name, template, skip = [("var", p) for p in convert.inputs]
    result = ("var", convert.outputs[0])
    instructions = convert.steps
    create = instructions[2385]
    append = instructions[2674][2][2]
    stored = instructions[1330][2]
    require(not convert.issue and convert.index == 45 and create[:3] == ("call", 69, 714)
            and create[3][10] == cause and create[3][1][0] == "switch" and create[3][1][2][0][-1] == name
            and instructions[1717][3][0] == template and instructions[117][2][2][3] == [ids]
            and instructions[2647] == ("set", append[3][1], create[3][-1])
            and append[:3] == ("call", 28, -112) and append[3][0] == stored
            and instructions[1284][:3] == ("call", 69, 854) and he._literal(instructions[1284][3][1], 5)
            and instructions[1315] == ("unless", 3488, skip)
            and instructions[3913][2][3] == [ids, stored, name, cause]
            and instructions[1330][:2] == ("set", result), "conversion_helper_changed")
    conversion = extra_signatures._output(convert)
    require(conversion["write_pcs"] == [1330] and not conversion["other_access_pcs"]
            and not conversion["structural_unassigned_return"], "conversion_output_changed")
    conversion.update(creation_pc=2385, append_pc=2674, enter_pc=1284, method=5,
                      notification_pc=3913, output_mode="created_ids", output_value_verified=False)
    add = he._function(code, "other num num out:num")
    remove = he._function(code, "other num num bool out:num")
    tag, target, sender = [("var", p) for p in add.inputs]
    forward = add.steps[154]
    require(not add.issue and not remove.issue and add.index == 5 and remove.index == 244
            and add.steps[0][2][3] == add.steps[43][2][3] == [tag]
            and add.steps[29] == ("unless", 207, add.steps[0][1])
            and add.steps[207][0] == "return" and forward[:3] == ("call", 69, 725)
            and forward[3][:3] == [add.steps[117][1], target, sender]
            and forward[3][3:6] == [("const", True), ("const", True), ("const", False)]
            and remove.steps[111][:3] == ("call", 69, 726)
            and all(add.steps[a][2][:3] == remove.steps[b][2][:3]
                    for a, b in ((43, 0), (80, 37), (117, 74))), "tag_helper_changed")
    addition = extra_signatures._output(add)
    require(addition["structural_unassigned_return"] and not addition["write_pcs"]
            and not addition["other_access_pcs"], "tag_output_changed")
    addition.update(forward_pc=154, forward_reference=725, related_routine=remove.index,
                    scalar_inferred=True, output_value_verified=False)
    return dict(source=source, helpers={CONVERT: conversion, TAG: addition}, status="inferred",
                live_verified=False)


def _slots(routines, names, program):
    """Bind every candidate call in the source graph to its typed VM slot."""
    uses = Counter(_uses(program))
    for key in ("local_inputs", "local_outputs"):
        for fields in program.get(key, {}).values():
            uses.update(fields)
    uses.update(program.get("instance_defaults", {}).keys())
    bindings = {}
    for fn in routines.values():
        require(not fn.issue, "unreadable_function")
        for pc, call in calls(fn):
            operation = names.name(call)
            if operation not in (CONVERT, TAG):
                continue
            value = fn.steps[pc]
            target = value[2] if value[0] in ("on", "safe_on", "class_on") else value
            size, typed = (6, "list") if operation == CONVERT else (4, "num")
            require(fn.graph and target is call and len(call[3]) == size and call[3][-1][0] == "var",
                    "unbound_nested_operation")
            ref = call[3][-1][1]
            slot = names.locals[fn.index, ref]
            step, = [s for s in program["steps"] if s["bo"] == pc]
            require(ref not in fn.inputs and ref not in fn.outputs and fn.types.get(ref) == typed
                    and step["i"] == pc and step["fn"] == operation and len(step["args"]) == size
                    and step["args"][-1].get("var") == slot and step["args"][-1]["scope"] == "local"
                    and step["outs"] == [{"param": size-1, "slot": slot}]
                    and step["recv"] == {"var": "cardFunction", "scope": "instance"}, "unbound_output")
            if operation == TAG:
                require(call[3][0][0] == "struct" and step["args"][0]["struct"] == "/Script/GameplayTags.GameplayTag"
                        and sum(part == ("var", ref) for expr in fn.steps.values() for part in walk(expr)) == 1
                        and uses[slot] == 1, "tag_output_read")
            else:
                require(step["args"][1] == {"var": "cardID", "scope": "instance"}
                        and step["args"][4] == {"bool": False}, "unknown_conversion_signature")
            bindings[pc] = dict(fn=operation, pc=pc, graph=fn.index, slot=slot, param=size-1,
                                kind=typed, references=uses[slot])
    require(any(x["fn"] == CONVERT for x in bindings.values()), "missing_conversion_graph")
    return bindings


def destination(program):
    names = set()
    dynamic = False
    for step in program["steps"]:
        if step.get("fn") != CONVERT:
            continue
        label, template = step["args"][2:4]
        if template == {"int": 0}:
            if "name" in label:
                names.add(label["name"])
            else:
                matches = [s for s in program["steps"] if s.get("dst") == label["var"]]
                require(len(matches) == 1 and "name" in matches[0].get("src", {}), "computed_template_not_supported")
                assignment = matches[0]
                require(assignment.get("dst_scope") == label["scope"] and assignment["i"] < step["i"],
                        "unbound_name_assignment")
                names.add(assignment["src"]["name"])
        else:
            require(label.get("var") == "name" and template.get("var") == "cardID"
                    and label["ctx"] == template["ctx"] and label["ctx"]["var"] == "otherCardPlayed",
                    "unbound_pointer")
            dynamic = True
    require((dynamic and not names) or (not dynamic and len(names) == 1), "ambiguous_destination")
    return None if dynamic else next(iter(names))


def _read(name, db, rows, reference, index, manifest, helpers, source):
    row = dict(rows[name], steam_build=db["build"])
    require(row["official_id"] and row["official_status"] == "matched" and row["identity_kind"] == "named"
            and name in db["definitions"], "missing_current_definition")
    body = analysis.read_record(row, manifest)
    profile = static_evidence.compare_record(row, body, reference)
    require(profile["id"] == name and profile["reference_pinned"]
            and profile["sha256"] == row["sha256"]
            and all(digest(profile[k]) == digest(v) for k, v in row["static"].items()),
            "static_declaration_changed")
    record = db["definitions"][name]
    require(all(record[k] == v for k, v in profile["stats"].items())
            and record["official_id"] == row["official_id"], "catalog_static_mismatch")
    pg, slots = None, {}
    if row["compiled"]:
        fns = decode(body)
        pg, names, _ = analysis.compile_current(row, fns, index[name], helpers)
        analysis._apply_profile(pg, analysis._profile(row, body))
        require(digest(pg) == row["program_sha256"] and pg["entrypoints"] == row["entries"],
                "recompiled_program_changed")
        if source:
            slots = _slots(fns, names, pg)
    else:
        require(row["is_data_only"] and not profile["has_local_functions"] and not source,
                "uncompiled_dependency")
    _, _, issues = pool_choices._profile(db, rows, {name: pg} if pg else {}, name)
    if source and profile["differing_fields"] == ["attack"] and row.get("attack") == profile["stats"]["attack"]:
        # The live profile supersedes the legacy attack. No other difference is waived.
        issues = [i for i in issues if i != "unconfirmed_static_fields"]
    tags = reference["live"][name]["usedTriggers"]
    require(not profile["suppression_trigger_count"] and not profile["suppression_trigger_indices"]
            and len(set(tags)) == len(tags) == profile["trigger_count"] == len(profile["trigger_indices"])
            and all(i == "unknown_trigger_registration" for i in issues), "unconfirmed_definition")
    if source:
        require(not set(tags) - (pg["entrypoints"].keys() | pg.get("locals", {}).keys()),
                "source_observer_unbound")
    return profile, pg, slots, list(tags)


def prepare(names, rows, db, manifest, home, helpers):
    index, fingerprint = alignment.load_index(home)
    reference = static_evidence.load_reference(home)
    require(reference["pinned"] and fingerprint == more_helpers.IR_DIGEST, "registration_reference_changed")
    profiles, programs, bindings, observers, failed, targets = {}, {}, {}, {}, {}, {}

    def stage(name):
        if name in profiles:
            return
        profile, program, pins, tags = _read(name, db, rows, reference, index, manifest, helpers, name in names)
        profiles[name] = profile
        if program:
            programs[name] = program
        if pins:
            bindings[name] = pins
        observers[name] = sorted(tags)

    for name in names:
        try:
            stage(name)
            target = destination(programs[name])
            require(target is None or target in rows[name]["literal_cards"], "undeclared_destination")
            if target:
                require(target != name, "same_template")
                stage(target)
            targets[name] = target
        except ERRORS as exc:
            failed[name] = str(exc) or "missing_source_or_template"
    options = []
    if any(not dest or set(programs[n]["entrypoints"]) & {"OnOtherCardDestroyed", "OnHandTargetSelected"}
           for n, dest in targets.items()):
        for key, row in sorted(rows.items()):
            static = row.get("static") or {}
            if (key in names or row.get("category") != "active" or not row.get("compiled")
                    or set(row.get("entries", {})) != {"OnMoveToFrontline"} or static.get("keywords")
                    or static.get("trigger_count") or static.get("select_target") or row.get("literal_cards")
                    or static.get("stats", {}).get("kind") != "infantry"):
                continue
            try:
                stage(key)
            except ERRORS:
                continue
            if not programs[key].get("locals"):
                options.append(key)
            if len(options) == 3:
                break
    definitions = vt._definitions(profiles, programs, home)
    for item in definitions:
        item["observers"] = observers[item["id"]]
    for kind in ("infantry", "tank", "fighter"):
        key = "fixture_" + kind
        require(key not in profiles, "fixture_collision")
        definitions.append(dict(id=key, stats=dict(kind=kind, faction="Soviet", card_set="Basic", rarity="Common",
            cost=6 if kind == "tank" else 2, attack=5 if kind == "tank" else 1, defense=6 if kind == "tank" else 2,
            operation_cost=1, range=1), heavy_armor=0, effect_type=0, cipher=0, target_tax=0, keywords=[],
            innate_abilities={}, select_target=False, wait_for_hand_target=False, choice_targets=[], observers=[]))
    return dict(profiles=profiles, programs=programs, bindings=bindings, definitions=definitions,
                targets=targets, options=options, observers=observers, failed=failed)
