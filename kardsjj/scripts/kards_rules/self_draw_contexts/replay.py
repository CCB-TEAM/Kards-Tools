"""Strict interpreter for invoked branches. All expected inputs come from current code or synthetic fixtures."""
from ..bytecode import require
from ..draw_contexts.declarations import COST, DRAW_FN
from ..draw_contexts.replay import Frame as HandFrame, Replay as HandReplay
from ..reveal_contexts.operations import Model as Core
from ..reveal_contexts.replay import Replay as Base
from ..reveal_contexts.state import check, ref
from .declarations import ADD, BLOCK, COPY, REMOVE, TAG

LIBRARY = {ADD, REMOVE, COST, DRAW_FN, "GetAllUnitsOnBoard", "GetAllCards", "GetCardsPlayedFromHandThisTurn",
           "GetCardFromID", "GetDeckByside", "GetTurnNumber", "JSON_GetBool", "JSON_GetInt", "JSON_SetInt",
           "JSON_SetBool", "JSON_Clear", "PersistCustomFields"}
QUERIES = {"getTotalOperationCost", "IsUnit", "IsSameSideUnit", "isBuffedByCard"}
PREDICATES = {"IsLocatedInHand", "IsLocatedOnBoard"}
TAG_FIELD = "__customGameplayTags"


class Frame(HandFrame):
    def expr(self, item):
        if item == dict(struct="/Script/GameplayTags.GameplayTag", array=[dict(name=TAG)]):
            return [TAG]
        if item.get("scope") == "instance" and "ctx" not in item:
            var = item["var"]
            if var in ("otherUnitPlayed", "affectedCardID") and var not in self.card["variables"]:
                self.m.assumptions.add("unset_instance_coercion")
                return False if var == "otherUnitPlayed" else 0
        return super().expr(item)

    def call(self, step):
        fn, pc, outs = step["fn"], step["i"], step["outs"]
        slots = [o["param"] for o in outs]
        require(slots == sorted(set(slots)) and all(
                step["args"][o["param"]].get("var") == o["slot"]
                and step["args"][o["param"]]["scope"] == "local" for o in outs), "unbound_output")
        args = [self.expr(v) for i, v in enumerate(step["args"]) if i not in slots]
        if step["op"] == "math":
            result = self.math(fn, args)
        else:
            target, receiver = step.get("recv"), None
            local = fn in self.decl["code"].get("locals", {})
            if fn in LIBRARY:
                require(target == dict(var="cardFunction", scope="instance"), "unbound_library")
                receiver = self.uid
            elif fn == "Array_Get":
                check(target, {"obj": "/Script/Engine.Default__KismetArrayLibrary"}, "wrong_array_library")
            elif fn in QUERIES:
                receiver = self.m.state.get(self.expr(target))["id"]
            elif local:
                require(target == {"self": True} and not args and not self.decl["code"]["local_inputs"][fn],
                        "unverified_local_receiver")
                receiver = self.uid
            else:
                require(fn in PREDICATES and target is None, "unconfirmed_receiver:" + fn)
            if local:
                result = self.m.program(self.uid, fn, {}, self.depth+1)
                self.m.diagnostics["<local-ran:" + fn + ">"] += 1
            else:
                result = self.m.invoke(self, fn, args, pc, receiver)
            state = self.m.state.data
            self.m.calls.append(dict(entry=self.entry, source=self.uid, receiver=receiver, pc=pc, fn=fn,
                                     handled=True, inputs=args, result=result, seed=state["seed"], cursor=state["cursor"]))
        if result is None:
            require(fn in (ADD, REMOVE, COST, "JSON_SetBool", "JSON_SetInt", "PersistCustomFields"),
                    "missing_result:" + fn)
            return
        values = [result] if len(slots) == 1 else result
        for out, value in zip(outs, values, strict=True):
            self.values[out["slot"]] = value
            self.m.stores.append(dict(entry=self.entry, pc=pc, slot=out["slot"], value=value))


class Replay(HandReplay):
    def program(self, uid, entry, named, depth=0):
        model = self.prepared["models"][self.state.cards[uid]["name"]]
        p = model["code"]
        local = entry in p.get("locals", {})
        require(depth < 3 and local != (entry in p["entrypoints"]), "unbound_program")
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
                if not local:
                    return None
                outputs = {k: frame.values[k] for k in p["local_outputs"][entry]}
                if entry == BLOCK:
                    require(type(outputs["blocked"]) is bool and all(isinstance(v, str)
                            for k, v in outputs.items() if k != "blocked"), "unknown_block_return")
                    return outputs
                value, = outputs.values()
                require(type(value) is bool, "untyped_local")
                return value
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
                    expected = {"dragonSlayerPlayed": bool, "otherUnitPlayed": bool, "affectedCardID": int}
                    require(type(value) is expected.get(step["dst"]), "unconfirmed_write")
                    frame.card["variables"][step["dst"]] = value
                else:
                    require(step["dst_scope"] == "local", "unbound_assignment")
                    frame.values[step["dst"]] = value
            elif op in ("call", "math"):
                frame.call(step)
            else:
                raise ValueError("unverified_instruction:" + op)
        raise ValueError("unbounded_trigger")

    def verify(self, row):
        require(not row["custom"], "opaque_name_read")
        for field in ("legality", "readings"):
            check(row[field], getattr(self, field), "mismatch:" + field)
        return Base.verify(self, row)

    def invoke(self, frame, fn, args, pc, receiver):
        uid, state = frame.uid, self.state
        c = state.cards[uid if receiver is None else receiver]
        if fn in PREDICATES or fn in ("GetCardFromID", "IsUnit"):
            return super().invoke(frame, fn, args, pc, receiver)
        if fn in ("Array_Get", "JSON_GetBool", "JSON_GetInt", "JSON_SetBool", "PersistCustomFields",
                  "GetTurnNumber", "GetAllUnitsOnBoard"):
            return Core.invoke(self, frame, fn, args, pc)
        if fn == "GetAllCards":
            require(not args, "wrong_all_cards")
            return [ref(k) for k in state.cards]
        if fn == "IsSameSideUnit":
            check(args, [frame.card["owner"]], "unknown_side")
            return c["owner"] == args[0] and c["kind"] in ("infantry", "artillery", "tank", "fighter", "bomber")
        if fn == "GetCardsPlayedFromHandThisTurn":
            require(not args and state.data["played"] in ([], [51]), "unknown_history")
            return list(state.data["played"])
        if fn == "isBuffedByCard":
            check(args, [uid], "wrong_issuer")
            require(receiver == uid and not c["buffs"], "unmeasured_buffs")
            return False
        if fn == "getTotalOperationCost":
            require(not args and c["zone"] == c["owner"]+4 and c["operation"] == c["raw"], "unknown_operation_cost")
            return c["operation"]
        if fn == COST:
            require(any(x["fn"] == fn and x["index"] == pc for x in frame.decl["proofs"]), "unbound_cost_result")
            check(args, [ref(uid), uid, -3, 0, False], "unverified_cost_parameters")
            require(receiver == uid and c["zone"] == c["owner"]+2 and c["cost"] == c["base_cost"] >= 3
                    and not c["buffs"], "unsupported_cost")
            c["buffs"].append(dict(id=uid, temporary=True, attack=0, defense=0, operation=0, cost=-3))
            c["cost"] -= 3
            c["base_cost"] -= 3
            return self.scalar(fn, uid)
        if fn == DRAW_FN:
            check(args, [51, c["owner"], 1, False, False, 0.4000000059604645], "wrong_draw_options")
            require(uid == 51 and c["name"] == self.scene["parent"], "wrong_previous_play")
            return [self.draw(c["owner"])]
        if fn == "GetDeckByside":
            check(args, [c["owner"]], "unexpected_deck")
            return list(state.data["decks"][args[0]-1])
        if fn == "JSON_Clear":
            check(args, [ref(uid), "affectedCardID"], "unknown_field")
            return c["fields"].pop("affectedCardID", None) is not None
        if fn == "JSON_SetInt":
            check(args, [ref(uid), "affectedCardID", state.data["decks"][c["owner"]-1][0]], "unknown_field_write")
            c["fields"]["affectedCardID"] = dict(type=3, value=str(args[2]))
            if self.enabled:
                self.effects.append(dict(fn=fn, target=uid, typed=True, value=args[2], written=True))
                return True
            return None
        if fn in (ADD, REMOVE):
            target = args[1]
            check(args, [[TAG], target, uid] + ([False] if fn == REMOVE else []), "tag_arguments")
            require(type(target) is int and target in (6, 7, 8) and state.cards[target]["owner"] == c["owner"],
                    "unbound_tag_target")
            fields = state.cards[target]["fields"]
            if fn == ADD:
                require(target == state.data["decks"][c["owner"]-1][0] and TAG_FIELD not in fields,
                        "not_fresh_deck_top")
                fields[TAG_FIELD] = dict(type=2, value=TAG)
            else:
                check(fields.pop(TAG_FIELD), dict(type=2, value=TAG), "tag_unavailable")
            return self.scalar(fn, uid, numeric=True)
        raise ValueError("unbound_operation:" + fn)
