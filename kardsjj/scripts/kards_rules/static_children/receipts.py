"""Narrow audit for direct support-line creation of metadata-restricted units.

Only own-side literal target names, append placement, cost payment, integer
flow control and a count of support-line cards are understood. A receipt with
a follow-up ability, a callback, or a read from a generated card is declined.
"""
from ..bytecode import require
from ..storage import digest
from .evidence import BOARD


SUPPORT = "GetCardsInSupportLineBySide"
SIDE = {"var": "side", "scope": "instance"}
ID = {"var": "cardID", "scope": "instance"}
API = {"var": "cardFunction", "scope": "instance"}


def _local(atom):
    return atom.keys() <= {"var", "scope", "element_type"} and atom.get("scope") == "local" and bool(atom["var"])


def _expression(atom):
    if _local(atom) or (atom.keys() == {"int"} and type(atom["int"]) is int):
        return True
    if atom.get("math") in ("Add_IntInt", "LessEqual_IntInt") and atom.keys() == {"math", "args"}:
        return len(atom["args"]) == 2 and all(_expression(a) for a in atom["args"])
    return (atom.keys() == {"call", "ctx", "args"} and atom["call"] == "Array_Length"
            and atom["ctx"] == {"obj": "/Script/Engine.Default__KismetArrayLibrary"}
            and len(atom["args"]) == 1 and _local(atom["args"][0]))


def _path(program, outcome):
    require(set(program["entrypoints"]) == {"OnPlayedFromHand"} and not program.get("locals"), "child_entry")
    entry = program["entrypoints"]["OnPlayedFromHand"]
    steps = {s["i"]: s for s in program["steps"]}
    executed = [pc for pc in outcome["steps"] if pc >= 0]
    require(len(steps) == len(program["steps"]) and entry == outcome["entry"] == executed[0], "entry_address")
    calls, requests = [], []
    for pc in executed:
        s = steps[pc]
        if s["op"] == "set":
            require(s["dst_scope"] == "local" and _expression(s["src"]), "unscoped_write")
        elif s["op"] in ("popFlowIfNot", "jumpIfNot"):
            require(_expression(s["cond"]), "unscoped_test")
        elif s["op"] == "call":
            fn, args = s["fn"], s["args"]
            require(fn in (BOARD, SUPPORT) and s["recv"] == API and args[0] == SIDE, "unscoped_method")
            calls.append(f"{fn}({outcome['name']}#31)")
            if fn == SUPPORT:
                require(len(args) == 4 and all(set(x) == {"bool"} and type(x["bool"]) is bool for x in args[1:3])
                        and _local(args[3]), "support_access")
                continue
            require(len(args) == 12 and args[1] == {"bool": False} and set(args[2]) == {"name"}
                    and args[3] == ID and _local(args[4]) and _local(args[10])
                    and args[6:10] == [{"int": -1}, {"int": 0}, {"bool": False}, {"bool": False}]
                    and all(set(x) == {"bool"} and type(x["bool"]) is bool for x in (args[5], args[11])),
                    "unsupported_spawn")
            requests.append((pc, args[2]["name"], args[10]["var"], args[5]["bool"], args[11]["bool"]))
        else:
            require(s["op"] in ("jump", "pushFlow", "popFlow", "return"), "unscoped_statement")
    require(calls == outcome["calls"] and requests, "additional_calls")
    return requests


def _units(snapshot):
    units = {u["id"]: u for u in snapshot["units"]}
    require(len(units) == len(snapshot["units"]), "duplicate_unit")
    return units


def _audit(report, outcome, program, allowed):
    caller = report["restricted_callers"][outcome["name"]]
    require(digest(program) == caller["sha256"] and report["seed"] == outcome["seed"],
            "different_caller_or_seed")
    require(all(outcome[k] is True for k in ("ok", "repeatable", "derived", "entryReached", "played",
                                           "canPlay", "payment_matched", "experimental"))
            and not any(outcome[k] for k in ("faults", "warnings", "unimplemented", "unsupportedOps",
                    "unresolvedCalls", "missing", "choicePending", "truncated", "guardCalls", "localRuns",
                    "entrypointRuns", "error")), "unverified_caller")
    requests = _path(program, outcome)
    names = [n for _, n, *_ in requests]
    require(names == outcome["requestedSpawns"] and set(names) <= allowed.keys()
            and all(report["candidates"][n]["scope"] == "restricted" for n in names)
            and all(set(outcome[k]) == set(names) for k in ("verified_static", "staticDependencies", "dependencies")),
            "wrong_child")
    a, b = outcome["before"], outcome["after"]
    before, after = _units(a), _units(b)
    order = caller["kind"] == "order"
    require(a["kredits"] - b["kredits"] == a["cost"] == caller["cost"] and a["hq"] == b["hq"]
            and a["decks"] == b["decks"] and a["hands"][0].count(31) == 1
            and b["hands"] == [[x for x in a["hands"][0] if x != 31], a["hands"][1]]
            and b["discards"] == [a["discards"][0] + ([31] if order else []), a["discards"][1]]
            and all(after.get(k) == v for k, v in before.items()), "unexpected_board_change")
    expected_action = "ZActionPlayOrderCardFromHand" if order else "ZActionPlayCardFromHand"
    require(outcome["events"] == [expected_action] + ["ZActionSpawnCard"] * len(names), "extra_callback")
    prior = {1, 41} | set(before)
    for zone in ("hands", "decks", "discards"):
        prior.update(i for group in a[zone] for i in group)
    slot = max([0] + [u["slot"] for u in before.values() if u["owner"] == 1 and u["location"] == 5]) + 1
    if not order:
        source = after[31]
        require((source["name"], source["location"], source["slot"], source["owner"]) ==
                (outcome["name"], 5, slot, 1), "producer_placement")
        slot += 1
    created = set()
    for call, assignment, unit, frame in zip(requests, outcome["assignments"], outcome["created"],
                                             outcome["evidence"], strict=True):
        pc, name, variable, blitz, flag = call
        key = unit["id"]
        require(type(key) is int and key > 0 and key not in prior | created and unit["name"] == name,
                "child_identity")
        created.add(key)
        require(digest(assignment) == digest(dict(fn=BOARD, index=pc, slot=variable, value=key, source=31,
                duringPlay=True, handled=True, arity=12, param=10, count=1, readback=True)), "creation_output")
        require(digest(frame) == digest(dict(fn=BOARD, spawner=31, spawned=key, flag=flag,
                method=report["flags"][str(flag).lower()], trace=[])), "child_callback")
        fields = report["candidates"][name]["static_fields"]
        stats = fields["stats"]
        words = set(fields["keywords"])
        if blitz:
            words.add("Blitz")
        if fields["heavy_armor"]:
            words.add("HeavyArmor")
        expected = dict(id=key, name=name, owner=1, location=5, slot=slot, attack=stats["attack"],
                        defense=stats["defense"], maxDefense=stats["defense"], kredits=stats["cost"],
                        operation=stats["operation_cost"], pinned=0, armor=fields["heavy_armor"],
                        customAbility=None, keywords=sorted(words))
        require(digest(after[key]) == digest(expected), "child_settlement")
        slot += 1
    require(set(after) == set(before) | created | (set() if order else {31}), "extra_recipient")


def receipt(report, outcome, program):
    """True only for the isolated restricted support-line branch, after derived.run."""
    from . import accepted
    try:
        allowed = accepted(report, restricted=True, methods=[BOARD])
        _audit(report, outcome, program, allowed)
        return True
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        return False
