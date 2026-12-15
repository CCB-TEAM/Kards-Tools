"""Typed controls and direct-entry observations. This module never plays a card."""
from itertools import product

from .. import novel_candidates as novel, result_slots
from ..bytecode import require
from . import evidence, validation


def controls(entry, program, static):
    """Derive the experiment from the declaration and operands, never the title."""
    normal = [None, None]
    moved = entry["name"] == "OnMoveToFrontline"
    require(moved or entry["name"] == "OnPlayedFromHand", "unsupported_trigger")
    expected = ["__input_0" if moved else "K2Node_Event_targetCard", "__input_1"]
    require(entry["inputs"] == expected and not (moved and entry["used_inputs"]), "unexpected_trigger_inputs")
    family = validation.family(entry)
    if family == "damage_branch":
        calls = [r["args"] for r in program["steps"] if r.get("fn") == "DamageCard"]
        require(entry["used_inputs"] == [0, 1] and entry["external_inputs"] == [1]
                and [x[0] for x in calls] == [dict(var=k, scope="local") for k in expected], "target_order")
        amounts = [x[1]["int"] for x in calls]
        require(all(type(v) is int and 0 < v <= 20 for v in amounts), "invalid_amount")
        for health in product(*[(n + 1, n) for n in amounts]):
            for mode in ("both", "baseline"):
                yield mode, [42, 43], list(health), 0, 0
    elif family == "valid_object":
        require(entry["used_inputs"] == [0] and not entry["external_inputs"], "unsupported_object")
        for target in (42, None):
            yield "both", [target, None], [4], 0, 0
    else:
        require(not entry["used_inputs"], "unknown_trigger_input")
        if family in ("choice", "choice_counter"):
            require(static["choice_targets"] == [False, False], "unknown_choice_count")
            for i in range(2):
                yield "both", normal, [], i, 0
        elif family == "position_arithmetic":
            for slot in range(2):
                yield "both", normal, [], 0, slot
        elif family == "bounded_counter":
            yield "both", normal, [], 0, 0
        else:
            raise ValueError("unknown_family")


def _verify_trace(graph, scene, row, repeat):
    require("error" not in row, row.get("error", "missing_result"))
    require(novel._digest(row) == novel._digest(repeat), "not_repeatable")
    require(not any(row[k] for k in ("unresolved_jumps", "step_limit_hits", "faulted_programs",
                                     "unsupported_instructions", "unsupported_ops", "unimplemented_calls")),
            "engine_unsupported")
    pcs = row["pcs"]
    require(len(pcs) + len(row["nested"]) == row["steps_executed"], "step_count")
    if graph.prefix:
        require(pcs[:2] == [graph.prefix[0]["bo"], -1], "graph_prologue")
        pcs = pcs[2:]
    path = graph.trace(pcs)
    conditions = row["conditions"]
    require([v["pc"] for v in conditions] == [pc for pc, _ in path], "condition_order")
    if scene["mode"] == "baseline":
        # Native null currently takes the false edge, but null is not a Boolean.
        require(conditions and all(v["value"] is None for v in conditions)
                and not any(taken for _, taken in path) and len(row["warnings"]) == len(path)
                and all("DamageCard" in w and "null" in w for w in row["warnings"]), "baseline_changed")
    else:
        require(not row["warnings"] and all(v["value"] is taken for v, (_, taken) in zip(conditions, path)),
                "non_boolean_branch")
    return pcs, path


def _read(node, values, board):
    if "var" in node:
        name = node["var"]
        if node["scope"] == "local":
            return values[name]
        require(node["scope"] == "instance", "unknown_scope")
        target = _read(node["ctx"], values, board)["card"] if "ctx" in node else 31
        return board[target][{"cardID": "id", "side": "owner", "locationNumber": "slot"}[name]]
    if "math" in node:
        args = [_read(v, values, board) for v in node["args"]]
        if node["math"] == "IsValid":
            require(len(args) == 1 and (args[0] is None or args[0]["card"] in board), "invalid_object")
            return args[0] is not None
        require(len(args) == 2 and all(type(x) is int for x in args), "bad_numeric_arguments")
        a, b = args
        return {"Add_IntInt": a + b, "LessEqual_IntInt": a <= b, "NotEqual_ByteByte": a != b}[node["math"]]
    if node == {"self": True}:
        return {"card": 31}
    require(len(node) == 1 and set(node) <= {"int", "bool", "name", "str"}, "unknown_operand")
    return next(iter(node.values()))


def _observed(row, scene, program, entry, pcs):
    """Independently recompute only the operands and effects used by these controls."""
    table = {s["bo"]: s for s in program["steps"]}
    board, after = ({v["id"]: v for v in row[phase]["units"]} for phase in ("before", "after"))
    require(board[31]["name"] == scene["alias"] and board[31]["owner"] == 1
            and all(board[k]["slot"] == scene["hq_slot"] for k in (1, 41)), "wrong_fixture")
    require([board[42 + j]["defense"] for j in range(len(scene["health"]))] == scene["health"], "wrong_health")
    moved = entry["name"] == "OnMoveToFrontline"
    inputs = [False, 0] if moved else [None if k is None else {"card": k} for k in scene["targets"]]
    values = dict(zip(entry["inputs"], inputs, strict=True))
    baseline = scene["mode"] == "baseline"
    health, zones = {k: v["defense"] for k, v in board.items()}, {k: v["zone"] for k, v in board.items()}
    effects, branches, created, gaps, nested = [], [], {}, set(), []
    unsafe, positions = set(), []
    moves = {x["id"]: x for x in row["moves"]}
    require(len(moves) == len(row["moves"]), "duplicate_spawn")

    def read(node):
        return _read(node, values, board)

    def damage(target, amount):
        require(target in (1, 41, 42, 43) and type(amount) is int and 0 < amount <= health[target],
                "unsupported_damage")
        health[target] -= amount
        if not health[target]:
            require(target > 41, "terminal_damage")
            zones[target] = 8
        return not health[target]

    for pc in pcs:
        step = table[pc]
        if "cond" in step:
            branches.append(dict(pc=pc, value=read(step["cond"])))
        if step["op"] == "set":
            values[step["dst"]] = read(step["src"])
        elif step["op"] == "setArray":
            values[step["dst"]] = [read(v) for v in step["values"]]
        if step["op"] != "call":
            continue
        name, args = step["fn"], step["args"]
        outs = [v["slot"] for v in step["outs"]]
        results = []
        if name == evidence.LOCATION:
            k = {1: 1, 2: 41}[read(args[2])]
            results = [dict(card=k), k]
        elif name == evidence.OTHER:
            results = [2]
        elif name == evidence.CHOOSE:
            results = [scene["choice"]]
        elif name == evidence.DAMAGE:
            require(read(args[0])["card"] in board, "invalid_local_input")
            literal = novel.evaluate_constant(dict(program, steps=[], entrypoints={}), name)
            results = [literal["damage"]]
            nested.extend(x["bo"] for x in program["locals"][name])
        elif name == evidence.MULTIPLE:
            targets, amount, source = map(read, args[:3])
            require(source == 31 and len(set(targets)) == len(targets), "invalid_multi_target")
            require(not any(damage(k, amount) for k in targets), "multiple_destroyed_not_evaluated")
            results = [[]]
        elif name == "DamageCard":
            k, amount = read(args[0])["card"], read(args[1])
            require(read(args[2]) == 31 and all(read(a) is False for a in args[3:6]), "damage_mode")
            before = health[k]
            destroyed = damage(k, amount)
            if not baseline:
                effects.append(dict(fn=name, target=k, on_board=True, before=before,
                                    after=health[k], destroyed=destroyed))
            results = [None if baseline else destroyed]
        elif name in (result_slots.BOARD, result_slots.HAND):
            owner = read(args[0])
            uid = 1001 + len(created)
            if name == result_slots.BOARD:
                front, key, source = map(read, args[1:4])
                slot, flag = read(args[6]), read(args[11])
                require(type(flag) is bool and type(front) is bool and source == 31, "spawn_arguments")
                zone = 7 if front else {1: 5, 2: 6}[owner]
                move = moves.pop(uid)
                require(move["argument"] == slot, "changed_slot_argument")
                if slot >= 0:
                    prior = [k for k, obj in board.items() if obj["zone"] == zone and obj["owner"] == owner
                             and obj["slot"] == slot]
                    require(move["requested"] == slot and prior == move["occupants"], "unknown_position_request")
                    positions.append(dict(owner=owner, requested=slot, occupied_by=prior, after_move=move["after_move"],
                                          final=after[uid]["slot"]))
                effects.append(dict(fn=name, flag=flag, spawner=source, spawned=uid,
                                    method=6 if flag else 3, trace=[]))
                results = [uid]
            else:
                key, source = map(read, args[1:3])
                require(source == 31 and owner == 1, "hand_arguments")
                effects.append(dict(fn=name, spawner=source, count=1, side=owner, key=key, ids=[uid], zone="hands"))
                zone = 3
                # The unchanged helper returns an object where the declaration
                # requests a number. Keep its raw shape and prohibit any read.
                gaps.add("unused_object_for_numeric_id")
                unsafe.update(outs)
                results = [dict(card=uid)]
            created[uid] = dict(id=uid, owner=owner, name=key, zone=zone, abilities={})
        elif name == "CustomAbilityAdd":
            label, uid, source = map(read, args[:3])
            require(source == 31 and all(read(v) is False for v in args[3:6]), "ability_mode")
            created[uid]["abilities"][label] = [source]
            # Only the recorded grant is under test, not the legacy flag.
            unsafe.update(outs)
            gaps.add("unused_ability_return")
            results = [row["values"][k] for k in outs]
        elif name == "MoveUnitFromBoardToOwnersHand":
            require([read(a) for a in args] == [dict(card=31), 31] and zones[31] == 7, "move_arguments")
            zones[31] = 3
        else:
            raise ValueError("unsupported_call:" + name)
        values.update(zip(outs, results, strict=True))

    # Every output under a type or meaning caveat must be dead in the
    # entire reachable program, including branches omitted by this run.
    for step in program["steps"]:
        excluded = {x["param"] for x in step.get("outs", [])}
        reads = [x for i, x in enumerate(step.get("args", [])) if i not in excluded]
        reads.extend(step.get(k, {}) for k in ("src", "cond", "values", "recv"))
        require(not any(_uses(reads, key) for key in unsafe), "uncertain_return_consumed")
    require(novel._digest(branches) == novel._digest(row["conditions"]), "predicate_mismatch")
    require(not moves, "unexplained_move")
    require(novel._digest(effects) == novel._digest(row["evidence"]), "effect_mismatch")
    require(row["nested"] == nested and row["programs_executed"] == 1 + int(bool(nested))
            and row["engine_gaps"] == ({"<local-ran:" + evidence.DAMAGE + ">": 1} if nested else {}),
            "unexplained_nested_call")
    require(all(novel._digest(row["values"][k]) == novel._digest(v) for k, v in values.items()),
            "slot_mismatch")
    require(set(after) == set(board) | set(created)
            and all(all(after[k][f] == v for f, v in expected.items()) for k, expected in created.items()),
            "unexpected_object")
    require(all((after[k]["defense"], after[k]["zone"]) == (health[k], zones[k]) for k in board)
            and row["after"]["hq"] == [health[1], health[41]], "board_mismatch")
    if any(p["requested"] != p["final"] for p in positions):
        gaps.add("requested_position_differs_from_final")
    return dict(mode=scene["mode"], targets=scene["targets"], choice=scene["choice"], health=scene["health"],
                hq_slot=scene["hq_slot"], conditions=branches, hq_after=row["after"]["hq"], positions=positions,
                targets_after=[health[i + 42] for i in range(len(scene["health"]))],
                created=list(created.values()), source_zone=zones[31], local_steps=len(nested),
                caveats=sorted(gaps), trace_sha256=novel._digest(row))


def _uses(node, key):
    if isinstance(node, dict):
        return node.get("var") == key or any(_uses(x, key) for x in node.values())
    return isinstance(node, list) and any(_uses(x, key) for x in node)


def assess(entry, program, graph, observations):
    tests, baselines, covered = [], [], set()
    for scene, row, repeat in observations:
        pcs, path = _verify_trace(graph, scene, row, repeat)
        observation = _observed(row, scene, program, entry, pcs)
        if scene["mode"] == "baseline":
            baselines.append(observation)
        else:
            covered.update(path)
            tests.append(observation)
    require(tests, "no_observations")
    if baselines:
        require(len(tests) == len(baselines) and all(
            x["health"] == y["health"] and x["targets_after"] == y["targets_after"] and not y["created"]
            for x, y in zip(tests, baselines)), "incomparable_controls")
    missing = set(product(entry["branches"], (True, False))) - covered
    return dict(status="observed", repeatable=True, direct_entry_only=True, whole_card=False,
                dependency_effects_verified=False, play_legality_verified=False, default_value_verified=False,
                static_only=entry["destinations"], tests=tests, legacy_controls=baselines,
                tested_edges=len(covered), missing_edges=[dict(pc=pc, value=v) for pc, v in sorted(missing)],
                caveats=sorted({v for t in tests for v in t["caveats"]}))
