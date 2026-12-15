"""Independent target legality, attack costs, combat sequence and per-card settlement."""
from copy import deepcopy

from ..bytecode import require
from ..movement_contexts.operations import Position as Board
from ..reveal_contexts.replay import Replay as Base
from ..reveal_contexts.state import check, ref
from .declarations import AFTER, ALIVE, BEFORE, BOARD, DRAW_FN, INTERRUPT, OTHER, RETREAT, SPAWN_FN, SURVIVE
from .replay import Replay

STRIKE_FIELDS = ("attackerCardID", "defenderCardID", "damageDefender", "damageAttacker",
                 "attackerAttackLeft", "defenderDefense")


class Position(Board):
    def __init__(self, profiles, scene, seed):
        super().__init__(profiles, dict(scene, prior_list=None, prior_zero=None, revealed=False, already_moved=False),
                         seed, None)
        self.data["combat"] = dict(all=[], turn=[], teams=[[], []], unit=False, aborted=False, expires={})
        a, t = self.cards[scene["actor"]], self.cards[scene["defender"]]
        require(a["owner"] != t["owner"] and a["kind"] != "location" and a["zone"] in (5, 6, 7)
                and a["defense"] > 0 and t["defense"] > 0, "invalid_actors")
        for unit, pinned in ((a, scene["pinned"]), (t, scene["disabled_target"])):
            if pinned:
                unit.update(pinned=1, words=sorted(unit["words"]+["Pinned"]))
        if scene["exhausted"]:
            a.update(ever=True, attacked=True, attacks=a["remaining"], remaining=0)
        if scene["prior_attack"]:
            self.adjust(t, 41, "attack", scene["prior_attack"], True)
        if scene["prior_tag"]:
            a["fields"]["__customGameplayTags"] = dict(type=2, value=scene["prior_tag"])

    def add(self, uid, name, owner, zone, slot):
        card = super().add(uid, name, owner, zone, slot)
        reach = 0 if name == "fixture_hq" else self.profiles[name]["stats"]["range"]
        card.update(attacked=False, ever=False, hit=False, pinned=0, reach=reach, extra=0)
        return card

    def adjust(self, c, uid, stat, amount, temporary):
        require(c["zone"] in (5, 6, 7) and uid in (31, 41) and abs(amount) == 1, "unknown_modifier")
        buff = next((b for b in c["buffs"] if b["id"] == uid and b["temporary"] == temporary), None)
        if buff is None:
            buff = dict(id=uid, temporary=temporary, attack=0, defense=0, operation=0, cost=0)
            c["buffs"].append(buff)
        buff[stat] += amount
        c[stat] += amount
        c["extra" if stat == "attack" else "max"] += amount
        if temporary:
            expiries = self.data["combat"]["expires"].setdefault("0", [])
            if uid not in expiries:
                expiries.append(uid)


class Model(Replay):
    def __init__(self, prepared, scene, seed, mode):
        super().__init__(prepared, scene, seed, mode)
        self.state = Position(prepared["profiles"], scene, seed)
        self.desc = prepared["tested"][scene["name"]]["events"][scene["event"]]
        self.attacker = self.state.cards[scene["actor"]]
        self.defender = self.state.cards[scene["defender"]]
        self.commands, self.strikes, self.moves = [], [], []
        self.blocked = None
        self.cost = self.attacker["operation"]
        self.aliases = []
        if scene["prior_tag"]:
            self.assumptions.add("explicit_subtype_not_verified_card_attribute")
        if scene["prior_attack"]:
            self.assumptions.add("prepared_temporary_attack")
        if scene["disabled_target"]:
            self.assumptions.add("previous_pin_explicit")
        if scene["suppressed"]:
            self.assumptions.add("preexisting_suppression")

    def window(self, source, entry, actor, args, named, *, inputs=None):
        muted = self.scene["muted"] and source == self.scene["subject"] and entry == self.scene["event"]
        muted = muted and actor == self.scene["trigger"]
        local = entry == INTERRUPT
        requested = ["stopAttack", "AttackedAndStopped"] if local else None
        w = dict(entry=entry, actor=actor, source=source, controller=self.state.cards[source]["owner"],
                 muted=muted, inputs=inputs, wanted=requested, args=args, named=named,
                 start=len(self.trace), begin=len(self.calls), first_store=len(self.stores), before=deepcopy(self.state.data))
        outcome = {} if muted else self.program(source, entry, named, inputs)
        if local and not muted:
            require(set(requested) == outcome.keys() and all(type(x) is bool for x in outcome.values()),
                    "unknown_interruption_flags")
        w.update(end=len(self.trace), finish=len(self.calls), last_store=len(self.stores), outputs=outcome,
                 after=deepcopy(self.state.data))
        self.events.append(w)
        return outcome

    def observes(self, c, event):
        if "Suppressed" in c["words"] or c["kind"] == "location":
            return False
        model = self.prepared["models"][c["name"]]
        return event in model["tags"] and model["code"] and event in (
            model["code"].get("locals", {}) if event == INTERRUPT else model["code"]["entrypoints"])

    def own(self, c, event):
        # The kernel still sends the unit's own survival event. Keep this
        # synthetic boundary separate from positive evidence.
        if ("Suppressed" in c["words"] and event != SURVIVE) or c["kind"] == "location":
            return False
        return event in (self.prepared["models"][c["name"]]["code"] or {}).get("entrypoints", {})

    def target_issue(self, c):
        a = self.attacker
        if c["owner"] == a["owner"] or c["zone"] not in (5, 6, 7) or c["defense"] <= 0:
            return "not_enemy_on_board"
        if self.state.data["kredits"][a["owner"]-1] < self.cost:
            return "insufficient"
        if a["kind"] not in ("bomber", "artillery") and c["guarded"]:
            return "protected"
        if 7 not in (a["zone"], c["zone"]) and a["reach"] < 2:
            return "out_of_range"
        if "Smokescreen" in c["words"]:
            return "obscured"
        return None

    def eligibility(self):
        a, data = self.attacker, self.state.data
        if a["owner"] != data["active"]:
            return "inactive"
        if a["remaining"] <= 0:
            return "exhausted"
        if a["entered"] == data["turn"] and "Blitz" not in a["words"]:
            return "new_unit"
        if a["pinned"]:
            return "pinned"
        return self.target_issue(self.defender)

    def move(self, card, zone, reason):
        old = card["zone"]
        card.update(zone=zone)
        self.state.refresh(old)
        if old == 7 and not self.state.line(7):
            self.state.data["front"] = 0
        self.moves.append({"id": card["id"], "from": old, "to": zone, "reason": reason, "slot": card["slot"],
                           "front": self.state.data["front"], "spent": self.state.data["spent"], "change_owner": False})

    def destroy(self, card):
        ledger = self.state.data["combat"]
        require(not ledger["all"] and card["zone"] in (5, 6, 7) and card["kind"] != "location"
                and "Destruction" not in card["words"], "unsupported_recursive_death")
        self.move(card, 8, "Destroyed")
        ledger["all"].append(card["id"])
        ledger["turn"].append(card["id"])
        ledger["teams"][card["owner"]-1].append(card["id"])
        ledger["unit"] = True

    def operation(self, frame, fn, args):
        state, uid, side = self.state, frame.uid, self.scene["owner"]
        if fn == "DestroyCard":
            check(args, [ref(self.defender["id"]), ref(uid)], "unknown_removal")
            require(self.defender["pinned"] and self.defender["defense"] > 0, "not_pinned_survivor")
            self.destroy(self.defender)
            return None
        if fn == "DamageCard":
            c = self.attacker
            check(args, [ref(c["id"]), 3, uid, False, False, False], "unexpected_pre_damage")
            require(not c["armor"] and not c["words"] and c["zone"] == 7, "unconfirmed_reaction_damage")
            before = c["defense"]
            c["defense"] -= 3
            killed = c["defense"] <= 0
            if killed:
                self.destroy(c)
            if self.enabled:
                self.effects.append(dict(fn=fn, target=c["id"], on_board=True, before=before, after=c["defense"],
                                         destroyed=killed))
                return killed
            return None
        if fn == RETREAT:
            check(args, [[ref(uid)], uid], "unexpected_retreat")
            card = state.cards[uid]
            require(card is self.defender and card["zone"] == side+4 and not state.hand(side), "not_support_retreat")
            card.update(slot=0, seen=True)
            self.move(card, side+2, "BoardToHand")
            return None
        if fn == DRAW_FN:
            check(args, [uid, side, 1, False, False, 0.4000000059604645], "unexpected_draw")
            deck, hand = state.data["decks"][side-1], state.hand(side)
            require(deck == [6, 7] and len(hand) in (0, 9), "wrong_deck")
            card = state.cards[deck.pop(0)]
            card.update(zone=8 if hand else side+2, slot=0)
            return [6]
        child = self.desc["child"]
        if fn == SPAWN_FN:
            check(args, [side, child, uid, True, False, False, "", None, 0, None], "unknown_hand_creation")
            slot = len(state.hand(side))
            c = state.add(9001, child, side, 8 if slot >= 9 else side+2, slot)
            c["seen"] = True
            if self.enabled:
                self.requested.append(child)
                self.effects.append(dict(fn=fn, spawner=uid, count=1, side=side, key=child, ids=[9001], zone="hands"))
            return ref(9001)
        if fn == BOARD:
            check(args, [side, False, child, uid, None, False, 1, 0, False, False, None, True],
                  "unexpected_support_creation")
            require(len(state.line(side+4)) <= 4 and state.cards[1]["slot"] == 0, "unsupported_support_slot")
            c = state.add(9001, child, side, side+4, 1)
            c["entered"] = 9
            state.refresh(side+4)
            if self.enabled:
                self.requested.append(child)
                self.effects.append(dict(fn=fn, flag=True, spawner=uid, spawned=9001, method=6, trace=None))
                return 9001
            return ref(9001)
        raise ValueError("unbound_call:" + fn)

    def survival(self, living, opponent):
        if "Suppressed" not in living["words"]:
            for other in list(self.state.cards.values()):
                if other is not living and self.observes(other, ALIVE):
                    self.window(other["id"], ALIVE, living["id"], [ref(living["id"]), ref(opponent["id"])],
                                dict(cardSurviving=ref(living["id"]), cardCombatted=ref(opponent["id"])))
        if self.own(living, SURVIVE):
            self.window(living["id"], SURVIVE, living["id"], [ref(opponent["id"])],
                        dict(cardCombatted=ref(opponent["id"])))

    def mark_attack(self):
        a = self.attacker
        a.update(attacked=True, ever=True, attacks=a["attacks"]+1, remaining=a["remaining"]-1,
                 moved=a["kind"] != "tank")

    def combat(self):
        a, t = self.attacker, self.defender
        require(all(set(c["words"]) <= {"Fury", "Guard", "Blitz", "Pinned", "HeavyArmor",
                                         "Deployment", "Suppressed"} for c in (a, t)), "additional_combat_rule")
        damage = max(0, a["attack"]-t["armor"])
        counter = max(0, t["attack"]-a["armor"])
        if a["kind"] == "artillery" or t["kind"] == "bomber" or a["kind"] == "bomber" and t["kind"] != "fighter":
            counter = 0
        self.mark_attack()
        t.update(hit=True, defense=t["defense"]-damage)
        a["defense"] -= counter
        if t["kind"] == "location":
            self.state.data["hq"][t["owner"]-1] = t["defense"]
        self.strikes.append([dict(field=k, amount=x) for k, x in zip(STRIKE_FIELDS,
                            (a["id"], t["id"], damage, counter, a["attack"], t["defense"]), strict=True)])
        if t["kind"] != "location":
            if a["defense"] > 0:
                self.survival(a, t)
            if t["defense"] > 0:
                self.survival(t, a)
        for participant in (a, t):
            if participant["defense"] <= 0:
                self.destroy(participant)
        return damage

    def attack(self):
        a, t, state = self.attacker, self.defender, self.state
        attacker, defender = a["id"], t["id"]
        self.blocked = self.eligibility()
        if self.blocked:
            diagnostic = {"obscured": "<attack-on-smokescreen-target>", "protected": "<attack-on-guarded-target>",
                          "not_enemy_on_board": "<attack-on-non-board-target>"}.get(self.blocked)
            if diagnostic:
                self.diagnostics[diagnostic] += 1
            return False
        self.commands.append(dict(owner=a["owner"], turn=state.data["turn"], attacker=attacker, defender=defender))
        interrupted = False
        for c in list(state.cards.values()):
            if c is not a and self.observes(c, INTERRUPT):
                result = self.window(c["id"], INTERRUPT, attacker, [], {},
                                     inputs=dict(cardAttacking=ref(attacker), defenderCard=ref(defender)))
                require(not result.get("stopAttack"), "unverified_free_interruption")
                interrupted |= result.get("AttackedAndStopped", False)
        state.data["kredits"][a["owner"]-1] -= self.cost
        state.data["spent"] += self.cost
        if a["zone"] == 8:
            return True
        if self.own(a, BEFORE):
            self.window(attacker, BEFORE, defender, [ref(defender)], dict(defender=ref(defender)))
        if interrupted:
            self.mark_attack()
            return True
        damage = self.combat()
        if self.own(a, AFTER):
            self.window(attacker, AFTER, defender, [ref(defender), False, self.cost],
                        dict(defender=ref(defender), afterShockAttack=False, attackCost=self.cost))
        for c in state.cards.values():
            if c is not a and self.observes(c, OTHER):
                self.window(c["id"], OTHER, attacker, [ref(defender), ref(attacker), damage, self.cost],
                            dict(defender=ref(defender), attacker=ref(attacker), damageToDefenderFinal=damage,
                                 attackCost=self.cost))
        return True

    def evaluate(self, row):
        require("error" not in row and not row["custom"], "unresolved_action")
        check([row["mode"], row["scene"], row["actor"], row["fn"], row["args"]],
              [self.mode, self.scene, self.scene["actor"], "Attack", [self.attacker["id"], self.defender["id"]]],
              "wrong_request")
        check(row["before"], self.state.data, "mismatch:fixture")
        self.targets = sorted(i for i, c in self.state.cards.items() if self.target_issue(c) is None)
        check(row["targets"], self.targets, "mismatch:targets")
        ok = self.attack()
        check([row["result"], row["declined"], row["rejected_by_range"]],
              [ok, not ok, int(self.blocked == "out_of_range")], "mismatch:parent")
        for attr in ("commands", "strikes", "moves"):
            check(row[attr], getattr(self, attr), "mismatch:" + attr)
        return Base.verify(self, row)
