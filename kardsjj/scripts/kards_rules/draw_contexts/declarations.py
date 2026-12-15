"""Choose observer procedures, incoming cards and witnesses from the current official catalog."""
from collections import Counter

from .. import (alignment, analysis, exile_fields, flow, kernel_bridge, more_helpers, outputs, pool, pool_choices,
                static_evidence, veteran_trials)
from ..bytecode import decode, require
from ..counter_contexts import declarations as counter
from ..reveal_contexts import declarations as base
from ..reveal_contexts.declarations import PLAY, ERRORS, check_source
from ..storage import digest

DRAW = "OnOtherCardDrawnFromDeck"
SPAWN = "OnOtherCardSpawnedInHand"
DISCARD = "OnOtherCardDiscarded"
SUCCESS = "OnSuccesfulDiscard"
ATTEMPT = "OnAttemptedDiscard"
EVENTS = (DRAW, SPAWN, DISCARD, SUCCESS, ATTEMPT)
OBSERVERS = (DRAW, SPAWN, DISCARD)
PLAYED = "OnOtherCardPlayedFromHand"
COST, CIPHER, ALPINE = "ChangeKreditCost", "AddIntelToCard", "GiveAlpine"
DRAW_FN, SPAWN_FN = counter.DRAW, counter.HAND_SPAWN
CREATE = "OnOtherCardCreatedAlterCard"
AVAILABLE = {COST, CIPHER, ALPINE, "DrawSpecificCardFromDeckBySide", DRAW_FN, "PlayCardDirectlyFromHand",
             "SpawnCardOnBattlefield"}


def _inspect(key, rows, db, index, ref, manifest, helpers):
    # An opaque custom suffix is allowed only in narrow experiments which
    # install a sentinel and record every KLink read. Never guess the name.
    r = rows[key]
    if not r["static"]["custom_name_indices"]:
        return (counter if r["static"]["heavy_armor"] else base)._inspect(
            key, rows, db, index, ref, manifest, helpers)
    item = dict(r, steam_build=db["build"])
    require(r["compiled"] and r["official_id"] and r["official_status"] == "matched"
            and r["identity_kind"] == "named" and key in db["definitions"], "missing_identity")
    raw = analysis.read_record(item, manifest)
    p = static_evidence.compare_record(item, raw, ref)
    require(p["id"] == key and p["sha256"] == r["sha256"] and p["reference_pinned"] and p["reference_match"]
            and all(digest(p[k]) == digest(v) for k, v in r["static"].items())
            and all(db["definitions"][key][k] == v for k, v in p["stats"].items())
            and db["definitions"][key]["official_id"] == item["official_id"], "definition_changed")
    routines = decode(raw)
    code, bindings, _ = analysis.compile_current(item, routines, index[key], helpers)
    analysis._apply_profile(code, analysis._profile(item, raw))
    require(digest(code) == item["program_sha256"] and code["entrypoints"] == item["entries"], "program_changed")
    _, _, issues = pool_choices._profile(db, rows, {key: code}, key)
    tags = ref["live"][key]["usedTriggers"]
    require(len(tags) == len(set(tags)) == p["trigger_count"] == len(p["trigger_indices"])
            and not p["suppression_trigger_count"] and not ref["live"][key]["suppressionExceptionTriggers"]
            and set(p["custom_name_indices"]) == {"119"} and not p["innate_abilities"]
            and not p["choice_targets"] and not p["wait_for_hand_target"] and not p["target_tax"]
            and not p["heavy_armor"] and set(issues) <= {"unknown_trigger_registration", "unknown_custom_name"},
            "additional_opaque_fields")
    return dict(profile=p, code=code, tags=tags, exceptions=[], literals=[], integers={},
                proofs=outputs.unobserved_returns(routines, bindings, code, helpers))


def _find(rows, stage, test, accept, categories=("active",)):
    for key in sorted(rows):
        row = rows[key]
        if row.get("category") not in categories or not row.get("static") or not test(row, row["static"]):
            continue
        try:
            m = stage(key)
            if not m["exceptions"] and not m["profile"]["custom_name_indices"] and accept(m):
                return key
        except ERRORS:
            continue
    return None


def _witnesses(rows, stage, helpers):
    ordinary = lambda m: not m["tags"] and not m["code"]
    unit = _find(rows, stage, lambda r, p: r.get("is_data_only") and not p["keywords"] and not r["id"].endswith("_vet")
                 and p["stats"]["faction"] == "Germany" and p["stats"]["cost"] == 3, ordinary)
    other = _find(rows, stage, lambda r, p: p["stats"]["faction"] != "Germany"
                  and p["stats"]["kind"] == "infantry" and p["stats"]["cost"] == 3
                  and not p["custom_name_indices"] and not r["id"].endswith("_vet") and r.get("compiled")
                  and set(r.get("entries", {})) == {PLAY} and p["keywords"] == ["Deployment"],
                  lambda m: not m["tags"] and not m["code"].get("locals"))
    costs = {amount: _find(rows, stage, lambda r, p: r.get("is_data_only") and not p["keywords"]
                         and not r["id"].endswith("_vet") and p["stats"]["cost"] == amount, ordinary)
             for amount in (4, 5)}
    covert = _find(rows, stage, lambda r, p: p["keywords"] == ["Covert"] and p["stats"]["cost"] > 0,
                   lambda m: not m["tags"] and m["code"] and set(m["code"]["entrypoints"]) == {"OnCardRevealed"},
                   ("active", "reserved"))
    pair = counter._counter_pair(rows, stage, helpers) or {}

    def actor(m):
        if m["tags"] or not m["code"] or m["code"].get("locals") or m["profile"]["select_target"]:
            return False
        p = m["code"]
        steps = flow.reachable(p["steps"], p["entrypoints"][PLAY])
        if steps[-1]["op"] != "return":
            return False
        if m["profile"]["keywords"] == ["Deployment"]:
            return (len(steps) == 2 and steps[0]["fn"] == DRAW_FN and steps[0]["args"][2] == {"int": 1})
        if len(steps) != 3:
            return False
        for s in steps[:-1]:
            if (s.get("fn") != SPAWN_FN or [o["param"] for o in s["outs"]] != [9]
                    or Counter(outputs._uses(steps))[s["args"][9]["var"]] != 1):
                return False
            child = stage(s["args"][1]["name"])
            if (child["tags"] or child["profile"]["stats"]["kind"] != "order" or child["profile"]["keywords"]
                    or not child["code"] or set(child["code"]["entrypoints"]) != {PLAY}):
                return False
        return helpers["spawn"]["hand_arity"] == 10

    parents = {}
    for event, fn in ((DRAW, DRAW_FN), (SPAWN, SPAWN_FN)):
        k = _find(rows, stage, lambda r, s: r.get("compiled") and set(r["entries"]) == {PLAY} and not s["cipher"]
                  and set(r.get("hand_scope", {}).get("functions", ())) == {fn}
                  and (s["keywords"] == ["Deployment"] if event == DRAW else s["stats"]["kind"] == "order"),
                  actor)
        if k:
            p = stage(k)["code"]
            keys = [s["args"][1]["name"] for s in p["steps"] if s.get("fn") == SPAWN_FN]
            parents[event] = dict(name=k, children=keys, sha256=digest(p))
    chosen = dict(unit=unit, other=other, costs=costs, covert=covert, order=pair.get("order", {}).get("name"),
                  counter=pair.get("countermeasure", {}).get("name"))
    return chosen, parents


def exile_audit(rows, catalog, manifest):
    """Older reports predate slot 57. Re-read missing positive exports; never patch the report."""
    audit = exile_fields.audit(list(rows.values()), catalog)
    if (audit["status"] == "partial" and not audit["hosts"]
            and set(audit["conflicts"].values()) == {"exile_field_missing"}
            and not any("exile_faction" in r.get("static", {}) or "exile_code" in r.get("static", {})
                        for r in rows.values())):
        updated = dict(rows)
        for n in audit["conflicts"]:
            item = dict(rows[n], steam_build=audit["build"])
            body = analysis.read_record(item, manifest)
            fields = static_evidence.parse_record(item, body)
            require(fields["sha256"] == item["sha256"], "changed_exile_source")
            extra = {k: fields[k] for k in ("exile_code", "exile_faction") if k in fields}
            updated[n] = dict(rows[n], static=dict(rows[n]["static"], **extra))
        audit = dict(exile_fields.audit(list(updated.values()), catalog), reread=True)
    return audit


def _exile_pair(rows, stage, audit):
    if audit["status"] != "matched":
        return None
    for name, host in sorted(audit["hosts"].items()):
        r = rows[name]
        stats = r["static"]["stats"]
        if r.get("category") != "active" or stats["kind"] != "order" or not stats["cost"]:
            continue
        try:
            positive = stage(name)
            if (positive["profile"].get("exile_faction") != host or positive["tags"]
                    or positive["profile"]["keywords"] or set(positive["code"]["entrypoints"]) != {PLAY}):
                continue
            negative = _find(rows, stage, lambda item, p: item["id"] not in audit["hosts"] and
                             not p["keywords"] and all(p["stats"][k] == stats[k] for k in ("kind", "faction", "cost")),
                             lambda m: not m["tags"] and not m["profile"].get("exile_code") and
                             m["code"] and set(m["code"]["entrypoints"]) == {PLAY})
            if negative:
                return name, negative
        except ERRORS:
            continue
    return None


def _bind(event, m, row, stage, chosen, parents):
    p = m["code"]
    if event == ATTEMPT:
        require(event in p.get("locals", {}) and p["local_inputs"][event] == ["discarderID"]
                and p["local_outputs"][event] == ["cancelDiscard"], "unknown_discard_local")
        steps = p["locals"][event]
        entry = steps[0]["i"]
        require(entry == row["local_events"][event], "entry_changed")
    else:
        entry = p["entrypoints"][event]
        steps = flow.reachable(p["steps"], entry)
    require(event not in OBSERVERS or (event in m["tags"] and event not in m["exceptions"]),
            "unconfirmed_subscription")
    scope = flow.scope(p, event)
    methods = set(scope["functions"])
    require(scope["complete"] and bool(methods & AVAILABLE), "unsupported_entry")
    # Only perturb an otherwise unconsumed numeric return. Locals and the
    # event graph can independently reuse the same temporary slot name.
    for body in (p["steps"], *p.get("locals", {}).values()):
        for effect in body:
            if effect.get("fn") not in (ALPINE, CIPHER):
                continue
            param = 3 if effect["fn"] == CIPHER else 1
            slot = effect["args"][param]["var"]
            require(effect["outs"] == [dict(param=param, slot=slot)]
                    and effect["args"][param]["scope"] == "local" and Counter(outputs._uses(body))[slot] == 1,
                    "opaque_output_consumed")
    require(not methods.intersection({"GetLeftMostCardInHand", "JSON_Clear", "JSON_SetInt"}),
            "persistent_selection_unbound")
    require(not (set(m["tags"]) & {"OnOtherCardKreditCostChanged", "OnAfterDeckChanged", "OnOtherCardLocationMoved"}),
            "secondary_callback")
    reads = set(outputs._uses(steps))
    flags = sorted({s["args"][1]["var"] for s in steps if s.get("fn") == "JSON_GetBool"
                    and s["args"][1].get("scope") == "instance"})
    required, incoming, alternate, parent, costs = [], None, None, None, {}
    if event in (DRAW, SPAWN):
        if "IsExile" in methods:
            require(chosen.get("exile"), "legacy_exile_stub")
            incoming, alternate = chosen["exile"]
        elif scope["literals"]:
            incoming, = scope["literals"]
        elif "IsGotcha" in methods:
            incoming = chosen["counter"]
        elif "hasCovert" in reads:
            incoming = chosen["covert"]
        elif "IsOrder" in methods:
            incoming = chosen["order"]
        else:
            incoming = chosen["unit"]
        if "EnumCompareFaction" in methods:
            alternate = chosen["other"]
            require(alternate, "missing_nationality_control")
        if {"getTotalKreditCost", "EqualEqual_IntInt"} <= methods:
            costs = {str(k): name for k, name in chosen["costs"].items()}
            require(all(costs.values()), "missing_cost_controls")
            required.extend(costs.values())
        if not alternate:
            alternate = chosen["order"] if incoming != chosen["order"] else chosen["unit"]
        require(incoming and alternate, "missing_input_card")
        for key in (incoming, alternate):
            dep = stage(key)
            require(not dep["profile"]["custom_name_indices"] and not dep["exceptions"]
                    and not key.endswith("_vet")
                    and set(dep["tags"]) <= {PLAYED}
                    and not (set((dep["code"] or {}).get("entrypoints", {})) &
                             {"OnCardSpawnedInHand", "OnCardDrawnFromDeck", CREATE}), "unbound_child_hook")
            required.append(key)
        if event in parents and not flags and not m["profile"]["custom_name_indices"]:
            witness = parents[event]
            if event == DRAW:
                usable = not stage(incoming)["tags"] and not set(m["tags"]) & {
                    "OnOtherCardEnterPlay", "OnBeforeOtherCardPlayedFromHand"}
            else:
                usable = (incoming in witness["children"] or
                          ("getTotalKreditCost" in methods and "EqualEqual_IntInt" in methods))
            if usable:
                parent = witness
                required.extend([parent["name"], *parent["children"]])
    elif event == SUCCESS:
        alternates = []
        for key in scope["literals"]:
            dep = stage(key)
            if dep["profile"]["stats"]["kind"] == "order" and not dep["tags"]:
                alternates.append(key)
        require(alternates, "unknown_discard_guard")
        alternate = sorted(alternates)[0]
        required += list(scope["literals"])
    elif event == ATTEMPT:
        require(not m["tags"] and not p.get("entrypoints") and not m["profile"]["select_target"]
                and all(k == row["id"] for k in scope["literals"]), "unmeasured_discard_trigger")
    return dict(event=event, entry=entry, local=event == ATTEMPT, flags=flags, costs=costs,
                scope=scope, required=sorted(set(required)), sha256=digest(p), incoming=incoming,
                alternate=alternate, salvage="isSalvaged" in reads, parent=parent, exile="IsExile" in methods,
                target_filter=bool(scope["literals"] or methods & {"IsOrder", "IsGotcha", "EnumCompareFaction",
                                                                 "IsExile"} or "hasCovert" in reads),
                opaque="customName1" if m["profile"]["custom_name_indices"] else None)


def prepare(cards, catalog, helpers, manifest, home, targets, seed):
    meta = check_source(home, manifest, helpers)
    db = pool.build_pool(cards, catalog, home=home)
    require(db["complete"] and db["build"] == meta["steam_build"], "incomplete_catalog")
    rows = {r["id"]: r for r in cards}
    index, stamp = alignment.load_index(home)
    ref = static_evidence.load_reference(home)
    require(ref["pinned"] and stamp == more_helpers.IR_DIGEST, "changed_reference")
    candidates, history = {}, {}
    for key in db["definitions"]:
        row = rows[key]
        current = set(row.get("entries", ())) | set(row.get("local_events", ()))
        legacy = set(index.get(key, {}).get("entrypoints", ())) | set(index.get(key, {}).get("locals", ()))
        if current.intersection(EVENTS) and row.get("compiled"):
            candidates[key] = [k for k in EVENTS if k in current]
        elif legacy.intersection(EVENTS):
            history[key] = sorted(legacy.intersection(EVENTS))
    if targets is None:
        targets = [n for n in candidates if not rows[n].get("executable")]
    names = sorted(kernel_bridge._explicit_names(targets, seed))
    require(len(names) == len(set(names)), "duplicate_source")
    models, tested, failed, gaps = {}, {}, {}, {}

    def stage(key):
        if key not in models:
            models[key] = _inspect(key, rows, db, index, ref, manifest, helpers)
        return models[key]

    chosen, parents = _witnesses(rows, stage, helpers)
    audit = exile_audit(rows, catalog, manifest)
    chosen["exile"] = _exile_pair(rows, stage, audit)
    keep = set()
    for n in names:
        events = {}
        for k in candidates.get(n, []):
            try:
                desc = _bind(k, stage(n), rows[n], stage, chosen, parents)
                events[k] = desc
                keep.update(desc["required"])
            except ERRORS as exc:
                gaps.setdefault(n, {})[k] = str(exc) if isinstance(exc, ValueError) else "missing_dependency"
        if events:
            keep.add(n)
            tested[n] = dict(next(iter(events.values())), events=events)
        else:
            failed[n] = next(iter(gaps.get(n, {}).values()), "no_current_entry")
    models = {key: models[key] for key in sorted(keep)}
    profiles = {k: m["profile"] for k, m in models.items()}
    programs = {k: m["code"] for k, m in models.items() if m["code"]}
    definitions = veteran_trials._definitions(profiles, programs, home)
    for item in definitions:
        m = models[item["id"]]
        item.update(observers=m["tags"], suppression=m["exceptions"])
        if "exile_code" in m["profile"]:
            item.update(exile_code=m["profile"]["exile_code"], exile_faction=m["profile"]["exile_faction"])
    return dict(source=meta, catalog_sha256=db["catalog_sha256"], available=candidates, history=history,
                tested=tested, failed=failed, models=models, gaps=gaps,
                profiles=profiles, programs=programs, definitions=definitions, parents=parents,
                categories={n: rows[n]["category"] for n in keep}, exile=audit)


def scenes(prepared):
    for name, group in prepared["tested"].items():
        for ev, desc in group["events"].items():
            effects = desc["scope"]["functions"]
            if ev in (DRAW, SPAWN):
                labels = ["support", "hostile", "suppressed", "hostile_suppressed"]
                if "AddToBattleLog" in effects:
                    labels += ["hostile_expired"]
                else:
                    labels += ["hand", "hostile_hand", "front"]
                if ev == DRAW:
                    labels += ["opening", "hostile_opening", "full", "hostile_full"]
                if desc["target_filter"]:
                    labels += ["different", "hostile_different"]
                if desc["salvage"]:
                    labels.append("ordinary")
                if desc["costs"]:
                    labels += ["cost4", "cost5"]
                if desc["flags"]:
                    labels.extend(["disabled", "absent", "hostile_disabled", "hostile_absent"])
                if desc["parent"]:
                    labels += ["play", "play_hostile"]
                    if "IsLocatedOnBoard" not in effects:
                        labels += ["play_hand", "play_hostile_hand"]
            elif ev == DISCARD:
                labels = ["hostile", "friendly", "hostile_other", "hostile_hand", "hostile_suppressed"]
            elif ev == SUCCESS:
                labels = ["friendly", "hostile", "excluded", "suppressed"]
            else:
                labels = ["friendly", "hostile", "other_zone", "hostile_force", "hostile_suppressed"]
            for case in labels:
                for side in (1, 2):
                    hostile = "hostile" in case
                    actor = 3-side if hostile else side
                    deck = (ev == ATTEMPT and ("IsLocatedInDeck" in effects) != (case == "other_zone"))
                    if ev in (SUCCESS, ATTEMPT):
                        zone = side if deck else side+2
                    elif ev == DISCARD:
                        zone = side+2 if case.endswith("hand") else side
                    elif "AddToBattleLog" in effects:
                        zone = 8
                    else:
                        zone = (7 if case == "front" else side+2 if case.endswith("hand") else side+4)
                    parent = (desc["parent"]["name"] if case.startswith("play") else
                              desc["alternate"] if case == "excluded" else None)
                    child = desc["alternate"] if case.endswith("different") else desc["incoming"]
                    if case.startswith("cost"):
                        child = desc["costs"][case[4:]]
                    yield dict(name=name, event=ev, case=case, owner=side, actor=actor, active=actor, zone=zone,
                               child=child, salvaged=desc["salvage"] and case != "ordinary",
                               opening=case.endswith("opening"), target_side=3-side if case.endswith("other") else side,
                               full=case.endswith("full"), muted=False,
                               flags=desc["flags"], suppressed=case.endswith("suppressed"), force=case.endswith("force"),
                               deck=deck, parent=parent, opaque=desc["opaque"])
