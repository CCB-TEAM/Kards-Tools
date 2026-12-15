"""Derive scene axes from operand shapes and known pool fields."""
from ..bytecode import require


def markers(pool, name, owner):
    # Include two distinct instances of the same definition. No ranks,
    # hidden identities or card orders are obtained from a live game.
    available = sorted(k for k, r in pool["definitions"].items() if k != name
                       and r["ordinary"] and r["category"] == "active" and r["is_unit"]
                       and not any(w in pool["unknown"].get(k, {}) for w in ("cost", "attack", "defense")))
    require(len(available) >= 8, "no_clean_markers")
    out = []
    for i, side in enumerate((owner, 3 - owner)):
        for loc in (side, side + 2):
            for j, offset in enumerate((0, 1, 0, 2)):
                out.append(dict(id=51 + len(out), name=available[3 * i + offset], owner=side,
                                location=loc, slot=j + int(loc == owner + 2)))
    return out


def cases(key, program, pool, seed):
    steps = program["locals"]["GetChooseSpawnCards"]
    functions = {s.get("fn") for s in steps}
    keyed = [s["args"][1]["str"] for s in steps if s.get("fn") == "JSON_GetBool"]
    require(len(set(keyed)) <= 1, "multiple_query_flags")
    flags = [(None, False), (False, False), (True, False), (True, True)] if keyed else [(None, False)]
    seeds = [seed]
    if "RandomIntFromRangeWithStream" in functions:
        seeds = list(dict.fromkeys([seed, 0, 1, 2, 3, 4]))
    factions = ["Britain"]
    if "GetMainNationForSide" in functions:
        factions.extend(["Japan", "USA", "Germany", "Soviet"])
    live = bool({"GetAllCards", "GetCardsInHandBySide"} & functions)
    for owner in (1, 2):
        for populated in ([False, True] if live else [False]):
            entities = markers(pool, key, owner) if populated else []
            for value, as_text in flags:
                for current in seeds:
                    for faction in factions:
                        case = dict(id=key, owner=owner, seed=current, faction=faction,
                                    other="Japan" if faction != "Japan" else "Britain",
                                    flag=keyed[0] if keyed else None, value=value, markers=entities,
                                    as_text=as_text, probe_attack=False)
                        yield case
                        if "getAndDecryptAttack" in functions:
                            yield dict(case, probe_attack=True)
