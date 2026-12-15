"""Independent, small state transition model for the bounded action fixtures.

It does not read KLink decisions, damage values or post-action state. Opposing
fixtures have no special abilities; all checked mechanics come from the exact
declared subject. An unknown transition rejects the observation.
"""
from collections import Counter
from copy import deepcopy

from ..bytecode import require
from ..pool_choices import _shuffle


def unit(profile, number, side, at, slot, *, entered=-1, wound=0):
    face = profile["stats"]
    words = set(profile["keywords"])
    if profile["heavy_armor"]:
        words.add("HeavyArmor")
    return dict(id=number, name=profile["id"], side=side, at=at, slot=slot,
                attack=face["attack"], defense=face["defense"] - wound, max=face["defense"],
                operation=face["operation_cost"], cost=face["cost"], armor=profile["heavy_armor"],
                cipher=profile["cipher"], tax=profile["target_tax"], range=face["range"],
                abilities=deepcopy(profile["innate_abilities"]), words=sorted(words),
                entered=entered, moved=False, strikes=0, left=2 if "Fury" in words else 1,
                hit=False, pinned_turns=0, salvage=False, original=0, salvage_faction=None)


def remove(card, word):
    if word in card["words"]:
        card["words"].remove(word)


def mask(card, name):
    if name is None:
        return
    if name in card["words"]:
        remove(card, name)
        if name == "Fury":
            card["left"] -= 1
        elif name == "HeavyArmor":
            require(card["armor"] > 0, "armor_not_declared")
            card["armor"] = 0
    elif name in card["abilities"]:
        del card["abilities"][name]
    elif name == "target_tax" and card["tax"] > 0:
        card["tax"] = 0
    elif name == "cipher" and card["cipher"] > 0:
        card["cipher"] = 0
    elif name == "legacy_bond":
        card["abilities"]["bond_removed"] = [card["id"]]
    else:
        raise ValueError("undeclared_mask")


def boost(card, amount):
    for key in ("attack", "defense", "max"):
        card[key] += amount


def board(card):
    return card["at"] in (5, 6, 7)


def _out(op, accepted=True, *, actor=31, target=None, legal=None, guarded=None, actions=(), strikes=(), effects=()):
    return dict(op=op, actor=actor, target=target, legal=legal, guarded=guarded,
                accepted=accepted, actions=list(actions), strikes=list(strikes),
                effects=["ZAction"+k for k in effects])


class Expected:
    def __init__(self, trial, profiles):
        self.t = trial
        self.profiles = profiles
        self.side = side = trial["owner"]
        self.other = other = 3-side
        self.profile = p = profiles[trial["id"]]
        foe = profiles[trial["foe"]]
        require(not (foe["keywords"] or foe["heavy_armor"] or foe["cipher"] or foe["target_tax"]
                     or foe["innate_abilities"]), "special_opponent")
        require(0 <= trial["wound"] < foe["stats"]["defense"], "invalid_injury")
        self.declared = unit(p, 31, side, side+2, 0)
        self.definition = dict(effect_type=p["effect_type"],
                               **{k: p["stats"][k] for k in ("kind", "faction", "card_set", "rarity")})
        self.subject = deepcopy(self.declared)
        require(trial["omit"] != "legacy_bond" or trial["legacy_bond"], "undeclared_tag")
        mask(self.subject, trial["omit"])
        self.spawned = []
        self.messages = Counter()
        self.assignments = [self.subject]
        self.assignments.extend(unit(p, 11+i, side, side+4, 1+i, entered=6)
                                for i in range(trial["friends"]))
        require(not trial["occupied"] or not trial["friends"], "overlapping_fixture")
        self.assignments.extend(unit(profiles[trial["draw"]], 11+i, side, side+4, 1+i, entered=6)
                                for i in range(trial["occupied"]))
        self.assignments.extend(unit(p, 21+i, other, other+4, 1+i, entered=6)
                                for i in range(trial["away"]))
        front = trial["front"]
        self.assignments.extend(unit(foe, 51+i, other, 7 if front else 4+other,
                                    i if front else trial["away"]+1+i, entered=6, wound=trial["wound"])
                                for i in range(trial["foes"]))
        self.state = dict(turn=7, active=side, front=other if front and trial["foes"] else 0,
                          credits=[trial["credits"], 0], hq=[20, 20], spent=0, units=self.assignments,
                          fatigue=[0, 0], has_bond=trial["legacy_bond"] and trial["omit"] != "legacy_bond",
                          factions=[],
                          hands=[[31] + list(range(61, 61+trial["fill"])),
                                 list(range(71, 71+trial["opposing_hand"]))], decks=[[81, 82], [85, 86]],
                          seen=list(range(71, 71+trial["seen"])),
                          seed=trial["seed"] & 0xffffffff, cursor=0)

    def who(self, number):
        return next(x for x in self.assignments if x["id"] == number)

    def kind(self, card):
        return self.profiles[card["name"]]["stats"]["kind"]

    def _play(self, op, card):
        state = self.state
        require(card["at"] == self.side+2 and state["active"] == self.side, "not_in_active_hand")
        friends = [c for c in self.assignments if c["side"] == self.side and c["at"] == 4+self.side]
        if len(friends) >= 4 or state["credits"][0] < card["cost"]:
            return _out(op, False, actor=card["id"], legal=False)
        state["hands"][0].remove(card["id"])
        state["credits"][0] -= card["cost"]
        card.update(at=self.side+4, slot=1+len(friends), entered=state["turn"])
        effects = ["PlayCardFromHand"]
        if card["cipher"]:
            unseen = [k for k in state["hands"][1] if k not in state["seen"]]
            if unseen:
                order, state["seed"] = _shuffle(unseen, state["seed"], False)
                state["cursor"] += len(unseen)
                state["seen"] = sorted(state["seen"] + order[:card["cipher"]])
                effects.append("CardsSeen")
        if (card is self.subject and state["has_bond"]
                and self.profile["stats"]["faction"] not in state["factions"]):
            state["fatigue"][0] += 1
            state["hq"][0] -= state["fatigue"][0]
            effects.append("FatigueDamage")
        if "Alpine" in card["words"]:
            count = sum("Alpine" in c["words"] and c["side"] == self.side and c is not card and board(c)
                        for c in self.assignments)
            if count:
                boost(card, count)
                effects.extend(["GainAttack", "GainDefense"])
        # The in-memory library is intentionally empty. Keep its diagnostic
        # visible in every record rather than treating it as a resolved effect.
        self.messages["<card:"+card["name"]+">"] += 1
        return _out(op, actor=card["id"], legal=True, actions=["XActionPlayCardFromHand"], effects=effects)

    def _pass(self):
        state = self.state
        side = 3-state["active"]
        ix = int(side != self.side)
        state.update(turn=state["turn"]+1, active=side, spent=0)
        state["factions"] = sorted({self.profiles[c["name"]]["stats"]["faction"]
                                   for c in self.assignments if c["side"] == side and board(c)})
        state["credits"][ix] = 12
        require(len(state["hands"][ix]) < 9, "unmodelled_burn")
        state["hands"][ix].append(state["decks"][ix].pop(0))
        effects = ["DrawCardFromDeck"]
        for card in self.assignments:
            if board(card) and card["side"] == side:
                card.update(strikes=0, moved=False, hit=False, left=2 if "Fury" in card["words"] else 1)
                if "Mobilize" in card["words"]:
                    boost(card, 1)
                    effects.extend(["GainAttack", "GainDefense"])
        return _out("pass", actions=["XActionEndOfTurn", "XActionStartOfTurn"], effects=effects)

    def _charge(self, card, amount):
        state = self.state
        ix = int(card["side"] != self.side)
        require(state["active"] == card["side"] and state["credits"][ix] >= amount, "unauthorized_spend")
        state["credits"][ix] -= amount
        state["spent"] += amount

    def _advance(self):
        card = self.subject
        state = self.state
        require(state["active"] == self.side and card["entered"] < state["turn"], "wrong_movement_turn")
        if not board(card) or card["moved"]:
            return _out("advance", False)
        if state["front"] == self.other:
            self.messages["<frontline-blocked-by-opponent>"] += 1
            return _out("advance", False)
        require(state["front"] == 0, "unexpected_frontline")
        self._charge(card, card["operation"])
        state["front"] = self.side
        card.update(at=7, slot=0, moved=True)
        effects = ["MoveCardToNewLocation"]
        if "Smokescreen" in card["words"]:
            effects.append("RemoveSmokescreen")
        remove(card, "Smokescreen")
        if self.kind(card) != "tank":
            card["left"] = 0
        return _out("advance", actions=["XActionMoveCardToLine"], effects=effects)

    def _challenge(self, op):
        """These three stimuli call the native API directly, not another card's script."""
        card = self.subject
        require(board(card), "missing_challenge_unit")
        effects = []
        if op == "pin":
            applied = "cantBePinned" not in card["abilities"]
            if applied:
                card["abilities"]["pinned"] = [51]
                card["words"] = sorted(card["words"] + ["Pinned"])
                card["pinned_turns"] = 3
                effects.append("PinUnit")
        elif op == "suppress":
            applied = "cantBeSuppressed" not in card["abilities"]
            if applied:
                effects.extend("Remove"+k for k in card["words"])
                effects.append("SuppressUnit")
                card.update(words=["Suppressed"], armor=0, abilities={})
        elif op == "retreat":
            applied = "cantRetreat" not in card["abilities"]
            if applied:
                # Returning to hand refreshes the original ability ledger.
                # The single disabled entry is a control on the first unit only.
                hand = self.state["hands"][0]
                card.update(at=self.side+2, slot=len(hand), abilities=deepcopy(self.profile["innate_abilities"]))
                hand.append(31)
                effects.extend(["LeaveBoardOrOwner", "PersistCustomFields", "MoveCardToNewLocation",
                                "PersistCustomFields", "CardsSeen"])
        else:
            raise ValueError("unknown_challenge")
        return _out(op, applied, effects=effects)

    def _salvage(self, victim):
        hand = self.state["hands"][0]
        if len(hand) >= 9:
            return
        require(not self.spawned and victim["side"] != self.side and self.state["turn"] > 0,
                "unmodelled_capture")
        profile = self.profiles[victim["name"]]
        fresh = unit(profile, 1000*self.state["turn"]+1, self.side, self.side+2, len(hand))
        # This is the observed Create route. Resetting a salvaged object's
        # stats later is a distinct route and is outside these fixtures.
        fresh.update(cost=min(3, fresh["cost"]), salvage=True, original=victim["id"],
                     salvage_faction=profile["stats"]["faction"])
        self.spawned.append(deepcopy(fresh))
        hand.append(fresh["id"])
        self.assignments.append(fresh)

    def _discard(self, dead):
        location = dead["at"]
        dead["at"] = 8
        if location == 7:
            front = sorted((c for c in self.assignments if c["at"] == 7), key=lambda r: r["slot"])
            for i, c in enumerate(front):
                c["slot"] = i
            if not front:
                self.state["front"] = 0

    def _combat(self, actor, target, effects):
        hq = target is None
        kind = self.kind(actor)
        foe = None if hq else self.kind(target)
        power = actor["attack"]
        counter = 0 if hq else target["attack"]
        shock = "Shock" in actor["words"]
        if (not hq and "Ambush" in target["words"] and not target["hit"] and not shock
                and kind != "artillery" and (kind != "bomber" or foe == "fighter")
                and foe != "bomber" and counter >= actor["defense"] + actor["armor"]):
            power = 0
        if kind == "artillery" or foe == "bomber" or shock or kind == "bomber" and foe != "fighter":
            counter = 0
        outgoing = max(0, power - (0 if hq else target["armor"]))
        incoming = max(0, counter - actor["armor"])
        actor["strikes"] += 1
        actor["left"] -= 1
        if kind != "tank":
            actor["moved"] = True
        if "Smokescreen" in actor["words"]:
            effects.append("RemoveSmokescreen")
        remove(actor, "Smokescreen")
        if not hq and shock and "CantLoseShock" not in actor["abilities"]:
            effects.append("RemoveShock")
            remove(actor, "Shock")
        effects.append("AttackCard")
        if hq:
            self.state["hq"][0] -= outgoing
            health = self.state["hq"][0]
            target_id = 1 if self.side == 1 else 41
        else:
            target["hit"] = True
            if "excess" in actor["abilities"] and outgoing > target["defense"]:
                self.state["hq"][int(target["side"] != self.side)] -= outgoing-target["defense"]
                outgoing = target["defense"]
                effects.append("DamageCard")
            target["defense"] -= outgoing
            actor["defense"] -= incoming
            health = target["defense"]
            target_id = target["id"]
            kill = health <= 0 or outgoing > 0 and "lethal" in actor["abilities"]
            loss = actor["defense"] <= 0 or incoming > 0 and "lethal" in target["abilities"]
            if kill and loss:
                effects.extend(["LeaveBoardOrOwner", "PersistCustomFields"]*2 + ["PersistCustomFields"]*2)
            elif kill or loss:
                effects.extend(["LeaveBoardOrOwner", "PersistCustomFields", "DestroyUnit", "PersistCustomFields"])
            if kill:
                self._discard(target)
                if "Salvage" in actor["words"] and actor["side"] == self.state["active"]:
                    self._salvage(target)
            elif outgoing > 0 and "Mobilize" in target["words"]:
                remove(target, "Mobilize")
                effects.append("RemoveMobilize")
            if loss:
                self._discard(actor)
            elif incoming > 0 and "Mobilize" in actor["words"]:
                remove(actor, "Mobilize")
                effects.append("RemoveMobilize")
        return dict(attackerCardID=actor["id"], defenderCardID=target_id, damageDefender=outgoing,
                    damageAttacker=incoming, attackerAttackLeft=actor["attack"], defenderDefense=health)

    def _attack(self, op):
        if not board(self.subject):
            return None
        hq = op == "guard"
        foe = self.who(51 if hq else 50+int(op[-1]))
        actor, defender = ((self.subject, foe) if op.startswith("off")
                           else (foe, None if hq else self.subject))
        state = self.state
        require(board(actor) and state["active"] == actor["side"] and (hq or board(defender)),
                "invalid_attack_fixture")
        target = (1 if self.side == 1 else 41) if hq else defender["id"]
        guarded = (hq and self.subject["at"] == 4+self.side and self.subject["slot"] == 1
                   and "Guard" in self.subject["words"])
        protected = guarded and self.kind(actor) not in ("bomber", "artillery")
        reach = actor["at"] == 7 or (not hq and defender["at"] == 7) or actor["range"] >= 2
        hidden = not hq and "Smokescreen" in defender["words"]
        price = actor["operation"] + (0 if hq else defender["tax"])
        funds = state["credits"][int(actor["side"] != self.side)]
        legal = not protected and reach and not hidden and funds >= price
        ready = (actor["entered"] < state["turn"] or "Blitz" in actor["words"]) and actor["left"] > 0
        accepted = legal and ready and not actor["pinned_turns"]
        if ready and protected:
            self.messages["<attack-on-guarded-target>"] += 1
        if ready and hidden:
            self.messages["<attack-on-smokescreen-target>"] += 1
        strikes = []
        effects = []
        if accepted:
            self._charge(actor, price)
            strikes.append(self._combat(actor, defender, effects))
        return _out(op, accepted, actor=actor["id"], target=target, legal=legal, guarded=guarded,
                    actions=["XActionAttackCard"] if accepted else [], strikes=strikes, effects=effects)

    def execute(self, op):
        if op == "play":
            return self._play(op, self.subject)
        if op == "copy":
            if not self.spawned:
                return None
            return self._play(op, self.who(self.spawned[0]["id"]))
        if op == "replay":
            return self._play(op, self.subject) if self.subject["at"] == self.side+2 else None
        if op == "pass":
            return self._pass()
        if op == "budget":
            self.state["credits"][int(self.state["active"] != self.side)] = self.t["budget"]
            return _out(op)
        if op == "advance":
            return self._advance()
        if op in ("pin", "suppress", "retreat"):
            return self._challenge(op)
        if op in ("guard", "off1", "off2", "off3", "def1", "def2"):
            return self._attack(op)
        raise ValueError("unknown_static_action")
