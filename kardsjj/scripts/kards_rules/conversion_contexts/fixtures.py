"""Choose fixtures from graph structure and independently enumerate this board's legal targets."""
from ..bytecode import require
from ..veteran_contexts.verification import _unit


EVENTS = {"order": "OnPlayedFromHand", "target": "OnPlayedFromHand", "deck": "OnPlayedFromHand",
          "end": "OnEndOfTurn", "return": "OnAfterCardMovedToDeckFromHand", "choose": "OnHandTargetSelected",
          "combat": "OnOtherCardDestroyed", "observe": "OnOtherCardPlayedFromHand"}


def plan(prepared):
    cases = []
    for name, dest in prepared["targets"].items():
        program = prepared["programs"][name]
        entries = program["entrypoints"].keys()
        functions = {s.get("fn") for s in program["steps"]}
        predicates = {s.get("fn") for s in program.get("locals", {}).get("CanPlayFromHand", [])}
        if not dest and EVENTS["observe"] in entries:
            mode, zones = "observe", ["owner", "opposing"]
        elif EVENTS["return"] in entries:
            mode, zones = "return", ["0", "2"]
        elif EVENTS["combat"] in entries and "GetRandomCard" in functions:
            mode, zones = "combat", ["owner"]
        elif EVENTS["end"] in entries:
            mode, zones = "end", ["owner", "opposing"]
        elif EVENTS["choose"] in entries and "GetChooseSpawnCards" in program.get("locals", {}):
            mode, zones = "choose", ["0", "1", "2"]
        elif EVENTS["target"] in entries and prepared["profiles"][name]["select_target"]:
            mode, zones = "target", ["ally", "enemy", "ally_front", "enemy_front", "hq"]
            if "IsAirUnit" in predicates:
                zones = ["ally_air_hurt", "enemy_air_hurt", "enemy_air", "hq"]
            if "getAndDecryptKredit" in predicates:
                zones.append("enemy_high")
        elif EVENTS["order"] in entries and "GetAllUnitsOnBoard" in functions:
            mode, zones = "order", ["ally", "enemy", "enemy_front"]
        elif EVENTS["deck"] in entries and "GetDeckByside" in functions:
            mode, zones = "deck", ["3", "10"]
        else:
            prepared["failed"][name] = "unbound_event"
            continue
        if mode in {"observe", "combat", "choose"} and len(prepared["options"]) != 3:
            prepared["failed"][name] = "incomplete_current_hand"
            continue
        for witness in ([dest] if dest else prepared["options"]):
            for zone in zones:
                for side in (1, 2):
                    cases.append(dict(name=name, mode=mode, zone=zone, owner=side, witness=witness,
                                      enabled=True, muted=False))
    return cases


def legal(obs, program, profiles):
    """Read the tested gate's side, cost, faction and injury constraints from its local function."""
    scene, before = obs["scene"], obs["before"]
    steps = program["locals"]["CanPlayFromHand"]
    calls = {s.get("fn") for s in steps if s.get("fn")}
    require({"GetTargetedCard"} <= calls <= {"GetTargetedCard", "GetOppositeSide", "IsUnit", "IsSameSideUnit",
            "getAndDecryptKredit", "EnumCompareFaction", "IsDamaged", "IsAirUnit"}, "unbound_gate")
    owner = scene["owner"]
    required = None
    if "IsSameSideUnit" in calls:
        required = 3-owner if "GetOppositeSide" in calls else owner
    limit = None
    if "getAndDecryptKredit" in calls:
        limit, = [s["src"]["args"][1]["int"] for s in steps if s.get("src", {}).get("math") == "LessEqual_IntInt"]
    if "EnumCompareFaction" in calls:
        require(any(s.get("fn") == "EnumCompareFaction" and s["args"][1] == {"int": 4} for s in steps),
                "unbound_air_faction")
    accepted = []
    for uid in before["battle"]:
        unit = _unit(before, uid)
        if unit["zone"] not in (5, 6, 7):
            continue
        kind = profiles[unit["name"]]["stats"]
        if required and unit["owner"] != required or limit is not None and unit["cost"] > limit:
            continue
        if ("EnumCompareFaction" in calls and kind["faction"] != "Soviet"
                or "IsDamaged" in calls and unit["defense"] >= unit["max_defense"]
                or "IsAirUnit" in calls and kind["kind"] not in ("fighter", "bomber")):
            continue
        accepted.append(uid)
    focus = 41 if owner == 1 else 1
    require(obs["focus"] == (focus if scene["zone"] == "hq" else 43)
            and sorted(obs["legal"]) == sorted(accepted) and obs["offered"] == (obs["focus"] in accepted),
            "target_enumeration_changed")
    return obs["offered"]
