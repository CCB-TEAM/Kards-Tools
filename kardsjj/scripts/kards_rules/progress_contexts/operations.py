"""Independent parent-action, ordered event and per-instance model for the tested paths."""
from copy import deepcopy

from ..bytecode import require
from ..movement_contexts.operations import Position as Board
from ..reveal_contexts.replay import Replay as Base
from ..reveal_contexts.state import check, ref
from .declarations import ACTIONS, ATTACK, BEFORE, DEFENSE, DRAW_FN, LOCAL, PREVENT, SLOT, SPAWN, TEMP, VETERAN
from .replay import Replay


class Position(Board):
    def __init__(self, profiles, scene, seed):
        super().__init__(profiles, dict(scene, budget=0, prior_list=None, prior_zero=None, new_unit=False,
                                      revealed=False, already_moved=False), seed, None)
        require(0 <= scene["maximum"] <= 24, "invalid_limit")
        self.data.update(expires={}, destroyed=[], kredits=[0, 0], maximum=[scene["maximum"]]*2)
        if scene["target_suppressed"]:
            t = self.cards[scene["target"]]
            t.update(words=sorted(t["words"]+["Suppressed"]))
        for i in scene["wounded"]:
            c = self.cards[i]
            require(c["defense"] > 1 and c["kind"] != "location" and c["zone"] in (5, 6, 7), "invalid_wound")
            c["defense"] -= 1

    def add(self, uid, name, owner, zone, slot):
        c = super().add(uid, name, owner, zone, slot)
        c["blitz"] = "Blitz" in c["words"]
        if c["kind"] != "location":
            c["abilities"] = deepcopy(self.profiles[name]["innate_abilities"])
        return c

    def adjust(self, c, source, field, amount, temporary=False):
        require(field in ("attack", "defense", "cost", "blitz") and type(amount) is int and amount != 0
                and source in self.cards and c["defense"] > 0, "unsupported_modifier")
        buff = next((b for b in c["buffs"] if b["id"] == source and b["temporary"] == temporary), None)
        if buff is None:
            buff = dict(id=source, temporary=temporary, attack=0, defense=0, operation=0, cost=0, blitz=0)
            c["buffs"].append(buff)
        buff[field] += amount
        if field == "blitz":
            require("Blitz" not in c["words"] and buff["blitz"] in (0, 1), "conflicting_blitz")
            sources = c["abilities"].setdefault("blitz", [])
            if amount == 1:
                sources.append(source)
            else:
                sources.remove(source)
                if not any(buff[k] for k in ("attack", "defense", "operation", "cost")):
                    c["buffs"].remove(buff)
            c["blitz"] = bool(sources)
        elif field == "cost":
            c["base_cost"] += amount
            c["cost"] += amount
            require(c["cost"] >= 0, "negative_cost")
        elif field == "attack":
            c["attack"] = max(0, c["attack"]+amount)
        else:
            c["defense"] += amount
            require(c["defense"] > 0, "unsupported_death")
            c["max"] = max(c["max"], c["defense"])
            if c["kind"] == "location":
                self.data["hq"][c["owner"]-1] = c["defense"]


class Model(Replay):
    def __init__(self, prepared, scene, seed, mode):
        super().__init__(prepared, scene, seed, mode)
        self.state = Position(prepared["profiles"], scene, seed)
        self.desc = prepared["tested"][scene["name"]]["events"][scene["event"]]
        self.observer = self.state.cards[31]
        self.target = self.state.cards[scene["target"]]
        self.issuer = scene["actor"]
        self.preparing = False
        self.depth = 0
        if scene["wounded"]:
            self.assumptions.add("prepared_damage")
        if scene["suppressed"] or scene["target_suppressed"]:
            self.assumptions.add("preexisting_suppression")
        if self.desc["refreshed"]:
            self.assumptions.add("current_client_and_catalog_override_old_stats")

    def window(self, source, entry, actor, args, named, *, inputs=None):
        require(self.depth <= 1, "unsupported_reentry")
        muted = self.scene["muted"] and source == 31 and entry == self.scene["event"] and not self.preparing
        w = dict(entry=entry, actor=actor, source=source, controller=self.state.cards[source]["owner"],
                 muted=muted, inputs=inputs, wanted=LOCAL[entry][1] if entry in LOCAL else None, args=args, named=named,
                 start=len(self.trace), begin=len(self.calls), first_store=len(self.stores), before=deepcopy(self.state.data))
        self.depth += 1
        outcome = {} if muted else self.program(source, entry, named, inputs)
        self.depth -= 1
        if entry in LOCAL and not muted:
            require(set(LOCAL[entry][1]) == outcome.keys() and type(outcome["stopAction"]) is bool
                    and type(outcome.get("newDefenseToAdd", 0)) is int, "unknown_interceptor_outputs")
        w.update(end=len(self.trace), finish=len(self.calls), last_store=len(self.stores), outputs=outcome,
                 after=deepcopy(self.state.data))
        self.events.append(w)
        return outcome

    def ability(self, event):
        decl = self.prepared["models"][self.observer["name"]]
        return "Suppressed" not in self.observer["words"] and event in decl["tags"]

    def promote(self, c):
        if c["zone"] not in (5, 6, 7) or c["name"] != self.desc["base"] or "Veteran" in c["words"]:
            return
        profile = self.prepared["profiles"][self.desc["variant"]]
        vt = profile["stats"]
        require(not c["buffs"] and c["defense"] == c["max"] and vt["operation_cost"] == c["operation"]
                and all(w in ("Blitz", "Shock", "Ambush", "Suppressed") for w in c["words"]),
                "unsupported_transformation")
        c["fields"]["veteran"] = dict(type=4, value="1")
        words = set(profile["keywords"]) | {"Veteran"} | (set(c["words"]) & {"Suppressed"})
        c.update(attack=vt["attack"], defense=vt["defense"], max=vt["defense"], words=sorted(words),
                 effect_type=profile["effect_type"], blitz="Blitz" in words)
        if c["id"] != 31 and "Suppressed" not in words and self.ability(VETERAN):
            self.window(31, VETERAN, c["id"], [ref(c["id"])], dict(card=ref(c["id"])))

    def attack_change(self, amount, issuer, temp=False):
        if not amount:
            return
        self.state.adjust(self.observer, issuer, "attack", amount, temp)
        self.window(31, ATTACK, 31, [ref(31), amount, issuer],
                    dict(cardChanged=ref(31), changedAmount=amount, instigatorID=issuer))
        if temp:
            issuers = self.state.data["expires"].setdefault("0", [])
            if issuer not in issuers:
                issuers.append(issuer)

    def defense_change(self, amount):
        if not amount:
            return
        c, event = self.target, self.desc["event"]
        tid = c["id"]
        if amount > 0 and event in LOCAL and self.ability(event):
            params = dict(zip(LOCAL[event][0], [ref(tid), amount], strict=True))
            result = self.window(31, event, tid, [], {}, inputs=params)
            if result.get("stopAction"):
                return
            amount = result.get("newDefenseToAdd", amount)
        if amount:
            self.state.adjust(c, self.issuer, "defense", amount)
        if amount > 0 and "Suppressed" not in c["words"] and self.ability(DEFENSE):
            self.window(31, DEFENSE, tid, [ref(tid), amount], dict(defenseGained=amount, cardGainingDefense=ref(tid)))

    def operation(self, frame, fn, args, pc):
        state, uid = self.state, frame.uid
        require(uid == 31, "unsupported_nested_change")
        if fn in ("ChangeAttack", "ChangeDefense", "ChangeKreditCost"):
            target, issuer, n, mode, hidden = args
            require(issuer == uid and mode == 1 and hidden is False and type(n) is int
                    and any(p["fn"] == fn and p["index"] == pc for p in frame.decl["proofs"]),
                    "unknown_modifier")
            state.adjust(state.get(target), uid, {"ChangeAttack": "attack", "ChangeDefense": "defense",
                                                 "ChangeKreditCost": "cost"}[fn], n)
            return self.scalar(fn, uid)
        if fn == "MakeVeteran":
            check(args, [ref(uid)], "wrong_veteran")
            self.promote(self.observer)
            return self.scalar(fn, uid, numeric=True)
        if fn == TEMP:
            check(args, [ref(uid), uid, 1], "unknown_temporary")
            self.attack_change(1, uid, True)
            return None
        if fn == "GiveBlitz":
            check(args, [uid, uid], "wrong_blitz_target")
            state.adjust(self.observer, uid, "blitz", 1)
            return None
        if fn == "RemoveBlitz":
            check(args, [uid, uid, False], "wrong_blitz_source")
            if self.observer["abilities"].get("blitz"):
                state.adjust(self.observer, uid, "blitz", -1)
            return self.scalar(fn, uid)
        if fn == "DamageCard":
            c = state.get(args[0])
            check(args[2:], [uid, False, False, False], "unknown_damage")
            require(c["zone"] in (5, 6, 7) and not c["armor"] and type(args[1]) is int
                    and c["defense"] > args[1] > 0, "uncontrolled_damage")
            before = c["defense"]
            c["defense"] -= args[1]
            if c["kind"] == "location":
                state.data["hq"][c["owner"]-1] = c["defense"]
            if self.enabled:
                self.effects.append(dict(fn=fn, target=c["id"], on_board=True, before=before, after=c["defense"],
                                         destroyed=False))
                return False
            return None
        if fn == "FullyHealCard":
            c = state.get(args[0])
            require(args[1:] == [uid] and c["defense"] < c["max"], "not_wounded")
            amount = c["max"]-c["defense"]
            c["defense"] = c["max"]
            return [amount]
        team = self.scene["owner"]
        if fn == DRAW_FN:
            check(args, [uid, team, 1, False, False, 0.4000000059604645], "unexpected_draw")
            deck, hand = state.data["decks"][team-1], state.hand(team)
            require(deck == [6, 7] and len(hand) in (0, 9), "wrong_deck")
            state.cards[deck.pop(0)].update(zone=8 if hand else team+2, slot=0)
            return [6]
        if fn == SPAWN:
            child = self.observer["name"]
            check(args, [team, False, child, uid, None, False, -1, 0, False, False, True], "unknown_copy")
            slot = len(state.line(team+4))
            require(slot < 5, "overflow")
            c = state.add(9001, child, team, team+4, slot)
            c["entered"] = 9
            if self.enabled:
                self.requested.append(child)
                self.window(9001, "OnEnterPlay", 9001, [6], dict(Method=6))
                self.effects.append(dict(fn=fn, flag=True, spawner=uid, spawned=9001, method=6, trace=None))
                return 9001
            return ref(9001)
        raise ValueError("unbound_operation:" + fn)

    def evaluate(self, row):
        require("error" not in row and not row["custom"], "unknown_result")
        scene = self.scene
        event, tid, team, amount = scene["event"], scene["target"], scene["team"], scene["amount"]
        args = [tid] if event == VETERAN else [team if event == SLOT else tid, amount, self.issuer]
        check([row["mode"], row["scene"], row["actor"], row["fn"], row["args"], row["result"]],
              [self.mode, scene, self.issuer, ACTIONS[event], args, None], "incorrect_request")
        check(row["before"], self.state.data, "mismatch:fixture")
        if scene["prior_blitz"]:
            self.preparing = True
            self.attack_change(1, self.issuer)
            self.preparing = False
            require(self.observer["blitz"], "missing_prior_grant")
            check(row["prepared"], self.state.data, "mismatch:setup")
        else:
            require(row["prepared"] is None, "unexpected_setup")
        if event == SLOT:
            values = self.state.data["maximum"]
            values[team-1] = max(0, min(24, values[team-1]+amount))
            if "Suppressed" not in self.observer["words"]:
                self.window(31, SLOT, self.issuer, [ref(self.issuer), team, amount < 0],
                            dict(cardGivingKredit=ref(self.issuer), sideGaining=team, isNegativeGain=amount < 0))
        elif event == VETERAN:
            self.promote(self.target)
        elif event == ATTACK:
            self.attack_change(amount, self.issuer)
        else:
            self.defense_change(amount)
        return Base.verify(self, row)
