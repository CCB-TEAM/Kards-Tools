"""Select real, pinned observer procedures and shape-matched natural stimuli."""
from collections import Counter
from .. import (alignment, analysis, flow, kernel_bridge, more_helpers, outputs,
                pool, pool_choices, static_evidence, veteran_trials)
from ..bytecode import decode, require
from ..reveal_contexts.declarations import ERRORS, PLAY, check_source
from ..storage import digest

COUNTER, DEATH, DEPLOY = EVENTS = ("OnCounterMeasureTriggered", "OnDestructionEffectTriggered",
                                  "OnDeploymentEffectTriggered")
ACTOR = {DEATH: "OnDestroyed", DEPLOY: PLAY}
ORDER_PLAY = "OnOtherCardPlayedFromHand"
BEFORE_PLAY = "OnBeforeOtherCardPlayedFromHand"
DRAW = "DrawCardsFromDeckBySide"
HEADERS = {
    COUNTER: (["countermeasureTriggering"], ["qqq"]),
    DEATH: (["cardTriggered", "instigatorID", "SelfAlsoDestroyed"], ["TriggerMultiple"]),
    DEPLOY: (["cardTriggered", "instigatorID"], ["TriggerMultiple"]),
}
OTHER_EXPERIMENTS = {"OnCardRevealed", "OnDeckShuffled", "OnIntelTriggered",
                     "OnCardDealDamage_ModifyDamageDealt", "OnDealDamageAddDamageAfterCalc"}
HAND_SPAWN = "SpawnCardInHandBySide"
TAG_READ = "getHasGameplayTag"
TAG = "subtype.navy"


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
    require(row["compiled"], "uncompiled_program")
    routines = decode(body)
    code, names, _ = analysis.compile_current(row, routines, index[key], helpers)
    analysis._apply_profile(code, analysis._profile(row, body))
    require(digest(code) == row["program_sha256"] and code["entrypoints"] == row["entries"],
            "program_changed")
    proofs = outputs.unobserved_returns(routines, names, code, helpers)
    integers = {label for (fn, ident), label in names.locals.items() if fn in names.functions
                and names.functions[fn] == COUNTER and routines[fn].types.get(ident) == "num"
                and ident not in routines[fn].inputs and ident not in routines[fn].outputs}
    _, _, issues = pool_choices._profile(db, rows, {key: code}, key)
    tags = ref["live"][key]["usedTriggers"]
    exceptions = ref["live"][key]["suppressionExceptionTriggers"]
    require(len(tags) == len(set(tags)) == profile["trigger_count"] == len(profile["trigger_indices"])
            and len(exceptions) == len(set(exceptions)) == profile["suppression_trigger_count"]
            and len(exceptions) == len(profile["suppression_trigger_indices"])
            and set(exceptions) <= set(tags)
            and not profile["custom_name_indices"]
            and not profile["wait_for_hand_target"] and not profile["choice_targets"]
            and not profile["innate_abilities"] and 0 <= profile["heavy_armor"] <= 1
            and not profile["target_tax"] and all(i == "unknown_trigger_registration" for i in issues),
            "unmeasured_fields")
    return dict(profile=profile, code=code, proofs=proofs, literals=[], tags=tags, exceptions=exceptions,
                integers={COUNTER: sorted(integers)})


def _bind(event, model, stage, helpers, row):
    p = model["code"]
    require(event not in p["entrypoints"] and set(p.get("locals", {})) == {event}
            and model["tags"].count(event) == 1 and event not in model["exceptions"]
            and (p["local_inputs"][event], p["local_outputs"][event]) == HEADERS[event]
            and set(model["tags"]) <= (set(p["entrypoints"]) | {event}), "unbound_subscription")
    steps = p["locals"][event]
    entry = steps[0]["i"]
    require(row["local_events"][event] == entry and not model["profile"]["select_target"],
            "missing_local_entry")
    scope = flow.scope(p, event)
    require(scope["complete"] and scope["included"] == [event], "indirect_unbound_dependency")
    reachable = flow.reachable(steps, entry, graph=False)
    flags = sorted({s["cond"]["var"] for s in reachable if s.get("cond", {}).get("scope") == "instance"
                    and set(s["cond"]) == {"scope", "var"}})
    require(all(any(s.get("dst") == f and s.get("dst_scope") == "instance" and s["src"] == {"bool": True}
                    for s in reachable) for f in flags), "unbound_instance_default")
    required = []
    for key in scope["literals"]:
        dep = stage(key)
        call, = (s for s in steps if s.get("fn") == HAND_SPAWN)
        slot = call["args"][9]["var"]
        require(call["outs"] == [dict(param=9, slot=slot)] and slot in model["integers"].get(event, ())
                and Counter(outputs._uses(steps))[slot] == 1, "hand_result_consumed")
        require(HAND_SPAWN in scope["functions"] and helpers["spawn"]["hand_arity"] == 10
                and dep["profile"]["stats"]["kind"] == "order" and not dep["profile"]["keywords"]
                and not dep["tags"] and not dep["exceptions"] and not dep["code"].get("locals")
                and set(dep["code"]["entrypoints"]) == {PLAY}, "unbound_creation")
        required.append(key)
    require(len(required) <= 1, "ambiguous_child")
    reads = [s for s in reachable if s.get("fn") == TAG_READ]
    require(all(s["recv"] == dict(var="countermeasureTriggering", scope="local") and
                s["args"][0] == dict(struct="/Script/GameplayTags.GameplayTag", array=[dict(name=TAG)])
                for s in reads), "unknown_tag_context")
    names = set(outputs._uses(steps))
    negatives = ["suppressed", "support" if "IsLocatedInHand" in scope["functions"] else "hand"]
    if flags:
        negatives.append("flagged")
    if reads:
        negatives.append("untagged")
    if "originalSide" in names:
        negatives.append("ordinary")
    if "cardSeen" in names:
        negatives.append("hidden")
    if "cardTriggered" in names:
        negatives.append("hostile")
    return dict(event=event, entry=entry, local=True, flags=flags, tag=TAG if reads else None,
                negatives=negatives, hand_id_perturbed=bool(required),
                scope=scope, required=required, inputs=p["local_inputs"][event],
                outputs=p["local_outputs"][event], sha256=digest(p))


def _parent(rows, stage, event):
    # Use one non-targeting source shape for both triggers. A nonlethal hit on
    # its own HQ makes repeated resolution independently countable.
    entry = ACTOR[event]
    keyword = "Deployment" if event == DEPLOY else "Destruction"
    for key, r in sorted(rows.items(), key=lambda item: (item[1].get("statements") or 0, item[0])):
        if (not r.get("compiled") or r.get("category") != "active"
                or set(r.get("entries", {})) != {entry} or r.get("local_events")
                or r["static"]["keywords"] != [keyword] or r.get("literal_cards")
                or r["static"]["cipher"] or r["static"]["select_target"]):
            continue
        try:
            m = stage(key)
            p, stats = m["code"], m["profile"]["stats"]
            if (m["tags"] or m["exceptions"] or p.get("locals") or stats["kind"] in ("order", "countermeasure")
                    or not 0 < stats["cost"] < 12):
                continue
            get, hit, end = flow.reachable(p["steps"], p["entrypoints"][entry])
            amount = hit["args"][1]["int"]
            require(get["fn"] == "GetLocationCardBySide" and hit["fn"] == "DamageCard"
                    and get["recv"] == hit["recv"] == dict(var="cardFunction", scope="instance")
                    and [o["param"] for o in get["outs"]] == [0, 1] and len(get["args"]) == 3
                    and get["args"][2] == dict(var="side", scope="instance") and 1 <= amount <= 4
                    and hit["args"][:-1] == [get["args"][0], dict(int=amount), dict(var="cardID", scope="instance"),
                                             *[{"bool": False}] * 3] and [o["param"] for o in hit["outs"]] == [6]
                    and end["op"] == "return", "unbound_witness")
            return dict(name=key, entry=entry, amount=amount, keyword=keyword, sha256=digest(p))
        except ERRORS:
            continue
    return None


def _counter_pair(rows, stage, helpers):
    """Pair active official cards by complete current graph shape. No fallback by id."""
    if helpers.get("counter_outputs") is not True:
        return None
    found = {}
    for key, row in sorted(rows.items()):
        if not row.get("compiled") or row.get("category") != "active":
            continue
        s = row["static"]
        kind = s["stats"]["kind"]
        if kind not in ("order", "countermeasure") or kind in found:
            continue
        entry = ORDER_PLAY if kind == "countermeasure" else PLAY
        if (set(row.get("entries", ())) != {entry} or row.get("literal_cards") or row.get("local_events")
                or s["keywords"] or s["cipher"] or s["select_target"] or not 0 < s["stats"]["cost"] < 12
                or kind == "order" and set(row.get("hand_scope", {}).get("functions", ())) != {DRAW}):
            continue
        try:
            model = stage(key)
            p = model["code"]
            steps = flow.reachable(p["steps"], p["entrypoints"][entry])
            require(not p.get("locals") and not model["exceptions"] and steps[-1]["op"] == "return",
                    "unbound_order_witness")
            if kind == "order":
                require(not model["tags"] and len(steps) == 2, "indirect_order")
                count = 2
            else:
                require(model["tags"] == [entry] and [s["fn"] for s in steps if s["op"] == "call"]
                        == ["IsOrder", "ShouldGotchaTrigger", "GotchaTriggered", DRAW]
                        and any(p["fn"] == "GotchaTriggered" and p["index"] == steps[-3]["i"]
                                for p in model["proofs"]), "unconfirmed_counter_dispatch")
                count = 1
            draw = steps[-2]
            require(draw["fn"] == DRAW and draw["recv"] == dict(var="cardFunction", scope="instance")
                    and draw["args"][:5] == [dict(var="cardID", scope="instance"), dict(var="side", scope="instance"),
                                             dict(int=count), dict(bool=False), dict(bool=False)]
                    and [o["param"] for o in draw["outs"]] == [5], "missing_draw")
            found[kind] = dict(name=key, cost=s["stats"]["cost"], entry=entry, count=count, sha256=digest(p))
            if len(found) == 2:
                return found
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
        current = set(row.get("local_events", ())).intersection(EVENTS)
        old = set(index.get(name, {}).get("locals", ())).intersection(EVENTS)
        if current and row.get("compiled"):
            candidates[name] = sorted(current)[0]
        elif old:
            history[name] = sorted(old)
    if targets is None:
        targets = [key for key in candidates if not rows[key].get("executable")
                   and not (set(rows[key].get("entries", ())) | set(rows[key]["local_events"])) & OTHER_EXPERIMENTS]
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
            tested[name] = _bind(candidates[name], stage(name), stage, helpers, rows[name])
        except ERRORS as exc:
            failed[name] = str(exc) if isinstance(exc, ValueError) else "missing_dependency"
    parents = {ev: _parent(rows, stage, ev) for ev in (DEATH, DEPLOY)
               if ev in {t["event"] for t in tested.values()}}
    for name, desc in list(tested.items()):
        if desc["event"] != COUNTER and not parents[desc["event"]]:
            tested.pop(name)
            failed[name] = "missing_witness"
    eligible = [n for n, d in tested.items() if d["event"] == COUNTER and not d["tag"]]
    pair = _counter_pair(rows, stage, helpers) if eligible else None
    if eligible:
        parents[COUNTER] = pair
    for name in eligible:
        tested[name]["natural"] = bool(pair)
    keep = set(tested)
    for desc in tested.values():
        keep.update(desc["required"])
    for event, parent in parents.items():
        if event == COUNTER:
            keep.update(w["name"] for w in (pair or {}).values())
            continue
        if parent:
            keep.add(parent["name"])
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
        parent = prepared["parents"].get(event) if event != COUNTER else None
        labels = ["support", "front", "hostile", "hand", "suppressed"]
        if event == COUNTER:
            labels += ["active", "active_hand", "inactive_hostile"]
            labels.extend(label for label in desc["negatives"] if label not in labels)
        for label in labels:
            for side in (1, 2):
                actor = 3-side if label in ("hostile", "inactive_hostile", "hidden", "active_hand") else side
                active = actor
                if event == COUNTER:
                    active = actor if label in ("inactive_hostile", "active") else 3-actor
                zone = 7 if label == "front" else side+2 if label in ("hand", "active_hand") else side+4
                yield dict(name=name, event=event, case=label, owner=side, actor=actor, active=active, zone=zone,
                           subject=1051 if event == COUNTER and label != "ordinary" else 51,
                           seen=event == COUNTER and label != "hidden", tag=desc["tag"] if label != "untagged" else None,
                           flags=desc["flags"], muted=False, parent=parent and parent["name"], counter=None)
        if desc.get("natural"):
            pair = prepared["parents"][COUNTER]
            labels = ["play", "play_hostile", "play_hand", "play_hostile_hand"]
            labels += [label.replace("play", "play_unarmed") for label in labels]
            labels.append("play_suppressed")
            if "ordinary" in desc["negatives"]:
                labels.append("play_ordinary")
            if "hidden" in desc["negatives"]:
                labels.append("play_hidden")
            for label in labels:
                for side in (1, 2):
                    # Active player plays the order. Counter owner is the opposite side.
                    actor = side if "hostile" in label or label == "play_hidden" else 3-side
                    yield dict(name=name, event=event, case=label, owner=side, actor=actor, active=actor,
                               zone=side+(2 if label.endswith("_hand") else 4),
                               subject=52 if label == "play_ordinary" else 1051, seen=label != "play_hidden",
                               tag=None, flags=desc["flags"], muted=False, parent=pair["order"]["name"],
                               counter=pair["countermeasure"]["name"])
