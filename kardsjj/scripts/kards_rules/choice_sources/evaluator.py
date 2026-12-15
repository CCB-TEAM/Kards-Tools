"""Bounded evaluator for local catalog and hand queries.

All control flow comes from the current program. No effects, local subcalls,
implicit numeric coercion, default output values or unrecognised receivers.
"""
from array import array
from collections import Counter
import hashlib
import sys

from .. import inventory, static_evidence as static
from ..bytecode import require
from ..pool_trials.filters import ARRAY, KIND
from ..random_trials.audit import roll
from ..storage import digest

FACTIONS = {v: k for k, v in inventory.FACTIONS.items()}
RARITY = {v: k for k, v in static.RARITIES.items()}
LIBRARY = {"var": "cardFunction", "scope": "instance"}
TAG = "/Script/GameplayTags.GameplayTag"
HQ = "query_headquarters"
UNKNOWN_ATTACK = object()
UNKNOWN_TEST = object()


def _bool(value):
    require(type(value) is bool, "boolean_required")
    return value


def _number(value):
    require(type(value) is int, "integer_required")
    return value


def _list(value):
    require(type(value) is list, "array_required")
    return value


def _literal(x, key, kind):
    require(set(x) == {key} and type(x[key]) is kind, "invalid_literal")
    return x[key]


def _slot(x):
    require(x.get("var") and x.get("scope") in ("local", "instance")
            and set(x) <= {"var", "scope", "element_type"}, "unbound_slot")
    return x["scope"], x["var"]


class Query:
    def __init__(self, program, scene, database, scopes, tags):
        self.database = database
        self.scopes = scopes
        self.tags = tags
        self.scene = scene
        self.owner = scene["owner"]
        self.self_card = (scene["id"], 31, self.owner, self.owner + 2)
        self.cards = [(HQ, 1, 1, 5), (HQ, 41, 2, 6), self.self_card]
        self.cards.extend((m["name"], m["id"], m["owner"], m["location"]) for m in scene["markers"])
        require(len({r[1] for r in self.cards}) == len(self.cards), "duplicate_instance")
        self.steps = program["locals"]["GetChooseSpawnCards"]
        self.index = {s["i"]: i for i, s in enumerate(self.steps)}
        require(len(self.index) == len(self.steps) and self.steps[0]["i"] == 0
                and all(type(s["i"]) is int and s["i"] == s["bo"] for s in self.steps)
                and all(s["to"] in self.index for s in self.steps if "to" in s), "invalid_pc")
        self.env, self.hist, self.stack = {}, array("i"), []
        self.path = Counter()
        self.reads, self.draws = [], []
        self.queries = Counter()
        self.uncertain = set()
        self.guard_masks = 0
        self.state = scene["seed"] & 0xffffffff
        self.consumed = 0

    def _field(self, card, field):
        name, _, owner, _ = card
        if field == "name":
            return name
        if field == "side":
            require(owner in (1, 2), "no_static_owner")
            return owner
        if field == "faction" and name == HQ:
            return FACTIONS[self.scene["faction" if self.owner == owner else "other"]]
        require(name in self.database["definitions"] and field not in self.database["unknown"].get(name, {}),
                "unverified_static_field")
        val = self.database["definitions"][name][field]
        if field == "faction":
            return FACTIONS[val]
        if field == "rarity":
            return RARITY[val]
        return val

    def _static(self, name):
        require(name in self.database["definitions"], "literal_template_missing")
        return (name, 0, None, None)

    def _append(self, x):
        key = _slot(x)
        require(x.get("element_type") == "Object" and key != ("local", "cards"), "unknown_collection")
        return _list(self.env.setdefault(key, []))

    def expr(self, x):
        if "var" in x:
            if x["scope"] == "instance" and x["var"] in ("name", "faction", "rarity", "side"):
                require(set(x) <= {"var", "scope", "ctx"}, "bad_property")
                return self._field(self.expr(x["ctx"]) if "ctx" in x else self.self_card, x["var"])
            key = _slot(x)
            if key not in self.env and x.get("element_type") == "Object":
                # On a fresh frame a never-written object list is absent, not
                # evidence that the body wrote an empty return.
                return None
            return self.env[key]
        if "int" in x:
            return _literal(x, "int", int)
        if "bool" in x:
            return _literal(x, "bool", bool)
        if "name" in x:
            return _literal(x, "name", str)
        if "call" in x:
            require(set(x) == {"call", "args", "ctx"} and x["ctx"] == ARRAY, "unknown_array_receiver")
            fn, args = x["call"], x["args"]
            if fn == "Array_Add":
                require(len(args) == 2, "missing_append")
                target = self._append(args[0])
                item = self.expr(args[1])
                require(type(item) is tuple and len(item) == 4, "not_a_card")
                target.append(item)
                return len(target) - 1
            require(len(args) == 1, "array_arity")
            value = self.expr(args[0])
            if fn == "Array_IsEmpty":
                return value is None or not _list(value)
            if fn == "Array_Length":
                return len(_list(value))
            if fn == "Array_LastIndex":
                return len(_list(value)) - 1
            raise ValueError("unknown_array_call")
        require(set(x) == {"math", "args"}, "unknown_expression")
        fn = x["math"]
        args = [self.expr(a) for a in x["args"]]
        if fn == "GetStaticCard":
            require(len(args) == 1, "invalid_template")
            return self._static(args[0])
        a, b = args
        if fn in ("BooleanAND", "BooleanOR"):
            if UNKNOWN_TEST in (a, b):
                # The result is known only when the other operand determines
                # it for both possible truth values of the missing comparison.
                value = b if a is UNKNOWN_TEST else a
                require(_bool(value) is (fn == "BooleanOR"), "unknown_decision")
                self.guard_masks += 1
                return value
            _bool(a)
            _bool(b)
            return (a and b) if fn == "BooleanAND" else (a or b)
        if fn == "EqualEqual_NameName":
            require(type(a) is type(b) is str, "not_a_name")
            return a == b
        if a is UNKNOWN_ATTACK and fn == "LessEqual_IntInt":
            _number(b)
            return UNKNOWN_TEST
        _number(a)
        _number(b)
        if fn == "Add_IntInt":
            return a + b
        if fn == "Less_IntInt":
            return a < b
        if fn == "LessEqual_IntInt":
            return a <= b
        if fn == "GreaterEqual_IntInt":
            return a >= b
        if fn == "EqualEqual_ByteByte":
            return a == b
        if fn == "NotEqual_ByteByte":
            return a != b
        raise ValueError("unknown_math")

    def _random(self, lo, hi):
        require(0 <= _number(lo) <= _number(hi) < 100000, "invalid_range")
        self.state, extra, _ = roll(self.state, 1, 10)
        for _ in range(extra):
            self.state = roll(self.state, 0, 1)[0]
        self.state, value, used = roll(self.state, lo, hi)
        self.consumed += 1 + extra + used
        self.draws.append(dict(low=lo, high=hi, extra=extra, value=value))
        return value

    def _call(self, fn, receiver, args, pc):
        if fn == "Array_Get":
            require(receiver == ARRAY, "wrong_array_receiver")
            value, pos = self.expr(args[0]), self.expr(args[1])
            require(len(args) == 2 and 0 <= _number(pos) < len(_list(value)), "invalid_element")
            return value[pos]
        if fn == "EnumCompareFaction":
            require(receiver is None and len(args) == 2, "enum_receiver")
            a, b = [_number(self.expr(x)) for x in args]
            require(a in inventory.FACTIONS and b in inventory.FACTIONS, "unknown_faction")
            return 0 if a == b else 1
        if fn == "GetOppositeSide":
            require(receiver is None and not args, "explicit_receiver")
            return 3 - self.owner
        if fn in KIND or fn in ("getTotalKreditCost", "getAndDecryptAttack", "IsUnit", "IsLocatedInDeck",
                                "getHasGameplayTag"):
            require(receiver.get("scope") == "local" and len(args) == int(fn == "getHasGameplayTag"),
                    "query_receiver")
            card = self.expr(receiver)
            if fn == "IsLocatedInDeck":
                require(card[1] > 0, "unbound_zone")
                return card[3] in (1, 2)
            if fn == "getHasGameplayTag":
                tag, = args
                require(set(tag) == {"array", "struct"} and tag["struct"] == TAG and len(tag["array"]) == 1,
                        "invalid_tag")
                label = _literal(tag["array"][0], "name", str)
                require(label in self.tags["labels"] and card[1] == 0, "unknown_or_dynamic_tag")
                self.queries[label] += 1
                if card[0] in self.tags["unknown"]:
                    self.uncertain.add(card[0])
                return card[0] in self.tags["labels"][label]
            if fn == "getTotalKreditCost":
                return _number(self._field(card, "cost"))
            if fn == "getAndDecryptAttack":
                if self.database["unknown"].get(card[0], {}).get("attack") == "no_comparison":
                    return UNKNOWN_ATTACK
                return _number(self._field(card, "attack"))
            if fn == "IsUnit":
                return _bool(self._field(card, "is_unit"))
            match = KIND[fn]
            return self._field(card, "kind") in ([match] if isinstance(match, str) else match)
        require(receiver == LIBRARY, "unexpected_receiver")
        if fn == "JSON_GetBool":
            require(len(args) == 2 and args[0] == {"self": True}, "unknown_state")
            key = _literal(args[1], "str", str)
            present = (self.scene["flag"] == key and self.scene["value"] is not None
                       and not self.scene["as_text"])
            return (_bool(self.scene["value"]) if present else False, present)
        values = [self.expr(a) for a in args]
        if fn == "IsCardReserved":
            require(values == [self.scene["id"]], "reserve_source")
            return _bool(self._field(self.self_card, "reserved"))
        if fn == "GetAllActiveStaticCards":
            special, reserve = map(_bool, values)
            ids = self.scopes[special, reserve]
            self.reads.append(dict(pc=pc, special=special, reserve=reserve, count=len(ids), sha256=digest(ids)))
            return [self._static(n) for n in ids]
        if fn == "GetMainNationForSide":
            require(values == [self.owner], "opposite_faction")
            return FACTIONS[self.scene["faction"]]
        if fn == "GetAllCards" and not values:
            return list(self.cards)
        if fn == "GetCardsInHandBySide":
            side, = values
            require(_number(side) in (1, 2), "bad_hand_side")
            return [c for c in self.cards if c[2] == side and c[3] == side + 2]
        if fn == "RandomIntFromRangeWithStream":
            return self._random(*values)
        raise ValueError("unknown_choice_method")

    def _execute(self, s):
        fn, args, outs = s["fn"], s["args"], s["outs"]
        if fn == "Array_Clear":
            require(s.get("recv") == ARRAY and not outs and len(args) == 1, "clear_args")
            self._append(args[0]).clear()
            return
        count = 2 if fn == "JSON_GetBool" else 1
        n = len(args) - count
        require(n >= 0 and len(outs) == count and (fn == "EnumCompareFaction") == (s["op"] == "math"),
                "unexpected_pin_count")
        slots = [_slot(a) for a in args[n:]]
        require(len(set(slots)) == count and all(scope == "local" for scope, _ in slots)
                and outs == [dict(param=i, slot=k) for i, (_, k) in enumerate(slots, n)], "unbound_result")
        value = self._call(fn, s.get("recv"), args[:n], s["i"])
        for dest, item in zip(slots, value if count == 2 else [value], strict=True):
            self.env[dest] = item

    def evaluate(self):
        require(sys.byteorder == "little" and self.hist.itemsize == 4, "unsupported_platform")
        pc = 0
        while True:
            require(0 <= pc < len(self.steps) and len(self.hist) < 100000 and len(self.stack) < 64,
                    "unbounded_query")
            s = self.steps[pc]
            self.hist.append(s["i"])
            pc += 1
            op = s["op"]
            if op == "return":
                break
            if op == "pushFlow":
                self.stack.append(self.index[s["to"]])
            elif op == "popFlow":
                pc = self.stack.pop()
            elif op == "jump":
                pc = self.index[s["to"]]
            elif op in ("jumpIfNot", "popFlowIfNot"):
                taken = not _bool(self.expr(s["cond"]))
                self.path[s["i"], taken] += 1
                if taken:
                    pc = self.index[s["to"]] if op == "jumpIfNot" else self.stack.pop()
            elif op in ("set", "setArray"):
                require(s["dst_scope"] == "local", "writes_foreign_slot")
                self.env["local", s["dst"]] = (self.expr(s["src"]) if op == "set"
                                                else [self.expr(a) for a in s["values"]])
            elif op in ("math", "call"):
                self._execute(s)
            else:
                raise ValueError("unrecognised_query_opcode")
        cards = self.env["local", "cards"]
        values = [] if cards is None else _list(cards)
        exposed = dict(names=[c[0] for c in values], ids=[c[1] for c in values],
                       mark=_bool(self.env["local", "markAsSeen"]), keep=_bool(self.env["local", "keepOrder"]))
        raw = dict(exposed, names=None, ids=None) if cards is None else exposed
        return dict(count=len(self.hist), steps=len(self.hist), pc_sha256=hashlib.sha256(self.hist).hexdigest(),
                    first=list(self.hist[:5]), last=list(self.hist[-5:]), consumed=self.consumed, end=self.state,
                    output=raw, observed=exposed, queries=dict(self.queries), unresolved=sorted(self.uncertain),
                    branches=[[pc, taken, n] for (pc, taken), n in sorted(self.path.items())],
                    reads=self.reads, draws=self.draws, guard_masks=self.guard_masks)
