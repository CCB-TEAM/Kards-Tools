"""Select reachable exit programs, victims, sources and matched deck witnesses in current, matched exports."""
from collections import Counter

from .. import alignment, flow, kernel_bridge, more_helpers, outputs, pool, static_evidence, veteran_trials
from ..bytecode import require
from ..draw_contexts import declarations as incoming
from ..draw_contexts.declarations import CREATE, DRAW_FN, ERRORS, PLAY, SPAWN_FN, _find, _inspect, check_source
from ..storage import digest

DEATH, OTHER, LEAVE, AFTER, WATCH, SUPPRESS, RESET, REAPPLY = EVENTS = (
    "OnDestroyed", "OnOtherCardDestroyed", "OnLeaveBoardOrOwner", "OnAfterLeaveBoard",
    "OnOtherCardLeaveBoardOrOwner", "OnSuppressed", "OnCardReset", "OnOtherCardReset")
RESTORE = "ResetCardInBattle"
ENTER = "OnEnterPlay"
MOVE = "MoveCardToTopOfOwnersDeck"
BOARD = "SpawnCardOnBattlefield"
SPECIFIC = "DrawSpecificCardFromDeckBySide"
COST, ADD, REMOVE = "ChangeKreditCost", "AddCustomGameplayTag", "RemoveCustomGameplayTag"


def entries(row):
    """Cheap pre-job filter. The compiled reachable branch is checked again by _bind."""
    declared = set(row.get("entries", {}))
    funcs = set(row.get("dependencies", ()))
    if not funcs:
        return set(EVENTS) & declared
    needs = {
        DEATH: {DRAW_FN, SPAWN_FN, SPECIFIC, BOARD, "DestroyCard", "GetTotalKreditsLostThisBattle", COST},
        OTHER: {"ChangeDefense", DRAW_FN, BOARD, "JSON_AddToIntArray", "JSON_SetInt", "DestroyCard"},
        LEAVE: {"RemoveGameplayRestriction", "RemoveImmune"},
        AFTER: {"ChangeFrontlineLimiter", REMOVE},
        WATCH: {"DamageCard"},
        SUPPRESS: {"ChangeFrontlineLimiter", "JSON_GetIntArray"},
        RESET: {"GetTotalKreditsLostThisBattle", "JSON_Clear"},
        REAPPLY: {COST, incoming.ALPINE, incoming.CIPHER},
    }
    result = {e for e in EVENTS if e in declared and funcs & needs[e]}
    if incoming.DRAW not in declared:
        result.discard(REAPPLY)
    return result


def _witnesses(rows, stage):
    def unit(test):
        return _find(rows, stage, lambda r, p: r.get("is_data_only") and not r["id"].endswith("_vet")
                     and not p["heavy_armor"] and not p["innate_abilities"] and not p["cipher"]
                     and set(p["keywords"]) <= {"Blitz", "Fury"} and test(p["stats"]),
                     lambda m: not m["tags"] and not m["code"])
    return dict(
        basic=unit(lambda s: s["kind"] == "infantry" and s["faction"] not in ("Soviet", "Poland")),
        tank=unit(lambda s: s["kind"] == "tank" and s["faction"] == "Soviet" and s["cost"] > 1),
        soviet=unit(lambda s: s["kind"] == "infantry" and s["faction"] == "Soviet"),
        polish=unit(lambda s: s["kind"] == "infantry" and s["faction"] == "Poland"),
        bomber=unit(lambda s: s["kind"] == "bomber" and s["faction"] != "Soviet"),
        other=unit(lambda s: s["kind"] == "tank" and s["faction"] != "Soviet" and s["cost"] > 1))


def _bind(event, key, m, stage, chosen, row, stimuli):
    p, profile = m["code"], m["profile"]
    entry, scope = p["entrypoints"][event], flow.scope(p, event)
    require(scope["complete"] and not m["exceptions"], "unverified_entry")
    functions = set(scope["functions"])
    require(event not in (OTHER, WATCH, REAPPLY) or event in m["tags"], "unconfirmed_subscription")
    require(event != DEATH or "Destruction" in profile["keywords"], "no_destruction_keyword")
    require(not functions.intersection({"GetAllActiveStaticCards", "IsCardReserved"}), "unknown_dynamic_pool")
    require("getHasGameplayTag" not in functions, "unconfirmed_catalog_subtype")
    required = {chosen["basic"]}
    child = field = binding = None
    if event == DEATH:
        if SPECIFIC in functions:
            require("GetRandomCard" in functions and set(scope["literals"]) <= {key}, "unsupported_candidates")
            kind = "copies" if scope["literals"] else "faction"
            required.update([chosen["soviet"], chosen["tank"]])
        elif COST in functions:
            require("IsTank" in functions, "unconfirmed_cost_condition")
            kind = "discount"
            required.update([chosen["soviet"], chosen["tank"], chosen["other"]])
        elif DRAW_FN in functions:
            kind = "seen" if "GetCardsInHandBySide" in functions else "covert"
        elif SPAWN_FN in functions or BOARD in functions:
            child, = scope["literals"]
            dep = stage(child)
            require(not dep["tags"] and not dep["exceptions"] and not dep["profile"]["custom_name_indices"]
                    and not dep["profile"]["innate_abilities"]
                    and (not dep["code"] or child == key and set(dep["code"]["entrypoints"]) == {DEATH}),
                    "unverified_child_callbacks")
            required.add(child)
            kind = "generate" if child != key else "copy"
        elif "GetTotalKreditsLostThisBattle" in functions:
            kind = "lost"
        elif "DestroyCard" in functions and scope["literals"] == [key]:
            kind = "cascade"
        else:
            raise ValueError("unsupported_death")
    elif event == OTHER:
        if "JSON_AddToIntArray" in functions:
            kind = "history"
            required.add(chosen["soviet"])
        elif "JSON_SetInt" in functions:
            kind = "counter"
            required.add(chosen["polish"])
        elif "ChangeDefense" in functions or DRAW_FN in functions:
            kind = "killer_draw" if DRAW_FN in functions else "killer_defense"
        elif BOARD in functions:
            child, = scope["literals"]
            dep = stage(child)
            require(not dep["tags"] and not dep["exceptions"] and not dep["code"]
                    and not dep["profile"]["custom_name_indices"], "unverified_child_callbacks")
            kind = "killer_spawn"
            required.add(child)
        elif "DestroyCard" in functions and "IsBomber" in functions:
            kind = "retaliation"
            required.add(chosen["bomber"])
        else:
            raise ValueError("unbound_combat_or_keyword")
    elif (event == RESET and "JSON_Clear" in functions) or (event == SUPPRESS and "JSON_GetIntArray" in functions):
        require(not m["profile"]["custom_name_indices"] and not set(m["tags"]) & {REAPPLY, CREATE},
                "unmeasured_reset_observers")
        body = flow.reachable(p["steps"], entry)
        clear, = (x for x in body if x.get("fn") == "JSON_Clear")
        name = clear["args"][1]["str"]
        paths = {e: {s["i"] for s in flow.reachable(p["steps"], i)}
                 for e, i in p["entrypoints"].items() if e != event}
        companion = set().union(*paths.values())
        writers = [x for x in p["steps"] if x["i"] in companion
                   and x.get("fn") in ("JSON_SetInt", "JSON_SetIntArray", "JSON_SetBool")
                   and x["args"][0] == {"self": True} and x["args"][1] == {"str": name}]
        require(clear["args"][0] == {"self": True} and "PersistCustomFields" in functions and writers
                and len({x["fn"] for x in writers}) == 1, "no_matching_writer")
        array = writers[0]["fn"] == "JSON_SetIntArray"
        value = [2] if array else writers[0]["args"][2].get("int", 1)
        if writers[0]["fn"] == "JSON_SetBool":
            require(all(x["args"][2] == {"bool": True} for x in writers), "unknown_marker")
            value = True
        site = writers[0]["i"]
        field = dict(key=name, value=value, writer=writers[0]["fn"], pc=site, prepared=True,
                     entries=sorted(e for e, addresses in paths.items() if site in addresses))
        if event == SUPPRESS:
            require(array and "ChangeAttack" in functions and any(s["i"] in companion and s.get("fn") == "ChangeAttack"
                    and s["args"][2:4] == [{"int": 2}, {"int": 0}] for s in p["steps"]),
                    "no_matching_attack_buff")
        kind = "purge" if event == RESET else "unbuff"
    elif event == REAPPLY:
        binding = incoming._bind(incoming.DRAW, m, row, stage, stimuli, {})
        require(not binding["flags"] and not binding["exile"] and not binding["salvage"]
                and m["profile"]["stats"]["kind"] != "order", "unresolved_reset_input")
        require(not (set(m["tags"]) & {CREATE, "OnOtherCardKreditCostChanged"})
                and set(m["tags"]) <= {REAPPLY, incoming.DRAW, incoming.SPAWN, incoming.PLAYED,
                                     "OnAfterOtherCardLeaveBoardOrOwner", "OnAfterOtherCardSuppressed"},
                "unbound_reset_callback")
        require(all("OnCardReset" not in (stage(n)["code"] or {}).get("entrypoints", {})
                    and REAPPLY not in stage(n)["tags"] for n in binding["required"]), "unbound_self_reset")
        required.update(binding["required"])
        kind = "reapply"
    elif event in (LEAVE, AFTER, SUPPRESS):
        if "RemoveGameplayRestriction" in functions:
            kind = "restriction"
        elif "ChangeFrontlineLimiter" in functions:
            kind = "capacity"
        elif REMOVE in functions:
            kind = "untag"
        elif "RemoveImmune" in functions:
            kind = "immune"
        else:
            raise ValueError("unconfirmed_active_effect")
        require(ENTER in p["entrypoints"] and not profile["select_target"], "unsupported_setup")
    elif event == WATCH and "DamageCard" in functions and "ChangeDefense" in functions:
        kind = "move"
    elif event == RESET and "GetTotalKreditsLostThisBattle" in functions and "JSON_SetInt" in functions:
        kind = "reset_loss"
    else:
        raise ValueError("unsupported_exit")
    require(all(required), "missing_matched_witness")
    for body in (p["steps"], *p.get("locals", {}).values()):
        uses = Counter(outputs._uses(body))
        for s in body:
            if s.get("fn") not in (ADD, REMOVE, COST, "ChangeFrontlineLimiter", "JSON_SetInt", "JSON_SetBool",
                                  "JSON_AddToIntArray", "RemoveImmune", "GiveImmune", "ChangeDefense",
                                  "DamageCard", "AddNumberToText"):
                continue
            out, = s["outs"]
            require(uses[out["slot"]] == 1 and s["args"][out["param"]] == dict(var=out["slot"], scope="local"),
                    "output_consumed")
    return dict(event=event, entry=entry, scope=scope, kind=kind, required=sorted(required), child=child,
                field=field, binding=binding,
                local=False, sha256=digest(p), opaque="customName1" if profile["custom_name_indices"] else None)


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
        current = set(row.get("entries", ()))
        legacy = set(index.get(key, {}).get("entrypoints", ()))
        if current.intersection(EVENTS) and row.get("compiled"):
            relevant = entries(row)
            if relevant:
                candidates[key] = [k for k in EVENTS if k in relevant]
        elif legacy.intersection(EVENTS):
            history[key] = sorted(legacy.intersection(EVENTS))
    if targets is None:
        targets = [n for n in candidates if candidates[n] and not rows[n].get("executable")]
    names = sorted(kernel_bridge._explicit_names(targets, seed))
    require(len(names) == len(set(names)), "duplicate_source")
    models, tested, failed, gaps = {}, {}, {}, {}

    def stage(key):
        if key not in models:
            models[key] = _inspect(key, rows, db, index, ref, manifest, helpers)
        return models[key]

    chosen = _witnesses(rows, stage)
    stimuli = incoming._witnesses(rows, stage, helpers)[0]
    keep = set()
    for n in names:
        events = {}
        for k in candidates.get(n, []):
            try:
                desc = _bind(k, n, stage(n), stage, chosen, rows[n], stimuli)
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
    return dict(source=meta, catalog_sha256=db["catalog_sha256"], available=candidates, history=history,
                tested=tested, failed=failed, models=models, gaps=gaps,
                profiles=profiles, programs=programs, definitions=definitions, witnesses=chosen,
                categories={n: rows[n]["category"] for n in keep})


CASES = {
    "seen": ("normal", "unseen", "full", "suppressed"),
    "covert": ("revealed", "concealed", "revealed_full", "revealed_suppressed"),
    "copies": ("normal", "empty", "single", "suppressed"),
    "faction": ("normal", "empty", "single", "suppressed"),
    "discount": ("normal", "wrong", "suppressed"),
    "copy": ("away", "home", "away_full", "away_suppressed"),
    "generate": ("normal", "full", "suppressed"),
    "lost": ("one", "three", "none", "suppressed"),
    "reset_loss": ("one", "three", "none", "destroy"),
    "cascade": ("normal", "different", "suppressed"),
    "history": ("friendly", "enemy", "different"),
    "counter": ("friendly", "enemy", "different"),
    "killer_draw": ("kill", "unrelated", "suppressed", "full"),
    "killer_defense": ("kill", "unrelated", "suppressed"),
    "killer_spawn": ("kill", "unrelated", "suppressed"),
    "retaliation": ("friendly", "different", "enemy", "suppressed"),
    "restriction": ("paid", "unprimed", "bystander"),
    "capacity": ("paid", "unprimed", "bystander"),
    "untag": ("paid", "unprimed", "bystander"),
    "immune": ("primed", "unprimed", "bystander"),
    "purge": ("primed", "unprimed", "unrelated", "bystander"),
    "unbuff": ("primed", "unprimed", "unrelated", "bystander"),
    "reapply": ("friendly", "enemy", "off_board", "enemy_off_board", "suppressed", "enemy_suppressed"),
    "move": ("friendly", "enemy", "destroy", "suppressed", "off_board")
}


def scenes(prepared):
    w = prepared["witnesses"]
    for name, group in prepared["tested"].items():
        for event, desc in group["events"].items():
            kind = desc["kind"]
            order = prepared["profiles"][name]["stats"]["kind"] == "order"
            extra = ("different", "enemy_different") if kind == "reapply" and desc["binding"]["target_filter"] else ()
            if kind == "purge" and "IsSideActive" in desc["scope"]["functions"]:
                extra = ("away",)
            if kind == "reapply" and desc["binding"]["costs"]:
                extra += ("cost4", "cost5")
            for case in CASES[kind] + extra:
                for side in (1, 2):
                    own = event not in (OTHER, WATCH, REAPPLY)
                    killer_effect = kind.startswith("killer_")
                    opponent = case.startswith("enemy") or killer_effect or case == "bystander"
                    team = 3-side if opponent else side
                    direct = kind == "immune" and case != "unprimed"
                    victim = 31 if own and case != "bystander" else 51
                    killer = (31 if killer_effect and case != "unrelated" else 2 if opponent else 42)
                    prior = kind in ("restriction", "capacity", "untag") and case != "unprimed"
                    zone = side+2 if prior or direct or order or case.endswith("off_board") else side+4
                    deck, hand, witness = [w["basic"]]*3, [w["basic"]]*3, w["basic"]
                    if kind in ("faction", "copies") and case != "empty":
                        deck[0] = name if kind == "copies" else w["soviet"]
                        if case != "single":
                            deck[2] = name if kind == "copies" else w["tank"]
                    if kind == "discount":
                        hand[0], deck[0] = w["soviet"], w["other"]
                        if case != "wrong":
                            hand[1] = deck[2] = w["tank"]
                    if kind == "cascade" and case != "different":
                        witness = name
                    if kind in ("history", "counter", "retaliation") and case != "different":
                        witness = w[dict(history="soviet", counter="polish", retaliation="bomber")[kind]]
                    if kind == "reapply":
                        witness = desc["binding"]["alternate" if case.endswith("different") else "incoming"]
                        if case.startswith("cost"):
                            witness = desc["binding"]["costs"][case[4:]]
                    move = event in (WATCH, RESET) and case != "destroy"
                    action = (RESTORE if kind in ("purge", "reapply") else "SuppressUnit" if event == SUPPRESS
                              else MOVE if move else "Destroy")
                    seed_field = desc["field"] if desc["field"] and case != "unprimed" else None
                    yield dict(name=name, event=event, case=case, owner=side, active=3-side if case.startswith("away")
                               or kind == "immune" else side, zone=zone, subject=31, parent=name if prior else None,
                               direct=direct, cohort=kind == "cascade", enemy=w["basic"] if kind == "retaliation" else None,
                               field=(("fixture_field" if case == "unrelated" else seed_field["key"]) if seed_field else None),
                               array=bool(seed_field and seed_field["writer"] == "JSON_SetIntArray"),
                               boolean=bool(seed_field and seed_field["writer"] == "JSON_SetBool"),
                               value=seed_field["value"] if seed_field and seed_field["writer"] == "JSON_SetInt" else 0,
                               ally=w["basic"] if kind=="unbuff" else None, reapply=kind=="reapply",
                               opaque=desc["opaque"], deck=deck, hand=hand, witness=witness, team=team, victim=victim,
                               killer=killer, combat=False, action=action, seen=case != "unseen",
                               loss=(0 if case == "none" else 3 if case == "three" else 1)
                               if kind in ("lost", "reset_loss") else 0, full=case.endswith("full"), muted=False,
                               suppressed=case.endswith("suppressed"), revealed=case.startswith("revealed"))
