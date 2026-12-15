"""Resolve current, reachable cards and measured combat branches entirely by declarations."""
from collections import Counter

from .. import alignment, analysis, flow, inventory, kernel_bridge, more_helpers, outputs, pool, pool_choices
from .. import static_evidence, veteran_trials
from ..bytecode import decode, require
from ..draw_contexts.declarations import DRAW_FN, ERRORS, SPAWN_FN, _find, _inspect, check_source
from ..storage import digest

BEFORE, AFTER, BEFORE_OTHER, OTHER, SURVIVE, ALIVE, INTERRUPT = EVENTS = (
    "OnBeforeAttack", "OnAfterAttack", "OnBeforeOtherCardAttacks", "OnAfterOtherCardAttacks",
    "OnSurvivedCombat", "OnOtherCardSurvivedCombat", "OnOtherCardAttacks")
BOARD = "SpawnCardOnBattlefield"
TEMP = "AddAttackUntilEndOfTurn"
RESET = "ResetUnitOperations"
RETREAT = "MakeCardRetreat"
TAG = "getHasGameplayTag"


def entries(row):
    return set(row.get("entries", {})) & set(EVENTS[:-1]) | set(row.get("local_events", {})) & {INTERRUPT}


def _order(key, rows, db, index, ref, manifest, helpers):
    """Only an immediate generated order in hand. Never play or choose a target for it."""
    row = dict(rows[key], steam_build=db["build"])
    require(row["identity_kind"] == "named" and row["official_status"] == "matched"
            and row["compiled"] and set(row["entries"]) == {"OnPlayedFromHand"}, "unconfirmed_order")
    body = analysis.read_record(row, manifest)
    p = static_evidence.compare_record(row, body, ref)
    require(p["reference_match"] and p["reference_pinned"] and p["id"] == key and p["sha256"] == row["sha256"]
            and all(digest(p[k]) == digest(v) for k, v in row["static"].items())
            and db["definitions"][key]["official_id"] == row["official_id"]
            and all(db["definitions"][key][k] == v for k, v in p["stats"].items()), "changed_order")
    code, _, _ = analysis.compile_current(row, decode(body), index[key], helpers)
    analysis._apply_profile(code, analysis._profile(row, body))
    require(digest(code) == row["program_sha256"] and code["entrypoints"] == row["entries"]
            and not pool_choices._profile(db, rows, {key: code}, key)[-1] and p["stats"]["kind"] == "order"
            and not any(p[k] for k in ("custom_name_indices", "target_tax", "keywords", "innate_abilities",
                                       "cipher", "heavy_armor", "choice_targets", "trigger_count",
                                       "suppression_trigger_count")) and not ref["live"][key]["usedTriggers"]
            and not ref["live"][key]["suppressionExceptionTriggers"], "unknown_order_observer")
    return dict(code=code, profile=p, tags=[], exceptions=[], proofs=[], integers={}, literals=[], hand_only=True)


def _witnesses(rows, stage):
    def unit(match):
        return _find(rows, stage, lambda r, p: r.get("is_data_only") and not r["id"].endswith("_vet")
                     and not p["heavy_armor"] and not p["innate_abilities"] and not p["cipher"]
                     and not p["target_tax"] and p["stats"]["operation_cost"] > 0 and match(p["stats"], p["keywords"]),
                     lambda m: not m["code"] and not m["tags"])

    def basic(test):
        return unit(lambda s, w: not w and s["kind"] == "infantry" and test(s))

    armored = _find(rows, stage, lambda r, p: r.get("compiled") and not r["id"].endswith("_vet")
                    and p["heavy_armor"] == 1 and p["stats"]["kind"] == "tank"
                    and p["stats"]["defense"] > 2 and p["stats"]["operation_cost"] > 0
                    and p["keywords"] == ["Deployment"],
                    lambda m: not m["tags"] and not m["profile"]["innate_abilities"]
                    and set(m["code"]["entrypoints"]) <= {"OnPlayedFromHand", "OnEnterPlay"})
    return dict(
        normal=basic(lambda s: s["attack"] == 1 and s["defense"] == 4),
        sturdy=basic(lambda s: s["attack"] == 3 and s["defense"] >= 6),
        weak=basic(lambda s: s["attack"] == 2 and s["defense"] == 2),
        air=unit(lambda s, w: s["kind"] == "fighter" and not w and s["defense"] >= 6 and s["attack"] >= 4),
        guard=unit(lambda s, w: s["kind"] == "infantry" and w == ["Guard"] and s["defense"] >= 5),
        smoke=unit(lambda s, w: s["kind"] == "infantry" and w == ["Smokescreen"]),
        matched=unit(lambda s, w: s["kind"] == "infantry" and w == ["Guard"] and s["defense"] == 2),
        armored=armored)


def _bind(event, key, m, stage, chosen, row):
    p = m["code"]
    local = event == INTERRUPT
    if local:
        entry = p["locals"][event][0]["i"]
        require(entry == row["local_events"][event]
                and p["local_inputs"][event] == ["cardAttacking", "defenderCard"]
                and p["local_outputs"][event] == ["stopAttack", "AttackedAndStopped"], "unknown_interruption")
    else:
        entry = p["entrypoints"][event]
        require(entry == row["entries"][event], "entry_changed")
    scope = flow.scope(p, event)
    fns = set(scope["functions"])
    require(scope["complete"] and not m["exceptions"] and not m.get("hand_only")
            and not m["profile"]["custom_name_indices"] and not m["profile"]["target_tax"]
            and not m["profile"]["cipher"] and not m["profile"]["innate_abilities"], "unknown_combat_dependency")
    require(event not in (INTERRUPT, BEFORE_OTHER, OTHER, ALIVE) or event in m["tags"], "missing_registration")
    required = {chosen[k] for k in ("normal", "sturdy", "weak", "guard", "smoke")}
    child = tag = None
    if event == BEFORE:
        if SPAWN_FN in fns:
            child, = scope["literals"]
            dep = stage(child)
            require(not dep["tags"] and not dep["exceptions"] and dep["profile"]["stats"]["kind"] == "order"
                    and set(dep["code"]["entrypoints"]) == {"OnPlayedFromHand"}, "unknown_hand_activation")
            kind = "generate"
        elif {TEMP, "ChangeAttack", "GetStaticCard"} <= fns:
            kind = "strip"
        else:
            raise ValueError("unknown_attack_setup")
    elif event == AFTER:
        if TEMP in fns:
            raise ValueError("attacker_alias_is_defender")
        if "Forecast" in fns:
            raise ValueError("unknown_dynamic_forecast")
        if RESET in fns:
            kind = "refresh"
        elif {"DestroyCard", "IsPinned"} <= fns:
            kind = "remove"
        else:
            raise ValueError("unknown_aftermath")
    elif event == OTHER:
        require(TEMP in fns and "EnumCompareFaction" in fns, "unverified_other_attack")
        compare, = (s for s in flow.reachable(p["steps"], entry) if s.get("fn") == "EnumCompareFaction")
        expected = inventory.FACTIONS[compare["args"][1]["int"]]
        require(stage(chosen["matched"])["profile"]["stats"]["faction"] == expected
                and stage(chosen["normal"])["profile"]["stats"]["faction"] != expected,
                "no_faction_control")
        required.add(chosen["matched"])
        kind = "rally"
    elif event in (SURVIVE, ALIVE):
        if BOARD in fns:
            child, = scope["literals"]
            dep = stage(child)
            require(not dep["exceptions"] and set(dep["tags"]) <= {OTHER, "OnStartOfTurn"}
                    and set(dep["code"]["entrypoints"]) <= {OTHER, "OnStartOfTurn"}
                    and dep["profile"]["keywords"] == ["Guard"], "unmeasured_spawn")
            kind = "reinforce"
        elif {"ChangeAttack", "ChangeDefense", "getTotalHeavyArmor"} <= fns:
            if event == ALIVE:
                required.add(chosen["armored"])
            kind = "armor"
        else:
            raise ValueError("unconfirmed_survival")
    elif event == INTERRUPT:
        if "ShouldGotchaTrigger" in fns:
            raise ValueError("needs_prior_activation")
        elif TAG in fns and DRAW_FN in fns:
            required.add(chosen["air"])
            lookup, = (x for x in p["locals"][event] if x.get("fn") == TAG)
            literal, = lookup["args"][0]["array"]
            tag = literal["name"]
            require(lookup["args"][0]["struct"] == "/Script/GameplayTags.GameplayTag" and tag.startswith("subtype."),
                    "unbound_label")
            kind = "tag_draw"
        elif "ChangeAttack" in fns:
            kind = "decrease"
        elif "DamageCard" in fns:
            kind = "respond"
        elif RETREAT in fns:
            kind = "withdraw"
        else:
            raise ValueError("unbound_interruption")
    else:
        raise ValueError("unknown_trigger")
    require(all(required), "missing_fixture")
    if child:
        required.add(child)
    for body in (p["steps"], *p.get("locals", {}).values()):
        uses = Counter(outputs._uses(body))
        for stmt in body:
            if stmt.get("fn") in ("ChangeAttack", "ChangeDefense", RESET, "JSON_SetBool", "DamageCard"):
                out, = stmt["outs"]
                require(uses[out["slot"]] == 1 and stmt["args"][out["param"]] == dict(var=out["slot"], scope="local"),
                        "output_consumed")
    desc = dict(event=event, entry=entry, local=local, kind=kind, scope=scope, sha256=digest(p),
                required=sorted(required), child=child, tag=tag)
    desc["variants"] = variants(desc, m["profile"])
    return desc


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
            inspect = _order if rows[key].get("static", {}).get("wait_for_hand_target") else _inspect
            models[key] = inspect(key, rows, db, index, ref, manifest, helpers)
        return models[key]

    chosen = _witnesses(rows, stage)
    keep = set()
    for n in names:
        events = {}
        for k in candidates.get(n, []):
            try:
                desc = _bind(k, n, stage(n), stage, chosen, rows[n])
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


def variants(desc, profile):
    event, kind = desc["event"], desc["kind"]
    options = ["normal", "suppressed", "wrong_side", "exhausted", "unfunded", "pinned"]
    if event not in (BEFORE, AFTER, SURVIVE) or "Blitz" not in profile["keywords"]:
        options.append("new")
    if event in (SURVIVE, ALIVE):
        options.extend(("hq", "defending"))
        if event == ALIVE and kind == "armor":
            options.append("ordinary")
    if kind in ("decrease", "respond", "withdraw"):
        options.append("elsewhere")
    if kind in ("remove", "refresh", "respond"):
        options.append("alternate")
    if kind == "strip":
        options.append("unmodified")
    if kind in ("tag_draw", "rally"):
        options.extend(("different", "off_board"))
    if kind in ("tag_draw", "generate"):
        options.append("full_hand")
    if kind in ("refresh", "rally"):
        options.extend(("protected", "far", "smoke", "not_deployed"))
    return options


def scenes(prepared):
    w = prepared["witnesses"]
    for key, group in prepared["tested"].items():
        for event, desc in group["events"].items():
            kind = desc["kind"]
            for case in variants(desc, prepared["profiles"][key]):
                for owner in (1, 2):
                    defending = case == "defending"
                    watching = event in (OTHER, ALIVE) or kind == "tag_draw"
                    reactive = event == INTERRUPT and not watching
                    side = 3-owner if reactive or defending else owner
                    other = 3-side
                    actor = 51 if watching or reactive or defending else 31
                    defender = 31 if reactive and case != "elsewhere" or defending and not watching else 52
                    if case == "hq":
                        defender = 41
                    victim = w["weak"] if kind == "refresh" and case != "alternate" else w["normal"]
                    if kind == "refresh" and case == "alternate":
                        victim = w["sturdy"]
                    if kind == "armor" and event == ALIVE and defending:
                        victim = w["armored"]
                    if case == "smoke":
                        victim = w["smoke"]
                    ally = w["sturdy"] if reactive and kind != "withdraw" else w["normal"]
                    if kind == "respond" and case == "alternate":
                        ally = w["weak"]
                    if kind == "rally" and case != "different":
                        ally = w["matched"]
                    if kind == "tag_draw":
                        ally = w["air"]
                    if kind == "armor" and event == ALIVE and case != "ordinary" and not defending:
                        ally = w["armored"]
                    bodies = []

                    def add(uid, name, team, location):
                        pos = sum(1 for b in bodies if b["zone"] == location) + int(location in (5, 6))
                        bodies.append(dict(id=uid, name=name, owner=team, zone=location, slot=pos))

                    if kind == "tag_draw":
                        for j in range(2):
                            add(6+j, w["normal"], owner, owner)
                    if case == "full_hand":
                        for j in range(9):
                            add(100+j, w["normal"], owner, owner+2)
                    source_zone = owner+2 if case == "off_board" else owner+4
                    if actor == 31 and case != "far":
                        source_zone = 7
                    add(31, key, owner, source_zone)
                    if actor == 51:
                        add(51, ally, side, side+4 if case == "far" else 7)
                    if defending and event == ALIVE and kind == "reinforce":
                        # Prevent an adjacent Guard observer from blocking the attack.
                        add(53, w["normal"], other, other+4)
                    if defender == 52:
                        add(52, victim, other, other+2 if case == "not_deployed" else other+4)
                    if case == "protected":
                        add(53, w["guard"], other, other+4)
                    trigger = defender if event in (BEFORE, AFTER) else 31 if event == SURVIVE else (
                        defender if event == ALIVE and defending else actor)
                    yield dict(name=key, event=event, case=case, subject=31, owner=owner, actor=actor, defender=defender,
                               trigger=trigger, active=3-side if case == "wrong_side" else side, layout=bodies,
                               budget=0 if case == "unfunded" else 12, muted=False, suppressed=case=="suppressed",
                               opaque=None, parent=None, full=case=="full_hand", exhausted=case=="exhausted",
                               new_unit=case=="new", pinned=case=="pinned", disabled_target=kind=="remove"
                               and case!="alternate", prior_attack=1 if kind=="strip" and case!="unmodified" else 0,
                               prior_tag=desc["tag"] if case!="different" else None)
