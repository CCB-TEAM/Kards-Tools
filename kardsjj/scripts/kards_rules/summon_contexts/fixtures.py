"""Select physical witnesses from current-source profiles and reachable play instructions."""
from copy import deepcopy

from .. import analysis, static_evidence, veteran_trials
from ..bytecode import require
from ..choice_sources import tags
from ..damage_contexts import fixtures as common
from ..deck_contexts import fixtures as deck
from ..draw_contexts.declarations import exile_audit
from ..storage import digest
from ..turn_contexts.fixtures import block


PLAY = "OnPlayedFromHand"
HAND = "SpawnCardInHandBySide"
BOARD = "SpawnCardOnBattlefield"
FUNCTIONS = {HAND, BOARD}
EVENTS = (PLAY,)
ERRORS = common.ERRORS
TARGETS = {"heal", "tank", "front", "exile"}
SEARCH = {"infantry", "destruction", "enemy_order"}
COLLISIONS = {"occupied", "overflow", "front_occupied", "front_overflow"}
QUARANTINE = COLLISIONS | {"unset_front"}


def matches(row):
    methods = (row.get("hand_scope") or {}).get("functions") or row.get("dependencies", ())
    return bool(PLAY in row.get("entries", {}) and FUNCTIONS.intersection(methods) and deck.DRAW not in methods)


def candidates(rows, include_prior=False):
    return sorted(n for n, r in rows.items() if r.get("compiled") and r.get("official_id") and matches(r)
                  and (include_prior or not r.get("executable")))


def classify(pg, helpers):
    body = block(pg, PLAY)
    ops = {s["fn"] for s in body if "fn" in s}
    if "GetAllActiveStaticCards" in ops or any("Random" in name and name != "GetRandomCard" for name in ops):
        raise ValueError("requires_catalog_filter")
    require("getPossibleCardsFromStaticCards" not in ops, "requires_catalog_filter")
    sites = [s for s in body if s.get("fn") in FUNCTIONS]
    require(sites, "spawn_not_in_play")
    require(len(sites) == 1, "multiple_entry_flags_or_covert")
    step, = sites
    fn, a = step["fn"], step["args"]
    hand = fn == HAND
    wrapper = helpers["spawn"]
    if hand:
        require(wrapper["hand_routine"] == 283 and wrapper["hand_arity"] == len(a) == 10
                and type(a[3].get("bool")) is bool and a[4:7] == [{"bool":False}]*2 + [{"str":""}]
                and a[7].get("scope") == "local" and not step["outs"], "unbound_hand_shape")
        pin = 9
    else:
        ref = wrapper["wrappers"][fn]
        require(ref == dict(routine=284, forward_pc=297, output_slot=10, added_bool_slot=11)
                and wrapper["board_routine"] == 285 and wrapper["methods"] == {"false":3, "true":6}
                and wrapper["forwarded_slot"] == 10 and wrapper["enter_switch_pc"] == 1943
                and len(a) == 12 and type(a[11].get("bool")) is bool
                and type(a[5].get("bool")) is bool and a[8] == {"bool":False}, "unbound_board_shape")
        pin = 10
    require(step["op"] == "call" and step["bo"] == step["i"] and a[pin].get("scope") == "local"
            and a[pin].get("var") and a[2 if hand else 3] == dict(var="cardID", scope="instance")
            and step["outs"] in ([], [dict(param=pin, slot=a[pin]["var"])]), "unbound_spawn_slot")
    name = a[1 if hand else 2].get("name")
    methods = {s.get("fn") for s in pg.get("locals", {}).get("CanPlayFromHand", [])}
    if "DiscardCardFromDeck" in ops and not hand:
        require([s["args"][1].get("int") for s in body if s.get("fn")=="EnumCompareFaction"] == [4],
                "unknown_deck_faction")
        if {"IsInfantry", "GetAllCards"} <= ops:
            family = "infantry"
        elif {"GetDeckByside", "CustomAbilityAdd", "IsUnit"} <= ops and any(
                s.get("cond", {}).get("var")=="hasDestruction" for s in body):
            family = "destruction"
        else:
            raise ValueError("unknown_deck_predicate")
    elif {"GetDeckByside", "GetRandomCard", "GetOppositeSide", "IsOrder", "ChangeDefense"} <= ops and hand:
        family = "enemy_order"
    elif {"DiscardCardFromHand", "GetCardsInHandBySide", "ChangeOperationCost"} <= ops and hand and name:
        family = "replace_hand"
    elif hand and name and "GetTargetedCard" in methods and "IsSameSideUnit" in methods:
        if "FullyHealCard" in ops and "getTotalDefense" in methods:
            family = "heal"
        elif {"ChangeAttack","ChangeDefense"} <= ops and "IsTank" in methods:
            family = "tank"
        elif {"GetPlayFromHandDamage","DamageCard"} <= ops and "EnumCompareCardLocation" in methods:
            family = "front"
        else:
            raise ValueError("unknown_ally_or_enemy")
    elif not hand and "IsExile" in methods and {"ChangeAttack","ChangeDefense","ChangeOperationCost"} <= ops:
        family = "exile"
    elif not hand and name and {"GetRandomCard", "DamageCard", "GetAllCardsOnBoard", "getTotalAttack"} <= ops:
        family = "random_hit"
    elif hand and name and ops == {HAND}:
        family = "generated_event"
    elif hand and "JSON_GetIntArray" in ops and "OnOtherCardDestroyed" in pg["entrypoints"]:
        before = block(pg, "OnOtherCardDestroyed")
        read, = [s for s in body if s.get("fn") == "JSON_GetIntArray"]
        write, = [s for s in before if s.get("fn") == "JSON_AddToIntArray"]
        comparisons = [s["src"]["args"] for s in before if s.get("src", {}).get("math") == "EqualEqual_ByteByte"]
        require(read["args"][1].get("str") and read["args"][1] == write["args"][1]
                and [b.get("int") for a,b in comparisons if a.get("var") == "faction"] == [4],
                "unbound_destroyed_history")
        family = "remember"
    elif "SetCardsSeenByCipher" in ops:
        raise ValueError("cipher_output_unconfirmed")
    else:
        raise ValueError("unsupported_spawn_chain")
    return dict(family=family, event=PLAY, entry=pg["entrypoints"][PLAY], pc=step["i"], function=fn,
                hand=hand, literal=name, sha256=digest(body), slot=a[pin]["var"], pin=pin,
                implicit=not step["outs"], seen=a[3]["bool"] if hand else None,
                entry_flag=None if hand else a[11]["bool"], blitz=False if hand else a[5]["bool"],
                history_key=read["args"][1]["str"] if family=="remember" else None)


def _roles(rows, db, reference, home, audit):
    initial = deck._roles(rows, db, reference, tags.table(home))
    roles = {k: initial[k] for k in ("order","expensive","faction","unit") if k in initial}
    for n, r in sorted(rows.items()):
        p = r.get("static") or {}
        if not (r.get("compiled") and r.get("official_id") and p.get("reference_match")
                and not db["unknown"].get(n) and not p["trigger_count"] and not p["custom_name_indices"]
                and not p["suppression_trigger_count"] and not r.get("local_events")
                and not set(r["entries"]) & {"OnEnterPlay","OnCreateCard","OnCardSpawnedInHand"}):
            continue
        if r["kind"] == "infantry" and r["faction"] == "Soviet":
            if not p["keywords"] and not set(r["entries"]) & {"OnDestroyed","OnAfterLeaveBoard"}:
                roles.setdefault("infantry", n)
            if p["keywords"] == ["Destruction"]:
                roles.setdefault("destruction", n)
        if (n in audit["hosts"] and r["kind"] in ("infantry","tank") and r["operation_cost"] >= 1
                and "Covert" not in p["keywords"] and audit["status"] in ("matched","partial")):
            roles.setdefault("exile", n)
    return roles


def _static(name, rows, db, data, manifest, home, ref):
    """Permit a literal data-only form only when its current declaration has no program or observers."""
    row = dict(rows[name], steam_build=db["build"])
    profile = static_evidence.compare_record(row, analysis.read_record(row, manifest), ref)
    require(row.get("is_data_only") and row["official_status"] == "matched"
            and not row.get("compiled") and not row.get("entries") and not row.get("local_events")
            and not db["unknown"].get(name) and not profile["custom_name_indices"] and profile["reference_pinned"]
            and not profile["trigger_count"] and not profile["suppression_trigger_count"]
            and profile["reference_match"] and profile["id"] == name and profile["sha256"] == row["sha256"]
            and not ref["live"][name]["usedTriggers"]
            and all(digest(profile[k]) == digest(v) for k, v in row["static"].items())
            and all(db["definitions"][name][k] == v for k,v in profile["stats"].items())
            and db["definitions"][name]["keywords"] == profile["keywords"], "unverified_data_only")
    definition, = veteran_trials._definitions({name:profile}, data["programs"], home)
    data["profiles"][name] = profile
    data["definitions"][name] = definition
    data["tags"][name] = []
    data["dormant"][name] = []
    data["static_only"][name] = profile["sha256"]


def prepare(names, rows, db, catalog, helpers, manifest, home):
    ref = static_evidence.load_reference(home)
    audit = exile_audit(rows, catalog, manifest)
    roles = _roles(rows, db, ref, home, audit)
    data = common.prepare(sorted(set(names) | set(roles.values())), rows, db, helpers, manifest, home)
    data.update(roles=roles, exile=audit, static_only={}, predicates={})
    # Keep the original hand IR. Its ABI writes int in the VM when the inferred pin is absent.
    data["staged"] = deepcopy(data["programs"])
    for n in names:
        if n in data["failures"]:
            continue
        try:
            pg = data["programs"][n]
            definition = data["definitions"][n]
            pred = classify(pg, helpers)
            family = pred["family"]
            require(not definition["wait_for_hand_target"] and not definition["choice_targets"]
                    and definition["select_target"] == (family in TARGETS) and n not in data["opaque"],
                    "unverified_admission")
            if pred["literal"]:
                key = pred["literal"]
                if key not in data["definitions"]:
                    _static(key, rows, db, data, manifest, home, ref)
                require(key in data["profiles"] and key not in data["opaque"]
                        and set(data["dormant"][key]) <= {"OnEndOfTurn"},
                        "unknown_child_fields")
            if family == "remember":
                require("OnOtherCardDestroyed" in data["tags"][n] and helpers["array_outputs"],
                        "unconfirmed_destroyed_registration")
            if family == "exile":
                witness = roles["exile"]
                profile = data["profiles"][witness]
                require(profile["exile_faction"] == audit["hosts"][witness] and profile["exile_code"] > 0,
                        "unconfirmed_exile")
                data["definitions"][witness].update(exile_code=profile["exile_code"],
                                                     exile_faction=profile["exile_faction"])
            if not pred["hand"] and pred["implicit"]:
                step, = [s for s in data["staged"][n]["steps"] if s["i"] == pred["pc"]]
                step["outs"] = [dict(param=pred["pin"], slot=pred["slot"])]
            data["predicates"][n] = pred
        except ERRORS as exc:
            data["failures"][n] = str(exc) or "invalid_spawn"
    return data


def packs(pred, cost):
    family = pred["family"]
    result = ["normal"]
    if family in SEARCH:
        result.extend(["reversed", "insertion", "empty", "miss"])
    if family == "replace_hand":
        result.extend(["empty","single","reversed"])
    if family in TARGETS:
        result.extend(["enemy","miss"])
        if family=="exile":
            # In the support branch, spawninfront has no observed initial value.
            result.extend(["unset_front","front_occupied","front_overflow"])
        elif family!="front":
            result.append("front")
    if family in ("random_hit","remember"):
        result.extend(["miss","empty"])
    if family == "random_hit":
        result.append("reversed")
    if pred["hand"]:
        result.append("full")
    else:
        result.append("overflow")
        if family in ("infantry","exile"):
            result.append("occupied")
    if cost > 0:
        result.append("short")
    return result


def _case(name, data, pack):
    pred = data["predicates"][name]
    family = pred["family"]
    roles = data["roles"]
    cost = data["definitions"][name]["stats"]["cost"]
    entities = []

    def add(uid, key, zone, player=1, slot=None):
        who = roles.get(key, key)
        require(who in data["programs"] and not data["dormant"][who] and who not in data["opaque"]
                or who == name and who in data["programs"], "unbound_physical_witness")
        if slot is None:
            slot = sum(e["zone"] == zone and e["player"] == player for e in entities) + int(zone == "support")
        entities.append(dict(id=uid,name=who,zone=zone,player=player,slot=slot))

    target = wound = warm = 0
    if family in TARGETS:
        target = 22
        key = "exile" if family=="exile" else "faction" if family=="tank" else "unit"
        opponent = (family == "front") != (pack == "enemy")
        on_front = pack=="front" or (family=="front" and pack!="miss") or (
            family=="exile" and pack not in ("unset_front","occupied","overflow"))
        place = "front" if on_front else "support"
        if family == "heal" and pack != "miss":
            wound = 2 if pack == "front" else 1
        if pack == "miss" and family in ("exile","tank"):
            key = "unit"
        add(22, key, place, 2 if opponent else 1)
    elif family in SEARCH:
        enemy = family == "enemy_order"
        good = "order" if enemy else family
        other = "unit"
        side = 2 if enemy else 1
        if pack != "empty":
            add(67, other, "deck", side)
            if pack != "miss":
                first, second = (63,71) if pack in ("reversed","insertion") else (71,63)
                add(first, good, "deck", side, 2 if pack=="insertion" else 1)
                add(second, good, "deck", side, 1 if pack=="insertion" else 2)
                add(65, "expensive" if enemy else "faction", "deck", side)
        add(77, good, "deck", 3-side)
    elif family == "replace_hand":
        if pack not in ("empty","full"):
            add(27, "unit" if pack=="reversed" else "order", "hand")
            if pack!="single":
                add(25, "order" if pack=="reversed" else "unit", "hand")
        add(59, "unit", "hand", 2)
    elif family == "random_hit":
        if pack != "empty":
            add(42, "unit", "support", 1 if pack=="miss" else 2)
            if pack == "reversed":
                add(43, "unit", "support", 2)
    elif family == "remember" and pack != "empty":
        warm = 22
        add(22, "unit" if pack=="miss" else "infantry", "support")
        add(42, "unit", "support", 2)
    if pack == "full":
        for u in range(100,108):
            add(u,"unit","hand")
    if pack in COLLISIONS:
        place = "front" if pack.startswith("front_") else "support"
        occupied = sum(c["zone"] == place and c["player"] == 1 for c in entities)
        for u in range(1 if pack.endswith("occupied") else (5 if place=="front" else 4)-occupied):
            add(120+u,"unit",place)
    add(31, name, "hand")
    return dict(name=name,event=PLAY,enabled=True,pack=pack,mode="summon",entities=entities,
                ending=1,zone="hand",choice=-1,stimulus=family,slots=cost-int(pack=="short"),
                amount=wound,dealer=0,receiver=target,dealing=None,receiving=None,adjacent=0,
                opposing=10,warmup=warm,witness=pred["literal"],tag="exile" if family=="exile" else None)


def plan(names, data):
    cases = []
    for n in names:
        if n not in data["predicates"]:
            continue
        try:
            family = data["predicates"][n]
            scenes = [_case(n, data, p) for p in packs(family, data["definitions"][n]["stats"]["cost"])]
        except ERRORS as exc:
            data["failures"][n] = str(exc) or "unavailable_witness"
            continue
        cases.extend(dict(case,owner=side) for case in scenes for side in (1,2))
    require(len(set(map(digest,cases))) == len(cases), "duplicate_summon_case")
    return cases
