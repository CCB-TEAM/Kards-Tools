"""Bind current definitions, method bodies, event subscriptions and external stimuli."""
from collections import Counter

from .. import (alignment, analysis, display_evidence, flow, helper_evidence, inventory, kernel_bridge,
                more_helpers, outputs, pool, pool_choices, static_evidence, veteran_trials)
from ..bytecode import decode, require
from ..storage import digest

REVEAL, INTEL, SHUFFLE = EVENTS = ("OnCardRevealed", "OnIntelTriggered", "OnDeckShuffled")
PLAY = "OnPlayedFromHand"
LOCATION = "OnCardLocationMoved"
EMPTY_TEXT = "MakeLiteralText"
SPAWN = "SpawnCardOnBattlefield"
INSERT = "SpawnCardInDeckBySide"
SHUFFLE_FN = "ShuffleDeckBySide"
ERRORS = (ValueError, KeyError, IndexError, StopIteration, AttributeError, TypeError, OSError)


def check_source(home, manifest, helpers):
    _, meta = helper_evidence.reviewed_export(manifest)
    require(meta == helpers["source"] and inventory._build(manifest) == meta["steam_build"]
            and kernel_bridge._sha(home / "BotData/card-ir.json") == more_helpers.IR_DIGEST
            and static_evidence.load_reference(home)["pinned"], "source_changed")
    return meta


def _empty_literals(routines, program, helpers):
    """Only current, typed zero-text literals with exactly one display consumer."""
    found = []
    reads = Counter(outputs._uses(program))
    for i, step in enumerate(program["steps"]):
        if step.get("src", {}).get("math") != EMPTY_TEXT:
            continue
        raw, = (f.steps[step["i"]] for f in routines.values() if f.graph)
        following = program["steps"][i+1]
        require(raw[0] == "set" and raw[2][:2] == ("call", 0x68)
                and raw[2][3] == [("text", 0, None, [])]
                and step["src"] == dict(math=EMPTY_TEXT, args=[dict(str="")])
                and step["dst_scope"] == "local" and reads[step["dst"]] == 2
                and following["fn"] == display_evidence.NAME and following["args"][1] ==
                    dict(var=step["dst"], scope="local")
                and helpers["display_output"]["body_sha256"] == display_evidence.BODY,
                "unbound_text_expression")
        found.append(step["i"])
    return found


def _inspect(key, rows, db, index, ref, manifest, helpers):
    row = dict(rows[key], steam_build=db["build"])
    require(row["official_id"] and row["official_status"] == "matched" and row["identity_kind"] == "named"
            and key in db["definitions"], "missing_identity")
    body = analysis.read_record(row, manifest)
    profile = static_evidence.compare_record(row, body, ref)
    require(profile["id"] == key and profile["reference_pinned"] and profile["reference_match"]
            and profile["sha256"] == row["sha256"]
            and all(digest(profile[k]) == digest(v) for k, v in row["static"].items())
            and all(db["definitions"][key][k] == v for k, v in profile["stats"].items())
            and db["definitions"][key]["official_id"] == row["official_id"], "definition_changed")
    code, proofs, text, integers = None, [], [], {}
    if row["compiled"]:
        routines = decode(body)
        code, names, _ = analysis.compile_current(row, routines, index[key], helpers)
        analysis._apply_profile(code, analysis._profile(row, body))
        require(digest(code) == row["program_sha256"] and code["entrypoints"] == row["entries"],
                "program_changed")
        proofs = outputs.unobserved_returns(routines, names, code, helpers)
        text = _empty_literals(routines, code, helpers)
        for (index_, ident), label in names.locals.items():
            f = routines[index_]
            if (index_ in names.functions and f.types.get(ident) == "num"
                    and ident not in f.inputs and ident not in f.outputs):
                integers.setdefault(names.functions[index_], []).append(label)
    else:
        require(row["is_data_only"] and not profile["has_local_functions"], "uncompiled_program")
    _, _, issues = pool_choices._profile(db, rows, {key: code} if code else {}, key)
    tags = ref["live"][key]["usedTriggers"]
    exceptions = ref["live"][key]["suppressionExceptionTriggers"]
    require(len(tags) == len(set(tags)) == profile["trigger_count"] == len(profile["trigger_indices"])
            and len(exceptions) == len(set(exceptions)) == profile["suppression_trigger_count"]
            and len(exceptions) == len(profile["suppression_trigger_indices"])
            and set(exceptions) <= set(tags)
            and not profile["custom_name_indices"]
            and not profile["wait_for_hand_target"] and not profile["choice_targets"]
            and not profile["innate_abilities"] and not profile["heavy_armor"]
            and not profile["target_tax"] and all(i == "unknown_trigger_registration" for i in issues),
            "unmeasured_fields")
    return dict(profile=profile, code=code, proofs=proofs, literals=text, tags=tags, exceptions=exceptions,
                integers=integers)


def _bind(entry, model, stage, helpers):
    p = model["code"]
    require(not model["profile"]["select_target"], "requires_target")
    require(entry in p["entrypoints"] and set(EVENTS) & p["entrypoints"].keys() == {entry}, "ambiguous_event")
    if entry == REVEAL:
        require("Covert" in model["profile"]["keywords"], "noncovert_source")
    else:
        require(model["tags"].count(entry) == 1 and entry not in model["exceptions"], "missing_subscription")
    scope = flow.scope(p, entry)
    required = []
    for key in scope["literals"]:
        dep = stage(key)
        require(dep["code"] is None and not dep["tags"] and not dep["exceptions"]
                and not dep["profile"]["has_deployment"] and not dep["profile"]["has_destruction"]
                and set(dep["profile"]["keywords"]) <= {"Blitz"}
                and SPAWN in scope["functions"] and helpers["spawn"]["methods"] == {"false": 3, "true": 6},
                "unbound_creation")
        required.append(key)
    reachable = flow.reachable(p["steps"], p["entrypoints"][entry])
    flags = sorted({s["cond"]["var"] for s in reachable if s.get("cond", {}).get("scope") == "instance"
                    and set(s["cond"]) == {"scope", "var"} and s["cond"]["var"] != "isSuppressed"})
    require(all(any(s.get("dst") == f and s.get("dst_scope") == "instance" and s["src"] == {"bool": True}
                    for s in reachable) for f in flags), "unbound_instance_default")
    unbound = sorted(set(model["tags"]) - set(p["entrypoints"]) - set(p.get("locals", {})))
    return dict(event=entry, entry=p["entrypoints"][entry], flags=flags, unbound_subscriptions=unbound,
                scope=scope, required=required, sha256=digest(p))


def _parent(rows, stage, event):
    """Find an official source by its current shape, never by card name."""
    for key, row in sorted(rows.items()):
        if not row.get("compiled") or row.get("category") != "active":
            continue
        entries = row.get("entries", {})
        if event == INTEL:
            if set(entries) != {"OnDestroyed"} or row["static"]["cipher"] <= 0 or row.get("literal_cards"):
                continue
        elif (event != SHUFFLE or set(entries) != {PLAY} or set(row.get("hand_scope", {}).get("functions", ()))
              != {INSERT, SHUFFLE_FN} or row["static"]["cipher"]):
            continue
        try:
            m = stage(key)
            p, s = m["code"], m["profile"]
            if (p.get("locals") or m["tags"] or m["exceptions"] or s["select_target"]
                    or s["stats"]["kind"] not in ("infantry", "fighter")
                    or not 0 < s["stats"]["cost"] < 12
                    or not set(s["keywords"]) <= {"Destruction", "Ambush", "Deployment"}):
                continue
            if event == INTEL:
                return dict(name=key, amount=s["cipher"], child=None)
            put, shuffle, end = flow.reachable(p["steps"], p["entrypoints"][PLAY])
            child = put["args"][1]["name"]
            side, actor = (dict(var=f, scope="instance") for f in ("side", "cardID"))
            require(put["fn"] == INSERT and shuffle["fn"] == SHUFFLE_FN and end["op"] == "return"
                    and put["args"][:-1] == [side, dict(name=child), actor, {"int": 1}, {"int": 0},
                                              *[{"bool": False}] * 5]
                    and shuffle["args"][:-1] == [side, {"bool": False}, actor]
                    and put["recv"] == shuffle["recv"] == dict(var="cardFunction", scope="instance")
                    and [s["param"] for s in put["outs"]] == [10] and [s["param"] for s in shuffle["outs"]] == [3]
                    and any(x["fn"] == SHUFFLE_FN and x["index"] == shuffle["i"] for x in m["proofs"]),
                    "unbound_shuffle_source")
            witness = stage(child)
            require(witness["profile"]["stats"]["kind"] == "order" and not witness["profile"]["keywords"]
                    and set(witness["tags"]) <= {"OnEndOfTurn"}
                    and set(witness["code"]["entrypoints"]) <= {PLAY, "OnEndOfTurn"}, "unbound_deck_child")
            return dict(name=key, amount=0, child=child)
        except ERRORS:
            continue
    return None


def prepare(cards, catalog, helpers, manifest, home, targets, seed):
    meta = check_source(home, manifest, helpers)
    db = pool.build_pool(cards, catalog, home=home)
    require(db["complete"] and db["build"] == meta["steam_build"], "incomplete_catalog")
    rows = {r["id"]: r for r in cards}
    index, stamp = alignment.load_index(home)
    ref = static_evidence.load_reference(home)
    require(ref["pinned"] and stamp == more_helpers.IR_DIGEST, "changed_reference")
    candidates, history = {}, {}
    for name in db["definitions"]:
        row = rows[name]
        current = set(row.get("entries", ())).intersection(EVENTS)
        old = set(index.get(name, {}).get("entrypoints", ())).intersection(EVENTS)
        if current and row.get("compiled"):
            candidates[name] = sorted(current)[0]
        elif old:
            history[name] = sorted(old)
    if targets is None:
        targets = [key for key in candidates if not rows[key].get("executable")]
    names = sorted(kernel_bridge._explicit_names(targets, seed))
    require(len(names) == len(set(names)), "duplicate_source")
    models, tested, failed = {}, {}, {}

    def stage(key):
        if key not in models:
            models[key] = _inspect(key, rows, db, index, ref, manifest, helpers)
        return models[key]

    for name in names:
        try:
            require(name in candidates, "no_current_entry")
            tested[name] = _bind(candidates[name], stage(name), stage, helpers)
        except ERRORS as exc:
            failed[name] = str(exc) if isinstance(exc, ValueError) else "missing_dependency"
    parents = {ev: _parent(rows, stage, ev) for ev in (INTEL, SHUFFLE)
               if ev in {t["event"] for t in tested.values()}}
    keep = set(tested)
    for desc in tested.values():
        keep.update(desc["required"])
    for parent in parents.values():
        if parent:
            keep.add(parent["name"])
            if parent["child"]:
                keep.add(parent["child"])
    chosen = {key: models[key] for key in sorted(keep)}
    profiles = {k: m["profile"] for k, m in chosen.items()}
    programs = {k: m["code"] for k, m in chosen.items() if m["code"]}
    definitions = veteran_trials._definitions(profiles, programs, home)
    for row in definitions:
        m = chosen[row["id"]]
        row.update(observers=m["tags"], suppression=m["exceptions"])
    return dict(source=meta, catalog_sha256=db["catalog_sha256"], available=candidates, history=history,
                tested=tested, failed=failed, models=chosen,
                profiles=profiles, programs=programs, definitions=definitions, parents=parents)


def scenes(prepared):
    for name, desc in prepared["tested"].items():
        event = desc["event"]
        parent = prepared["parents"].get(event)
        labels = {REVEAL: ("support", "front", "inactive", "young", "other", "suppressed"),
                  INTEL: ("support", "hostile", "hand", "small", "known"),
                  SHUFFLE: ("support", "hostile", "hand", "different_deck", "empty")}[event]
        if desc["flags"]:
            labels += ("flagged",)
        if parent:
            labels += ("play",)
        for label in labels:
            for side in (1, 2):
                actor = 3-side if label == "hostile" else side
                playing = label == "play"
                yield dict(name=name, event=event, case=label, owner=side, actor=actor,
                           active=3-side if label == "inactive" else actor,
                           zone=7 if label == "front" else side+2 if label == "hand" else side+4,
                           deck_side=3-side if label == "different_deck" else side,
                           amount=parent["amount"] if playing else 1 if label == "small" else 4,
                           age=0 if label == "young" else 7, known=label == "known", flags=desc["flags"],
                           mark="JSON_GetInt" in desc["scope"]["functions"], muted=False,
                           parent=parent["name"] if playing else None)
