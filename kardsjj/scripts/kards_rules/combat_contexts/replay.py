"""Evaluate combat event programs independently, retaining the actual receiver at each call."""
from copy import deepcopy

from ..bytecode import require
from ..draw_contexts.replay import Frame as BaseFrame, Replay as BaseReplay
from ..reveal_contexts.state import check, ref
from .declarations import AFTER, ALIVE, BEFORE, BOARD, DRAW_FN, OTHER, RESET, RETREAT, SPAWN_FN, TAG, TEMP

LIBRARY = {"ChangeAttack", "ChangeDefense", "DamageCard", "DestroyCard", "GetLocationCardBySide",
           "JSON_SetBool", "PersistCustomFields", RETREAT, SPAWN_FN, BOARD, DRAW_FN, RESET, TEMP}
QUERIES = {"IsUnit", "IsLocatedOnBoard", "IsPinned", "IsVeteran", "getAndDecryptAttack", "getTotalHeavyArmor",
           "HasCustomAbility", TAG}
SELF = {"IsLocatedOnBoard", "IsSideActive", "getTotalHeavyArmor", "getAndDecryptAttack"}
VOID = {"ChangeAttack", "ChangeDefense", "DamageCard", "DestroyCard", RESET, RETREAT, TEMP, "PersistCustomFields"}


class Frame(BaseFrame):
    def expr(self, value):
        if value.get("scope") == "local":
            var = value["var"]
            if var.startswith("K2Node_Event_"):
                name = var.removeprefix("K2Node_Event_")
                if name not in self.named:
                    if self.entry in (BEFORE, AFTER) and name == "defenderCard":
                        self.m.assumptions.add("defender_event_subject_alias")
                        return self.named["defender"]
                    if self.entry == ALIVE and name == "survivor":
                        self.m.assumptions.add("survivor_event_subject_alias")
                        return self.named["cardSurviving"]
                    if self.entry == OTHER and name == "attackerCard":
                        self.m.assumptions.add("attacker_event_subject_alias")
                        return self.named["attacker"]
                    if self.entry == OTHER and name == "defenderCard" and self.uid == 9001:
                        # The observed VM uses the event actor here. The child is
                        # created after damage and cannot equal either combatant.
                        require(self.uid not in (self.named["attacker"]["id"], self.named["defender"]["id"]),
                                "ambiguous_new_recipient")
                        self.m.assumptions.add("bystander_alias_false_for_both_combatants")
                        return self.named["attacker"]
                    raise ValueError("unconfirmed_event_subject")
            if var.startswith("CallFunc_Spawn") and var.endswith(("spawnedCardID", "spawnedCardID_1")):
                require(var not in self.values, "consumed_creation_result")
                return None
        if value.get("scope") == "instance":
            key = value["var"]
            if "ctx" not in value and key in self.card["variables"]:
                return self.card["variables"][key]
            if "ctx" in value and key in ("cardsGivingImmunity", "locationNumber", "attackBuff"):
                c = self.m.state.get(self.expr(value["ctx"]))
                if key == "cardsGivingImmunity":
                    require("Immune" not in c["words"] and not c["abilities"], "unbound_immunity")
                    return []
                return c["slot" if key == "locationNumber" else "extra"]
        if value.get("struct") == "/Script/GameplayTags.GameplayTag":
            check(value["array"], [dict(name=self.m.desc["tag"])], "unresolved_subtype")
            return [self.m.desc["tag"]]
        return super().expr(value)

    def math(self, fn, args):
        if fn == "GetStaticCard":
            check(args, [self.m.defender["name"]], "wrong_definition")
            require(self.m.desc["kind"] == "strip" and self.m.defender["id"] == 52, "unknown_static_target")
            return ref(0)
        return super().math(fn, args)

    def call(self, step):
        fn, pc, outs = step["fn"], step["i"], step["outs"]
        slots = [o["param"] for o in outs]
        require(slots == sorted(set(slots)) and len({o["slot"] for o in outs}) == len(outs), "unbound_output")
        for o in outs:
            value = dict(step["args"][o["param"]])
            if "element_type" in value:
                require(fn == DRAW_FN and value.pop("element_type") == "Int", "unknown_array")
            check(value, dict(var=o["slot"], scope="local"), "unbound_output")
        args = [self.expr(x) for i, x in enumerate(step["args"]) if i not in slots]
        helper = fn in self.decl["code"].get("locals", {})
        if step["op"] == "math":
            result = self.math(fn, args)
        else:
            recv = step.get("recv")
            receiver = None
            if helper:
                code = self.decl["code"]
                require(not recv and not outs and not code["local_outputs"][fn], "unbound_helper_result")
                params = dict(zip(code["local_inputs"][fn], args, strict=True))
                self.m.program(self.uid, fn, {}, params, self.depth+1)
                self.m.diagnostics["<local-ran:" + fn + ">"] += 1
                result = None
            else:
                if fn in LIBRARY:
                    check(recv, dict(var="cardFunction", scope="instance"), "unbound_library")
                    receiver = self.uid
                elif fn in QUERIES and recv is not None:
                    obj = self.expr(recv)
                    if obj == ref(0) and fn == "getAndDecryptAttack":
                        receiver = 0
                    else:
                        receiver = self.m.state.get(obj)["id"]
                else:
                    require(fn in SELF and recv is None, "unconfirmed_receiver:" + fn)
                result = self.m.invoke(self, fn, args, pc, receiver)
            data = self.m.state.data
            self.m.calls.append(dict(entry=self.entry, pc=pc, receiver=receiver, source=self.uid, fn=fn,
                                     inputs=deepcopy(args), result=deepcopy(result), handled=True,
                                     seed=data["seed"], cursor=data["cursor"]))
        if result is None:
            require(fn in VOID or helper, "missing_result:" + fn)
            return
        if not outs:
            require(fn in (SPAWN_FN, BOARD), "missing_output_slot")
            return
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
        if receiver == 0:
            require(fn == "getAndDecryptAttack" and not args, "unknown_template_query")
            return state.profiles[self.defender["name"]]["stats"]["attack"]
        c = state.cards[receiver if receiver is not None else uid]
        if fn == "IsLocatedOnBoard":
            require(not args, "unverified_location_test")
            return c["zone"] in (5, 6, 7)
        if fn == "IsUnit":
            require(not args, "unknown_unit_test")
            return c["kind"] in ("infantry", "fighter", "bomber", "tank", "artillery")
        if fn == "IsSideActive":
            check(args, [c["owner"]], "wrong_team")
            return state.data["active"] == c["owner"]
        if fn == "HasCustomAbility":
            check(args, ["cantRetreat"], "unknown_retreat_predicate")
            require(not c["abilities"] and not state.profiles[c["name"]]["innate_abilities"], "custom_ability")
            return False
        if fn == "IsPinned":
            require(not args and receiver == self.defender["id"], "wrong_pin_target")
            return c["pinned"] > 0
        if fn == "IsVeteran":
            require(receiver == self.defender["id"] and not c["name"].endswith("_vet") and not c["words"]
                    and not self.prepared["models"][c["name"]]["code"], "unconfirmed_veteran")
            check(args, [False], "unknown_veteran_query")
            return False
        if fn == TAG:
            check(args, [[self.desc["tag"]]], "unresolved_tag")
            require(c is self.attacker and not c["words"], "unexpected_tag_source")
            return c["fields"].get("__customGameplayTags") == dict(type=2, value=self.desc["tag"])
        if fn == "GetLocationCardBySide":
            check(args, [self.scene["owner"]], "unknown_location")
            return [ref(1), 1]
        if fn in ("getTotalHeavyArmor", "getAndDecryptAttack"):
            require(not args, "unexpected_card_arguments")
            return c["armor" if fn == "getTotalHeavyArmor" else "attack"]
        if fn in ("ChangeAttack", "ChangeDefense"):
            require(any(q["index"] == pc and q["fn"] == fn for q in frame.decl["proofs"]), "unbound_change_output")
            target, source, n, duration, hidden = args
            require(source == uid == 31 and hidden is False and type(n) is int
                    and duration in (1, 2), "unverified_modifier")
            affected = state.get(target)
            if duration == 2:
                require(fn == "ChangeAttack" and affected is self.defender and n >= 0, "invalid_replacement")
                n -= affected["attack"]
            state.adjust(affected, source, "attack" if fn == "ChangeAttack" else "defense", n, False)
            return self.scalar(fn, uid)
        if fn == TEMP:
            check(args, [ref(uid), uid, 1], "wrong_temporary_modifier")
            state.adjust(c, uid, "attack", 1, True)
            return None
        if fn == RESET:
            check(args, [uid, uid], "wrong_refresh")
            require(c is self.attacker and c["attacks"] == 1 and c["remaining"] == 0, "unknown_attack_quota")
            c.update(moved=False, attacked=False, attacks=0, remaining=1)
            return self.scalar(fn, uid, numeric=True)
        return self.operation(frame, fn, args)
