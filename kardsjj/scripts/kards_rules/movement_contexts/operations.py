"""Independent legality, ordered state transitions and action budgets."""
from copy import deepcopy

from ..bytecode import require
from ..draw_contexts.operations import Hand
from ..reveal_contexts.state import check, ref
from ..reveal_contexts.replay import Replay as Base
from .declarations import ADVANCE, BACK, CONTROL, DIRECT, DRAW_FN, FRONT, MOVE, PLAY, RETREAT, SPAWN, WATCH
from .replay import LABELS, Replay


class Position(Hand):
    def __init__(self, profiles, scene, seed, matched):
        self.cards, self.profiles, self.scene, self.random = {}, profiles, scene, []
        self.data = dict(active=scene["active"], front=0, turn=9, stop=False, kredits=[12, 12], hq=[20, 20],
                         maximum=[12, 12], spent=0, cards=[], decks=[[], []], played=[], auto=[],
                         seed=seed & 0xffffffff, cursor=0)
        team = scene["owner"]
        require(scene["active"] in (1, 2) and 0 <= scene["budget"] <= 12, "invalid_fixture")
        self.data["kredits"][scene["active"]-1] = scene["budget"]
        self.add(1, "fixture_hq", team, team+4, 0)
        self.add(41, "fixture_hq", 3-team, 7-team, 0)
        for body in scene["layout"]:
            zone, owner = body["zone"], body["owner"]
            require(zone in (owner, owner+2, owner+4, 7) and body["slot"] == len(self.line(zone)) and
                    len(self.line(zone)) < (9 if zone == owner+2 else 5), "noncontiguous_position")
            if zone == 7:
                require(self.data["front"] in (0, owner), "mixed_front")
                self.data["front"] = owner
            self.add(body["id"], body["name"], owner, zone, body["slot"])
        card = self.cards[scene["subject"]]
        require(card["id"] == 31 and card["name"] == scene["name"] and card["owner"] == team, "wrong_subject")
        unit = self.cards[scene["actor"]]
        if scene["already_moved"]:
            unit["moved"] = True
        if scene["new_unit"]:
            unit["entered"] = self.data["turn"]
        if scene["suppressed"]:
            card["words"] = sorted(card["words"] + ["Suppressed"])
        if scene["revealed"]:
            self.reveal(31)
        for zone in (5, 6, 7):
            self.refresh(zone)
        if scene["prior_list"]:
            members = self.neighbors(card, True)
            require(members in ([], [1], [1, 51]), "unverified_adjacent_history")
            card["fields"][scene["prior_list"]] = dict(type=5, value=",".join(map(str, members)))
        if scene["prior_zero"]:
            count = scene["prior_count"]
            require(count == sum(self.cards[i]["name"] == matched for i in self.neighbors(card)),
                    "wrong_previous_count")
            card["fields"][scene["prior_zero"]] = dict(type=3, value=str(count))
            if count:
                self.buff(ref(31), 31, "attack", count, 0)

    def add(self, uid, name, owner, zone, slot):
        card = super().add(uid, name, owner, zone, slot)
        card.update(moved=False, attacks=0, remaining=2 if "Fury" in card["words"] else 1)
        if zone in (5, 6, 7) and name != "fixture_hq":
            card["entered"] = 2
        return card

    def line(self, zone):
        return sorted((x for x in self.cards.values() if x["zone"] == zone), key=lambda x: x["slot"])

    def neighbors(self, c, include_covert=False):
        return [i for i, x in self.cards.items() if c["zone"] == x["zone"] and abs(x["slot"]-c["slot"]) == 1
                and (include_covert or "Covert" not in x["words"])]

    def refresh(self, zone):
        for position, c in enumerate(self.line(zone)):
            c["slot"] = position
        for c in self.line(zone):
            c["guarded"] = "Guard" not in c["words"] and any(
                "Guard" in self.cards[i]["words"] for i in self.neighbors(c))

    def change(self, card, uid, key, value, duration):
        if uid == 31:
            self.buff(card, uid, key, value, duration)
        else:
            c = self.get(card)
            require(c["id"] == uid == 9001 and c["zone"] == 7 and not c["buffs"] and key == "attack"
                    and duration == 0 and value == 1, "unverified_child_buff")
            c["attack"] += value
            c["buffs"].append(dict(id=uid, temporary=True, attack=value, defense=0, operation=0, cost=0))


class Model(Replay):
    def __init__(self, prepared, scene, seed, mode):
        super().__init__(prepared, scene, seed, mode)
        self.state = Position(prepared["profiles"], scene, seed, prepared["witnesses"].get("guard"))
        self.uid, self.moves = scene["subject"], []
        self.desc = prepared["tested"][scene["name"]]["events"][scene["event"]]
        self.unit = self.state.cards[scene["actor"]]
        self.source = prepared["models"][scene["name"]]
        self.blocked = None
        if scene["prior_list"] or scene["prior_zero"]:
            self.assumptions.add("prepared_previous_neighbors")
        if scene["suppressed"] or scene["revealed"]:
            self.assumptions.add("explicit_prior_status")

    def window(self, source, entry, actor, args, named):
        muted = self.scene["muted"] and source == self.uid and entry == self.scene["event"]
        local = entry == BACK
        w = dict(entry=entry, actor=actor, source=source, controller=self.state.cards[source]["owner"],
                 muted=muted, inputs=named if local else None, wanted=["stopAction"] if local else None,
                 args=args, named=named, start=len(self.trace), begin=len(self.calls), first_store=len(self.stores),
                 before=deepcopy(self.state.data))
        outcome = {} if muted else self.program(source, entry, named, named if local else None)
        if local and not muted:
            check(outcome, {"stopAction": False}, "unconfirmed_retreat_return")
        w.update(end=len(self.trace), finish=len(self.calls), last_store=len(self.stores), outputs=outcome,
                 after=deepcopy(self.state.data))
        self.events.append(w)

    def moved(self, c, old, why, *, synthetic_creation=False):
        state, zone, uid = self.state, c["zone"], c["id"]
        table = self.prepared["models"][c["name"]]
        args = [old, zone, False, LABELS[why]]
        named = dict(cardMoved=ref(uid), oldLocation=old, newLocation=zone, ChangeOwner=False, MoveReason=LABELS[why])
        if MOVE in (table["code"] or {}).get("entrypoints", {}) and "Suppressed" not in c["words"]:
            self.window(uid, MOVE, uid, args, named)
        if uid != 31 and WATCH in self.source["tags"] and not self.scene["suppressed"]:
            self.window(31, WATCH, uid, [ref(uid), *args], named)
        if not synthetic_creation:
            if old == 7 or zone == 7:
                line, previous = state.line(7), state.data["front"]
                current = line[0]["owner"] if line else 0
                state.data["front"] = current
                if current != previous and CONTROL in self.source["tags"] and not self.scene["suppressed"]:
                    self.window(31, CONTROL, uid, [uid, previous, current],
                                dict(instigator=uid, instigatorID=uid, oldSide=previous, newSide=current))
            reason = {0: "AdvancePlayerMove", 4: "PlayCardPlayerMove", 8: "PlayCardForce", 9: "Retreat"}[why]
            self.moves.append({"id": uid, "from": old, "to": zone, "slot": c["slot"], "change_owner": False,
                               "reason": reason, "front": state.data["front"], "spent": state.data["spent"]})

    def advance(self):
        state, u = self.state, self.unit
        owner, old = u["owner"], u["zone"]
        data, cost = state.data, u["operation"]
        require(old == owner+4 and u["kind"] in ("infantry", "artillery", "fighter", "bomber", "tank")
                and u["defense"] > 0 and u["attacks"] == 0 and self.scene["slot"] == min(4, len(state.line(7))),
                "unverified_departure")
        if owner != data["active"]:
            self.blocked = "other_side"
        elif u["moved"]:
            self.blocked = "already_moved"
        elif u["entered"] == data["turn"] and "Blitz" not in u["words"]:
            self.blocked = "new_unit"
        elif cost > data["kredits"][owner-1]:
            self.blocked = "insufficient"
        elif data["front"] not in (0, owner):
            self.blocked = "opposing_front"
            self.diagnostics["<frontline-blocked-by-opponent>"] += 1
        elif len(state.line(7)) >= 5:
            self.blocked = "full_front"
            self.diagnostics["<frontline-blocked-full>"] += 1
        if self.blocked:
            return False
        data["kredits"][owner-1] -= cost
        data["spent"] += cost
        u.update(zone=7, slot=self.scene["slot"])
        state.refresh(old)
        state.refresh(7)
        self.moved(u, old, 0)
        if u["kind"] != "tank":
            u["remaining"] = 0
        u["moved"] = True
        model = self.prepared["models"][u["name"]]
        if FRONT in (model["code"] or {}).get("entrypoints", {}) and "Suppressed" not in u["words"]:
            self.window(u["id"], FRONT, u["id"], [False, cost], dict(cardMoved=ref(u["id"]), ForceMove=False,
                                                                    moveCost=cost))
        return True

    def operation(self, frame, fn, args):
        state, uid = self.state, frame.uid
        c, side = state.cards[uid], self.scene["owner"]
        if fn == DIRECT:
            check(args, [ref(31), True, 31, -1], "unexpected_direct_play")
            require(c["zone"] == side+2 and len(state.hand(side)) == 1 and len(state.line(7)) == 1
                    and state.data["front"] == side, "invalid_direct_play")
            c.update(zone=7, slot=1, entered=9)
            for key in ("WasLeftMostCardWhenPlayedFromHand", "WasRightMostWhenPlayedFromHandKey"):
                c["fields"][key] = dict(type=4, value="1")
            self.moved(c, side+2, 8)
            return True
        if fn == SPAWN:
            child = self.desc["child"]
            check(args, [child, 31, side, False, False, 0, False, True], "wrong_adjacent_spawn")
            require(c["zone"] == 7 and c["slot"]+1 == len(state.line(7)) < 5, "no_adjacent_space")
            created = state.add(9001, child, side, 7, c["slot"]+1)
            created["entered"] = 9
            if self.enabled:
                self.requested.append(child)
                self.effects.append(dict(fn=fn, flag=True, spawner=uid, spawned=9001, method=6, trace=None))
            self.moved(created, 0, 12, synthetic_creation=True)
            return 9001
        if fn == DRAW_FN:
            check(args, [31, side, 1, False, False, 0.4000000059604645], "wrong_draw")
            deck, hand = state.data["decks"][side-1], state.hand(side)
            require(deck == [6, 7] and len(hand) <= 9, "wrong_deck")
            drawn = state.cards[deck.pop(0)]
            if len(hand) == 9:
                drawn.update(zone=8, slot=0)
            else:
                drawn.update(zone=side+2, slot=len(hand))
            return [drawn["id"]]
        raise ValueError("unbound_operation:" + fn)

    def retreat(self):
        state, u = self.state, self.unit
        support = u["owner"] + 4
        require(u["zone"] == 7 and len(state.line(7)) == 1 and len(state.line(support)) in (1, 2),
                "unsupported_retreat")
        if BACK in self.source["tags"] and not self.scene["suppressed"]:
            self.window(31, BACK, u["id"], [ref(u["id"])], dict(cardRetreated=ref(u["id"])))
        for other in state.line(support)[1:]:
            other["slot"] += 1
        u.update(moved=True, zone=support, slot=1)
        self.moved(u, 7, 9)

    def play(self):
        state, u = self.state, self.unit
        side = u["owner"]
        require(state.data["active"] == side and u["zone"] == side+2 and len(state.hand(side)) == 1
                and len(state.line(side+4)) == 1, "unsupported_play")
        if state.data["kredits"][side-1] < u["cost"]:
            self.blocked = "insufficient"
            return False
        state.data["kredits"][side-1] -= u["cost"]
        u.update(zone=side+4, slot=1, entered=9)
        self.moved(u, side+2, 4)
        state.data["played"].append(u["id"])
        return True

    def evaluate(self, row):
        require("error" not in row and not row["custom"] and row["handled"], "unresolved_action")
        scene = self.scene
        check([row["mode"], row["scene"], row["actor"], row["fn"]],
              [self.mode, scene, scene["actor"], scene["action"]], "wrong_request")
        check(row["before"], self.state.data, "mismatch:fixture")
        retry = None
        if scene["action"] == ADVANCE:
            args = [scene["actor"], scene["slot"]]
            result = self.advance()
            if result:
                retry = False
        elif scene["action"] == PLAY:
            args, result = [scene["actor"]], self.play()
        else:
            require(scene["action"] == RETREAT, "unsupported_action")
            args, result = [[ref(scene["actor"])], 1], self.retreat()
        check([row["args"], row["result"], row["declined"], row["retry"]],
              [args, result, bool(self.blocked), retry], "mismatch:parent")
        check(row["moves"], self.moves, "mismatch:moves")
        return Base.verify(self, row)
