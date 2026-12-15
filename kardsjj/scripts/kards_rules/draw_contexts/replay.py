"""Replay the exercised branch independently, including local calls and explicit receivers."""
from collections import Counter

from ..bytecode import require
from ..counter_contexts.replay import Frame as CounterFrame
from ..reveal_contexts.operations import Model as Parent
from ..reveal_contexts.state import check, ref
from .declarations import (ALPINE, ATTEMPT, CIPHER, COST, DISCARD, DRAW_FN, SPAWN_FN)

QUERIES = {"IsLocatedOnBoard", "IsLocatedInHand", "IsLocatedInDeck", "IsOrder", "IsUnit", "IsGotcha",
           "getAndDecryptKredit", "getTotalKreditCost", "isBuffedByCard", "IsExile"}
LIBRARY = {"GetCardFromID", "GetTurnNumber", "JSON_GetBool", "DrawSpecificCardFromDeckBySide", DRAW_FN,
           SPAWN_FN, COST, CIPHER, ALPINE, "PlayCardDirectlyFromHand", "SpawnCardOnBattlefield", "AddToBattleLog"}


class Frame(CounterFrame):
    def expr(self, item):
        if item.get("scope") == "instance" and "ctx" in item:
            c = self.m.state.get(self.expr(item["ctx"]))
            if item["var"] == "faction":
                return c["faction"]
            if item["var"] == "isSalvaged":
                return c["salvaged"]
            if item["var"] == "hasCovert":
                return "Covert" in c["words"]
        if item.get("scope") == "local":
            if item["var"] in ("Temp_text_Variable", "Temp_text_Variable_1"):
                return None
            if item["var"] == "K2Node_Event_discardedCard" and self.entry == DISCARD:
                # Pinned VM falls back to the event subject for this alias.
                self.m.assumptions.add("discard_subject_alias")
                return self.named["cardDiscarded"]
        return super().expr(item)

    def math(self, fn, args):
        if fn == "EnumCompareFaction":
            require(len(args) == 2 and all(type(v) is int and 1 <= v <= 12 for v in args), "unknown_faction")
            return int(args[0] != args[1])
        if fn == "NotEqual_IntInt":
            require(len(args) == 2 and all(type(v) is int for v in args), "unknown_integer")
            return args[0] != args[1]
        return super().math(fn, args)

    def call(self, step):
        fn, pc, declared = step["fn"], step["i"], step["outs"]
        slots = [out["param"] for out in declared]
        require(slots == sorted(set(slots)) and all(
            step["args"][o["param"]].get("var") == o["slot"] and step["args"][o["param"]]["scope"] == "local"
            for o in declared), "unbound_slot")
        args = [self.expr(v) for i, v in enumerate(step["args"]) if i not in slots]
        if step["op"] == "math":
            result = self.math(fn, args)
        else:
            target = step.get("recv")
            receiver = None
            if fn in LIBRARY:
                require(target == dict(var="cardFunction", scope="instance"), "wrong_library")
                receiver = self.uid
            elif fn in QUERIES:
                if target is not None:
                    receiver = self.m.state.get(self.expr(target))["id"]
            else:
                require(target is None, "unconfirmed_receiver")
            if fn in self.decl["code"].get("locals", {}):
                inputs = self.decl["code"]["local_inputs"][fn]
                result = self.m.program(self.uid, fn, {}, dict(zip(inputs, args, strict=True)), self.depth+1)
                self.m.diagnostics["<local-ran:" + fn + ">"] += 1
            else:
                result = self.m.invoke(self, fn, args, pc, receiver)
            state = self.m.state.data
            self.m.calls.append(dict(entry=self.entry, source=self.uid, receiver=receiver, pc=pc, fn=fn,
                                     handled=True, inputs=args, result=result, seed=state["seed"], cursor=state["cursor"]))
        if result is None:
            require(not declared or fn in (COST, CIPHER, ALPINE), "missing_result")
            return
        if not declared:
            require(fn in ("SpawnCardOnBattlefield", "DrawSpecificCardFromDeckBySide"), "missing_slot")
            return
        values = [result] if len(slots) == 1 else result
        for out, value in zip(declared, values, strict=True):
            self.values[out["slot"]] = value
            self.m.stores.append(dict(entry=self.entry, pc=pc, slot=out["slot"], value=value))


class Replay(Parent):
    def __init__(self, prepared, scene, seed, mode):
        self.prepared, self.scene, self.mode = prepared, scene, mode
        self.enabled, self.high = mode in ("spawn0", "spawn1"), mode == "spawn1"
        self.exile = []
        self.trace, self.calls, self.stores, self.effects, self.requested = [], [], [], [], []
        self.diagnostics, self.missing = Counter(), Counter()
        self.assumptions = set()
        self.programs, self.events = 0, []

    def program(self, source, entry, named, inputs=None, depth=0):
        decl = self.prepared["models"][self.state.cards[source]["name"]]
        p = decl["code"]
        local = entry in p.get("locals", ())
        require(depth < 3 and local != (entry in p["entrypoints"]), "unbound_program")
        steps = p["locals"][entry] if local else p["steps"]
        if local:
            require(list(inputs) == p["local_inputs"][entry], "wrong_local_inputs")
        indices = {step["i"]: i for i, step in enumerate(steps)}
        require(len(indices) == len(steps), "ambiguous_address")
        frame = Frame(self, source, entry, named, decl, depth)
        frame.values.update(inputs or {})
        self.programs += 1
        pos = 0 if local else indices[p["entrypoints"][entry]]
        stack = [steps[0]["to"]] if pos and steps[0]["op"] == "pushFlow" else []
        while len(self.trace) < 2048:
            step = steps[pos]
            op = step["op"]
            self.trace.append(dict(entry=entry, source=source, pc=step["i"]))
            pos += 1
            if op == "return":
                if local and entry == ATTEMPT:
                    value = frame.values["cancelDiscard"]
                    require(type(value) is bool, "untyped_cancel_discard")
                    return dict(cancelDiscard=value)
                require(not local or not p["local_outputs"][entry], "unknown_local_result")
                return None
            if op in ("jumpIfNot", "popFlowIfNot"):
                decision = frame.expr(step["cond"])
                require(type(decision) is bool, "untyped_condition")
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
                    require(step["dst"].lower() in ("tempcardid", "tempcard", "tmpcard"),
                            "unconfirmed_instance_write")
                    frame.card["variables"][step["dst"]] = value
                else:
                    require(step["dst_scope"] == "local", "unbound_assignment")
                    frame.values[step["dst"]] = value
            elif op in ("call", "math"):
                frame.call(step)
            else:
                raise ValueError("unbound_instruction:" + op)
        raise ValueError("unbounded_trigger")

    def verify(self, row):
        require(not row["custom"], "opaque_name_read")
        check(row["exile"], self.exile, "exile_read_changed")
        return super().verify(row)

    def invoke(self, frame, fn, args, pc, receiver):
        c = self.state.cards[receiver if receiver is not None else frame.uid]
        uid = frame.uid
        if fn == "GetCardFromID":
            require(len(args) == 1 and type(args[0]) is int and args[0] in self.state.cards, "unknown_card_id")
            return ref(args[0])
        if fn in QUERIES:
            require(not args or fn == "isBuffedByCard", "non_unary_query")
            if fn == "IsLocatedOnBoard":
                return c["zone"] in (5, 6, 7)
            if fn == "IsLocatedInHand":
                return c["zone"] == c["owner"]+2
            if fn == "IsLocatedInDeck":
                return c["zone"] == c["owner"]
            if fn == "IsOrder":
                return c["kind"] == "order"
            if fn == "IsGotcha":
                return c["kind"] == "gotcha"
            if fn == "IsUnit":
                require(c["kind"] in ("infantry", "tank", "order", "gotcha", "artillery", "bomber", "fighter"),
                        "unknown_type")
                return c["kind"] not in ("order", "gotcha")
            if fn in ("getAndDecryptKredit", "getTotalKreditCost"):
                return c["base_cost" if fn == "getAndDecryptKredit" else "cost"]
            if fn == "isBuffedByCard":
                check(args, [31], "unknown_buff_probe")
                require(not c["buffs"], "unmodeled_buffs")
                return False
            if fn == "IsExile":
                key = c["name"]
                profile = self.prepared["profiles"][key]
                host = self.prepared["exile"]["hosts"].get(key)
                require(receiver == c["id"] and self.prepared["exile"]["status"] == "matched"
                        and host == profile.get("exile_faction"), "unconfirmed_exile_source")
                actual = self.mode != "native" and host is not None
                self.exile.append(dict(id=c["id"], key=key, exile_code=profile.get("exile_code"),
                                       exile_faction=host, prior=False, use_field=self.mode != "native", actual=actual))
                self.assumptions.add("experimental_exile_predicate" if self.mode != "native" else "legacy_exile_false")
                return actual
            raise ValueError("unverified_query:" + fn)
        if fn == COST:
            require(any(x["fn"] == fn and x["index"] == pc for x in frame.decl["proofs"]), "unbound_cost_result")
            card, source, delta, kind, hidden = args
            target = self.state.get(card)
            require(source == uid == 31 and type(delta) is int and type(kind) is int and kind in (0, 1)
                    and target["zone"] == target["owner"]+2 and not target["buffs"]
                    and (hidden is False or hidden is True and "Covert" in target["words"]),
                    "unverified_cost_adjustment")
            target["buffs"].append(dict(id=uid, temporary=kind == 0, attack=0, defense=0, operation=0, cost=delta))
            target["base_cost"] = max(0, target["base_cost"]+delta)
            target["cost"] = min(99, target["base_cost"])
            return self.scalar(fn, uid)
        if fn in (CIPHER, ALPINE):
            check(args, [args[0], uid, 1] if fn == CIPHER else [args[0], uid], "unknown_keyword_signature")
            target = self.state.get(ref(args[0]))
            require(target["zone"] == target["owner"]+2, "not_in_hand")
            if fn == CIPHER:
                require(target["cipher"] == 0, "cipher_already_set")
                target["cipher"] = 1
            else:
                require(set(target["words"]) <= {"Alpine"} and not target["buffs"], "keyword_interaction")
                target["words"] = ["Alpine"]
                target["fields"]["alpineGivers"] = dict(type=5, value=str(uid))
            self.assumptions.add("unused_number_perturbed")
            return self.scalar(fn, uid, numeric=True)
        if fn == "AddToBattleLog":
            check(args, [uid, uid, False, True], "unknown_log_marker")
            self.assumptions.add("log_not_replayed")
            return None
        if fn in ("GetTurnNumber", "GetOppositeSide", "JSON_GetBool"):
            return super().invoke(frame, fn, args, pc)
        return self.operation(frame, fn, args)
