"""Independent evaluation of the invoked client branches, not a replacement for any KLink method."""
from copy import deepcopy

from ..bytecode import require
from ..draw_contexts.replay import Frame as HandFrame, Replay as HandReplay
from ..reveal_contexts.operations import Model as Core
from ..reveal_contexts.replay import Replay as Base
from ..reveal_contexts.state import check, ref
from .declarations import ADD, BOARD, COST, DRAW_FN, REAPPLY, REMOVE, SPAWN_FN, SPECIFIC


LIBRARY = {COST, DRAW_FN, SPAWN_FN, BOARD, SPECIFIC, ADD, REMOVE, "ChangeDefense", "GetLocationCardBySide",
           "GetCardsInHandBySide", "GetCardsOnBoardBySide", "GetAllCards", "GetRandomCard", "ShowNotification",
           "GetTurnNumber", "GetDestroyedCardsIDsThisBattle", "GetDeckByside", "GetCardFromID", "PersistCustomFields",
           "GetTotalKreditsLostThisBattle", "JSON_GetInt", "JSON_GetBool", "JSON_SetInt", "JSON_SetBool",
           "JSON_AddToIntArray", "JSON_Clear", "GetAllCardsInFrontline", "MakeCardRetreat", "DamageCard",
           "ChangeFrontlineLimiter", "RemoveGameplayRestriction", "AddGameplayRestriction", "AddNumberToText",
           "GiveImmune", "RemoveImmune", "DestroyCard", "JSON_GetIntArray", "ChangeAttack"}
CARDS = {"IsUnit", "IsLocatedInHand", "IsLocatedInDeck", "IsTank", "IsBomber", "getTotalDefense"}
SELF = {"IsLocatedOnBoard", "IsSideActive", "GetOppositeSide", "IsUnrevealedCovertCard"}
ARRAY = {"obj": "/Script/Engine.Default__KismetArrayLibrary"}
VARIABLES = ("Cards", "possibleCards", "24thCards")
NONE = {COST, ADD, REMOVE, "JSON_SetInt", "JSON_SetBool", "JSON_AddToIntArray", "AddNumberToText",
        "ChangeFrontlineLimiter", "MakeCardRetreat", "AddGameplayRestriction", "GiveImmune", "RemoveImmune",
        "PersistCustomFields", "Array_Clear", "ShowNotification", "DamageCard", "ChangeDefense", "DestroyCard",
        "ChangeAttack"}


class Frame(HandFrame):
    def expr(self, item):
        if item.get("scope") == "instance":
            name = item["var"]
            if name == "locationNumber" and "ctx" in item:
                return self.m.state.get(self.expr(item["ctx"]))["slot"]
            if name == "salvageFaction":
                require(not self.card["salvaged"], "salvage_unknown")
                return 0
            if name in VARIABLES and item.get("element_type") == "Object":
                return self.card["variables"].setdefault(name, [])
        if item.get("scope") == "local":
            if item["var"] == "Temp_text_Variable" and item["var"] in self.values:
                return self.values[item["var"]]
            if item["var"] in ("CallFunc_SpawnCardinHandbySide_spawnedCardID",
                               "CallFunc_SpawnCardonBattlefield_spawnedCardID"):
                require(item["var"] not in self.values, "consumed_spawn_result")
                return None
        if item.get("ctx") == ARRAY and item.get("call") in ("Array_IsNotEmpty", "Array_Add"):
            values = [self.expr(s) for s in item["args"]]
            require(type(values[0]) is list, "not_an_array")
            if item["call"] == "Array_IsNotEmpty":
                return bool(values[0])
            require(len(values) == 2 and self.m.state.get(values[1])["zone"] == self.card["owner"]
                    and values[1] not in values[0], "invalid_selection")
            values[0].append(values[1])
            return len(values[0])-1
        return super().expr(item)

    def math(self, fn, args):
        if fn == "EqualEqual_ObjectObject":
            require(len(args) == 2, "unknown_identity_test")
            return self.m.state.get(args[0])["id"] == self.m.state.get(args[1])["id"]
        if fn == "Conv_IntToText":
            check(args[1:], [False, True, 1, 324], "unverified_text_format")
            require(type(args[0]) is int and 0 <= args[0] < 10, "unknown_display")
            return str(args[0])
        return super().math(fn, args)

    def call(self, step):
        fn, pc, outputs = step["fn"], step["i"], step["outs"]
        slots = [o["param"] for o in outputs]
        require(slots == sorted(set(slots)) and all(
                step["args"][o["param"]].get("var") == o["slot"]
                and step["args"][o["param"]]["scope"] == "local" for o in outputs), "unbound_output")
        args = [self.expr(v) for i, v in enumerate(step["args"]) if i not in slots]
        if step["op"] == "math":
            result = self.math(fn, args)
        else:
            target, receiver = step.get("recv"), None
            if fn in LIBRARY:
                require(target == dict(var="cardFunction", scope="instance"), "unbound_library:" + fn)
                receiver = self.uid
            elif fn in ("Array_Get", "Array_Clear"):
                check(target, ARRAY, "wrong_array_library")
            elif fn in CARDS:
                require(target is not None, "unknown_card_receiver")
                receiver = self.m.state.get(self.expr(target))["id"]
            else:
                require(fn in SELF and target is None, "unconfirmed_receiver:" + fn)
            result = self.m.invoke(self, fn, args, pc, receiver)
            state = self.m.state.data
            self.m.calls.append(dict(entry=self.entry, source=self.uid, receiver=receiver, pc=pc, fn=fn,
                                     handled=True, inputs=deepcopy(args), result=deepcopy(result),
                                     seed=state["seed"], cursor=state["cursor"]))
        if result is None:
            require(fn in NONE, "missing_result:" + fn)
            return
        if not outputs:
            require(fn in (SPAWN_FN, BOARD, SPECIFIC), "missing_output:" + fn)
            return
        values = [result] if len(slots) == 1 else result
        for out, value in zip(outputs, values, strict=True):
            self.values[out["slot"]] = value
            self.m.stores.append(dict(entry=self.entry, pc=pc, slot=out["slot"], value=deepcopy(value)))


class Replay(HandReplay):
    def program(self, uid, entry, named, inputs=None, depth=0):
        if self.scene["event"] == REAPPLY:
            return super().program(uid, entry, named, inputs, depth)
        model = self.prepared["models"][self.state.cards[uid]["name"]]
        p = model["code"]
        local = entry in p.get("locals", {})
        require(depth == 0 and not local and entry in p["entrypoints"], "unbound_program")
        steps = p["locals"][entry] if local else p["steps"]
        indices = {s["i"]: i for i, s in enumerate(steps)}
        require(len(indices) == len(steps), "ambiguous_address")
        frame = Frame(self, uid, entry, named, model, depth)
        self.programs += 1
        pos = 0 if local else indices[p["entrypoints"][entry]]
        stack = [steps[0]["to"]] if pos and steps[0]["op"] == "pushFlow" else []
        while len(self.trace) < 4096:
            step = steps[pos]
            op = step["op"]
            self.trace.append(dict(entry=entry, source=uid, pc=step["i"]))
            pos += 1
            if op == "return":
                require(not local, "unsupported_local")
                return None
            if op in ("jumpIfNot", "popFlowIfNot"):
                decision = frame.expr(step["cond"])
                require(type(decision) is bool, "untyped_branch")
                if decision:
                    continue
            if op in ("jumpIfNot", "jump"):
                pos = indices[step["to"]]
            elif op in ("popFlowIfNot", "popFlow"):
                pos = indices[stack.pop()]
            elif op == "pushFlow":
                stack.append(step["to"])
            elif op == "set":
                value = frame.expr(step["src"])
                if step["dst_scope"] == "instance":
                    expected = {"seenFound": bool, "Cards": list, "affectedCardID": int, "count": int,
                                "tempCard": dict, "tmpCardInLoop": dict, "oldAdjacentCardIDs": list}
                    require(type(value) is expected.get(step["dst"]), "unconfirmed_write")
                    frame.card["variables"][step["dst"]] = deepcopy(value)
                else:
                    require(step["dst_scope"] == "local", "unbound_assignment")
                    frame.values[step["dst"]] = value
            elif op in ("call", "math"):
                frame.call(step)
            else:
                raise ValueError("unverified_instruction:" + op)
        raise ValueError("unbounded_trigger")

    def verify(self, row):
        check(row["moves"], self.moves, "mismatch:moves")
        return Base.verify(self, row)

    def invoke(self, frame, fn, args, pc, receiver):
        if self.scene["event"] == REAPPLY:
            return super().invoke(frame, fn, args, pc, receiver)
        uid, state = frame.uid, self.state
        c = state.cards[receiver if receiver is not None else uid]
        if fn in ("IsUnit", "IsLocatedOnBoard", "IsLocatedInHand", "IsLocatedInDeck", "GetCardFromID"):
            return super().invoke(frame, fn, args, pc, receiver)
        if fn in ("GetLocationCardBySide", "IsSideActive", "GetOppositeSide", "GetCardsOnBoardBySide",
                  "GetCardsInHandBySide", "Array_Get", "JSON_GetInt", "JSON_GetBool", "PersistCustomFields",
                  "GetTurnNumber", "IsUnrevealedCovertCard", "DamageCard", "ChangeDefense"):
            result = Core.invoke(self, frame, fn, args, pc)
            if fn == "ChangeDefense":
                hq = state.get(args[0])
                require(hq["name"] == "fixture_hq", "defense_not_hq")
                state.data["hq"][hq["owner"]-1] = hq["defense"]
            return result
        if fn == "IsTank":
            return c["kind"] == "tank"
        if fn == "IsBomber":
            return c["kind"] == "bomber"
        if fn == "getTotalDefense":
            return c["defense"]
        if fn == "GetAllCards":
            require(not args, "wrong_all_cards")
            return [ref(i) for i in state.cards]
        if fn == "JSON_GetIntArray":
            check(args, [ref(uid), self.desc["field"]["key"]], "unknown_array")
            value = c["fields"].get(args[1])
            if value is None:
                return [[], False]
            check(value, dict(type=5, value="2"), "unknown_adjacent_target")
            return [[2], True]
        if fn == "ChangeAttack":
            check(args, [ref(2), 31, 0, 4, False], "unverified_removal")
            target = state.cards[2]
            check(target["buffs"], [dict(id=31, temporary=True, attack=2, defense=0, operation=0, cost=0)],
                  "unknown_buff_source")
            target["attack"] -= 2
            target["buffs"].clear()
            return self.scalar(fn, uid)
        if fn == "GetAllCardsInFrontline":
            check(args, [False], "unverified_frontline")
            require(all(x["zone"] != 7 for x in state.cards.values()), "unmeasured_frontline")
            return []
        if fn == "MakeCardRetreat":
            check(args, [[], uid], "unmeasured_retreat")
            return None
        if fn == "GetDeckByside":
            check(args, [c["owner"]], "unexpected_deck")
            return list(state.data["decks"][args[0]-1])
        if fn == "GetTotalKreditsLostThisBattle":
            check(args, [c["owner"]], "unverified_losses")
            return state.data["exits"]["lost"][args[0]-1]
        if fn == "GetDestroyedCardsIDsThisBattle":
            require(not args, "unverified_history")
            return list(state.data["exits"]["all"])
        if fn == "Array_Clear":
            check(args, [[]], "nonempty_array")
            return None
        if fn == "GetRandomCard":
            require(args[1] is False and args[0], "unknown_candidate_order")
            return state.pick(args[0], fn)
        if fn == "ShowNotification":
            require(args[0] == c["owner"] and type(args[1]) is str and args[1], "invalid_message")
            self.assumptions.add("notification_only")
            return None
        if fn == "AddNumberToText":
            check(args, [uid, args[1], 0], "unknown_display")
            require(type(args[1]) is str and args[1].isdigit() and len(args[1]) == 1, "unknown_counter")
            if self.enabled:
                text = " (" + args[1] + ")"
                self.effects.append(dict(fn=fn, source=uid, target=uid, input=args[1], style=0, observer=False,
                                         before=self.display, suffix=text, readback=text, written=True,
                                         forced=int(self.high), original_null=True, during_play=True))
                self.display = text
                return int(self.high)
            return None
        if fn == "JSON_Clear":
            check(args, [ref(uid), args[1]], "wrong_clear_source")
            return c["fields"].pop(args[1], None) is not None
        if fn in ("JSON_SetInt", "JSON_SetBool"):
            card, key, val = args
            target = state.get(card)
            require(key and type(val) is (bool if fn == "JSON_SetBool" else int), "untyped_counter")
            target["fields"][key] = dict(type=4 if fn == "JSON_SetBool" else 3, value=str(int(val)))
            if self.enabled:
                self.effects.append(dict(fn=fn, target=target["id"], typed=True, value=val, written=True))
                return True
            return None
        if fn == "JSON_AddToIntArray":
            check(args, [ref(uid), args[1], 51], "unverified_history_write")
            key = args[1]
            require(key and key not in c["fields"], "duplicate_history")
            c["fields"][key] = dict(type=5, value="51")
            if self.enabled:
                self.effects.append(dict(fn=fn, target=uid, key=key, before=[], input=[51], typed=True,
                                         value=[51], written=True, returned=True, original_null=True))
                return True
            return None
        if fn == COST:
            check(args[1:], [uid, -1, 1, False], "wrong_discount")
            target = state.get(args[0])
            require(target["owner"] == c["owner"] and target["zone"] in (c["owner"], c["owner"]+2)
                    and not target["buffs"] and target["cost"] == target["base_cost"] > 0, "unsupported_discount")
            target["buffs"].append(dict(id=uid, temporary=False, attack=0, defense=0, operation=0, cost=-1))
            target["cost"] -= 1
            target["base_cost"] -= 1
            return self.scalar(fn, uid)
        if fn in (ADD, REMOVE):
            check(args, [["subtype.navy"], 6, uid] + ([False] if fn == REMOVE else []), "invalid_tag_target")
            fields = state.cards[6]["fields"]
            expected = dict(type=2, value="subtype.navy")
            if fn == ADD:
                require(not fields, "unknown_initial_tag")
                fields["__customGameplayTags"] = expected
            else:
                check(fields.pop("__customGameplayTags"), expected, "missing_tag")
            return self.scalar(fn, uid, numeric=True)
        if fn == "ChangeFrontlineLimiter":
            check(args, [uid, frame.entry != "OnEnterPlay"], "unknown_limiter")
            state.data["exits"].update(limiters=[] if args[1] else [uid], capacity=5 if args[1] else 2)
            return self.scalar(fn, uid, numeric=True)
        if fn in ("RemoveGameplayRestriction", "AddGameplayRestriction"):
            add = fn == "AddGameplayRestriction"
            side = c["owner"]
            check(args, [side, 5, uid, 9999 if add else False], "unknown_restriction")
            state.data["exits"]["restrictions"] = [dict(owner=side, kind=5, source=uid, turns=9999)] if add else []
            state.data["exits"]["restricted"][side-1] = add
            return None if add else False
        if fn in ("GiveImmune", "RemoveImmune"):
            add = fn == "GiveImmune"
            check(args, [1, uid] + ([] if add else [False]), "wrong_immunity_target")
            state.cards[1]["words"] = ["Immune"] if add else []
            return self.scalar(fn, uid)
        return self.operation(frame, fn, args)
