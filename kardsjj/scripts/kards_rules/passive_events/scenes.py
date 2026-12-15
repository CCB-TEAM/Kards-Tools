"""Build deterministic synthetic opponents and hands for queries only."""
import json
import re

from ..bytecode import require
from ..inventory import FACTIONS
from ..storage import digest


PLAY, HAND, DAMAGE = "CanPlayFromHand", "IsValidHandTarget", "GetPlayFromHandDamage"
FORMALS = {
    PLAY: ([], ["canIt", "reason", "reasonParam1", "reasonParam2", "targetedCard"]),
    HAND: (["targetedCard"], ["isIt", "reason"]),
    DAMAGE: (["targetCard"], ["damage"]),
}
COST = ("getTotalKreditCost", "getAndDecryptKredit")
UNITS = ("infantry", "tank", "fighter", "bomber", "artillery")
NATION = {v: k for k, v in FACTIONS.items()}
RARITY = {"Common": 1, "Uncommon": 2, "Rare": 3, "Unique": 4}


def source(row, program):
    static = row["static"]
    stats = static["stats"]
    definition = program["definition"]
    require(program["asset"] == row["asset"] and row["asset"].endswith("/" + row["id"] + ".uasset")
            and static["id"] == row["id"] and static["sha256"] == row["sha256"]
            and re.fullmatch("[0-9a-f]{64}", row["sha256"])
            and static["steam_build"] == "27198077" and static["has_local_functions"] is True
            and static["reference_pinned"] is True and static["status"] in ("matched", "different"),
            "unchecked_source")
    require(stats["kind"] in (*UNITS, "order") and stats["kind"] == definition["type"]
            and stats["faction"] in NATION and stats["faction"] == definition["faction"]
            and stats["rarity"] in RARITY and type(static["select_target"]) is bool
            and all(type(stats[key]) is int for key in ("cost", "attack", "defense")), "unchecked_definition")
    # The evaluator accepts only the source's owner, faction and unique runtime id.
    # Do not copy legacy effects, trigger lists or keywords into the synthetic state.
    return dict(name=row["id"], kind=stats["kind"], faction=stats["faction"], rarity=stats["rarity"],
                cost=stats["cost"], attack=stats["attack"], defense=stats["defense"],
                select=static["select_target"], keywords=[])


def _variants(query, steps):
    """Change one condition at a time. Extra cost 103 tests raw versus clamped reads."""
    body = json.dumps(steps)
    if "GetDeckByside" in body or "GetCardsInHandBySide" in body and query == PLAY:
        for mine, theirs in ((0, 0), (2, 2), (3, 2), (2, 3), (3, 3)):
            yield dict(kind=None, mine=mine, theirs=theirs)
        return
    if query != HAND:
        yield dict(kind=None)
    if query == DAMAGE:
        if "GetOperationKreditsSpentThisTurn" in body:
            for spent in (1, 2, 7):
                yield dict(kind=None, spent=spent)
        if "GetLeftMostCardInHand" in body:
            yield dict(kind=None, before=True)
        for step in steps:
            if step.get("fn") == "JSON_GetInt":
                for count in (0, 1, 4):
                    yield dict(kind=None, fields={step["args"][1]["str"]: count})
        for enemy in (False, True):
            yield dict(kind="infantry", enemy=enemy)
        return
    for enemy in ((False,) if query == HAND else (False, True)):
        base = dict(kind="infantry", enemy=enemy)
        for kind in UNITS + (("gotcha", "order") if query == HAND else ("location",)):
            yield dict(base, kind=kind)
        if any(fn in body for fn in COST):
            for cost in (0, 1, 3, 4, 5, 6, 7, 8, 12, 103):
                yield dict(base, cost=cost)
        if "getTotalAttack" in body:
            for attack in (1, 3, 4, 7):
                yield dict(base, attack=attack)
        if "getTotalDefense" in body:
            yield dict(base, damage=1)
        if "EnumCompareCardLocation" in body:
            yield dict(base, front=True)
        if '"faction"' in body:
            for country in ("Germany", "Britain", "Japan", "Soviet", "USA"):
                for kind in ("infantry", "fighter"):
                    yield dict(base, kind=kind, faction=country)
                    if "IsDamaged" in body:
                        yield dict(base, kind=kind, faction=country, damage=1)
        if '"rarity"' in body:
            yield dict(base, rarity="Unique")
        if "hasBeenAttackedThisTurn" in body:
            yield dict(base, attacked=True)
            yield dict(base, kind="location", attacked=True)
        if "GetCombatKeywords" in body:
            for words in (["Guard"], ["Alpine", "Guard"], ["Blitz", "Guard"], ["Ambush", "Fury", "Shock"]):
                yield dict(base, keywords=words)
        for step in steps:
            if step.get("fn") == "HasCustomAbility":
                yield dict(base, ability=step["args"][0]["str"])
            if step.get("fn") == "CustomName1HasAttribute":
                yield dict(base, keywords=["Destruction"])
                yield dict(base, keywords=["Destruction"], fields={"customName1": step["args"][0]["str"]})
            if step.get("fn") == "JSON_GetBool":
                for flag in (False, True):
                    for kind in ("infantry", "gotcha"):
                        yield dict(base, kind=kind, fields={step["args"][1]["str"]: flag})
        for predicate, word in (("hasGuard", "Guard"), ("IsVeteran", "Veteran"), ("getHasAlpine", "Alpine"),
                                ("hasCovert", "Covert"), ("hasDeployment", "Deployment")):
            if predicate in body:
                yield dict(base, keywords=[word])
                if word == "Deployment":
                    yield dict(base, keywords=[word], select=True)


def generate(profile, query, steps, profiles):
    name = profile["name"]
    profiles[name] = profile

    def fixture(kind, **opts):
        data = dict(kind=kind, cost=2, attack=2, defense=4, faction="France",
                    rarity="Common", keywords=[], select=False)
        data.update(opts)
        key = "fixture_" + digest(data)[:16]
        profiles[key] = dict(name=key, **data)
        return key

    hq = fixture("location", cost=0, attack=0, defense=20)
    blank = fixture("infantry")
    deck = any(step.get("fn") == "GetDeckByside" for step in steps)
    for owner in (1, 2):
        for variant in _variants(query, steps):
            def add(key, identifier, side, zone, slot, damage=0, attacked=False):
                pieces.append(dict(name=key, id=identifier, owner=side, zone=zone, slot=slot,
                                   damage=damage, attacked=attacked))

            pieces, target = [], None
            add(hq, 1, 1, 5, 0)
            add(hq, 41, 2, 6, 0)
            add(name, 31, owner, 2 + owner, int(variant.get("before", False)))
            if variant.get("before"):
                add(blank, 30, owner, 2 + owner, 0)
            for side, n in ((owner, variant.get("mine", 0)), (3 - owner, variant.get("theirs", 0))):
                for slot in range(n):
                    add(blank, 5 + side * 10 + slot, side, side if deck else 2 + side,
                        slot + int(not deck and side == owner))
            if kind := variant["kind"]:
                other = 3 - owner if variant.get("enemy") else owner
                if kind == "location":
                    target = 1 if other == 1 else 41
                else:
                    target = 51
                    zone = 2 + owner if query == HAND else 7 if variant.get("front") else 4 + other
                    opts = {k: variant[k] for k in ("cost", "attack", "faction", "rarity", "keywords", "select")
                            if k in variant}
                    if kind in ("order", "gotcha"):
                        opts.update(attack=0, defense=0)
                    add(fixture(kind, **opts), target, other, zone, 0 if zone == 7 else 1,
                        variant.get("damage", 0), variant.get("attacked", False))
            edited = next(p for p in pieces if p["id"] == (target or 31))
            edited.update({key: variant[key] for key in ("ability", "fields", "attacked") if key in variant})
            scene = dict(name=name, query=query, owner=owner, target=target, spent=variant.get("spent", 0),
                         prior=query == PLAY and owner == 2, cards=sorted(pieces, key=lambda c: c["id"]))
            yield variant, scene


def snapshot(scene, profiles):
    """Independently check the concrete synthetic fields used by the .NET query."""
    cards = []
    front = 0
    for piece in scene["cards"]:
        row = dict(piece)
        face = profiles[piece["name"]]
        row.update({key: face[key] for key in ("kind", "cost", "attack", "select", "keywords")})
        row.update(defense=face["defense"] - row.pop("damage"), max_defense=face["defense"],
                   faction_id=NATION[face["faction"]], rarity_id=RARITY[face["rarity"]], target=None,
                   variables={"targetOverride": {"id": 31}} if scene["prior"] and row["id"] == 31 else {})
        ability = row.pop("ability", None)
        row["abilities"] = {ability: [31]} if ability else {}
        row["fields"] = {key: dict(type={bool: 4, int: 3, str: 2}[type(value)],
                                   value=str(int(value)) if type(value) is bool else str(value))
                         for key, value in piece.get("fields", {}).items()}
        if row["zone"] == 7:
            front = row["owner"]
        cards.append(row)
    return dict(active=scene["owner"], turn=7, front=front, spent=scene["spent"],
                credits=[12, 12], hq=[20, 20], cards=cards)
