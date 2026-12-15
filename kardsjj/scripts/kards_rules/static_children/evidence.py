"""Assert the complete creation window. Opaque names are scoped to methods that never query them."""
from collections import defaultdict

from ..bytecode import require
from ..random_trials.audit import roll
from ..storage import digest

FRONT = "SpawnCardInFrontline"
BOARD = "SpawnCardOnBattlefield"
NEXT = "SpawnNextToCard"
MULTI = "SpawnMultipleCardsOnBattlefield"
HAND = "SpawnCardInHandBySide"
DECK = "SpawnCardInDeckBySide"
ENTRIES = (FRONT, BOARD, NEXT, MULTI)
METHODS = (*ENTRIES, HAND, DECK)


def scenarios(name):
    return [dict(name=name, method=fn, side=side, flag=flag, give_blitz=blitz)
            for fn in METHODS for side in (1, 2) for flag in ((False, True) if fn in ENTRIES else (False,))
            for blitz in ((False, True) if fn == BOARD else (False,))]


def per_method(method):
    return 8 if method == BOARD else 4 if method in ENTRIES else 2


def _expect(actual, expected, issue):
    require(digest(actual) == digest(expected), issue)


def declaration(candidate, document):
    fields = candidate["static_fields"]
    expected = dict(fields, triggers=0, exceptions=0, targets=False, scripted=False, custom=0)
    _expect(document["current"], expected, "current_definition")
    _expect(document["original"], dict(expected, custom=int("custom" in candidate["opaque"])), "loaded_definition")


def _unit(fields, card_id, side, zone, slot, *, initial, alpine=False, blitz=False):
    stats = fields["stats"]
    bonus = int(alpine)
    words = list(fields["keywords"])
    if fields["heavy_armor"]:
        words.append("HeavyArmor")
    if blitz and "Blitz" not in words:
        words.append("Blitz")
    return dict(id=card_id, name=fields["id"], side=side, zone=zone, slot=slot, attack=stats["attack"] + bonus,
                defense=stats["defense"] + bonus, max_defense=stats["defense"] + bonus, cost=stats["cost"],
                operation=stats["operation_cost"], range=stats["range"], heavy_armor=fields["heavy_armor"],
                cipher=fields["cipher"], tax=fields["target_tax"], effect_type=fields["effect_type"],
                entered_play_on_turn=-1 if initial or zone < 5 else 7, is_gold=False, is_salvaged=False,
                is_suppressed=False, keywords=sorted(words), abilities=fields["innate_abilities"])


def check(scene, pair, repeat, candidate, seed, flags):
    _expect(pair, repeat, "different_replay")
    _expect(pair["scene"], scene, "wrong_case")
    require(not pair.get("error"), "driver_error")
    row, current = pair["original"], pair["current"]
    _expect({k: v for k, v in row.items() if k != "post"}, {k: v for k, v in current.items() if k != "post"},
            "projection_differs")
    fields = candidate["static_fields"]
    name, fn, side, flag = scene["name"], scene["method"], scene["side"], scene["flag"]
    require(fields["id"] == name and fn in METHODS and type(side) is int and side in (1, 2)
            and type(flag) is bool and (fn in ENTRIES or not flag)
            and type(scene["give_blitz"]) is bool and (fn == BOARD or not scene["give_blitz"]), "invalid_scene")
    require(row["handled"] is True and not row["pending"] and not row["faults"] and not row["diagnostics"]
            and not row["variant_fallbacks"] and not row["programs_executed"] and not row["unimplemented_calls"]
            and not row["unsupported_ops"] and not row["moved"], "runtime_dependency")
    n = 2 if fn == MULTI else 1
    ids = row["ids"]
    require(len(set(ids)) == len(ids) == n and all(type(i) is int and i > 41 for i in ids), "generated_ids")
    require(row["requested"] == [name] * n and row["total"] == 3 + n, "requested_or_total")
    state, cursor = seed & 0xFFFFFFFF, 0
    if fn == DECK:
        state, padding, _ = roll(state, 1, 10)
        for _ in range(padding + 1):
            state, _, _ = roll(state, 0, 1)
        cursor = padding + 2
    require(row["seed"] == state and row["consumed_count"] == cursor
            and row["credits"] == [12, 12] and row["hq"] == [20, 20]
            and row["owner"] == (side if fn == FRONT else 0), "board_delta")
    zone = 7 if fn == FRONT else side + (4 if fn in ENTRIES else 2 if fn == HAND else 0)
    events, evidence, initial, final, actions = [], [], [], [], []
    for i, card_id in enumerate(ids):
        slot = i + 2 if fn in (BOARD, NEXT, MULTI) else 0
        alpine = i == 1 and fn == MULTI and "Alpine" in fields["keywords"]
        initial.append(_unit(fields, card_id, side, zone, 0, initial=True))
        final.append(_unit(fields, card_id, side, zone, slot, initial=False, alpine=alpine, blitz=scene["give_blitz"]))
        events.extend([dict(kind="created", id=card_id, extra=0), dict(kind="modifiers", id=card_id, extra=0)])
        if fn in ENTRIES:
            method = flags[str(flag).lower()]
            events.extend([dict(kind=k, id=card_id, extra=method) for k in ("enter", "others")])
            events.append(dict(kind="location", id=card_id, extra=0))
            evidence.append(dict(fn=fn, flag=flag, spawner=31, spawned=card_id, method=method, trace=None))
        else:
            events.append(dict(kind="hand", id=card_id, extra=0) if fn == HAND else
                          dict(kind="deck", id=None, extra=side))
            evidence.append(dict(fn=fn, spawner=31, count=1, side=side, key=name, ids=ids,
                                 zone="hands" if fn == HAND else "decks"))
        if alpine:
            actions.extend(["ZActionGainAttack", "ZActionGainDefense"])
        actions.append("ZActionNewDeck" if fn == DECK else "ZActionSpawnCard")
    if fn == MULTI:
        evidence.append(dict(fn=fn, multi_summary=True, names=[name, name], offset=0, used=2, remaining=4,
                             side=side, frontline=False, make_veteran=False, bound=True, ids=ids))
    for key, expected in (("initial", initial), ("final", final), ("chronology", events),
                          ("evidence", evidence), ("actions", actions)):
        _expect(row[key], expected, "different_" + key)
    # The hand routine checks an external autoplay tag. A nonempty unresolved
    # name list can never be assumed to lack that tag, even if old KLink does.
    _expect(row["reads"], ["tag:autoplay"] if fn == HAND else [], "unexpected_name_read")
    unknown = sorted({read for read in row["reads"] if read.partition(":")[0] in candidate["opaque"]})
    require(len(row["post"]) == len(current["post"]) == n, "missing_later_probe")
    differs = {key for a, b in zip(row["post"], current["post"]) for key in ("move_attack", "tag")
               if a[key] != b[key]}
    require(not differs or candidate["scope"] == "restricted", "unexplained_later_difference")
    return dict(sha256=digest(pair), unknown=unknown, later=sorted(differs))


def assess(candidates, scenarios_in, runs, seed, flags):
    original, repeat = runs
    _expect(original["pairs"], repeat["pairs"], "changed_declarations")
    outcomes, groups = {}, defaultdict(list)
    for scene, a, b in zip(scenarios_in, original["cases"], repeat["cases"], strict=True):
        groups[scene["name"]].append((scene, a, b))
    require(groups.keys() == candidates.keys(), "生成试验集合有缺失或额外目标")
    for (name, candidate), decl in zip(candidates.items(), original["pairs"], strict=True):
        attempts = groups[name]
        require([scene for scene, _, _ in attempts] == scenarios(name), "两方、入口标记或方法覆盖不完整")
        result = dict(sha256=candidate["sha256"], methods={}, status="unverified", later=[])
        outcomes[name] = result
        try:
            declaration(candidate, decl)
        except (ValueError, KeyError, TypeError):
            result["status"] = "invalid_definition"
            continue
        result["status"] = "compared"
        for method in METHODS:
            group = [row for row in attempts if row[0]["method"] == method]
            try:
                proofs = [check(scene, a, b, candidate, seed, flags) for scene, a, b in group]
                unknowns = sorted(set(k for p in proofs for k in p["unknown"]))
                result["later"] = sorted(set(result["later"]) | {k for p in proofs for k in p["later"]})
                result["methods"][method] = dict(tested=len(group), repeatable=True, available=not unknowns,
                                                 unresolved=unknowns, proof_sha256=digest(proofs))
            except (ValueError, TypeError, IndexError, KeyError) as exc:
                result["methods"][method] = dict(tested=len(group), available=False,
                                                 unresolved=[str(exc) if isinstance(exc, ValueError)
                                                             else "incomplete_evidence"])
    return outcomes
