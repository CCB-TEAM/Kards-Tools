"""Independently model the board ledger before and after each real exit."""
from copy import deepcopy

from ..bytecode import require
from ..draw_contexts.operations import Hand
from ..reveal_contexts.state import check, ref
from ..self_draw_contexts.operations import Model as Arrival
from .declarations import (AFTER, BOARD, CREATE, DEATH, DRAW_FN, ENTER, LEAVE, MOVE, OTHER, PLAY,
                           REAPPLY, RESET, RESTORE, SPAWN_FN, SPECIFIC, SUPPRESS, WATCH)
from .replay import Replay

GAIN = "OnAfterExtraKreditSlotGain"


class Fixture(Hand):
    def __init__(self, profiles, scene, seed):
        super().__init__(profiles, dict(scene, actor=scene["owner"]), seed)
        self.data["exits"] = dict(all=[], turn=[], teams=[[], []], unit=False, lost=[0, 0], limiters=[], capacity=5,
                                  restrictions=[], restricted=[False, False])
        for uid in (3, 4, 5, 43, 44, 45):
            self.cards[uid]["seen"] = uid == 45 and scene["seen"]

    def add(self, uid, name, owner, zone, slot, *, salvaged=False):
        if uid == 2 and self.scene["ally"]:
            name = self.scene["ally"]
        if name == "fixture_unit" and 3 <= uid <= 48:
            if uid == 42 and self.scene["enemy"]:
                name = self.scene["enemy"]
            if zone == owner+2:
                name = self.scene["hand"][slot]
            elif zone == owner:
                name = self.scene["deck"][slot]
        return super().add(uid, name, owner, zone, slot, salvaged=salvaged)

    def normalize(self, old):
        team = [x for x in self.cards.values() if x["zone"] == old]
        for slot, c in enumerate(sorted(team, key=lambda x: x["slot"])):
            c["slot"] = slot


class Model(Replay):
    window = Arrival.window

    def __init__(self, prepared, scene, seed, mode):
        super().__init__(prepared, scene, seed, mode)
        self.state = state = Fixture(prepared["profiles"], scene, seed)
        self.uid = 31
        self.source = prepared["models"][scene["name"]]
        self.desc = prepared["tested"][scene["name"]]["events"][scene["event"]]
        self.moves = []
        self.display = ""
        self.side = side = scene["owner"]
        team, zone = scene["team"], scene["zone"]
        if scene["full"]:
            for j in range(3, 9):
                state.add(100+j, "fixture_unit", side, side+2, j)
        if scene["reapply"]:
            state.add(51, scene["witness"], team, team+2, 3)
        elif scene["victim"] == 51 or scene["cohort"]:
            state.add(51, scene["witness"], team, team+4, 2)["entered"] = 2
        slot = sum(c["zone"] == zone for c in state.cards.values())
        self.c = c = state.add(31, scene["name"], side, zone, slot)
        if CREATE in self.source["tags"]:
            enabled, self.enabled = self.enabled, False
            self.window(31, CREATE, 31, [ref(31), 0], dict(cardPlayed=ref(31), method=0))
            self.enabled = enabled
        if zone == side+4:
            c["entered"] = 2
        if scene["suppressed"]:
            self.assumptions.add("preexisting_suppression_in_fixture")
            c["words"] = sorted(c["words"] + ["Suppressed"])
        if scene["revealed"]:
            state.reveal(31)
        if scene["opaque"]:
            c["fields"][scene["opaque"]] = dict(type=2, value="__probe_marker")
        if scene["field"] is not None:
            self.assumptions.add("explicit_prior_field_not_writer_activation")
            c["fields"][scene["field"]] = (
                dict(type=5, value="2") if scene["array"] else dict(type=4, value="1") if scene["boolean"]
                else dict(type=3, value=str(scene["value"])))
            if scene["ally"] and scene["case"] != "unrelated":
                self.assumptions.add("explicit_prior_attack_from_same_source")
                state.buff(ref(2), 31, "attack", 2, 0)
        if zone == side+4 and "Guard" in c["words"]:
            state.cards[2]["guarded"] = True

    def prior(self):
        scene, state, side, c = self.scene, self.state, self.side, self.c
        if scene["parent"] or scene["direct"]:
            require(c["zone"] == side+2 and len(state.hand(side)) == 4, "unexpected_placement")
            c.update(zone=side+4, slot=2, entered=9)
            method = 2 if scene["direct"] else 1
            if scene["direct"]:
                c["fields"]["WasRightMostWhenPlayedFromHandKey"] = dict(type=4, value="1")
                state.cards[2]["guarded"] = "Guard" in c["words"]
                self.assumptions.add("forced_placement_without_payment")
            else:
                state.data["kredits"][side-1] -= c["cost"]
                state.data["played"].append(31)
                if c["cipher"]:
                    state.expose(side, c["cipher"])
            self.window(31, ENTER, 31, [method], dict(Method=method))
            if PLAY in self.source["code"]["entrypoints"]:
                self.program(31, PLAY, {})
        for _ in range(scene["loss"]):
            state.data["maximum"][side-1] -= 1
            state.data["exits"]["lost"][side-1] += 1
            if not scene["suppressed"]:
                self.window(31, GAIN, None, [None, side, True], dict(cardGivingKredit=None, sideGaining=side,
                                                                    isNegativeGain=True))

    def before_exit(self, uid, destination, method):
        named = dict(cardLeaving=ref(uid), goingToLocation=destination, NewLocation=destination, method=method)
        if uid == 31 and LEAVE in self.source["code"]["entrypoints"] and not self.scene["suppressed"]:
            self.window(uid, LEAVE, uid, [destination, method], named)
        if uid != 31 and WATCH in self.source["tags"] and not self.scene["suppressed"]:
            self.window(31, WATCH, uid, [ref(uid), destination, method], named)

    def move(self, uid, destination, old):
        c, state = self.state.cards[uid], self.state
        require(c["zone"] == old == c["owner"]+4, "not_in_support_line")
        destroyed = destination == 8
        c["zone"] = destination
        if destroyed:
            state.normalize(old)
            if uid == 31 and "Guard" in c["words"]:
                state.cards[2]["guarded"] = False
        else:
            c["slot"] = 3
        self.moves.append({"id": uid, "from": old, "to": destination, "slot": c["slot"],
                           "change_owner": False, "reason": "Destroyed" if destroyed else "ToTopOfDeck"})
        if not destroyed:
            state.arrange(destination, [uid] + state.data["decks"][destination-1])
        if uid == 31 and AFTER in self.source["code"]["entrypoints"] and not self.scene["suppressed"]:
            self.window(uid, AFTER, uid, [destination], dict(goingToLocation=destination, OldLocation=old,
                                                            cardLeaving=ref(uid)))

    def destroy(self, uid, killer):
        state = self.state
        card = state.cards[uid]
        old = card["zone"]
        exits = state.data["exits"]
        require(uid not in exits["all"] and len(exits["all"]) < 2 and uid != killer, "unsupported_destroy")
        self.before_exit(uid, 8, 1)
        self.move(uid, 8, old)
        exits["all"].append(uid)
        exits["turn"].append(uid)
        exits["teams"][card["owner"]-1].append(uid)
        exits["unit"] = True
        if "Destruction" in card["words"] and "Suppressed" not in card["words"]:
            require(card["name"] == self.scene["name"], "unbound_destruction_source")
            self.window(uid, DEATH, uid, [ref(killer), False], dict(killer=ref(killer), TriggerNotDestroyed=False))
        if uid != 31 and OTHER in self.source["tags"] and not self.scene["suppressed"]:
            self.window(31, OTHER, uid, [ref(uid), ref(killer), False, old, False, False],
                        dict(cardDestroyed=ref(uid), killer=ref(killer), TriggerNotDestroyed=False,
                             destroyedLocation=old, selfIsAlsoGettingDestroyed=False, destroyedInCombat=False))

    def parent_action(self):
        uid, killer, fn = self.scene["victim"], self.scene["killer"], self.scene["action"]
        card = self.state.cards[uid]
        side, old = card["owner"], card["zone"]
        result = None
        if fn == "Destroy":
            self.destroy(uid, killer)
            args = [uid, killer, False]
        elif fn == MOVE:
            args = [uid, killer, 0, None]
            self.before_exit(uid, side, 4)
            self.move(uid, side, old)
            if uid == 31 and RESET in self.source["code"]["entrypoints"]:
                self.window(31, RESET, 31, [], {})
            result = self.scalar(fn, killer, numeric=True)
        elif fn == "SuppressUnit":
            args = [uid]
            card["words"] = sorted(card["words"]+["Suppressed"])
            if uid == 31:
                self.window(uid, SUPPRESS, uid, [], {})
            card["armor"], card["effect_type"] = 0, 0
            card["fields"].clear()
            card["words"] = [w for w in card["words"] if w not in ("HeavyArmor", "Blitz", "Fury")]
        elif fn == RESTORE:
            args = [uid]
            if uid == 31:
                self.window(31, RESET, uid, [], {})
            if REAPPLY in self.source["tags"] and not self.scene["suppressed"]:
                self.window(31, REAPPLY, uid, [ref(uid), uid], dict(cardReset=ref(uid), resetCardID=uid))
        else:
            raise ValueError("unknown_action")
        return fn, killer, args, result

    def draw(self, side, uid, seen):
        state = self.state
        c = state.cards[uid]
        require(c["zone"] == side == c["owner"], "wrong_deck")
        state.data["decks"][side-1].remove(uid)
        n = len(state.hand(side))
        if n >= 9:
            c["zone"] = 8
        else:
            c.update(zone=side+2, slot=n)
        c["seen"] = seen
        return ref(uid)

    def operation(self, frame, fn, args):
        state, side = self.state, self.side
        if fn == DRAW_FN:
            check(args, [31, side, 1, False, False, 0.4000000059604645], "unknown_draw_parameters")
            self.draw(side, 6, False)
            return [6]
        if fn == SPECIFIC:
            uid = state.random[-1]["selected"]["id"]
            seen = self.desc["kind"] == "copies"
            check(args, [31, uid, side, seen], "not_selected_card")
            return self.draw(side, uid, seen)
        if fn == SPAWN_FN:
            key = self.desc["child"]
            check(args, [side, key, 31, True, False, False, "", None, 0, None], "unknown_generation")
            n = len(state.hand(side))
            c = state.add(9001, key, side, side+2, n)
            c["seen"] = True
            if n >= 9:
                c["zone"] = 8
            if self.enabled:
                self.requested.append(key)
                self.effects.append(dict(fn=fn, spawner=31, count=1, side=side, key=key, ids=[9001], zone="hands"))
            return ref(9001)
        if fn == BOARD:
            key = self.desc["child"]
            check(args, [side, False, key, 31, None, False, 1, 0, False, False, None, True], "unknown_board_spawn")
            require(state.cards[31]["slot"] == 2, "unconfirmed_board_position")
            c = state.add(9001, key, side, side+4, 2)
            require(c["words"] == ["Guard"], "unmeasured_guard_transition")
            c["entered"] = 9
            state.cards[31].update(slot=3, guarded=True)
            state.cards[2]["guarded"] = True
            if self.enabled:
                self.requested.append(key)
                self.effects.append(dict(fn=fn, flag=True, spawner=31, spawned=9001, method=6, trace=None))
                return 9001
            return ref(9001)
        if fn == "DestroyCard":
            uid = state.get(args[0])["id"]
            require(uid in (42, 51) and args[1] == ref(31), "unverified_recursive_destroy")
            self.destroy(uid, 31)
            return None
        raise ValueError("unknown_call:" + fn)

    def evaluate(self, row):
        require("error" not in row, "driver_error")
        check([row["scene"], row["mode"], row["handled"]], [self.scene, self.mode, True], "wrong_stimulus")
        check(row["before"], self.state.data, "mismatch:fixture")
        self.prior()
        self.ready = deepcopy(self.state.data)
        check(row["ready"], self.ready, "mismatch:ready")
        check([row["fn"], row["actor"], row["args"], row["result"]], list(self.parent_action()), "mismatch:parent")
        return self.verify(row)
