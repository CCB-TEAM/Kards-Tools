"""Independent hand, deck and CanPlay model, including a paid preceding deployment where specified."""
from copy import deepcopy

from ..bytecode import require
from ..draw_contexts.declarations import PLAY, SPAWN_FN
from ..draw_contexts.operations import Hand
from ..reveal_contexts.state import check, ref
from .declarations import BLOCK, COPY, CREATE, DECK, DRAW, PLAYED, SPAWN, TAG
from .replay import Replay, TAG_FIELD


class Fixture(Hand):
    def add(self, uid, name, owner, zone, slot, *, salvaged=False):
        scene = self.scene
        if zone == owner:
            if scene["event"] == DECK:
                name = scene["deck"][slot]
            elif scene["event"] == DRAW and uid == scene["subject"]:
                name = scene["name"]
        return super().add(uid, name, owner, zone, slot, salvaged=salvaged)


class Model(Replay):
    def __init__(self, prepared, scene, seed, mode):
        super().__init__(prepared, scene, seed, mode)
        self.state = state = Fixture(prepared["profiles"], scene, seed)
        self.source = prepared["models"][scene["name"]]
        self.uid, self.side = scene["subject"], scene["owner"]
        self.legality, self.readings = None, []
        side, zone, team = self.side, scene["zone"], scene["team"]
        if scene["event"] == DECK:
            c = state.add(31, scene["name"], side, zone, 2 if zone == side+4 else 3 if zone == side+2 else 0)
            c["entered"] = scene["entered"]
            if scene["opaque"]:
                self.assumptions.add("opaque_name_unread")
                c["fields"][scene["opaque"]] = dict(type=2, value="__probe_marker")
            if scene["prime"]:
                self.assumptions.add("preexisting_tag_in_fixture")
                state.cards[6]["fields"][TAG_FIELD] = dict(type=2, value=TAG)
                c["variables"]["affectedCardID"] = 6
                if c["kind"] != "order":
                    c["fields"]["affectedCardID"] = dict(type=3, value="6")
        if scene["witness"]:
            if scene["parent"]:
                state.add(51, scene["parent"], team, team+2, 8 if scene["full"] else 3)
            elif scene["copy_key"]:
                witness = state.add(51, scene["witness"], team, 8, 0)
                self.creation(51)
                if scene["marked"]:
                    self.assumptions.add("preexisting_boolean_in_fixture")
                    witness["fields"][COPY] = dict(type=4, value="1")
            else:
                state.add(51, scene["witness"], team, team+4, 2)["entered"] = 2
                state.data["kredits"][side-1] = 4
        if scene["full"]:
            actor = scene["actor"]
            for slot in range(len(state.hand(actor)), 9):
                state.add(100+slot, "fixture_unit", actor, actor+2, slot-1 if scene["parent"] else slot)

    def window(self, source, entry, actor, args, named, wanted=None):
        state = self.state.data
        muted = self.scene["muted"] and source == self.uid and entry == self.scene["event"]
        w = dict(entry=entry, actor=actor, muted=muted, source=source, controller=self.state.cards[source]["owner"],
                 inputs=None, wanted=wanted, args=args, named=named, start=len(self.trace),
                 begin=len(self.calls), first_store=len(self.stores), before=deepcopy(state))
        result = None if muted else self.program(source, entry, named)
        w.update(end=len(self.trace), finish=len(self.calls), last_store=len(self.stores), outputs=result or {},
                 after=deepcopy(state))
        self.events.append(w)
        return result

    def creation(self, uid):
        if CREATE in self.source["tags"]:
            for source, c in self.state.cards.items():
                if c["name"] == self.scene["name"]:
                    self.window(source, CREATE, uid, [ref(uid), 0], dict(cardPlayed=ref(uid), method=0))

    def draw(self, side):
        state = self.state
        uid = state.data["decks"][side-1].pop(0)
        card = state.cards[uid]
        require(card["zone"] == side, "wrong_draw_zone")
        if self.scene["event"] == DECK:
            self.window(31, DECK, None, [side], dict(deckSide=side))
            tags = [i for i, c in state.cards.items() if TAG_FIELD in c["fields"]]
            self.readings.append(dict(top=state.data["decks"][self.side-1][0], tagged=tags))
        n = len(state.hand(side))
        if n >= 9:
            card["zone"] = 8
            return None
        card.update(zone=side+2, slot=n)
        if self.scene["event"] == DRAW and uid == self.uid:
            opening = self.scene["opening"]
            self.window(uid, DRAW, uid, [opening, side], dict(drawnCardID=uid, StartOfTurnDraw=opening, drawnSide=side))
        return uid

    def spawn(self):
        state, side, uid = self.state, self.side, self.uid
        n = len(state.hand(side))
        c = state.add(uid, self.scene["name"], side, side+2, n)
        c["seen"] = True
        self.creation(uid)
        if n >= 9:
            c["zone"] = 8
        self.window(uid, SPAWN, uid, [side], dict(spawnedSide=side))
        if self.enabled:
            self.requested.append(c["name"])
            self.effects.append(dict(fn=SPAWN_FN, spawner=2, count=1, side=side, key=c["name"], ids=[uid], zone="hands"))
        return ref(uid)

    def decision(self):
        c = self.state.cards[self.uid]
        if self.scene["event"] == DECK or c["zone"] != self.side+2:
            return
        cost = c["cost"]
        allowed, reason = True, ""
        if cost > self.state.data["kredits"][self.side-1]:
            allowed, reason = False, "kredit 不足"
        elif BLOCK in self.source["code"].get("locals", {}):
            names = self.source["code"]["local_outputs"][BLOCK]
            output = self.window(self.uid, BLOCK, None, [], {}, names)
            allowed, reason = not output["blocked"], output["reason"]
        self.legality = dict(id=self.uid, cost=cost, can_play=allowed, reason=reason)

    def prior(self):
        if not self.scene["parent"]:
            return
        state = self.state
        state.play()
        for slot, card in enumerate(state.hand(self.side)):
            card["slot"] = slot
        state.data["played"].append(51)
        self.program(51, PLAY, {})
        if self.uid in state.cards and PLAYED in self.source["tags"]:
            self.window(self.uid, PLAYED, 51, [ref(51)], dict(cardPlayed=ref(51)))

    def parent_action(self):
        scene, uid, side = self.scene, self.uid, self.side
        if scene["event"] in (DRAW, DECK):
            actor = 2 if scene["actor"] == side else 42
            args = [scene["actor"], scene["opening"], actor]
            return "DrawCard", actor, args, [self.draw(scene["actor"]) for _ in range(scene["count"])]
        if scene["event"] == SPAWN:
            args = [side, scene["name"], 2, True, False, False, "", None, 0, None]
            return SPAWN_FN, 2, args, self.spawn()
        require(scene["event"] == CREATE, "unbound_entry")
        fn = "SpawnCardInDeckBySide"
        args = [side, scene["name"], 2, 1, 0, False, True, False, False, False, None]
        self.state.add(uid, scene["name"], side, side, 0)
        self.state.data["decks"][side-1].sort(key=lambda i: self.state.cards[i]["slot"])
        self.creation(uid)
        # The kernel advances its stream even for an explicit bottom placement.
        self.state.pick(list(range(5)), fn)
        self.state.arrange(side, [6, 7, 8, uid])
        if self.enabled:
            self.requested.append(scene["name"])
            self.effects.append(dict(fn=fn, spawner=2, count=1, side=side, key=scene["name"], ids=[uid], zone="decks"))
        return fn, 2, args, [uid]

    def evaluate(self, row):
        require("error" not in row, "driver_error")
        check([row["scene"], row["mode"], row["handled"]], [self.scene, self.mode, True], "wrong_stimulus")
        check(row["before"], self.state.data, "mismatch:fixture")
        self.prior()
        self.ready = deepcopy(self.state.data)
        check(row["ready"], self.ready, "mismatch:ready")
        check([row["fn"], row["actor"], row["args"], row["result"]], list(self.parent_action()), "mismatch:parent")
        self.decision()
        return self.verify(row)
