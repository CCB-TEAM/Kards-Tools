"""Re-evaluate argument values and branch order, then reconcile with the kernel."""
from collections import deque

from ..bytecode import require
from ..entry_conditions.scenes import _read
from ..storage import digest
from .scenes import choices


BOARD, HAND = "SpawnCardOnBattlefield", "SpawnCardInHandBySide"
SELECT = "selectCardToDraw"
TYPES = {
    "WhichChooseOne": {0: "Int32"}, "GetOppositeSide": {0: "Int32"},
    "GetLocationCardBySide": {0: "CardInstance", 1: "Int32"},
    "DamageCard": {6: "Boolean"}, "DrawCardsFromDeckBySide": {5: "List`1"},
    "MoveUnitFromBoardToOwnersHand": {}, BOARD: {10: "Int32"}, HAND: {9: "Int32"}, SELECT: {3: "Int32"},
}


def _expect_args(actual, expected):
    require(digest(actual) == digest(expected), "unsupported_call_arguments")


def _external(effect, fn, args, pool, picked):
    side, scene = effect.owner, effect.scene
    if fn in ("WhichChooseOne", "GetOppositeSide"):
        _expect_args(args, [None])
        return scene["choice"] if fn == "WhichChooseOne" else 3-side
    if fn == "GetLocationCardBySide":
        _expect_args(args, [None, None, args[2]])
        require(args[2] in (1, 2), "unknown_headquarters")
        uid = 1 if args[2] == side else 41
        return [{"card": uid}, uid]
    if fn == "DamageCard":
        _expect_args(args, [{"card": 1}, args[1], 31, False, False, False, None])
        effect.damage(args[0]["card"], args[1])
        return False
    if fn == "DrawCardsFromDeckBySide":
        _expect_args(args, [31, side, args[2], False, False, None, args[6]])
        require(type(args[6]) is float and 0 <= args[6] < 10, "unbound_delay")
        return effect.draw(side, args[2])
    if fn == "MoveUnitFromBoardToOwnersHand":
        _expect_args(args, [{"card": 31}, 31])
        require(effect.board[31]["zone"] == 7, "off_frontline")
        effect.returned.append(dict(id=31, to=effect.to_hand(31, seen=True)))
        return None
    if fn == BOARD:
        _expect_args(args, [args[0], args[1], args[2], 31, None, args[5], args[6], 0, False, False, None, True])
        require(type(args[1]) is type(args[5]) is bool and type(args[6]) is int, "spawn_flags")
        return effect.create(args[2], args[0], front=args[1], position=args[6], blitz=args[5])
    if fn == HAND:
        _expect_args(args, [side, args[1], 31, True, False, False, "", None, 0, None])
        return effect.create(args[1], side, hand=True, seen=True)
    if fn == SELECT:
        _expect_args(args, [31, False, False, None])
        require(len(pool) > scene["pick"] >= 0 and not picked, "unexpected_choice")
        selected = pool[scene["pick"]]
        offered = [dict(card_id=0, name=n, total_kredit_cost=effect.definitions[n]["stats"]["cost"]) for n in pool]
        picked.append(dict(id=31, items=offered, picked=selected, index=scene["pick"]))
        effect.create(selected, side, hand=True)
        return 0
    raise ValueError("unhandled_call")


def _wire(value):
    return value["card"] if isinstance(value, dict) else value


def _type(value):
    if value is None:
        return None
    return {int: "Int32", float: "Double", bool: "Boolean", str: "String", dict: "CardInstance"}[type(value)]


def _call(step, env, effect, ledger, writes, pool, picked):
    fn = step["fn"]
    require(fn in TYPES and [o["param"] for o in step["outs"]] == list(TYPES[fn]), "unexpected_output_slots")
    args = []
    for i, node in enumerate(step["args"]):
        if i in TYPES[fn]:
            require(node["scope"] == "local" and node["var"] in {v["slot"] for v in step["outs"]}, "nonlocal_output")
            value = None
        elif (fn, i) in ((BOARD, 4), (HAND, 7)) and node.get("scope") == "local" and node["var"] not in env:
            value = None  # Preserved as unknown. No claim about the optional text parameter.
        elif set(node) == {"float"}:
            value = node["float"]
        else:
            value = _read(node, env, effect.board)
        args.append(value)
    record = ledger.popleft()
    require(record["source"] == 31 and fn == record["fn"] and record["types"] == [_type(a) for a in args]
            and digest(record["values"]) == digest([_wire(x) for x in args]), "evaluated_arguments")
    result = _external(effect, fn, args, pool, picked)
    multi = len(step["outs"]) > 1
    require(digest(record["result"]) == digest([_wire(v) for v in result] if multi else _wire(result)),
            "call_result")
    for index, out in enumerate(step["outs"]):
        write, pos, dst = writes.popleft(), out["param"], out["slot"]
        value = result[index] if multi else result
        require(step["args"][pos]["var"] == dst == write["slot"] and write["param"] == pos
                and write["source"] == 31 and write["pc"] == step["i"] and write["fn"] == fn
                and write["raw_type"] == write["stored_type"] == TYPES[fn][pos]
                and digest(write["result"]) == digest(write["value"]) == digest(_wire(value)), "output_readback")
        env[dst] = value


def run(program, effect, raw):
    event = effect.scene["event"]
    pool = choices(program)
    table = {s["i"]: s for s in program["steps"]}
    next_pc = dict(zip(table, list(table)[1:]))
    pc = program["entrypoints"][event]
    stack, path, decisions, picked, env = [], [], [], [], {}
    ledger, writes = deque(raw["ledger"]), deque(raw["outputs"])
    first = program["steps"][0]
    if first["op"] == "pushFlow" and first["i"] != pc:
        stack.append(first["to"])
    for _ in range(256):
        step = table[pc]
        path.append(pc)
        op = step["op"]
        if op == "return":
            break
        if op == "call":
            _call(step, env, effect, ledger, writes, pool, picked)
            if step["fn"] == SELECT:
                path.extend(s["i"] for s in program["locals"]["GetChooseSpawnCards"])
        elif op == "set":
            require(step["dst_scope"] == "local", "persistent_assignment")
            env[step["dst"]] = _read(step["src"], env, effect.board)
        elif op == "pushFlow":
            stack.append(step["to"])
        elif op in ("popFlow", "jump", "popFlowIfNot", "jumpIfNot"):
            take = True
            if op.endswith("IfNot"):
                condition = _read(step["cond"], env, effect.board)
                require(type(condition) is bool, "not_boolean")
                decisions.append([pc, condition])
                take = not condition
            if take:
                pc = stack.pop() if op.startswith("pop") else step["to"]
                continue
        else:
            raise ValueError("unhandled_step")
        pc = next_pc[pc]
    else:
        raise ValueError("execution_limit")
    actual = [s for s in raw["trace"] if s["kind"] == "step"]
    require(not ledger and not writes and [s["pc"] for s in actual] == path and
            all(s["source"] == 31 for s in actual) and raw["choices"] == picked
            and bool(pool) == bool(picked) and not stack, "instruction_trace")
    expected = (["GetChooseSpawnCards"] if picked else []) + [event]
    require([v["body"] for v in raw["output_frames"]] == expected and raw["programs_executed"] == len(expected)
            and all(v["name"] == effect.scene["name"] and v["source"] == 31 for v in raw["output_frames"]),
            "unexpected_callback")
    return dict(path=path, branches=decisions, selected=[p["picked"] for p in picked],
                calls=[a["fn"] for a in raw["ledger"]], outputs=len(raw["outputs"]))
