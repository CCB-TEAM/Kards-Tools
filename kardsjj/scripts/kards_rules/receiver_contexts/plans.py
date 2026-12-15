"""Admit only independently paired instructions and define their counterexamples."""
from collections import Counter

from ..bytecode import require
from ..storage import digest
from ..receiver_evidence.sites import ABILITY, ACTIVE, LOCATION, OPPOSITE, TARGET, _consumer, _plain, _prefix

PLAY = "OnPlayedFromHand"
DESTROY = "OnOtherCardDestroyed"
GUARD = "CanPlayFromHand"
COMPARE = "EqualEqual_ByteByte"


def _one(items, text):
    items = list(items)
    require(len(items) == 1, text)
    return items[0]


def _single(block, fn):
    return _one((s for s in block if s.get("fn") == fn), "missing_or_ambiguous_" + fn)


def _at(block, pc):
    return _one((s for s in block if s["i"] == pc), "ambiguous_address")


def _profile(row, p, site, ref, build):
    s = row["static"]
    name = row["id"]
    require(row.get("compiled") is True and row.get("official_status") == row.get("status") == "matched"
            and s["id"] == name == site["id"] and s["sha256"] == row["sha256"]
            and s["steam_build"] == build == row.get("steam_build", build)
            and row["program_sha256"] == site["program_sha256"] == digest(p), "unbound_program")
    stat, d = s["stats"], p["definition"]
    require(s["reference_pinned"] and s["keyword_match"] and not s["innate_abilities"]
            and not any(s[k] for k in ("target_tax", "heavy_armor", "effect_type", "cipher", "choice_targets",
                                        "wait_for_hand_target", "suppression_trigger_count", "custom_name_indices"))
            and not any(d[k] for k in ("hasGuard", "heavyArmor", "targetTax", "cipher", "waitForHandTarget",
                                        "chooseOneOptionCount", "chooseOneSelectTargets", "innateAbilities"))
            and s["select_target"] is d["selectTargetOnPlayedFromHand"]
            and all(d[k] == stat[field] for k, field in zip(
                ("kredits", "type", "attack", "defense", "range", "operationcost", "faction"),
                ("cost", "kind", "attack", "defense", "range", "operation_cost", "faction")))
            and type(stat["cost"]) is int and 0 < stat["cost"] <= 12 and stat["faction"] == "Japan",
            "unmeasured_profile")
    # Old registration *names* are inferred. Only exercise the matching branch.
    triggers = ref["live"][name]["usedTriggers"]
    require(ref["pinned"] and len(triggers) == len(set(triggers)) == s["trigger_count"]
            and not ref["live"][name]["suppressionExceptionTriggers"], "unbound_triggers")
    return dict(name=name, kind=stat["kind"], faction=stat["faction"], rarity=stat["rarity"],
                cost=stat["cost"], operation=stat["operation_cost"], range=stat["range"],
                attack=stat["attack"], defense=stat["defense"], select=s["select_target"],
                keywords=s["keywords"], triggers=triggers, entry=site["entry"], pc=site["pc"])


def _validate_site(p, site):
    require(site.get("status") == "receiver_conflict" and site["method"] == OPPOSITE
            and site["receiver"] == "local" and site["opcode"] == 0x1C and site["span"] == 19
            and site["reference"] < 0 and site["argument"] is None, "unbound_call")
    require([(x["owner"], x["other"], x["observed_side"], x["receiver_side"])
             for x in site["conflicts"]] == [(1, 2, 2, 1), (2, 1, 1, 2)], "unpaired_sides")
    consumer = site["consumer"]
    local = consumer == COMPARE
    block = p["locals"][GUARD] if local else p["steps"]
    entry = GUARD if local else DESTROY
    require(consumer in (COMPARE, LOCATION, ACTIVE) and site["entry"] == entry
            and site["entry_pc"] == (block[0]["i"] if local else p["entrypoints"][entry])
            and site["function"] == (entry if local else "graph")
            and site["origin"] == ("initial:GetTargetedCard#2" if local else "event_0"),
            "unrecognized_consumer")
    query = _at(block, site["pc"])
    reader = _at(block, site["consumer_pc"])
    receiver = (_single(block, TARGET)["args"][2] if local
                else dict(var="K2Node_Event_cardDestroyed", scope="local"))
    require(query["op"] == "call" and query["fn"] == OPPOSITE and query["recv"] == receiver
            and receiver["scope"] == "local" and set(receiver) == {"var", "scope"}
            and len(query["args"]) == 1 and query["outs"] == [{"param": 0, "slot": query["args"][0]["var"]}]
            and block.index(reader) == block.index(query) + 1, "wrong_receiver_or_slot")
    prefix = _prefix(block, block.index(query), consumer)
    require(reader == _consumer(block, query, site["origin"]) and reader.get("fn", COMPARE) == consumer
            and site.get("guard") == (prefix[0]["fn"] if prefix else None)
            and site["shape"] == digest([_plain(s) for s in [*prefix, query, reader]]), "shape_changed")
    if not local:
        check = _single([s for s in block if s.get("recv") == receiver], ABILITY)
        require(check["recv"] == receiver and check["args"][:2] ==
                [{"str": "destruction"}, dict(var="cardID", scope="instance")], "unbound_marker")
    return receiver["var"]


def plan(row, p, sites, ref, build):
    site = _one(sites, "multiple_affected_entries")
    profile = _profile(row, p, site, ref, build)
    profile["receiver"] = _validate_site(p, site)
    block = p["steps"]
    methods = Counter(s["fn"] for s in block if s.get("fn"))
    consumer = site["consumer"]
    damage = None
    if consumer == ACTIVE:
        require(not profile["select"] and profile["kind"] == "infantry"
                and profile["keywords"] == ["Destruction"] and DESTROY in profile["triggers"]
                and "OnDestroyed" in p["entrypoints"] and methods["IsLocationFull"] == 1
                and methods["GetAllActiveStaticCards"] == 1 and not methods["DamageCard"],
                "unbound_active_branch")
        implicit = _at(block, p["entrypoints"]["OnDestroyed"])
        require(implicit["fn"] == OPPOSITE and not implicit.get("recv"), "implicit_control_changed")
    else:
        require(profile["kind"] == "order" and not profile["keywords"] and PLAY in p["entrypoints"],
                "unsupported_order")
        action = _single(block, "DamageCard")
        args = action["args"]
        require(len(args) == 7 and args[3:6] == [{"bool": False}] * 3 and
                action["outs"] == [{"param": 6, "slot": args[6]["var"]}], "unsupported_damage")
        if consumer == LOCATION:
            require(site.get("guard") == ABILITY and not profile["select"] and DESTROY in profile["triggers"]
                    and methods["GetAllCards"] + methods["GetAllUnitsOnBoard"] == 1
                    and methods["GainKreditSlot"] == methods["LoseKreditSlot"] <= 1
                    and args[0] == _single(block, LOCATION)["args"][0]
                    and args[2] == dict(var="cardID", scope="instance",
                                        ctx=dict(var=profile["receiver"], scope="local"))
                    and _single(block, "CustomAbilityAdd")["args"][0] == {"str": "destruction"},
                    "unbound_destruction")
            damage = args[1]["int"]
        else:
            getter = _single(block, "GetPlayFromHandDamage")
            local = p["locals"]["GetPlayFromHandDamage"]
            require(profile["select"] and not profile["triggers"] and getter["i"] == p["entrypoints"][PLAY]
                    and getter["args"] == args[:2] and args[2] == dict(var="cardID", scope="instance")
                    and [x["op"] for x in local] == ["set", "return", "return"]
                    and local[0]["dst"] == "damage" and local[0]["dst_scope"] == "local", "unbound_play_damage")
            damage = local[0]["src"]["int"]
        require(type(damage) is int and 0 < damage < 4, "requires_lethal_scene")
    return dict(site=site, profile=profile, damage=damage, slots=bool(methods["GainKreditSlot"]),
                all_zones=bool(methods["GetAllCards"]), program=p)


def number(owner, index):
    return (owner - 1) * 40 + index


def scenes(plan):
    """The same cases with both controller orientations; no game session or hand-crafted deck."""
    profile = plan["profile"]
    for owner in (1, 2):
        other = 3 - owner
        mine, theirs = number(owner, 2), number(other, 2)

        def case(label, subject, *, play=False, destroy=False, transfer=False, active=owner,
                 full=False, grant=False, poor=False):
            return dict(name=profile["name"], case=label, owner=owner, subject=subject, active=active,
                        play=play, destroy=destroy, transfer=transfer, full=full, grant=grant, poor=poor)

        if profile["select"]:
            for label, subject in (("opposing_unit", theirs), ("opposing_hq", theirs - 1), ("own_unit", mine),
                                   ("own_hq", mine - 1), ("no_target", 0), ("opposing_hand", theirs + 1)):
                yield case(label, subject, play=True)
            yield case("insufficient", theirs, play=True, poor=True)
        elif plan["damage"]:
            yield case("play_only", 0, play=True)
            yield case("no_prior_play", mine, destroy=True)
            yield case("unlinked", theirs, play=True, destroy=True)
            yield case("linked", mine, play=True, destroy=True)
            yield case("control_change", mine, play=True, destroy=True, transfer=True)
            yield case("other_active", mine, play=True, destroy=True, transfer=True, active=other)
        else:
            yield case("implicit", 31, destroy=True)
            for label, subject in (("own", mine), ("opposing", theirs)):
                for turn in (owner, other):
                    yield case(label + "_unlinked", subject, destroy=True, active=turn)
                    yield case(label + "_full", subject, destroy=True, grant=True, full=True, active=turn)
