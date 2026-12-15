"""Predict one paid entry without consulting the recorded branch or call results.

This small reader interprets only the exercised instruction subset. Unknown fields,
ambiguous targets, excessive steps and unexpected writes all stop the comparison.
"""
from copy import deepcopy
import operator

from ..bytecode import require
from ..storage import digest
from .effects import apply, query, WRITES

MATH = {
    "Subtract_IntInt": operator.sub, "Max": max, "GreaterEqual_IntInt": operator.ge,
    "Greater_IntInt": operator.gt, "LessEqual_IntInt": operator.le, "Less_IntInt": operator.lt,
    "Multiply_IntInt": operator.mul, "Add_IntInt": operator.add, "Abs_Int": abs,
    "EqualEqual_ByteByte": operator.eq, "NotEqual_ByteByte": operator.ne,
    "EqualEqual_NameName": operator.eq, "Not_PreBool": operator.not_,
    "BooleanAND": operator.and_, "BooleanOR": operator.or_,
}


def calculate(fn, args, units):
    if fn == "IsValid":
        require(len(args) == 1 and type(args[0]) is int, "unknown_object")
        return args[0] in units
    kind = bool if fn in ("BooleanAND", "BooleanOR", "Not_PreBool") else (
        str if fn == "EqualEqual_NameName" else int)
    require(fn in MATH and all(type(x) is kind for x in args)
            and len(args) == (1 if fn in ("Not_PreBool", "Abs_Int") else 2), "unsupported_math_" + fn)
    return MATH[fn](*args)


class Replay:
    def __init__(self, before, scene, data, offset):
        self.scene, self.data, self.offset = scene, data, offset
        self.pg = data["programs"][scene["name"]]
        self.state = deepcopy(before)
        self.units = {u["id"]: u for u in self.state["units"]}
        require(len(self.units) == len(before["units"]), "duplicate_unit")
        self.trace, self.receipts, self.private_calls = [], [], []
        self.outputs, self.missing, self.variables = [], [], []
        self.frames, self.changes, self.moves = [], [], []

    @property
    def pos(self):
        return self.offset + len(self.trace)

    def _value(self, arg, local):
        for key, kind in (("int", int), ("bool", bool), ("name", str), ("str", str)):
            if key in arg:
                require(len(arg) == 1 and type(arg[key]) is kind, "wrong_literal")
                return arg[key]
        if arg == {"self": True}:
            return 31
        if arg == {"obj": "/Script/Engine.Default__KismetArrayLibrary"}:
            return None
        if "math" in arg:
            return calculate(arg["math"], [self._value(a, local) for a in arg["args"]], self.units)
        if "call" in arg:
            require(arg["call"] == "Array_Length" and self._value(arg["ctx"], local) is None,
                    "unknown_expression_call")
            return self._dispatch("Array_Length", None, [self._value(a, local) for a in arg["args"]])
        name = arg["var"]
        if arg["scope"] == "local":
            return local[name]
        require(arg["scope"] == "instance", "unknown_scope")
        uid = self._value(arg["ctx"], local) if "ctx" in arg else 31
        unit = self.units[uid]
        fields = {"cardFunction": uid, "cardID": uid, "side": unit["owner"],
                  "name": unit["name"], "hasMobilize": "Mobilize" in unit["words"]}
        return fields[name] if name in fields else unit["variables"][name]

    def _dispatch(self, name, subject, args):
        start = self.pos
        if name in WRITES:
            result = apply(self, name, subject, args)
        else:
            result = query(self, name, subject, args)
        self.receipts.append(dict(fn=name, inputs=args, subject=subject, result=result,
                                  start=start, end=self.pos, source=31, cursor=0, consumed=0))
        return result

    def _call(self, step, local, nested):
        name, pc = step["fn"], step["i"]
        subject = self._value(step["recv"], local) if "recv" in step else None
        pins = {p["param"]: p["slot"] for p in step["outs"]}
        require(len(pins) == len(step["outs"]) and all(
            0 <= i < len(step["args"]) and step["args"][i].get("scope") == "local"
            and step["args"][i].get("var") == slot for i, slot in pins.items()), "unbound_output")
        inputs = [None if i in pins else self._value(a, local) for i, a in enumerate(step["args"])]
        if name in self.pg.get("locals", {}):
            require(not nested and subject is None and sorted(pins) == list(pins), "unsafe_private_call")
            kwargs = dict(zip(self.pg["local_inputs"][name],
                              [v for i, v in enumerate(inputs) if i not in pins], strict=True))
            values = self.run(name, kwargs)
            outputs = {key: values[key] for key in self.pg["local_outputs"][name]}
            self.private_calls.append(dict(fn=name, inputs=kwargs, outputs=outputs, pc=pc,
                                           pos=self.pos, source=31))
            results = list(outputs.values())
        else:
            result = self._dispatch(name, subject, inputs)
            require(pins or result is None, "dropped_return")
            results = [result] if len(pins) == 1 else ([] if not pins else result)
        for (index, slot), value in zip(pins.items(), results, strict=True):
            pin = dict(source=31, fn=name, pc=pc, param=index, slot=slot)
            if value is None:
                require(name in WRITES, "missing_read")
                self.missing.append(pin)
                local.pop(slot, None)
            else:
                local[slot] = value
                self.outputs.append(dict(**pin, result=value, value=value))

    def run(self, name="OnPlayedFromHand", kwargs=None):
        nested = kwargs is not None
        body = self.pg["locals"][name] if nested else self.pg["steps"]
        pcs = {s["i"]: i for i, s in enumerate(body)}
        require(len(pcs) == len(body) and all(s["i"] == s["bo"] for s in body), "ambiguous_address")
        index = 0 if nested else pcs[self.pg["entrypoints"][name]]
        stack = [body[0]["to"]] if not nested and body[0]["op"] == "pushFlow" else []
        local, start = dict(kwargs or {}), self.pos
        while len(self.trace) < 2048:
            s = body[index]
            op = s["op"]
            self.trace.append(dict(source=31, kind="step", pc=s["i"], fn=s.get("fn")))
            index += 1
            if op == "return":
                self.frames.append(dict(source=31, name=self.scene["name"], body=name, local=nested,
                                        subject=None, start=start, end=self.pos))
                return local
            if op == "call":
                self._call(s, local, nested)
            elif op == "set":
                v, key = self._value(s["src"], local), s["dst"]
                if s["dst_scope"] == "instance":
                    self.units[31]["variables"][key] = v
                    self.variables.append(dict(pos=self.pos, source=31, pc=s["i"], slot=key, value=v, result=v))
                else:
                    require(s["dst_scope"] == "local", "unknown_store")
                    local[key] = v
            elif op == "pushFlow":
                stack.append(s["to"])
            elif op in ("jump", "jumpIfNot", "popFlow", "popFlowIfNot"):
                cond = self._value(s["cond"], local) if op.endswith("IfNot") else False
                require(type(cond) is bool, "unresolved_branch")
                if not cond:
                    index = pcs[s["to"] if op.startswith("jump") else stack.pop()]
            else:
                raise ValueError("unresolved_op_" + op)
        raise ValueError("step_limit")

    def compare(self, row):
        self.run()
        # Exact lists preserve multiple visits to one instruction and writes in loops.
        require(digest(self.trace) == digest(row["trace"][self.offset:]), "unexpected_instruction_path")
        for key in ("receipts", "private_calls", "outputs", "missing", "variables"):
            expected = getattr(self, key)
            got = [v for v in row[key] if v["source"] == 31]
            if key == "outputs":
                got = [{k: pin[k] for k in ("source", "fn", "pc", "param", "slot", "value", "result")}
                       for pin in got]
            require(digest(got) == digest(expected), "different_" + key)
        frames = [{k: f[k] for k in self.frames[0]} for f in row["output_frames"] if f["source"] == 31]
        require(digest(frames) == digest(self.frames), "different_frames")
        require(digest(self.state) == digest(row["after"]), "different_predicted_state")
