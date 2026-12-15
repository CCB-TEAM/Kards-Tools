"""Small, explicit read and write semantics for isolated deployments and orders."""
from copy import deepcopy

from ..bytecode import require
from ..storage import digest

LEFT = "WasLeftMostCardWhenPlayedFromHand"
RIGHT = "WasRightMostCardWhenPlayedFromHand"
EDGE = {LEFT: LEFT, RIGHT: "WasRightMostWhenPlayedFromHandKey"}
WRITES = {"ChangeAttack", "ChangeDefense", "GiveGuard", "GiveBlitz", "MakeVeteran",
          "GainKreditSlot", "LoseKreditSlot", "MoveUnitFromSupportToFrontLine", "ShowNotification"}


def _board(vm, side=None, zone=None):
    return [i for i in vm.state["battle"] if i not in (1, 41) and vm.units[i]["zone"] in (5, 6, 7)
            and (side is None or vm.units[i]["owner"] == side) and (zone is None or vm.units[i]["zone"] == zone)]


def query(vm, fn, subject, x):
    owner, state = vm.scene["owner"], vm.state
    if fn in ("IsFighter", "IsOrder", "getTotalDefense", "getHasBlitz"):
        require(x == [None] and subject in vm.units, "missing_receiver")
        unit = vm.units[subject]
        if fn == "getTotalDefense":
            return unit["defense"]
        if fn == "getHasBlitz":
            return "Blitz" in unit["words"] or bool(unit["abilities"].get("blitz"))
        return vm.data["definitions"][unit["name"]]["stats"]["kind"] == ("order" if fn == "IsOrder" else "fighter")
    if fn == "Array_Length":
        require(subject is None and len(x) == 1 and isinstance(x[0], list), "unknown_list")
        return len(x[0])
    if fn == "Array_Get":
        require(subject is None and len(x) == 3 and type(x[1]) is int and x[2] is None
                and 0 <= x[1] < len(x[0]), "out_of_bounds")
        return x[0][x[1]]
    if fn in ("GetOppositeSide", "WhichChooseOne", "IsLocatedOnBoard"):
        require(subject is None and x == [None], "unconfirmed_self")
        return {"GetOppositeSide": 3-owner, "WhichChooseOne": vm.scene["choice"],
                "IsLocatedOnBoard": 31 in _board(vm)}[fn]
    require(subject == 31, "unknown_receiver_" + fn)
    if fn in EDGE and x == [31, None]:
        return vm.units[31]["fields"].get(EDGE[fn]) == "1"
    if fn == "GetLocationCardBySide" and x[:2] == [None, None] and len(x) == 3 and x[2] in (1, 2):
        return [1 if x[2] == owner else 41]*2
    if fn == "IsTopDeckNavy" and x == [owner, None]:
        return bool(state["deck"] and state["deck"][0] == vm.scene["navy"])
    if fn == "GetMaxKreditsBySide" and len(x) == 2 and x[0] in (1, 2) and x[1] is None:
        return state["max" if x[0] == owner else "opponent_max"]
    if fn == "GetOperationKreditsSpentThisTurn" and x == [None]:
        return state["spent"]
    if fn == "GetCardsPlayedThisTurn" and x == [None]:
        return state["played"]
    if fn == "GetAllUnitsOnBoard" and digest(x) == digest([False, None]):
        return _board(vm)
    if fn in ("GetCardsOnBoardBySide", "GetCardsInSupportLineBySide"):
        require(x[0] in (1, 2) and digest(x[1:]) == digest([True, False, None]), "unknown_board_flags")
        return _board(vm, x[0], None if fn == "GetCardsOnBoardBySide" else 4+x[0])
    if fn == "DoesSideControlTheFrontline" and x == [3-owner, None]:
        return state["front"] == x[0]
    if fn == "IsLocationFull" and x == [7, None]:
        return len(_board(vm, zone=7)) >= 5
    raise ValueError("unbound_read_" + fn)


def _promote(vm, target):
    key = vm.data["veterans"][vm.scene["name"]]["variant"]
    d = vm.data["definitions"][key]
    require(not target["flag"] and not d["observers"] and not d["innate_abilities"]
            and target["defense"] == target["max_defense"] and set(d["keywords"]) <= set(target["words"])
            and target["heavy_armor"] == d["heavy_armor"] and target["cost"] == d["stats"]["cost"]
            and target["operation"] == d["stats"]["operation_cost"], "unbound_upgrade")
    target.update(flag=True, attack=d["stats"]["attack"], defense=d["stats"]["defense"],
                  max_defense=d["stats"]["defense"], effect_type=d["effect_type"])
    target["fields"]["veteran"] = "1"
    target["words"].append("Veteran")
    template = {**d["stats"], **{k: d[k] for k in ("id", "heavy_armor", "cipher", "effect_type",
                                                   "innate_abilities", "keywords", "target_tax")}}
    vm.trace.append(dict(kind="upgrade", source=31, template=template, variant=key, unit=deepcopy(target)))


def apply(vm, fn, subject, x):
    require(subject == 31, "unexpected_writer")
    state, owner, result = vm.state, vm.scene["owner"], None
    actor = x[0]
    if fn in ("ChangeAttack", "ChangeDefense"):
        uid, source, amount, mode, relative, slot = x
        require(source == 31 and uid in _board(vm, owner) and type(amount) is int
                and mode == 1 and relative is False and slot is None, "unverified_modifier")
        if amount == 0:
            return None
        unit = vm.units[uid]
        stat = "attack" if fn == "ChangeAttack" else "defense"
        unit[stat] += amount
        if stat == "defense":
            unit["max_defense"] += amount
        require(unit["defense"] > 0 and unit["attack"] >= 0, "unresolved_clamp")
    elif fn in ("GiveGuard", "GiveBlitz") and x == [31, 31]:
        unit, word = vm.units[31], fn[4:]
        require(word.lower() not in unit["abilities"] and word not in unit["words"], "duplicate_ability")
        unit["abilities"][word.lower()] = [31]
        if word == "Guard":
            unit["words"].append(word)
    elif fn == "MakeVeteran" and x == [31, None]:
        _promote(vm, vm.units[31])
    elif fn in ("GainKreditSlot", "LoseKreditSlot"):
        gain = fn == "GainKreditSlot"
        require(x == ([31, owner] if gain else [owner]), "unknown_limit_target")
        state["max"] += 1 if gain else -1
        require(state["credits"] <= state["max"] <= 12, "limit_boundary")
        actor = None
    elif fn == "ShowNotification" and len(x) == 2 and x[0] == owner and isinstance(x[1], str):
        return None
    elif fn == "MoveUnitFromSupportToFrontLine":
        require(x[1:] == [31, None] and actor in _board(vm, owner, 4+owner)
                and not _board(vm, zone=7), "unverified_forced_advance")
        state["front"] = owner
        vm.units[actor].update(slot=0, zone=7, has_moved_this_turn=True)
        vm.moves.append(dict(id=actor, pos=vm.pos, reason="AdvanceForce", slot=0, to=7, **{"from": 4+owner}))
        # Observed old return, checked separately from the location change.
        result = False
    else:
        raise ValueError("unbound_write_" + fn)
    vm.changes.append(dict(fn=fn, id=actor, amount=x[2] if fn in ("ChangeAttack", "ChangeDefense") else None))
    return result
