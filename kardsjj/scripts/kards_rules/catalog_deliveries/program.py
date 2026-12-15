"""Follow the actual entry, callback loop and outputs of small development orders."""
from ..bytecode import require
from ..choice_sources.evaluator import ARRAY, LIBRARY, TAG
from ..selection_contexts import receipts as book
from ..selection_contexts.queries import equal, flags
from .fixtures import PLAY, ANSWER, SELECT, CHOOSE, CUSTOM


def ref(card):
    return dict(name=card["name"], id=card["id"], bound=True)


class Frame:
    def __init__(self, pg, scene, meta, state, labels):
        self.pg, self.scene, self.meta, self.state = pg, scene, meta, state
        self.owner, self.labels = scene["owner"], labels
        self.flag = meta["flag"]
        self.writes, self.events, self.addresses = [], [], []
        self.variables, self.hq = {}, [{}, {}]
        self.offset = 0
        self.positions = {s["i"]: i for i, s in enumerate(pg["steps"])}
        self.flags = {s["dst"] for s in pg["steps"] if s.get("dst_scope") == "instance"
                      and s.get("src") == {"bool": True}}
        require(len(self.positions) == len(pg["steps"]), "duplicate_pc")

    def event(self, name, values, output=None):
        self.events.append(dict(method=name, source=31, args=values, output=output))

    def call(self, step, query, receiver, args):
        fn = step["fn"]
        side, tag = self.owner, self.flag
        source = self.state["cards"][2]
        if fn == SELECT:
            equal(args, [31, False, False], "unbound_selection")
            if query is not None:
                self.offset += query["steps"]
                if any(s.get("fn") == "JSON_GetBool" for s in self.pg["locals"][CHOOSE]):
                    self.event("JSON_GetBool", [dict(card=31), tag, None, None])
            return [0]
        if fn == "IsSideActive":
            equal(args, [side], "wrong_player")
            return [self.state["active"] == side]
        if fn == "GetCardsOnBoardBySide":
            equal(args, [side, True, False], "wrong_board")
            return [[ref(row["card"]) for row in self.state["cards"] if row["location"] == side+4
                     and row["card"]["id"] not in (1, 41)]]
        if fn == "Array_Get":
            cards, pos = args
            require(type(pos) is int and 0 <= pos < len(cards), "bad_board_index")
            return [cards[pos]]
        if fn == "getHasGameplayTag":
            equal(args, [self.meta["board"]], "wrong_board_tag")
            return [receiver["name"] in self.labels[args[0]]]
        if fn == "GetLocationCardBySide":
            equal(args, [side], "wrong_hq_owner")
            target = self.state["cards"][side-1]["card"]
            return [ref(target), target["id"]]
        if fn == CUSTOM:
            hq = self.state["cards"][side-1]["card"]
            require(args[0] and type(args[0]) is str, "unknown_ability")
            equal(args, [args[0], hq["id"], 31, False, False, False], "unbound_hq_tag")
            self.hq[side-1] = {args[0]: [31]}
            hq["custom_ability"] = args[0]
            # This wrapper always returns false even after the giver was added.
            self.event(fn, args+[None], False)
            return [False]
        if fn == "JSON_GetBool":
            equal(args, [dict(card=31), tag], "wrong_flag")
            self.event(fn, args+[None, None])
            return [bool(source["flags"])]*2
        if fn == "JSON_SetBool":
            equal(args, [dict(card=31), tag, True], "wrong_write")
            require(not source["flags"], "repeated_response")
            source["flags"] = flags(tag)
            self.event(fn, args+[None])
            return [None]
        if fn == "PersistCustomFields":
            equal(args, [31, False], "wrong_save")
        elif fn == "AddToTriggerQueue":
            equal(args, [dict(card=31)], "wrong_requeue")
            require(not self.state["queue"] and source["flags"], "unexpected_replay")
            self.state["queue"] = [31]
        else:
            raise ValueError("unknown_delivery_function")
        self.event(fn, args)
        return []

    def expr(self, arg):
        if arg == {"self": True}:
            return dict(card=31)
        if len(arg) == 1 and set(arg) <= {"int", "str", "bool"}:
            return next(iter(arg.values()))
        if "var" in arg and not set(arg) - {"var", "scope", "element_type"}:
            var = arg["var"]
            if arg["scope"] == "local":
                return self.local[var]
            if arg["scope"] == "instance":
                if var in self.flags:
                    return self.variables.get(var, False)
                return {"side": self.owner, "cardID": 31}[var]
        if set(arg) == {"struct", "array"} and arg["struct"] == TAG:
            item, = arg["array"]
            return item["name"]
        if arg.get("call") == "Array_Length" and arg.get("ctx") == ARRAY:
            item, = arg["args"]
            return len(self.expr(item))
        if set(arg) == {"math", "args"}:
            fn = arg["math"]
            args = [self.expr(a) for a in arg["args"]]
            if fn == "Not_PreBool" and len(args) == 1 and type(args[0]) is bool:
                return not args[0]
            if fn == "BooleanAND" and len(args) == 2 and all(type(a) is bool for a in args):
                return all(args)
            if len(args) == 2 and all(type(a) is int for a in args):
                if fn == "Add_IntInt":
                    return args[0] + args[1]
                if fn == "Less_IntInt":
                    return args[0] < args[1]
        raise ValueError("unsupported_delivery_expression")

    def dispatch(self, step, query):
        fn = step["fn"]
        recv = step.get("recv")
        if fn == "getHasGameplayTag":
            target = self.expr(recv)
        else:
            expected = ARRAY if fn == "Array_Get" else None if fn == "IsSideActive" else LIBRARY
            equal(recv, expected, "unbound_delivery_receiver")
            target = {"id": 31} if recv == LIBRARY else {}
        pins = step["outs"]
        bound = {p["param"] for p in pins}
        require(len(bound) == len(pins), "overlapping_outputs")
        inputs = [self.expr(a) for i, a in enumerate(step["args"]) if i not in bound]
        values = self.call(step, query, target, inputs)
        for pin, value in zip(pins, values, strict=True):
            arg = step["args"][pin["param"]]
            require(arg["var"] == pin["slot"] and arg["scope"] == "local", "wrong_delivery_slot")
            if fn == "JSON_SetBool":
                continue
            self.local[arg["var"]] = value
            self.writes.append(dict(source=31, pc=step["i"], slot=arg["var"], target=target.get("id"),
                                    fn=fn, same=True, handled=True, value=value))

    def at(self, pc, fn):
        self.offset += 1
        self.addresses.append(dict(pos=self.offset, source=31, pc=pc, fn=fn))

    def run(self, entry, query=None):
        self.local = {}
        steps, stack = self.pg["steps"], []
        pos = self.positions[self.pg["entrypoints"][entry]]
        if steps[0]["op"] == "pushFlow":
            stack.append(steps[0]["to"])
            self.at(-1000000, "<dispatch pushFlow>")
        self.at(-999999 if stack else -1000000, "<dispatch jump>")
        for _ in range(3*len(steps)):
            s = steps[pos]
            pos += 1
            self.at(s["i"], s.get("fn"))
            op = s["op"]
            if op == "return":
                return
            if op == "call":
                require((entry == PLAY and s["fn"] in (SELECT, "GetLocationCardBySide", CUSTOM)) or
                        (entry == ANSWER and s["fn"] not in (SELECT, CUSTOM)), "wrong_delivery_entry")
                self.dispatch(s, query)
            elif op == "pushFlow":
                stack.append(s["to"])
            elif op == "set":
                value = self.expr(s["src"])
                if s["dst_scope"] == "local":
                    self.local[s["dst"]] = value
                else:
                    require(s["dst_scope"] == "instance" and s["dst"] in self.flags and value is True,
                            "unexplained_instance_write")
                    self.variables[s["dst"]] = value
            elif op in ("jump", "jumpIfNot", "popFlow", "popFlowIfNot"):
                cond = self.expr(s["cond"]) if "cond" in s else False
                require(type(cond) is bool, "bad_delivery_guard")
                if not cond:
                    pos = self.positions[stack.pop() if op.startswith("pop") else s["to"]]
            else:
                raise ValueError("unknown_delivery_opcode")
        raise ValueError("unbounded_response_loop")
