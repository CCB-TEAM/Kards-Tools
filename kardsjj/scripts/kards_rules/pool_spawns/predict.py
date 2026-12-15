"""Reconstruct a target query, nested array loops, padded draws and ordered emissions.

This interpreter does not call KLink. It only admits a fresh order, optional single
board target, no other occupants, zero modifiers and no previous query cache.
"""
from array import array
import hashlib

from ..bytecode import require
from ..catalog_contexts.filters import draw
from ..choice_sources.evaluator import (ARRAY, KIND, LIBRARY, Query, _bool, _list, _literal,
                                         _number, _slot)
from ..storage import digest

EVENT = "OnPlayedFromHand"
PREDICATE = "CanPlayFromHand"
BATTLE = "SpawnCardOnBattlefield"
HAND = "SpawnCardInHandBySide"
MAP = {"obj": "/Script/Engine.Default__BlueprintMapLibrary"}
EFFECTS = (BATTLE, HAND, "DestroyCard")
LIMIT = 160000


class Generation(Query):
    def __init__(self, program, pool, scopes, scene, *, alpines, priority=()):
        self.program, self.database, self.scopes = program, pool, scopes
        self.alpines, self.priority = alpines, set(priority)
        self.scene, self.owner = scene, scene["owner"]
        require(_number(self.owner) in (1, 2), "side")
        self.self_card = (scene["id"], 31, self.owner, self.owner + 2)
        self.target = None
        if scene.get("target"):
            side = 3 - self.owner if scene.get("enemy") else self.owner
            self.target = (scene["target"], 12, side, 7 if scene["front"] else side + 4)
        self.state = _number(scene["seed"]) & 0xffffffff
        self.consumed = self.guard_masks = 0
        self.env, self.members, self.cache = {}, {}, {}
        self.pcs, self.frames, self.depth = array("i"), [], 0
        self.reads, self.flags, self.draws, self.ranges, self.actions = [], [], [], [], []
        self.allowed = None
        self.slots = []
        self.frame = None

    def _field(self, card, field):
        if field in ("location", "cardID"):
            require(card and card[1] > 0, "dynamic_field")
            return card[3] if field == "location" else card[1]
        if field == "hasAlpine":
            require(card[0] in self.alpines and card[1] == 0, "unknown_keyword")
            return _bool(self.alpines[card[0]])
        return super()._field(card, field)

    def expr(self, x):
        if x == {"none": True}:
            return None
        if x == {"self": True}:
            return self.self_card
        if "str" in x:
            return _literal(x, "str", str)
        if x.get("scope") == "instance" and x["var"] in ("location", "cardID", "hasAlpine"):
            require(set(x) <= {"scope", "var", "ctx"}, "field_signature")
            return self._field(self.expr(x["ctx"]) if "ctx" in x else self.self_card, x["var"])
        if x.get("math") in ("Not_PreBool", "IsValid", "EqualEqual_IntInt", "Subtract_IntInt", "Divide_IntInt"):
            require(set(x) == {"math", "args"}, "math_shape")
            values = [self.expr(a) for a in x["args"]]
            op = x["math"]
            if op == "Not_PreBool":
                v, = values
                return not _bool(v)
            if op == "IsValid":
                v, = values
                require(v is None or type(v) is tuple and len(v) == 4, "not_card_reference")
                return v is not None
            a, b = map(_number, values)
            if op == "EqualEqual_IntInt":
                return a == b
            if op == "Subtract_IntInt":
                return a - b
            require(a >= 0 and b > 0, "division_bound")
            return a // b
        op = x.get("call")
        if op == "Map_Find":
            require(x["ctx"] == MAP and set(x) == {"call", "args", "ctx"}, "map_receiver")
            ref, card, out = x["args"]
            key = _slot(ref), _number(self.expr(card))
            require(key[0][0] == "instance" and _slot(out)[0] == "local", "map_argument")
            if key in self.cache:
                self.env[_slot(out)] = self.cache[key]
            return key in self.cache
        if op in ("Array_Add", "Array_RemoveItem", "Array_IsNotEmpty"):
            require(x["ctx"] == ARRAY and set(x) == {"call", "args", "ctx"}, "array_receiver")
            first, *others = x["args"]
            if op == "Array_IsNotEmpty":
                require(not others, "array_length")
                items = self.expr(first)
                return items is not None and bool(_list(items))
            if first.get("element_type") == "Int":
                items = _list(self.env.setdefault(_slot(first), []))
                arg, = others
                item = _number(self.expr(arg))
                if op == "Array_Add":
                    items.append(item)
                    return len(items) - 1
                before = len(items)
                items[:] = [i for i in items if i != item]
                return len(items) < before
        return super().expr(x)

    def _random(self, lo, hi):
        require(_number(lo) == 0 and 0 <= _number(hi) < 10000, "range")
        sample = draw(self.state, range(hi + 1))
        for item in sample["ranges"]:
            self.ranges.append({**item, "cursor": self.consumed})
            self.consumed += 1
        self.state = sample["end"]
        return sample["selected"]

    def _call(self, fn, receiver, args, pc):
        if fn == "GetTargetedCard":
            require(receiver == LIBRARY and args == [{"self": True}], "target_query")
            return self.target is not None, self.target
        if fn in KIND or fn in ("getAndDecryptKredit", "IsSameSideUnit", "IsUnit"):
            card = self.expr(receiver)
            require(card and card[0] in self.database["definitions"], "member_source")
            if fn == "IsSameSideUnit":
                require(args == [{"scope": "instance", "var": "side"}], "target_side")
                return card[2] == self.owner and _bool(self._field(card, "is_unit"))
            require(not args, "member_inputs")
            if fn == "getAndDecryptKredit":
                return _number(self._field(card, "cost"))
            if fn == "IsUnit":
                return _bool(self._field(card, "is_unit"))
            match = KIND[fn]
            return self._field(card, "kind") in ([match] if type(match) is str else match)
        if fn in ("IsCardReserved", "GetRandomCard", "GetCardsInFrontlineBySide", "DoesSideControlTheFrontline"):
            require(receiver == LIBRARY, "library_call")
            values = [self.expr(a) for a in args]
            if fn == "IsCardReserved":
                name, = values
                result = _bool(self._field(self._static(name), "reserved"))
                self.flags.append(dict(index=pc, name=name, value=result))
                return result
            if fn == "GetRandomCard":
                cards, skip = values
                if cards is None or not _list(cards):
                    return None
                require(all(v[1] == 0 for v in cards), "dynamic_candidate")
                subset = [] if _bool(skip) else [c for c in cards if c[0] in self.priority]
                actual = subset or cards
                before, cursor = self.state, self.consumed
                index = self._random(0, len(actual) - 1)
                self.draws.append(dict(input=[c[0] for c in cards], actual=[c[0] for c in actual],
                                       skip=skip, index=index, selected=actual[index][0], before=before,
                                       after=self.state, cursor=cursor, consumed=self.consumed))
                return actual[index]
            require(self.target is None and _number(values[0]) == 3 - self.owner, "not_empty_front")
            if fn == "GetCardsInFrontlineBySide":
                require(len(values) == 2 and _bool(values[1]) is False, "front_query")
                return []
            require(len(values) == 1, "front_owner")
            return False
        require(fn in ("EnumCompareFaction", "Array_Get", "GetOppositeSide", "GetAllActiveStaticCards",
                       "getAndDecryptAttack", "RandomIntFromRangeWithStream"), "unverified_op:" + fn)
        return super()._call(fn, receiver, args, pc)

    def _effect(self, step):
        fn, args, outs = step["fn"], step["args"], step["outs"]
        require(step.get("recv") == LIBRARY and step["op"] == "call", "effect_receiver")
        pc = step["i"]
        if fn == "DestroyCard":
            require(not outs and [self.expr(v) for v in args] == [self.target, self.self_card]
                    and self.target is not None and not self.actions, "removal_origin")
            self.actions.append(dict(fn=fn, pc=pc, target=self.target[1]))
            return
        require(self.expr(args[0]) == self.owner, "spawn_side")
        board = fn == BATTLE
        if board:
            require(len(args) == 12 and args[6:10] == [{"int": -1}, {"int": 0},
                                                     {"bool": False}, {"bool": False}]
                    and args[11] == {"bool": True}, "board_modifiers")
            location = 7 if _bool(self.expr(args[1])) else self.owner + 4
            label, slot, index = 4, 10, 2
        else:
            require(len(args) == 10 and args[3:7] == [{"bool": False}] * 3 + [{"str": ""}]
                    and args[8] == {"int": 0}, "hand_modifiers")
            location = self.owner + 2
            label, slot, index = 7, 9, 1
        require(_slot(args[label])[0] == "local" and _slot(args[label]) not in self.env
                and _number(self.expr(args[index + 1])) == 31, "spawn_origin")
        key = self.expr(args[index])
        require(key in self.database["definitions"] and self._field(self._static(key), "is_unit"),
                "spawn_key")
        dest = _slot(args[slot])
        require(dest[0] == "local" and (not outs or outs == [{"param": slot, "slot": dest[1]}]),
                "spawn_output")
        # Deliberately leave return pins unreadable. A later consumer is an
        # unsupported dependency until a typed readback is established.
        require(dest not in self.env, "reused_return")
        self.actions.append(dict(fn=fn, pc=pc, key=key, location=location,
                                 slot=dest[1], declared=bool(outs), param=slot,
                                 blitz=_bool(self.expr(args[5])) if board else False))

    def _execute(self, s):
        fn, args, outs, recv = s["fn"], s["args"], s["outs"], s.get("recv")
        if fn in EFFECTS:
            self._effect(s)
            return
        if fn == "Map_Add":
            require(recv == MAP and not outs and s["op"] == "call", "map_call")
            ref, instance, val = args
            self.cache[_slot(ref), _number(self.expr(instance))] = _bool(self.expr(val))
            return
        local = fn in self.program.get("locals", {})
        if not local and fn != "GetTargetedCard":
            super()._execute(s)
            if fn in ("IsCardReserved", "GetAllActiveStaticCards", "GetRandomCard"):
                self.slots.append(dict(fn=fn, index=s["i"], slot=outs[0]["slot"],
                                       local=None if self.frame == EVENT else self.frame))
            return
        count = len(self.program["local_outputs"][fn]) if local else 2
        split = len(args) - count
        slots = [_slot(a) for a in args[split:]]
        require(len(slots) == len(set(slots)) == count > 0 and all(k[0] == "local" for k in slots)
                and outs == [dict(param=i, slot=v) for i, (_, v) in enumerate(slots, split)], "local_alias")
        if local:
            require(recv is None and s["op"] == "call", "local_receiver")
            results = self._invoke(fn, [self.expr(a) for a in args[:split]])
        else:
            results = self._call(fn, recv, args[:split], s["i"])
        self.env.update(zip(slots, results, strict=True))

    def _invoke(self, name, values=()):
        require(self.depth < 6, "nested_limit")
        self.depth += 1
        saved, old_name = self.env, self.frame
        self.frame = name
        self.env = self.members.copy()
        stack = []
        if name == EVENT:
            steps = self.program["steps"]
            self.env["local", "K2Node_Event_targetCard"] = self.target
            address = self.program["entrypoints"][name]
            if steps[0]["op"] == "pushFlow":
                stack.append(steps[0]["to"])
        else:
            steps = self.program["locals"][name]
            inputs = self.program.get("local_inputs", {}).get(name, ())
            require(len(inputs) == len(values), "local_inputs")
            self.env.update((("local", k), v) for k, v in zip(inputs, values, strict=True))
            address = 0
        offsets = {s["i"]: i for i, s in enumerate(steps)}
        require(len(offsets) == len(steps) and all(type(s["i"]) is int and s["i"] == s["bo"]
                and ("to" not in s or s["to"] in offsets) for s in steps), "wrong_address")
        pc = offsets[address]
        self.frames.append([name, len(self.pcs)])
        while True:
            require(0 <= pc < len(steps) and len(self.pcs) < LIMIT and len(stack) < 64, "path_limit")
            s = steps[pc]
            self.pcs.append(s["i"])
            pc += 1
            op = s["op"]
            if op == "return":
                break
            if op == "pushFlow":
                stack.append(s["to"])
            elif op in ("popFlow", "popFlowIfNot", "jump", "jumpIfNot"):
                if op.endswith("IfNot") and _bool(self.expr(s["cond"])):
                    continue
                pc = offsets[stack.pop() if op.startswith("pop") else s["to"]]
            elif op == "set":
                key = s["dst_scope"], s["dst"]
                require(key[0] == "local" or key[0] == "instance" and key[1] in
                        {"currentTarget", "tmpLoopCard", "frontline", "cardToSpawn", "chosenMaxAttack"},
                        "unknown_write")
                self.env[key] = self.expr(s["src"])
                if key[0] == "instance":
                    self.members[key] = self.env[key]
            else:
                require(op in ("call", "math"), "unknown_step")
                self._execute(s)
        results = [] if name == EVENT else [self.env["local", v] for v in self.program["local_outputs"][name]]
        self.env, self.frame = saved, old_name
        self.env.update(self.members)
        self.depth -= 1
        return results

    def inspect(self, predicate=False):
        if predicate:
            result = self._invoke(PREDICATE)
            outputs = dict(zip(self.program["local_outputs"][PREDICATE], result, strict=True))
            self.allowed = _bool(outputs["canIt"])
            require(not self.actions and not self.draws and not self.ranges and
                    (not self.allowed or self.target and outputs["targetedCard"] == self.target),
                    "impure_predicate")
        else:
            self._invoke(EVENT)
            generated = [s["key"] for s in self.actions if s["fn"] in (HAND, BATTLE)]
            require(generated and generated == [d["selected"] for d in self.draws], "draw_output")
        require(self.pcs.itemsize == 4, "platform")
        return dict(pcs=len(self.pcs), trace=hashlib.sha256(self.pcs).hexdigest(), frames=self.frames,
                    reads=self.reads, flags=self.flags, draws=self.draws, ranges=self.ranges, actions=self.actions,
                    slots=self.slots, masked=self.guard_masks, allowed=self.allowed, end=self.state)
