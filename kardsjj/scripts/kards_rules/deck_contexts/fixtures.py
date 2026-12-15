"""Plan physical deck identities from the current script, independent of translated card names."""
from copy import deepcopy
import re

from .. import alignment, analysis, static_evidence, veteran_profiles, veteran_trials
from ..bytecode import require
from ..choice_sources import tags as tag_table
from ..damage_contexts import fixtures as common
from ..storage import digest
from ..turn_contexts import fixtures as turns


PLAY = "OnPlayedFromHand"
DESTROY = "OnDestroyed"
UPGRADE = "OnOtherCardBecomingVeteran"
DISCARD = "OnOtherCardDiscarded"
END = "OnEndOfTurn"
DRAW = "DrawSpecificCardFromDeckBySide"
EVENTS = (PLAY, DESTROY, UPGRADE, DISCARD, END)
ERRORS = common.ERRORS
UNITS = {"infantry", "fighter", "bomber", "tank", "artillery"}


def candidates(rows, include_prior=False):
    return sorted(n for n, r in rows.items() if r.get("compiled") and r.get("official_id")
                  and (include_prior or not r.get("executable")) and DRAW in r.get("dependencies", ())
                  and set(EVENTS).intersection(r.get("entries", {})))


def classify(pg):
    """Classify only known expression forms. Actual dispatch and membership are checked independently."""
    scopes = [(event, turns.block(pg, event)) for event in EVENTS if event in pg["entrypoints"]]
    sites = [(event, steps, s) for event, steps in scopes for s in steps if s.get("fn") == DRAW]
    require(len(sites) == 1, "ambiguous_draw_sites")
    event, steps, site = sites[0]
    args = site["args"]
    require(site["op"] == "call" and site["i"] == site["bo"] and site["outs"] == [] and len(args) == 4
            and args[0] == dict(var="cardID", scope="instance")
            and args[1].get("var") == "cardID" and args[1].get("scope") == "instance"
            and args[2] == dict(var="side", scope="instance") and type(args[3].get("bool")) is bool,
            "unbound_draw_signature")
    methods = {s["fn"] for s in steps if s.get("fn")}
    math = [s["src"] for s in steps if s.get("src", {}).get("math")]
    ops = {s["math"] for s in math}
    bounds = [s["args"][1].get("int") for s in math
              if s["math"] == "Greater_IntInt" and s["args"][1].get("int") != 0]
    labels = [s["args"][1].get("name") for s in math if s["math"] == "EqualEqual_NameName"]
    tags = [s["args"][0]["array"][0].get("name") for s in steps if s.get("fn") == "getHasGameplayTag"]
    factions = [s["args"][0].get("int") for s in steps if s.get("fn") == "EnumCompareFaction"]
    desc = dict(event=event, pc=site["i"], seen=args[3]["bool"], sha256=digest(steps), maximum=1,
                affects_hq="getAndDecryptKredit" in methods, spawn="SpawnCardInHandBySide" in methods,
                opposing="GetCardsOnBoardBySide" in methods, choice="WhichChooseOne" in methods,
                order="slot" if "GetDeckByside" in methods else "battle")
    if "GetRandomCard" not in methods:
        if event == DISCARD and args[1] == args[0]:
            require({"IsLocatedInDeck", "GetCardFromID"} <= methods, "unknown_discard_conditions")
            return dict(desc, family="self")
        require(event == PLAY and {"IsOrder", "getTotalKreditCost", "GetDeckByside"} <= methods
                and {"Less_IntInt", "LessEqual_IntInt"} <= ops and bounds == [99]
                and [s["args"][1].get("int") for s in math if s["math"] == "LessEqual_IntInt"] == [9],
                "unknown_minimum")
        return dict(desc, family="minimum", threshold=bounds[0], maximum=10)
    require(("GetAllCards" in methods) != ("GetDeckByside" in methods), "unbound_candidate_enumeration")
    if labels:
        require(len(labels) == 1 and labels[0] and not tags and not bounds, "unknown_name_comparison")
        return dict(desc, family="name", value=labels[0])
    if tags:
        require(len(tags) == 1 and re.fullmatch(r"subtype\.[a-z0-9_]+", tags[0]), "unbound_subtype")
        return dict(desc, family="tag", value=tags[0])
    if bounds:
        require(len(bounds) == 1 and bounds[0] in (99, 1000), "unrecognized_id_filter")
        return dict(desc, family="threshold", threshold=bounds[0])
    if factions:
        require(factions == [4], "unbound_faction")
        return dict(desc, family="faction", value="Soviet", enum=4)
    if "IsGotcha" in methods:
        require([s["args"][1].get("int") for s in math if s["math"] == "LessEqual_IntInt"] == [1]
                and any(s.get("src", {}).get("call") == "Array_RemoveItem" for s in steps), "unsupported_multidraw")
        return dict(desc, family="countermeasure", maximum=2)
    if "IsOrder" in methods:
        require(not desc["opposing"] or "GreaterEqual_IntInt" in ops, "unknown_board_gate")
        return dict(desc, family="order")
    if "IsUnit" in methods:
        hidden = [a for s in math for a in s["args"] if a.get("var") == "hasCovert"]
        require(len(hidden) <= 1, "ambiguous_covert_gate")
        return dict(desc, family="covert" if hidden else "unit")
    raise ValueError("unbound_deck_predicate")


def _host(name, data, db, rows, reference, hints, helpers, manifest, home):
    """A current cost and defense can differ from the old assembly while both live sources agree."""
    row = dict(rows[name], steam_build=db["build"])
    profile = static_evidence.compare_record(row, analysis.read_record(row, manifest), reference)
    card = db["definitions"][name]
    require(profile["reference_pinned"] and profile["differing_fields"] == ["cost", "defense"]
            and not db["unknown"].get(name) and profile["id"] == name and profile["sha256"] == row["sha256"]
            and not profile["custom_name_indices"] and not profile["suppression_trigger_count"]
            and all(digest(profile[k]) == digest(v) for k, v in row["static"].items())
            and all(card[k] == v for k, v in profile["stats"].items())
            and all(profile["stats"][k] == row[k] for k in ("cost", "attack", "defense", "operation_cost"))
            and card["keywords"] == profile["keywords"], "unconfirmed_current_declaration")
    old = reference["live"][name]
    labels = old["usedTriggers"]
    require(len(labels) == len(set(labels)) == profile["trigger_count"] == len(profile["trigger_indices"])
            and set(labels) <= row["entries"].keys(), "unconfirmed_registration")
    pg = analysis.recompile(row, manifest, hints, row["program_sha256"], proofs=data["proofs"], helpers=helpers)
    require(pg["entrypoints"] == row["entries"] and digest(pg) == row["program_sha256"], "changed_source")
    definition, = veteran_trials._definitions({name: profile}, {name: pg}, home)
    data["definitions"][name] = dict(definition, observers=labels)
    data["programs"][name] = pg
    data["staged"][name] = deepcopy(pg)
    data["profiles"][name] = profile
    data["tags"][name] = labels
    data["dormant"][name] = []
    data["overrides"][name] = dict(previous=[old["kredits"], old["defense"]],
                                   current=[row["cost"], row["defense"]], fields=["cost", "defense"],
                                   record=row["sha256"], official_id=card["official_id"])
    del data["failures"][name]


def _roles(rows, db, reference, legacy):
    """Require real, compiled physical witnesses with no untracked draw or creation callbacks."""
    roles = {}
    forbidden = {"OnDrawnFromDeck", "OnCardSpawnedInHand", "OnOtherCardDrawnFromDeck", "OnOtherCardDiscarded",
                 "OnOtherCardBecomingVeteran", "OnAfterDeckChanged", "OnOtherCardCreatedAlterCard"}
    for n, r in sorted(rows.items()):
        p = r.get("static") or {}
        if not (r.get("official_id") and r.get("compiled") and p.get("reference_match") and not db["unknown"].get(n)
                and not p.get("custom_name_indices") and not p.get("suppression_trigger_count")
                and not set(r["entries"]).intersection(forbidden) and n in db["definitions"]
                and db["definitions"][n]["ordinary"] and
                (db["definitions"][n]["category"] == "active" or p["keywords"] == ["Covert"])):
            continue
        if p["trigger_count"]:
            if (r["kind"] == "countermeasure" and reference["live"][n]["usedTriggers"] == ["OnOtherCardAttacks"]
                    and "OnOtherCardAttacks" in r.get("local_events", {})):
                roles.setdefault("countermeasure", n)
            continue
        if legacy.get(n):
            if len(legacy[n]) == 1 and legacy[n][0].startswith("subtype."):
                roles.setdefault(legacy[n][0], n)
        elif "Covert" in p["keywords"]:
            roles.setdefault("covert", n)
        elif not p["keywords"]:
            if r["kind"] == "order" and r["cost"] in (1, 4) and r["faction"] != "Soviet":
                roles.setdefault("order" if r["cost"] == 1 else "expensive", n)
            elif r["kind"] in UNITS and r["cost"] > 0:
                if r["faction"] == "Soviet":
                    roles.setdefault("faction", n)
                elif r["kind"] == "infantry":
                    roles.setdefault("unit", n)
    return roles


def _veteran(data, rows, db, catalog, helpers, manifest, home):
    audit, profiles, _ = veteran_profiles._inspect(list(rows.values()), catalog, manifest, home)
    for n, proof in sorted(audit["results"].items()):
        form = proof["variant"]
        if (not proof["identity"] or proof["legacy_differences"] or proof["variant_trigger_count"]
                or proof["self_event"] or profiles[n]["trigger_count"]
                or any(profiles[x]["custom_name_indices"] or profiles[x]["suppression_trigger_count"] for x in (n, form))
                or not (rows[form].get("is_data_only") or rows[form].get("compiled")) or not rows[n].get("compiled")
                or not set(rows[n]["entries"]) <= {"OnMoveToFrontline"}):
            continue
        staged = common.prepare([n], rows, db, helpers, manifest, home)
        if n in staged["failures"] or staged["programs"][n].get("locals"):
            continue
        for key in ("programs", "profiles", "definitions", "staged", "tags"):
            data[key][n] = staged[key][n]
        if rows[form].get("compiled"):
            raw = dict(rows[form], steam_build=db["build"])
            pg = analysis.recompile(raw, manifest, alignment.load_index(home)[0], raw["program_sha256"],
                                    proofs=data["proofs"], helpers=helpers)
            data["programs"][form] = pg
            data["staged"][form] = deepcopy(pg)
        definition, = veteran_trials._definitions({form: profiles[form]}, data["programs"], home)
        data["definitions"][form] = definition
        data["tags"][form] = []
        data["profiles"][form] = profiles[form]
        data["veterans"][n] = proof
        data["roles"]["veteran"] = n
        return


def prepare(names, rows, db, catalog, helpers, manifest, home):
    reference = static_evidence.load_reference(home)
    hints = alignment.load_index(home)[0]
    labels = tag_table.table(home)
    roles = _roles(rows, db, reference, labels)
    keys = sorted(set(names) | set(roles.values()))
    data = common.prepare(keys, rows, db, helpers, manifest, home)
    data.update(roles=roles, overrides={}, labels={}, slot_counts={}, predicates={})
    for n in names:
        if n in data["failures"]:
            try:
                _host(n, data, db, rows, reference, hints, helpers, manifest, home)
            except ERRORS:
                continue
        try:
            desc = classify(data["programs"][n])
            require(desc["event"] in (PLAY, DESTROY) or desc["event"] in data["tags"][n], "missing_registration")
            require(not data["definitions"][n]["select_target"] and not data["definitions"][n]["wait_for_hand_target"],
                    "needs_other_target")
            if desc["choice"]:
                require(data["definitions"][n]["choice_targets"] == [False, True]
                        and "CanPlayFromHand" in data["programs"][n]["locals"], "unknown_choice_mapping")
            data["predicates"][n] = desc
        except ERRORS as exc:
            data["failures"][n] = str(exc) or "unknown_selector"
    for n in keys:
        if n not in data["definitions"]:
            continue
        try:
            fields = tag_table.read_slots(dict(rows[n], steam_build=db["build"]), manifest)
            require(len(fields) == len(labels.get(n, [])), "unexpected_tag_count")
            data["labels"][n] = labels.get(n, [])
            data["slot_counts"][n] = fields
        except ERRORS:
            continue
    if any(p["event"] == UPGRADE for p in data["predicates"].values()):
        _veteran(data, rows, db, catalog, helpers, manifest, home)
    for n in set(roles.values()):
        if n in data["definitions"] and data["definitions"][n]["stats"]["kind"] == "countermeasure":
            require(reference["live"][n]["type"] == "gotcha", "unconfirmed_countermeasure_type")
            d = data["definitions"][n]
            d["stats"] = dict(d["stats"], kind="gotcha")
    return data


def _plans(name, data):
    desc = data["predicates"][name]
    event, family = desc["event"], desc["family"]
    roles = data["roles"]
    card = data["definitions"][name]
    match family:
        case "name" | "self":
            good = desc.get("value", name)
        case "tag":
            good = roles[desc["value"]]
        case "threshold" | "unit":
            good = roles["unit"]
        case "minimum":
            good = roles["order"]
        case _:
            good = roles[family]
    other = roles["expensive"] if family in ("unit", "covert", "countermeasure", "name", "self") else roles["unit"]
    if family == "threshold":
        other = roles["order"]
    require(good != other and good in data["definitions"] and other in data["definitions"],
            "unavailable_physical_witness")
    if family == "tag":
        require(data["labels"].get(good) == [desc["value"]] and data["labels"].get(other) == [],
                "unconfirmed_tag_slots")
    if family == "name":
        require(good == name, "unsupported_referenced_card")
    if family == "self":
        require(event == DISCARD, "unconfirmed_self_draw")
    source_zone = "hand" if event == PLAY else "deck" if event == DISCARD else "support"
    unit = roles["unit"]
    if event == UPGRADE:
        require("veteran" in roles, "missing_veteran")
    label = "choice" if desc["choice"] else "ordinary"
    cost = card["stats"]["cost"]

    def make(pack):
        entities = []

        def add(k, key, zone, player=1, slot=None):
            if slot is None:
                slot = sum(c["zone"] == zone and c["player"] == player for c in entities) + int(zone == "support")
            entities.append(dict(id=k, name=key, zone=zone, player=player, slot=slot))

        # Both ordinary and high-ID entities have identical definitions. Never select by name alone.
        left, right, cutoff = (73, 61, 64) if family != "threshold" else (
            desc["threshold"]+1, 7012, desc["threshold"])
        first, second = ((right, left) if pack in ("reversed", "insertion") else (left, right))
        if family == "minimum" and pack == "chain":
            first = 7012
        if pack not in ("empty", "miss"):
            add(cutoff, roles["expensive"] if family == "minimum" else other, "deck", slot=0)
            if family == "self":
                add(66, other, "deck", slot=1)
            else:
                add(first, good, "deck", slot=2 if pack == "insertion" else 1)
                add(second, good, "deck", slot=1 if pack == "insertion" else 2)
                add(69, other, "deck", slot=3)
        elif pack == "miss":
            add(cutoff, other, "deck")
        # Include enemy/hand lookalikes. A self-listener in the deck must be the only active copy.
        add(71, other if family == "self" else good, "deck", player=2)
        if event == DISCARD:
            add(22, other, "hand")
            add(42, unit, "support", player=1 if pack == "miss" else 2)
        if event == DESTROY:
            add(42, unit, "support", player=2)
        if event == UPGRADE:
            add(22, roles["veteran"], "support", player=2 if pack == "miss" else 1)
        if desc["opposing"] and pack != "gate":
            add(42, unit, "support", player=2)
            add(43, unit, "support", player=2)
        if pack == "full":
            for j in range(9-int(event in (PLAY, DISCARD))):
                add(120+j, other, "hand")
        elif family != "self":
            add(52, good, "hand")
        # For the self listener the genuinely empty deck cannot also contain the source.
        add(31, name, source_zone if pack != "empty" or family != "self" else "hand")
        require(len({e["id"] for e in entities}) == len(entities)
                and all(e["name"] in data["programs"] for e in entities), "missing_candidate_program")
        return dict(name=name, event=event, enabled=True, pack=pack, mode="deck", entities=entities,
                    ending=2 if event == DISCARD and pack != "miss" else 1, zone=source_zone,
                    choice=0 if desc["choice"] else -1, stimulus=label, slots=cost-int(pack == "short"),
                    amount=0, dealer=0, receiver=0, dealing=None, receiving=None, adjacent=0, opposing=10,
                    warmup=0, witness=good, tag=desc.get("value") if family == "tag" else None)

    for pack in (("normal", "full", "empty", "miss") if family == "self" else
                 ("normal", "reversed", "insertion", "full", "empty", "miss")):
        yield make(pack)
    if event == PLAY and cost > 0:
        yield make("short")
    if desc["opposing"]:
        yield make("gate")
    if family == "minimum":
        yield make("chain")


def plan(names, data):
    result = []
    for n in names:
        if n not in data["predicates"]:
            continue
        try:
            scenes = list(_plans(n, data))
        except ERRORS as exc:
            data["failures"][n] = str(exc) or "unbound_deck_scene"
            continue
        result.extend(dict(scene, owner=owner) for scene in scenes for owner in (1, 2))
    require(len(set(map(digest, result))) == len(result), "duplicate_scene")
    return result
