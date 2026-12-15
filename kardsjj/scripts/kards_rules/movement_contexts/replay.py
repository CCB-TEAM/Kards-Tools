"""Interpret movement branches separately from the VM under observation."""
from copy import deepcopy

from ..bytecode import require
from ..draw_contexts.replay import Frame as BaseFrame, Replay as BaseReplay
from ..reveal_contexts.state import check, ref
from .declarations import BACK, DIRECT, DRAW_FN, SPAWN

MOVE_TYPE = "/Game/Structs/CardMoveReason.CardMoveReason"
# Enum *labels* come from the pinned kernel. They are never used as a claim
# that a future client keeps the same spelling or dispatches the same events.
LABELS = {0: "Advance_playerMove", 4: "PlayCard_playerMove", 8: "PlayCard_Force", 9: "Retreat", 12: "Uncategorized "}
ARRAY = {"obj": "/Script/Engine.Default__KismetArrayLibrary"}
LIBRARY = {"ChangeAttack", "ChangeDefense", "GetTurnNumber", "GetCardFromID", "GetAllCards",
           "GetAdjacentCards", "GetCardsOnBoardBySide", "GiveGuard", "GiveAmbush", "GiveSalvage",
           "GetCardsInFrontlineBySide", "DoesSideControlTheFrontline", "PersistCustomFields", "JSON_SetInt",
           "JSON_GetInt", "JSON_GetIntArray", "JSON_SetIntArray", DRAW_FN, SPAWN, DIRECT}
QUERIES = {"IsUnit", "IsGroundUnit", "isBuffedByCard"}
SELF = {"IsSideActive", "IsLocatedOnBoard", "IsLocatedInHand", "IsUnrevealedCovertCard", "isBuffedByCard"}
VOID = {"GiveGuard", "GiveAmbush", "ChangeAttack", "ChangeDefense", "GiveSalvage", "PersistCustomFields",
        "JSON_SetInt", "JSON_SetIntArray", "Array_Clear"}


class Frame(BaseFrame):
    def expr(self, value):
        if value == {"obj": MOVE_TYPE}:
            return MOVE_TYPE
        if value == {"none": True}:
            return None
        if value.get("scope") == "instance":
            key = value["var"]
            if "ctx" not in value and value.get("element_type") == "Int":
                return self.card["variables"].setdefault(key, [])
            if "ctx" not in value and key in self.card["variables"]:
                return self.card["variables"][key]
            if key == "hasGuard" and "ctx" in value:
                return "Guard" in self.m.state.get(self.expr(value["ctx"]))["words"]
        if value.get("ctx") == ARRAY and value.get("call") in ("Array_Add", "Array_Contains"):
            items, n = (self.expr(x) for x in value["args"])
            require(isinstance(items, list) and all(type(x) is int for x in [*items, n]), "untyped_membership")
            if value["call"] == "Array_Contains":
                return n in items
            require(n in self.m.state.cards and n not in items, "unverified_adjacent_id")
            items.append(n)
            return len(items)-1
        return super().expr(value)

    def math(self, fn, args):
        if fn in ("MakeLiteralInt", "Conv_IntToByte", "Conv_ByteToInt"):
            require(len(args) == 1 and type(args[0]) is int and 0 <= args[0] <= 255, "out_of_range")
            return args[0]
        if fn in ("GetEnumeratorValueFromIndex", "GetValidValue", "GetEnumeratorUserFriendlyName"):
            table, position = args
            require(table == MOVE_TYPE and type(position) is int and position in LABELS, "unknown_movement_label")
            self.m.assumptions.add("legacy_movement_enum_labels")
            return LABELS[position] if fn == "GetEnumeratorUserFriendlyName" else position
        if fn == "EqualEqual_StriStri":
            require(all(type(x) is str and x in LABELS.values() for x in args), "unverified_enum_label")
            return args[0] == args[1]
        if fn == "BooleanOR":
            require(len(args) == 2 and all(type(x) is bool for x in args), "untyped_disjunction")
            return any(args)
        return super().math(fn, args)

    def call(self, step):
        fn, pc = step["fn"], step["i"]
        outputs = step["outs"]
        indices = [o["param"] for o in outputs]
        require(indices == sorted(set(indices)) and len({x["slot"] for x in outputs}) == len(outputs),
                "unbound_output")
        for o in outputs:
            param = dict(step["args"][o["param"]])
            if "element_type" in param:
                expected = ("Int" if fn in ("JSON_GetIntArray", DRAW_FN) else "Object"
                            if fn in ("GetAllCards", "GetCardsOnBoardBySide",
                                      "GetCardsInFrontlineBySide", "GetAdjacentCards") else "")
                require(param.pop("element_type") == expected and expected, "unknown_element_type")
            check(param, dict(var=o["slot"], scope="local"), "unbound_output")
        args = [self.expr(x) for i, x in enumerate(step["args"]) if i not in indices]
        if step["op"] == "math":
            result = self.math(fn, args)
        else:
            recv, receiver = step.get("recv"), None
            code = self.decl["code"]
            if fn in code.get("locals", {}):
                require(not recv and len(outputs) == 1 and len(code["local_outputs"][fn]) == 1, "unbound_helper")
                params = dict(zip(code["local_inputs"][fn], args, strict=True))
                local = self.m.program(self.uid, fn, {}, params, self.depth+1)
                result, = local.values()
                require(result is not None, "missing_local_result")
                self.m.diagnostics["<local-ran:" + fn + ">"] += 1
            else:
                if fn in LIBRARY:
                    check(recv, dict(var="cardFunction", scope="instance"), "unbound_library")
                    receiver = self.uid
                elif fn in ("Array_Get", "Array_Clear"):
                    check(recv, ARRAY, "unknown_array_library")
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
        values = [result] if len(indices) == 1 else result
        for descriptor, value in zip(outputs, values, strict=True):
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
        uid, state = frame.uid, self.state
        c = state.cards[receiver if receiver is not None else uid]
        side = c["owner"]
        if fn in ("IsLocatedOnBoard", "IsLocatedInHand", "GetCardFromID"):
            return super().invoke(frame, fn, args, pc, receiver)
        if fn in ("IsUnit", "IsGroundUnit"):
            require(not args and c["kind"] in ("infantry", "artillery", "tank", "fighter", "bomber", "location"),
                    "unknown_unit")
            return c["kind"] != "location" if fn == "IsUnit" else c["kind"] in ("infantry", "artillery", "tank")
        if fn == "IsSideActive":
            check(args, [side], "wrong_actor")
            return state.data["active"] == side
        if fn == "IsUnrevealedCovertCard":
            require(not args, "wrong_covert_query")
            return "Covert" in c["words"] and not c["revealed"]
        if fn == "GetTurnNumber":
            require(not args, "wrong_turn_query")
            return state.data["turn"]
        if fn == "GetAllCards":
            require(not args, "unbound_ledger")
            return [ref(i) for i in state.cards]
        if fn == "GetCardsOnBoardBySide":
            check(args, [side, True, False], "unbound_board")
            return state.board(side, units=True)
        if fn == "DoesSideControlTheFrontline":
            check(args, [side], "wrong_owner_query")
            return state.data["front"] == side
        if fn == "GetCardsInFrontlineBySide":
            check(args, [side, True], "unverified_occupants")
            return [ref(x["id"]) for x in state.line(7) if x["owner"] == side]
        if fn == "GetAdjacentCards":
            require(len(args) == 2 and args[0] == ref(uid) and type(args[1]) is bool, "wrong_adjacent_unit")
            return [ref(x) for x in state.neighbors(c, args[1])]
        if fn == "Array_Get":
            values, i = args
            require(type(i) is int and 0 <= i < len(values), "invalid_index")
            return values[i]
        if fn == "Array_Clear":
            check(args, [[]], "nonempty_prior_array")
            return None
        if fn == "isBuffedByCard":
            check(args, [uid], "unbound_buff_query")
            return any(x["id"] == uid for x in c["buffs"])
        if fn in ("JSON_GetInt", "JSON_GetIntArray", "JSON_SetInt", "JSON_SetIntArray"):
            card, key, *values = args
            require(card == ref(uid) and type(key) is str and key, "unbound_field")
            prev = c["fields"].get(key)
            array = fn.endswith("Array")
            field_type = 5 if array else 3
            require(prev is None or prev["type"] == field_type, "untyped_field")
            if array:
                require(prev is not None and key == self.scene["prior_list"], "uninitialized_members")
                before = [int(i) for i in prev["value"].split(",") if i]
            else:
                before = int(prev["value"]) if prev else 0
            if fn.startswith("JSON_Get"):
                require(not values, "unbound_reader")
                return [before, prev is not None]
            value, = values
            if array:
                check(value, state.neighbors(c, True), "wrong_adjacent_list")
                text = ",".join(map(str, value))
            else:
                require(type(value) is int, "noninteger_field")
                text = str(value)
            c["fields"][key] = dict(type=field_type, value=text)
            if self.enabled:
                if array:
                    self.effects.append(dict(fn=fn, target=uid, key=key, before=before, input=value, typed=True,
                                             value=value, written=True, returned=False, original_null=True))
                    return False
                self.effects.append(dict(fn=fn, target=uid, typed=True, value=value, written=True))
                return True
            return None
        if fn == "PersistCustomFields":
            check(args, [uid, False], "unbound_persistence")
            return None
        if fn in ("ChangeAttack", "ChangeDefense"):
            require(any(x["index"] == pc and x["fn"] == fn for x in frame.decl["proofs"]), "unbound_buff_output")
            target, source, value, duration, hidden = args
            require(source == uid and hidden is False and type(value) is int and 0 < value <= 2 and duration in (0, 1),
                    "unverified_buff")
            state.change(target, source, "attack" if fn == "ChangeAttack" else "defense", value, duration)
            return self.scalar(fn, uid)
        if fn in ("GiveGuard", "GiveAmbush"):
            check(args, [uid, uid], "unbound_keyword_giver")
            word = fn.removeprefix("Give")
            require(word not in c["words"] and c["zone"] == side+4, "unknown_keyword_transition")
            c["words"] = sorted(c["words"] + [word])
            if word == "Guard":
                c["abilities"]["guard"] = [uid]
                state.refresh(c["zone"])
            else:
                c["buffs"].append(dict(id=uid, temporary=False, attack=0, defense=0, operation=0, cost=0))
            return None
        if fn == "GiveSalvage":
            raise ValueError("recursive_ability_change_unconfirmed")
        return self.operation(frame, fn, args)
