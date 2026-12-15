"""Small independent evaluator for the source and reached child guards.

Selection is replayed separately against the complete catalog. Unsupported
expressions, dispatchers, outputs and child actions invalidate the sample.
"""
from copy import deepcopy

from ..bytecode import require
from ..selection_contexts import receipts as book
from ..selection_contexts.queries import equal
from .fixtures import PLAY, END, ANSWER, START, SELECT, SPAWN, LIBRARY


def _check_call(step):
    function = step["fn"]
    equal(step.get("recv"), None if function == "IsSideActive" else LIBRARY, "unbound_receiving_object")
    args = step["args"]
    slot, = step["outs"]
    equal(slot, dict(param=len(args)-1, slot=slot["slot"]), "wrong_output_slot")
    equal(args[-1], dict(var=slot["slot"], scope="local"), "wrong_return_binding")
    return slot["slot"]


def _ref(card):
    return dict(id=card["id"], name=card["name"], exact=True)


class Chain:
    def __init__(self, data, scene, state, arrays, events):
        self.programs, self.observers = data["programs"], data["subscriptions"]
        self.field = data["facts"][scene["id"]]["field"]
        self.state, self.scene, self.arrays = state, scene, arrays
        self.owner = scene["owner"]
        self.values = {}
        self.windows, self.triggers, self.turns = [], [], []
        self.addresses, self.pins, self.lookups, self.events = [], [], [], events
        self.creations, self.deliveries, self.draws = [], [], []

    def snapshot(self):
        state = self.state
        return dict(state=deepcopy(state), source=deepcopy(self.values), options=self.arrays, weather=False,
                    entered={str(k): 7 if k == 31 else -1 for k in book.by_id(state)},
                    deck=[[r["card"]["id"] for r in state["cards"] if r["location"] == side] for side in (1, 2)],
                    seen=[], auto=[], stop=False, hq=[20, 20])

    def _spawn(self, name):
        turn, hand = self.state["turn"], self.owner+2
        selected = self.values[self.field]["id"]
        actual = book.by_id(self.state)[selected]
        require(actual["location"] == 8 and actual["card"]["name"] == name and self.state["active"] == self.owner,
                "missing_selected_instance")
        slot = book._slot(self.state, self.owner)
        card = dict(actual["card"], id=turn*1000+1, zone=book.ZONES[hand], slot=slot)
        require(card["id"] not in book.by_id(self.state), "reused_spawn_id")
        self.creations.append(deepcopy(card))
        dest = hand if slot < 9 else 8
        result = book.row(card, dest)
        book.assign(result, dest, slot)
        self.state["cards"].append(result)
        self.deliveries.append(dict(turn=turn, selected=selected, created=card["id"], name=name, slot=slot,
                                    zone=dest, cost=card["cost"], received=(dest == hand)))
        return _ref(card)

    def _call(self, entry, function, args, actor):
        if (entry, function) == (PLAY, SELECT):
            equal(args, [31, False, True], "invalid_deferred_request")
            return 0
        if (entry, function) == (ANSWER, "GetCardFromID"):
            equal(args, [actor], "invalid_choice_argument")
            return _ref(book.by_id(self.state)[actor]["card"])
        if (entry, function) == (START, "IsSideActive"):
            equal(args, [self.owner], "wrong_start_side")
            return self.state["active"] == self.owner
        if (entry, function) == (START, SPAWN):
            equal(args, [self.owner, self.values[self.field]["name"], 31, False, False, False, "", None, 0],
                  "wrong_spawn_arguments")
            result = self._spawn(args[1])
            self.events.append(dict(method=function, source=31, args=args+[None], output=dict(card=result["id"])))
            return result
        if (entry, function) == (END, "GetTurnNumber") and not args:
            return self.state["turn"]
        raise ValueError("unsupported_turn_call")

    def execute(self, source, entry, actor=None):
        turn = self.state["turn"]
        card = book.by_id(self.state)[source]["card"]
        program = self.programs[card["name"]]
        steps = program["steps"]
        index = {s["i"]: k for k, s in enumerate(steps)}
        require(len(index) == len(steps), "ambiguous_turn_pc")
        position = index[program["entrypoints"][entry]]
        local = {}
        if entry == ANSWER:
            local["K2Node_Event_handTargetCardID"] = actor
        if entry == START:
            local["Temp_text_Variable"] = None
        if entry == END:
            local["K2Node_Event_turnnumber"] = turn

        def emit(pc):
            self.addresses.append(dict(turn=turn, source=source, pc=pc))

        def expr(arg):
            if arg == {"none": True}:
                return None
            if len(arg) == 1 and set(arg) <= {"bool", "int", "str"}:
                return next(iter(arg.values()))
            if set(arg) == {"math", "args"}:
                fn = arg["math"]
                values = [expr(k) for k in arg["args"]]
                if fn == "IsValid" and len(values) == 1:
                    return values[0] is not None
                if fn == "BooleanAND" and len(values) == 2 and all(type(x) is bool for x in values):
                    return all(values)
                if fn == "EqualEqual_IntInt" and len(values) == 2 and all(type(x) is int for x in values):
                    return values[0] == values[1]
            if arg == dict(var="name", scope="instance", ctx=dict(var=self.field, scope="instance")):
                return self.values[self.field]["name"]
            if set(arg) == {"scope", "var"}:
                key = arg["var"]
                if arg["scope"] == "local":
                    return local[key]
                if arg["scope"] == "instance":
                    if source == 31:
                        return {"cardID": 31, "side": self.owner, self.field: self.values.get(self.field)}[key]
                    if entry == END and key == "enterPlayOnTurn":
                        # Never played a chosen/generated child in this fixture.
                        return -1
            raise ValueError("unverified_turn_expression")

        emit(-1000000)
        exit_pc = None
        if steps[0]["op"] == "pushFlow":
            exit_pc = steps[0]["to"]
            require(steps[index[exit_pc]]["op"] == "return", "unknown_dispatch_return")
            emit(-999999)
        if entry == END:
            # The legacy end trigger tests a custom name twice. The selected
            # card must have no custom-name slots, established in prepare().
            self.lookups.extend([dict(id=source, key="customName1")]*2)
        for _ in range(len(steps)):
            step = steps[position]
            emit(step["i"])
            op = step["op"]
            position += 1
            if op == "return":
                return
            if op == "call":
                slot = _check_call(step)
                result = self._call(entry, step["fn"], [expr(x) for x in step["args"][:-1]], actor)
                local[slot] = result
                self.pins.append(dict(source=source, turn=turn, fn=step["fn"], pc=step["i"], slot=slot,
                                      handled=True, same=True, value=result))
            elif op == "set":
                value = expr(step["src"])
                if step["dst_scope"] == "local":
                    local[step["dst"]] = value
                else:
                    require(source == 31 and step["dst_scope"] == "instance" and step["dst"] == self.field,
                            "unrecognized_turn_write")
                    self.values[self.field] = value
                    book.by_id(self.state)[31]["references"] = {} if value is None else {self.field: value["id"]}
            elif op == "jump":
                position = index[step["to"]]
            elif op in ("jumpIfNot", "popFlowIfNot"):
                guard = expr(step["cond"])
                require(type(guard) is bool and (entry != END or guard is False), "unverified_child_effect")
                if not guard:
                    position = index[exit_pc if op == "popFlowIfNot" else step["to"]]
            else:
                raise ValueError("unsupported_turn_opcode")
        raise ValueError("nonterminating_turn_program")

    def window(self, source, name, args, actor=None, muted=False):
        trace = dict(name=name, source=source, actor=actor, side=self.owner, muted=muted,
                     start=len(self.addresses), first=len(self.pins), args=args, before=self.snapshot())
        self.triggers.append(dict(name=name, source=source, target=actor, selected=args[0] if args else None,
                                  instigator=args[1] if len(args) > 1 else None))
        if not muted:
            self.execute(source, name, actor)
        self.windows.append(dict(trace, end=len(self.addresses), last=len(self.pins), after=self.snapshot()))

    def resolve(self, chosen):
        state, variant = self.state, self.scene["variant"]
        for _ in self.scene["picks"]:
            self.execute(31, PLAY)
        for i, item in enumerate(chosen):
            number = 7001+i
            require(item["card"]["id"] == number, "wrong_template_id")
            state["cards"].append(deepcopy(item))
            self.creations.append(deepcopy(item["card"]))
            pending = len(chosen)-i-1
            state.update(queued=pending, pending=bool(pending))
            self.window(31, ANSWER, [number, 31], number, variant == "skip_all" or
                        (variant == "skip_last" and not pending))
        self.turns.append(self.snapshot())
        for turn in range(8, 12):
            for row in state["cards"]:
                card = row["card"]
                if END in self.observers.get(card["name"], ()):
                    self.window(card["id"], END, [turn-1])
            side = 3-state["active"]
            state.update(turn=turn, active=side)
            state["left" if side == 1 else "right"] = 12
            item = next(r for r in state["cards"] if r["location"] == side)
            slot = book._slot(state, side)
            if slot < 9:
                book.assign(item, side+2, slot)
            else:
                book.assign(item, 8, item["card"]["slot"])
            self.draws.append(dict(turn=turn, id=item["card"]["id"], slot=item["card"]["slot"], zone=item["location"]))
            self.window(31, START, [], muted=variant == "skip_turn" and turn == 9)
            self.turns.append(self.snapshot())
