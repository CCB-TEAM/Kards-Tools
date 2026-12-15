"""Independent hand/deck and discard bookkeeping. No observed result initializes the model."""
from copy import deepcopy

from ..bytecode import require
from ..inventory import FACTIONS
from ..reveal_contexts.state import State, ref, check
from .declarations import (ATTEMPT, CREATE, DISCARD, DRAW, DRAW_FN, PLAY, PLAYED, SPAWN, SPAWN_FN, SUCCESS)
from .replay import Replay

FACTION_ID = {v: k for k, v in FACTIONS.items()}
BOARD = "SpawnCardOnBattlefield"


class Hand(State):
    def __init__(self, profiles, scene, seed):
        self.profiles, self.scene = profiles, scene
        self.cards, self.random = {}, []
        self.data = dict(active=scene["active"], front=0, turn=9, stop=False, kredits=[12, 12], hq=[20, 20],
                         maximum=[12, 12], spent=0, cards=[], decks=[[], []], played=[], auto=[],
                         seed=seed & 0xffffffff, cursor=0)
        for team, offset in ((scene["owner"], 0), (3-scene["owner"], 40)):
            self.add(offset+1, "fixture_hq", team, team+4, 0)
            self.add(offset+2, "fixture_unit", team, team+4, 1)
            for j in range(3):
                self.add(offset+3+j, "fixture_unit", team, team+2, j)["seen"] = j == 2
                drawn = scene["event"] == DRAW and team == scene["actor"] and not j
                self.add(offset+6+j, scene["child"] if drawn else "fixture_unit", team, team, j,
                         salvaged=drawn and scene["salvaged"])

    def add(self, uid, name, owner, zone, slot, *, salvaged=False):
        c = super().add(uid, name, owner, zone, slot)
        kind, faction = ("location" if name == "fixture_hq" else "infantry"), 0
        if name not in ("fixture_hq", "fixture_unit"):
            stats = self.profiles[name]["stats"]
            kind, faction = stats["kind"], FACTION_ID[stats["faction"]]
            if kind == "countermeasure":
                kind = "gotcha"
        if c["armor"]:
            c["words"] = sorted(set(c["words"]) | {"HeavyArmor"})
        if salvaged:
            c["cost"] = min(3, c["cost"])
        c.update(salvaged=salvaged, faction=faction, kind=kind, base_cost=c["cost"])
        if zone == owner:
            self.data["decks"][owner-1].append(uid)
        return c


class Model(Replay):
    def __init__(self, prepared, scene, seed, mode):
        super().__init__(prepared, scene, seed, mode)
        self.state = state = Hand(prepared["profiles"], scene, seed)
        self.source = prepared["models"][scene["name"]]
        self.playing = bool(scene["parent"]) and scene["event"] in (DRAW, SPAWN)
        side, zone, actor = scene["owner"], scene["zone"], scene["actor"]
        self.actor = 51 if scene["parent"] else (2 if side == actor else 42)
        self.next_id = 9001
        card = state.add(31, scene["name"], side, zone, 2 if zone == side+4 else 0 if zone in (7, 8) else 3)
        self.creation(31)
        if zone == 7:
            state.data["front"] = side
        if zone in (5, 6, 7):
            card["entered"] = 2
        if zone == 8:
            card["entered"] = 7 if scene["case"].endswith("expired") else 8
        if scene["suppressed"]:
            card["words"] = sorted(card["words"] + ["Suppressed"])
        if scene["opaque"]:
            self.assumptions.add("opaque_name_unread")
            card["fields"][scene["opaque"]] = dict(type=2, value="__probe_marker")
        for flag in scene["flags"]:
            self.assumptions.add("explicit_flag_without_inferred_key")
            card["variables"][flag] = "fixture_flag"
            if not scene["case"].endswith("absent"):
                card["fields"]["fixture_flag"] = dict(type=4, value="0" if scene["case"].endswith("disabled") else "1")
        if scene["parent"]:
            state.add(51, scene["parent"], actor, actor+2 if self.playing else 8,
                      len(state.hand(actor)) if self.playing else 0)
            self.creation(51)
        if scene["full"]:
            for i in range(len(state.hand(actor)), 9):
                state.add(100+i, "fixture_unit", actor, actor+2, i)
                self.creation(100+i)
        if zone == side+4 and "Guard" in card["words"]:
            state.cards[2]["guarded"] = True

    def _window(self, entry, actor, args, named, inputs=None, wanted=None):
        muted = self.scene["muted"] and entry == self.scene["event"]
        state = self.state.data
        w = dict(entry=entry, actor=actor, muted=muted, source=31, controller=self.scene["owner"],
                 inputs=inputs, wanted=wanted, args=args, named=named, start=len(self.trace),
                 begin=len(self.calls), before=deepcopy(state))
        result = {} if muted else self.program(31, entry, named, inputs)
        w.update(end=len(self.trace), finish=len(self.calls), outputs=result or {}, after=deepcopy(state))
        self.events.append(w)
        return w["outputs"]

    def observer(self, entry, actor, args, named):
        if entry in self.source["tags"] and "Suppressed" not in self.state.cards[31]["words"]:
            self._window(entry, actor, args, named)

    def creation(self, uid):
        self.observer(CREATE, uid, [ref(uid), 0], dict(cardPlayed=ref(uid), method=0))

    def draw(self, side, *, opening=False, selected=None, seen=False):
        state = self.state
        deck = state.data["decks"][side-1]
        uid = selected if selected is not None else deck[0]
        require(uid in deck and state.cards[uid]["zone"] == side, "not_in_deck")
        deck.remove(uid)
        card = state.cards[uid]
        n = len(state.hand(side))
        if n >= 9:
            card["zone"] = 8
            return None
        card.update(zone=side+2, slot=n)
        if uid != 31:
            self.observer(DRAW, uid, [uid, opening, side], dict(drawnCardID=uid, StartOfTurnDraw=opening, drawnSide=side))
        if seen:
            card["seen"] = True
        return ref(uid)

    def spawn(self, side, key, source, salvage):
        state, uid = self.state, self.next_id
        self.next_id += 1
        n = len(state.hand(side))
        card = state.add(uid, key, side, side+2, n, salvaged=salvage)
        card["seen"] = True
        self.creation(uid)
        if n >= 9:
            card["zone"] = 8
        self.observer(SPAWN, uid, [uid, side], dict(spawnedCardID=uid, spawnedSide=side))
        if self.enabled:
            self.requested.append(key)
            self.effects.append(dict(fn=SPAWN_FN, spawner=source, count=1, side=side, key=key, ids=[uid], zone="hands"))
        return uid if self.high and self.playing else ref(uid)

    def discard(self):
        scene, state = self.scene, self.state
        event, side, deck = scene["event"], scene["target_side"], scene["deck"]
        uid = (3 if side == scene["owner"] else 43) if event == DISCARD else 31
        actor = self.actor
        c = state.cards[uid]
        fn = "DiscardCardFromDeck" if deck else "DiscardCardFromHand"
        args = [ref(uid), actor, scene["force"], False] if deck else [ref(uid), actor, False, scene["force"]]
        require(c["zone"] == (side if deck else side+2), "wrong_discard_zone")
        if event == ATTEMPT and not scene["force"] and (deck or not scene["suppressed"]):
            result = self._window(ATTEMPT, None, [], {}, dict(discarderID=actor), ["cancelDiscard"])
            if result.get("cancelDiscard"):
                return fn, actor, args, False
        if deck:
            state.data["decks"][side-1].remove(uid)
        c["zone"] = 8
        if not deck:
            for i, card in enumerate(state.hand(side)):
                card["slot"] = i
            if event == SUCCESS and not scene["suppressed"]:
                self._window(SUCCESS, uid, [actor], dict(discarderID=actor))
            self.observer(DISCARD, uid, [ref(uid), actor], dict(cardDiscarded=ref(uid), discarderID=actor))
        return fn, actor, args, True

    def parent_action(self):
        scene, state = self.scene, self.state
        event, side, actor = scene["event"], scene["actor"], self.actor
        if self.playing:
            require(scene["parent"] == self.prepared["parents"][event]["name"], "wrong_parent")
            c = state.cards[actor]
            if event == DRAW:
                state.play()
            else:
                require(c["kind"] == "order" and c["zone"] == side+2, "wrong_order")
                c.update(zone=8, slot=0, entered=9)
                state.data["kredits"][side-1] -= c["cost"]
            state.data["played"].append(actor)
            self.program(actor, PLAY, {})
            self.observer(PLAYED, actor, [ref(actor)], dict(cardPlayed=ref(actor)))
            return "PlayCard", actor, [actor], True
        if event == DRAW:
            return "DrawCard", actor, [side, scene["opening"], actor], self.draw(side, opening=scene["opening"])
        if event == SPAWN:
            args = [side, scene["child"], actor, True, False, False, "", None, int(scene["salvaged"]), None]
            return SPAWN_FN, actor, args, self.spawn(side, scene["child"], actor, scene["salvaged"])
        return self.discard()

    def operation(self, frame, fn, args):
        state, source = self.state, frame.uid
        side = state.cards[source]["owner"]
        if fn == DRAW_FN:
            require((source == 51 and self.scene["event"] == DRAW) or
                    (source == 31 and self.scene["event"] == SUCCESS), "unverified_draw_path")
            count = 1 if source == 51 else 2
            check(args, [source, side, count, False, False, 0.4000000059604645], "unknown_draw_params")
            return [self.draw(side)["id"] for _ in range(count)]
        if fn == SPAWN_FN and source == 51:
            key = self.prepared["parents"][SPAWN]["children"][self.next_id - 9001]
            check(args, [side, key, source, True, False, False, "", None, 0], "wrong_incoming_card")
            self.assumptions.add("unused_spawn_result_instance_or_id")
            return self.spawn(side, key, source, False)
        if fn == "PlayCardDirectlyFromHand":
            check(args, [ref(31), False, self.actor, -1], "unknown_direct_play")
            c = state.cards[31]
            require(state.hand(side)[-1] == c and not c["words"], "unconfirmed_discard_play")
            c.update(zone=side+4, slot=2, entered=9)
            c["fields"]["WasRightMostWhenPlayedFromHandKey"] = dict(type=4, value="1")
            return True
        if fn == BOARD:
            key = self.scene["name"]
            check(args, [side, False, key, source, None, False, -1, 0, False, False, None, False],
                  "unbound_discard_spawn")
            require(self.scene["event"] == ATTEMPT and self.scene["deck"], "unbound_deck_spawn")
            state.add(9001, key, side, side+4, 2)["entered"] = 9
            if self.enabled:
                self.requested.append(key)
                self.effects.append(dict(fn=fn, flag=False, spawner=source, spawned=9001, method=3, trace=None))
                return 9001
            return ref(9001)
        if fn == "DrawSpecificCardFromDeckBySide":
            check(args, [31, 31, side, True], "unverified_specific_draw")
            return self.draw(side, selected=31, seen=True)
        raise ValueError("unverified_operation:" + fn)
