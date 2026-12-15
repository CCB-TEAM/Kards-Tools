"""Select synthetic positions from current predicate inputs without looking at card titles."""
from .. import passive_events as queries
from ..bytecode import require
from ..event_contexts.probe import _conditions, FACTIONS
from ..scenes import targets, validate
from ..storage import digest


UNITS = ("infantry", "tank", "fighter", "bomber", "artillery")
KEYWORDS = ("Guard", "Ambush", "Fury", "Shock", "Blitz", "Alpine", "Bond", "Veteran", "Covert")
PREFIX = "fixture_predicate_"


def _card(definitions, marks, kind="infantry", faction="France", *, attack=2, defense=4, cost=2, rarity="Common",
          keywords=(), attacked=False, damage=0, tag=None):
    require(kind in (*UNITS, "order") and faction in FACTIONS and faction and set(keywords) <= set(KEYWORDS),
            "unsupported_predicate_subject")
    require(type(cost) is int and 0 <= cost <= 12 and type(attack) is int and 0 <= attack <= 12 and
            type(damage) is int and 0 <= damage < defense <= 12 and rarity in queries.scenes.RARITY,
            "out_of_range_fixture")
    unit = kind != "order"
    fields = dict(type=kind, faction=faction, kredits=cost, attack=attack if unit else 0, defense=defense if unit else 0,
                  rarity=rarity, operationcost=1 if unit else 0, usedTriggers=[], suppressionExceptionTriggers=[],
                  waitForHandTarget=False, selectTargetOnPlayedFromHand=False, chooseOneOptionCount=0,
                  chooseOneSelectTargets=[], heavyArmor=0, cipher=0, targetTax=0)
    flags = dict(tag=tag, keywords=sorted(keywords), attacked=attacked, damage=damage)
    name = PREFIX + digest([fields, flags])[:16]
    definitions[name] = dict(name=name, **fields)
    marks[name] = dict(name=name, **flags)
    return name


def _case(label, definitions, markers, *, left=(), right=(), hand=(), deck=(), front=0,
          preferred=None, loss=0, predicate=None, expected=None, slot=0):
    scene = dict(left=list(left), right=list(right), hand=list(hand), deck=list(deck),
                 front=front, hqLoss=loss, injured=False, sourceSlot=slot)
    scene["targets"] = targets(scene)
    if preferred is not None:
        scene["targets"].remove(preferred)
        scene["targets"].insert(0, preferred)
    validate(scene, definitions)
    used = set(left) | set(right) | set(deck) | set(hand)
    require(used <= markers.keys() and all(definitions[n]["type"] in UNITS for n in (*left, *right)), "fixture_kind")
    return dict(label=label, scene=scene, markers=[markers[k] for k in sorted(used)], preferred=preferred,
                expected=expected, predicate=predicate)


def target_cases(row, program, evidence, definitions):
    """Reconstruct the actual successful and opposing query positions. No result is forced."""
    q = queries.PLAY
    if not evidence or not evidence.get("query_verified") or evidence.get("program_sha256") != digest(program):
        return []
    require(evidence.get("scope") == "synthetic_local_query" and evidence.get("static_sha256") == row["sha256"]
            and evidence["status"] == "conditional" and evidence["replay_equal"], "unverified_predicate")
    steps = queries.shape(program, q)
    if not any(t.get("fn") == "GetTargetedCard" for t in steps) or not row["static"].get("select_target"):
        return []
    face = queries.source(row, program)
    profiles, result = {}, []
    for variant, state in queries.generate(face, q, steps, profiles):
        if (state["owner"] != 1 or state.get("prior") or not state["target"] or variant.get("cost", 2) > 12
                or not set(variant.get("keywords", ())) <= set(KEYWORDS)
                or not variant.keys() <= {"kind", "faction", "rarity", "enemy", "front", "cost", "keywords",
                                          "damage", "attack", "attacked"}):
            continue
        predicted = queries.predict(state, profiles, steps)
        positive = predicted["result"]["can"]
        if positive and predicted["returns"][0]["outputs"]["targetedCard"] != {"id": state["target"]}:
            continue
        enemy = bool(variant.get("enemy"))
        left, right, markers = [], [], {}
        if variant["kind"] == "location":
            if variant.get("attacked"):
                continue
            target = 41 if enemy else 1
        else:
            target = 42 if enemy else 2
            values = {k: v for k, v in variant.items() if k not in ("enemy", "front")}
            (right if enemy else left).append(_card(definitions, markers, **values))
        result.append(_case("query-" + str(len(result)), definitions, markers, left=left, right=right,
                            front=(2 if enemy else 1) if variant.get("front") else 0, preferred=target,
                            expected=bool(positive), predicate=variant))
    return result


def mixed_cases(row, program, definitions, profiles):
    """Probe cards, zones, costs and gameplay tags drawn from the program's conditions."""
    calls, tags, factions = _conditions(program, "OnPlayedFromHand")
    if not calls or calls.intersection({"Forecast", "GetAllStaticCards", "GetAllActiveStaticCards", "WhichChooseOne"}):
        return []
    kind = row["kind"]
    nation = row["faction"]
    if nation not in FACTIONS[1:]:
        return []
    result, marks = [], {}
    def unit(*args, **kw):
        return _card(definitions, marks, *args, **kw)
    def mixed(label, card, other, *, first=True, enemy=False):
        board = [card] if definitions[card]["type"] in UNITS else []
        result.append(_case(label, definitions, marks, left=board + [other], right=[other] + board,
                            front=2 if enemy else 1, hand=[card, other, card], deck=[card, other, card, card],
                            loss=5 if enemy else 0, slot=0 if first else 3))
    peer = unit("tank", nation, cost=5, attack=4, defense=6, damage=1)
    if calls.intersection({"GetAllCards", "GetDeckByside", "GetCardsInHandBySide", "GetAllUnitsOnBoard",
                           "GetCardsOnBoardBySide", "GetCardsInSupportLineBySide", "IsLocatedInDeck",
                           "GetRandomCard", "EnumCompareFaction", "IsOrder", "IsAirUnit", "IsTank", "IsInfantry",
                           "GetAdjacentCards", "GetCardsInFrontlineBySide", "GetAllCardsOnBoard"}):
        for f in dict.fromkeys([nation, *factions]):
            for i, profile in enumerate((("infantry", 1, 1), ("fighter", 3, 4), ("bomber", 8, 6),
                                         ("order", 1, 0), ("order", 6, 0), ("artillery", 2, 3))):
                t, cost, attack = profile
                candidate = unit(t, f, cost=cost, attack=attack)
                mixed(f"zone-{f}-{i}", candidate, peer, first=i % 2 == 0, enemy=i % 3 == 1)
    for tag in tags:
        for i, (t, f) in enumerate(profiles.get(tag, ())[:4]):
            if f in FACTIONS[1:] and t in (*UNITS, "order"):
                mixed(f"tag-{tag}-{i}", unit(t, f, tag=tag), peer, first=not i, enemy=bool(i % 2))
    for fn, word in (("IsVeteran", "Veteran"), ("HasBond", "Bond"), ("getHasAlpine", "Alpine"),
                     ("GetCombatKeywords", "Guard"), ("getHasSmokescreen", "Covert")):
        if fn in calls:
            mixed("keyword-" + word, unit("infantry", nation, keywords=[word]), peer)
    return result
