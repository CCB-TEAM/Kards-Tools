"""Small event interpreter for the exercised control flow, parameters, result slots and arrays."""
from copy import deepcopy

from ..bytecode import require
from ..draw_contexts.replay import Frame as BaseFrame, Replay as BaseReplay
from ..reveal_contexts.state import check, ref
from .declarations import DRAW_FN, SPAWN, TEMP, VETERAN

ARRAY = dict(obj="/Script/Engine.Default__KismetArrayLibrary")
LIBRARY = {"GetMaxKreditsBySide", "GetLocationCardBySide", "ChangeAttack", "ChangeDefense", "ChangeKreditCost",
           "GetRandomCard", "DamageCard", "FullyHealCard", "MakeVeteran", "GiveBlitz", "RemoveBlitz",
           "GetAllCardsOnBoard", "GetAllCards", "GetAllUnitsOnBoard", DRAW_FN, SPAWN, TEMP}
QUERIES = {"IsLocatedOnBoard", "IsLocation", "IsUnit", "getTotalDefense", "IsUnrevealedCovertCard"}
SELF = {"IsLocatedOnBoard", "IsLocatedInHand", "getAndDecryptKredit", "getTotalAttack", "GetOppositeSide"}
VOID = {"ChangeAttack", "ChangeDefense", "ChangeKreditCost", "DamageCard", "GiveBlitz", "RemoveBlitz",
        "MakeVeteran", TEMP, "Array_Clear"}


class Frame(BaseFrame):
    def expr(self, item):
        var = item.get("var")
        if var == "K2Node_Event_cardBecomingVeteran" and item["scope"] == "local" and self.entry == VETERAN:
            self.m.assumptions.add("upgraded_card_alias")
            return self.named["card"]
        if item.get("scope") == "instance":
            if "ctx" in item and var == "maxDefense":
                return self.m.state.get(self.expr(item["ctx"]))["max"]
            if var == "salvageFaction":
                require(not self.card["salvaged"] and "ctx" not in item, "unknown_salvage")
                self.m.assumptions.add("unsalvaged_faction_zero")
                return 0
            if "ctx" not in item and var in self.card["variables"]:
                return self.card["variables"][var]
        if item.get("call") in ("Array_Add", "Array_IsNotEmpty"):
            check(item["ctx"], ARRAY, "unbound_array_library")
            args = [self.expr(x) for x in item["args"]]
            values = args[0]
            require(isinstance(values, list), "missing_array")
            if item["call"] == "Array_IsNotEmpty":
                require(len(args) == 1, "unknown_predicate")
                return bool(values)
            require(len(args) == 2 and self.m.state.get(args[1]) and args[1] not in values, "bad_array_member")
            values.append(args[1])
            return len(values)-1
        return super().expr(item)

    def call(self, step):
        fn, pc, outs = step["fn"], step["i"], step["outs"]
        slots = [o["param"] for o in outs]
        require(slots == sorted(set(slots)) and len({o["slot"] for o in outs}) == len(outs), "unbound_output")
        for o in outs:
            value = dict(step["args"][o["param"]])
            if "element_type" in value:
                expected = "Int" if fn == DRAW_FN else "Object" if fn.startswith("GetAll") else None
                require(expected and value.pop("element_type") == expected, "unknown_array")
            check(value, dict(var=o["slot"], scope="local"), "unbound_output")
        if fn == "Array_Clear":
            arg, = step["args"]
            require(arg.get("scope") == "instance" and arg["element_type"] == "Object" and "ctx" not in arg,
                    "unknown_array_target")
            self.card["variables"][arg["var"]] = []
        args = [self.expr(x) for i, x in enumerate(step["args"]) if i not in slots]
        if step["op"] == "math":
            result = self.math(fn, args)
        else:
            recv, receiver = step.get("recv"), None
            if fn in LIBRARY:
                check(recv, dict(var="cardFunction", scope="instance"), "unbound_library")
                receiver = self.uid
            elif fn in ("Array_Get", "Array_Clear"):
                check(recv, ARRAY, "array_receiver")
            elif fn in QUERIES and recv is not None:
                receiver = self.m.state.get(self.expr(recv))["id"]
            else:
                require(fn in SELF and recv is None, "unconfirmed_receiver:" + fn)
            result = self.m.invoke(self, fn, args, pc, receiver)
            data = self.m.state.data
            self.m.calls.append(dict(entry=self.entry, pc=pc, receiver=receiver, source=self.uid, fn=fn,
                                     inputs=deepcopy(args), result=deepcopy(result), handled=True,
                                     seed=data["seed"], cursor=data["cursor"]))
        if result is None:
            require(fn in VOID, "missing_result:" + fn)
            return
        require(slots, "missing_output_slot")
        values = [result] if len(slots) == 1 else result
        for descriptor, value in zip(outs, values, strict=True):
            key = descriptor["slot"]
            self.values[key] = value
            self.m.stores.append(dict(entry=self.entry, pc=pc, slot=key, value=deepcopy(value)))


class Replay(BaseReplay):
    def program(self, uid, entry, named, inputs=None, depth=0):
        decl = self.prepared["models"][self.state.cards[uid]["name"]]
        code = decl["code"]
        local = entry in code.get("locals", {})
        require(depth < 3 and local != (entry in code["entrypoints"]), "unbound_program")
        steps = code["locals"][entry] if local else code["steps"]
        if local:
            require(list(inputs) == code["local_inputs"][entry], "unknown_parameters")
        frame = Frame(self, uid, entry, named, decl, depth)
        frame.values.update(inputs or {})
        indices = {s["i"]: i for i, s in enumerate(steps)}
        require(len(steps) == len(indices), "ambiguous_address")
        pos = 0 if local else indices[code["entrypoints"][entry]]
        stack = [steps[0]["to"]] if pos and steps[0]["op"] == "pushFlow" else []
        self.programs += 1
        while len(self.trace) < 4096:
            stmt = steps[pos]
            pos += 1
            op = stmt["op"]
            self.trace.append(dict(entry=entry, source=uid, pc=stmt["i"]))
            if op == "return":
                return {k: frame.values[k] for k in code["local_outputs"][entry]} if local else {}
            if op in ("jumpIfNot", "popFlowIfNot"):
                taken = frame.expr(stmt["cond"])
                require(type(taken) is bool, "untyped_branch")
                if taken:
                    continue
            if op in ("jump", "jumpIfNot"):
                pos = indices[stmt["to"]]
            elif op in ("popFlow", "popFlowIfNot"):
                pos = indices[stack.pop()]
            elif op == "pushFlow":
                stack.append(stmt["to"])
            elif op in ("set", "setArray"):
                value = frame.expr(stmt["src"]) if op == "set" else [frame.expr(a) for a in stmt["values"]]
                key = stmt["dst"]
                if stmt["dst_scope"] == "instance":
                    frame.card["variables"][key] = deepcopy(value)
                else:
                    require(stmt["dst_scope"] == "local", "unknown_destination")
                    frame.values[key] = value
            elif op in ("call", "math"):
                frame.call(stmt)
            else:
                raise ValueError("unbound_instruction:" + op)
        raise ValueError("unbounded_program")

    def invoke(self, frame, fn, args, pc, receiver):
        state, uid = self.state, frame.uid
        c = state.cards[receiver if receiver is not None else uid]
        if fn in QUERIES | SELF:
            require(not args, "unexpected_query_arguments")
            if fn == "IsUnrevealedCovertCard":
                require("Covert" not in c["words"], "unknown_covert")
                return False
            return {"IsLocatedOnBoard": c["zone"] in (5, 6, 7) and c["kind"] != "location",
                    "IsLocatedInHand": c["zone"] == c["owner"]+2,
                    "IsLocation": c["kind"] == "location", "IsUnit": c["kind"] != "location",
                    "GetOppositeSide": 3-c["owner"], "getTotalAttack": c["attack"], "getTotalDefense": c["defense"],
                    "getAndDecryptKredit": c["cost"]}[fn]
        if fn == "GetMaxKreditsBySide":
            check(args, [c["owner"]], "unknown_kredit_target")
            return state.data["maximum"][c["owner"]-1]
        if fn == "GetLocationCardBySide":
            check(args, [c["owner"]], "wrong_headquarters")
            return [ref(1), 1]
        if fn == "GetAllCards":
            require(not args and len(state.board()) == len(state.cards), "unknown_card_pool")
            return state.board()
        if fn in ("GetAllCardsOnBoard", "GetAllUnitsOnBoard"):
            check(args, [False], "unknown_board_filter")
            return state.board(units=fn == "GetAllUnitsOnBoard")
        if fn == "Array_Clear":
            check(args, [[]], "uncleared_array")
            return None
        if fn == "Array_Get":
            items, index = args
            require(isinstance(items, list) and type(index) is int and 0 <= index < len(items), "invalid_array_index")
            state.get(items[index])
            return items[index]
        if fn == "GetRandomCard":
            candidates, hidden = args
            require(candidates and hidden is False, "unresolved_card_pool")
            if self.desc["kind"] == "heal":
                expected = [ref(i) for i, x in state.cards.items() if x["owner"] == c["owner"]
                            and x["kind"] != "location" and x["zone"] in (5, 6, 7) and 0 < x["defense"] < x["max"]]
            else:
                expected = [ref(i) for i, x in state.cards.items() if x["owner"] != c["owner"]
                            and x["kind"] != "location" and x["zone"] in (5, 6, 7) and x["defense"] > 0]
            check(candidates, expected, "incomplete_candidate_order")
            return state.pick(candidates, fn)
        return self.operation(frame, fn, args, pc)
