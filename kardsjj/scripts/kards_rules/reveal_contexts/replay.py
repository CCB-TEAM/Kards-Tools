"""Replay only measured IR operations, independently of the .NET trace."""
from collections import Counter
import operator

from ..bytecode import require
from ..storage import digest
from .declarations import EMPTY_TEXT, SPAWN
from .state import check, ref


NUMBERS = {
    "Add_IntInt": operator.add, "Subtract_IntInt": operator.sub, "Multiply_IntInt": operator.mul,
    "Divide_IntInt": lambda x, y: int(x / y), "GreaterEqual_IntInt": operator.ge, "Less_IntInt": operator.lt,
    "Greater_IntInt": operator.gt, "LessEqual_IntInt": operator.le, "EqualEqual_ByteByte": operator.eq,
    "EqualEqual_IntInt": operator.eq, "NotEqual_ByteByte": operator.ne,
}
PROPERTIES = {"side": "owner", "name": "name", "cardID": "id", "location": "zone",
              "enterPlayOnTurn": "entered", "cardSeen": "seen"}


class Replay:
    def __init__(self, prepared, scene, seed, mode):
        from .state import State
        self.state = State(prepared["profiles"], scene, seed)
        self.prepared, self.scene, self.mode = prepared, scene, mode
        self.enabled, self.high = mode != "native", mode == "spawn1"
        self.trace, self.calls, self.stores, self.effects, self.requested = [], [], [], [], []
        self.diagnostics, self.missing = Counter(), Counter()
        self.assumptions = set()
        self.programs = 0
        self.events = []

    def program(self, source, entry, named, depth=0):
        model = self.prepared["models"][self.state.cards[source]["name"]]
        code = model["code"]
        local = entry in code.get("locals", {})
        require(depth < 4 and not (local and code.get("local_inputs", {}).get(entry)), "unsupported_local_signature")
        steps = code["locals"][entry] if local else code["steps"]
        start = steps[0]["i"] if local else code["entrypoints"][entry]
        by_pc = {s["i"]: i for i, s in enumerate(steps)}
        require(len(by_pc) == len(steps) and start in by_pc, "ambiguous_address")
        cursor = by_pc[start]
        stack = [steps[0]["to"]] if not local and steps[0]["op"] == "pushFlow" and cursor else []
        frame = Frame(self, source, entry, named, model, depth)
        self.programs += 1
        while len(self.trace) < 4096:
            step = steps[cursor]
            op, pc = step["op"], step["i"]
            self.trace.append(dict(entry=entry, source=source, pc=pc))
            cursor += 1
            if op == "return":
                if local:
                    outputs = [frame.values[k] for k in code["local_outputs"][entry]]
                    require(len(outputs) <= 1, "multiple_local_outputs")
                    if outputs:
                        require(outputs[0] is not None, "local_output_missing")
                        return outputs[0]
                return None
            if op in ("jumpIfNot", "popFlowIfNot"):
                condition = frame.expr(step["cond"])
                require(type(condition) is bool, "unknown_condition")
                if condition:
                    continue
            if op in ("jump", "jumpIfNot"):
                cursor = by_pc[step["to"]]
            elif op in ("popFlow", "popFlowIfNot"):
                cursor = by_pc[stack.pop()]
            elif op == "pushFlow":
                stack.append(step["to"])
            elif op == "set":
                value = frame.expr(step["src"])
                if step["dst_scope"] == "instance":
                    require(step["dst"] not in PROPERTIES, "protected_instance_field")
                    frame.card["variables"][step["dst"]] = value
                else:
                    require(step["dst_scope"] == "local", "unknown_destination")
                    frame.values[step["dst"]] = value
            elif op in ("call", "math"):
                frame.call(step)
            else:
                raise ValueError("unsupported_step:" + op)
        raise ValueError("unbounded_event")

    def verify(self, row):
        require(not row["faults"] and not row["unsupported_ops"] and not row["variant_fallbacks"]
                and not row["pending"] and not row["scripted"], "unsupported_execution")
        for key, expected in (("trace", self.trace), ("calls", self.calls), ("stores", self.stores),
                              ("events", self.events), ("effects", self.effects), ("requested", self.requested),
                              ("diagnostics", self.diagnostics), ("unimplemented_calls", self.missing),
                              ("programs_executed", self.programs), ("after", self.state.data)):
            check(row[key], expected, "mismatch:" + key)
        require(row["steps_executed"] >= len(self.trace), "truncated_trace")
        return digest(row)


class Frame:
    def __init__(self, model, source, entry, named, declaration, depth):
        self.m = model
        self.uid, self.entry, self.named, self.depth = source, entry, named, depth
        self.card = model.state.cards[source]
        self.decl = declaration
        self.values = {}

    def expr(self, item):
        if "var" in item:
            name = item["var"]
            if item["scope"] == "local":
                if name.startswith("K2Node_Event_"):
                    return self.named[name.removeprefix("K2Node_Event_")]
                if name in self.values:
                    return self.values[name]
                if name in self.decl["integers"].get(self.entry, ()):
                    return None
                # Optional text and implicit (native) spawn output. These are
                # accepted only as empty arguments in the strict spawn check.
                if name in ("Temp_text_Variable", "CallFunc_SpawnCardonBattlefield_spawnedCardID"):
                    return None
                raise ValueError("missing_local:" + name)
            require(item["scope"] == "instance", "unknown_scope")
            c = self.m.state.get(self.expr(item["ctx"])) if "ctx" in item else self.card
            if name == "cardFunction":
                return ref(c["id"])
            if name == "isSuppressed":
                return "Suppressed" in c["words"]
            if name in PROPERTIES:
                return c[PROPERTIES[name]]
            return c["variables"][name]
        if item == {"self": True}:
            return ref(self.uid)
        if "math" in item:
            return self.math(item["math"], [self.expr(a) for a in item["args"]])
        if item.get("call") == "Array_Length" and item.get("ctx") == {"obj": "/Script/Engine.Default__KismetArrayLibrary"}:
            return self.math(item["call"], [self.expr(a) for a in item["args"]])
        for typ in ("bool", "int", "str", "name"):
            if set(item) == {typ}:
                return item[typ]
        raise ValueError("unknown_expression")

    def math(self, fn, args):
        if fn == EMPTY_TEXT:
            check(args, [""], "nonempty_display")
            require(self.decl["literals"], "unbound_literal")
            if self.m.enabled:
                return ""
            self.m.missing["math:" + fn] += 1
            self.m.diagnostics["math:" + fn] += 1
            return None
        if fn == "Array_Length" and len(args) == 1 and isinstance(args[0], list):
            return len(args[0])
        if fn == "IsValid" and len(args) == 1:
            return self.m.state.get(args[0]) is not None
        a, b = args
        if fn == "BooleanAND":
            require(type(a) is type(b) is bool, "untyped_condition")
            return a and b
        if fn == "EqualEqual_NameName":
            require(type(a) is type(b) is str, "untyped_label")
            return a == b
        if fn == "Add_IntInt" and a is None and b == 1:
            # A declared local integer, before the first increment. This is
            # KLink coercion only. A null returned without a write is refused.
            self.m.assumptions.add("local_counter_zero_coercion")
            a = 0
        require(type(a) is type(b) is int, "untyped_integer")
        if fn in ("EnumCompareSide", "EnumCompareCardLocation"):
            return int(a != b)
        require(fn in NUMBERS and (fn != "Divide_IntInt" or b != 0), "unbound_math:" + fn)
        return NUMBERS[fn](a, b)

    def call(self, step):
        fn, pc = step["fn"], step["i"]
        declared = step["outs"]
        if fn == SPAWN and self.m.enabled and not declared:
            output = step["args"][10]
            require(output["scope"] == "local", "spawn_output_unbound")
            declared = [dict(param=10, slot=output["var"])]
        slots = {item["param"] for item in declared}
        args = [self.expr(a) for i, a in enumerate(step["args"]) if i not in slots]
        if step["op"] == "math":
            result = self.math(fn, args)
        else:
            receiver = step.get("recv")
            if fn == "Array_Get":
                require(receiver == {"obj": "/Script/Engine.Default__KismetArrayLibrary"}, "wrong_array_receiver")
                receiver = None
            elif receiver is not None:
                require(receiver == dict(var="cardFunction", scope="instance"), "unknown_receiver")
                receiver = self.uid
            if fn in self.decl["code"].get("locals", ()):
                require(receiver is None and not args, "unbound_local")
                result = self.m.program(self.uid, fn, self.named, self.depth+1)
                self.m.diagnostics["<local-ran:" + fn + ">"] += 1
            else:
                result = self.m.invoke(self, fn, args, pc)
            same_order = True
            if fn == "GetCardsOnBoardBySide":
                side = args[0]
                board = [self.m.state.get(o) for o in self.m.state.board(side)]
                client = sorted(board, key=lambda c: (c["id"] != 51, c["slot"], c["id"]))
                same_order = client == board
                if not same_order:
                    require("GetRandomCard" not in self.m.prepared["tested"][self.m.scene["name"]]["scope"]["functions"],
                            "alternate_random_order")
            self.m.calls.append(dict(entry=self.entry, source=self.uid, receiver=receiver, pc=pc,
                fn=fn, handled=True, same_order=same_order, inputs=args, result=result,
                seed=self.m.state.data["seed"], cursor=self.m.state.data["cursor"]))
        if result is None:
            require(not slots or fn in ("ChangeAttack", "ChangeDefense", "DamageCard", "JSON_SetBool",
                                        "AddNumberToText", "ShuffleDeckBySide"), "unassigned_output")
            return
        if not declared and fn == SPAWN and not self.m.enabled:
            require(isinstance(result, dict), "unknown_spawn_result")
            return
        if not declared:
            require(fn in ("ChangeOperationCost",), "missing_output_operand")
            return
        out = result if len(slots) > 1 else [result]
        for item, value in zip(declared, out, strict=True):
            slot = item["slot"]
            require(step["args"][item["param"]]["var"] == slot, "output_binding")
            self.values[slot] = value
            self.m.stores.append(dict(entry=self.entry, pc=pc, slot=slot, value=value))
