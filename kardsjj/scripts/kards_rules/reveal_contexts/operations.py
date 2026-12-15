"""Narrow KLink contracts for revealed units, cipher sightings and shuffled decks."""
from copy import deepcopy

from ..bytecode import require
from .declarations import INSERT, INTEL, LOCATION, PLAY, REVEAL, SHUFFLE, SHUFFLE_FN, SPAWN
from .replay import Replay
from .state import check, ref


class Model(Replay):
    def scalar(self, fn, source, *, numeric=False):
        if not self.enabled:
            return None
        forced = int(self.high) if numeric else self.high
        self.effects.append(dict(fn=fn, forced=forced, original_null=True, source=source, during_play=True))
        return forced

    def event(self, entry, actor, args, named):
        muted = self.scene["muted"] and entry == self.scene["event"]
        state = self.state.data
        event = dict(entry=entry, muted=muted, source=31, actor=actor, controller=self.scene["owner"],
                     args=args, named=named, start=len(self.trace), begin=len(self.calls), before=deepcopy(state))
        if not muted:
            self.program(31, entry, named)
        event.update(end=len(self.trace), finish=len(self.calls), after=deepcopy(state))
        self.events.append(event)

    def shuffle(self, side, actor):
        deck = self.state.data["decks"][side-1]
        if deck:
            self.state.arrange(side, self.state.shuffle(deck, SHUFFLE_FN))
            self.event(SHUFFLE, actor, [side, ref(actor)], dict(deckSide=side, instigatorCard=ref(actor)))
        return self.scalar(SHUFFLE_FN, actor)

    def parent_action(self):
        scene, state = self.scene, self.state
        side = scene["actor"]
        actor = 2 if side == scene["owner"] else 42
        playing = bool(scene["parent"])
        event = scene["event"]
        if playing:
            actor = 51
            state.play()
        if event == REVEAL:
            uid = 42 if scene["case"] == "other" else 31
            state.reveal(uid)
            if uid == 31 and "Suppressed" not in state.cards[uid]["words"]:
                self.event(REVEAL, 31, [], {})
                if LOCATION in self.prepared["programs"][scene["name"]]["entrypoints"]:
                    zone = scene["zone"]
                    self.event(LOCATION, 31, [0, zone, False, "Uncategorized "],
                               dict(cardMoved=ref(31), oldLocation=0, newLocation=zone, ChangeOwner=False,
                                    MoveReason="Uncategorized "))
            return "RevealCard", actor, [uid, actor, None], 0
        if event == INTEL:
            value = state.cards[51]["cipher"] if playing else scene["amount"]
            require(value == scene["amount"], "cipher_mismatch")
            self.event(INTEL, actor, [ref(actor), value], dict(intelCard=ref(actor), intelValue=value))
            self.visible = state.expose(side, value)
            if not playing:
                return "SetCardsSeenByCipher", actor, [value, actor, side, None], None
            state.data["played"].append(actor)
        elif event == SHUFFLE:
            if not playing:
                value = self.shuffle(scene["deck_side"], actor)
                return SHUFFLE_FN, actor, [scene["deck_side"], False, actor, None], value
            state.data["played"].append(actor)
            self.program(actor, PLAY, {})
        else:
            raise ValueError("unknown_stimulus")
        return "PlayCard", actor, [actor], True

    def evaluate(self, row):
        require("error" not in row, "driver_error")
        check([row["scene"], row["mode"], row["handled"]], [self.scene, self.mode, True], "wrong_stimulus")
        check(row["before"], self.state.data, "mismatch:fixture")
        check([row["fn"], row["actor"], row["args"], row["result"]], list(self.parent_action()), "mismatch:parent")
        return self.verify(row)

    def invoke(self, frame, fn, args, pc):
        state, source = self.state, frame.uid
        unit = frame.card
        side = unit["owner"]
        if fn in ("ChangeAttack", "ChangeDefense", "AddNumberToText", SHUFFLE_FN):
            require(any(x["fn"] == fn and x["index"] == pc for x in frame.decl["proofs"]),
                    "unbound_unused_scalar")
        if fn == "IsLocatedOnBoard":
            return unit["zone"] in (5, 6, 7)
        if fn == "IsSideActive":
            return state.data["active"] == args[0]
        if fn == "IsUnrevealedCovertCard":
            return "Covert" in unit["words"] and not unit["revealed"]
        if fn == "GetOppositeSide":
            return 3-side
        if fn == "GetTurnNumber":
            return state.data["turn"]
        if fn == "HasCustomAbility":
            require(not unit["abilities"], "unmodeled_ability_source")
            return False
        if fn == "GetLocationCardBySide":
            target, = (c for c in state.cards.values() if c["name"] == "fixture_hq" and c["owner"] == args[0])
            return [ref(target["id"]), target["id"]]
        if fn == "GetCardsInHandBySide":
            return [ref(c["id"]) for c in state.hand(args[0])]
        if fn == "GetCardsOnBoardBySide":
            return state.board(args[0], units=args[1], covert=args[2])
        if fn in ("GetAllUnitsOnBoard", "GetAllCardsOnBoard"):
            return state.board(units=fn == "GetAllUnitsOnBoard", covert=args[0])
        if fn == "GetRandomCard":
            require(args[1] is False and args[0] and all(state.get(c)["name"] in ("fixture_hq", "fixture_unit")
                                                         for c in args[0]), "unconfirmed_random_pool")
            return state.pick(args[0], fn)
        if fn == "Array_Get":
            require(0 <= args[1] < len(args[0]), "array_index")
            return args[0][args[1]]
        if fn in ("JSON_GetBool", "JSON_GetInt"):
            c = state.get(args[0])
            field = c["fields"].get(args[1])
            if field is None:
                return [False if fn == "JSON_GetBool" else 0, False]
            require(field["type"] == (4 if fn == "JSON_GetBool" else 3), "unknown_field_type")
            return [field["value"] == "1" if fn == "JSON_GetBool" else int(field["value"]), True]
        if fn == "JSON_SetBool":
            card, key, val = args
            require(type(val) is bool and key and card == ref(source), "invalid_field_write")
            state.get(card)["fields"][key] = dict(type=4, value=str(int(val)))
            if self.enabled:
                self.effects.append(dict(fn=fn, target=source, typed=True, value=val, written=True))
                return True
            return None
        if fn == "PersistCustomFields":
            check(args, [source, False], "unbound_persistence")
            return None
        if fn in ("ChangeAttack", "ChangeDefense", "ChangeOperationCost"):
            key = {"ChangeAttack": "attack", "ChangeDefense": "defense", "ChangeOperationCost": "operation"}[fn]
            check(args[4:], [False] * (3 if key == "operation" else 1), "unsupported_buff_signature")
            require(args[1] == source, "unbound_buff_source")
            state.buff(args[0], source, key, args[2], args[3])
            return None if key == "operation" else self.scalar(fn, source)
        if fn == "DamageCard":
            check(args[2:], [source, False, False, False], "unbound_damage")
            remaining = state.damage(args[0], args[1])
            if self.enabled:
                self.effects.append(dict(fn=fn, target=args[0]["id"], on_board=True,
                                         before=remaining+args[1], after=remaining, destroyed=False))
                return False
            return None
        if fn == "AddNumberToText":
            check(args, [source, "" if self.enabled else None, 0], "unrecognized_display")
            if self.enabled:
                self.effects.append(dict(fn=fn, source=source, target=source, input="", style=0, observer=False,
                    before="", suffix="", readback="", written=True, forced=int(self.high), original_null=True,
                    during_play=True))
                return int(self.high)
            return None
        if fn == SPAWN:
            child, = self.prepared["tested"][self.scene["name"]]["required"]
            check(args, [side, False, child, source, None, False, -1, 0, False, False,
                         *([] if self.enabled else [None]), True], "unconfirmed_generation")
            n = sum(c["zone"] == side+4 for c in state.cards.values())
            require(n < 5, "full_board")
            state.add(9001, child, side, side+4, n)["entered"] = 9
            if self.enabled:
                self.requested.append(child)
                self.effects.append(dict(fn=fn, flag=True, spawner=source, spawned=9001, method=6, trace=None))
                return 9001
            return ref(9001)
        if fn == INSERT and source == 51:
            child = self.prepared["parents"][SHUFFLE]["child"]
            check(args, [side, child, source, 1, 0, *[False] * 5], "unconfirmed_deck_insertion")
            deck = state.data["decks"][side-1]
            state.add(9001, child, side, side, 0)
            # The pinned engine consumes a padded random index, even for a
            # top insertion. The range includes the newly created instance.
            state.pick(list(range(len(deck)+2)), INSERT)
            state.arrange(side, [9001, *deck])
            if self.enabled:
                self.requested.append(child)
                self.effects.append(dict(fn=fn, spawner=51, count=1, side=side, key=child, ids=[9001], zone="decks"))
            return [9001]
        if fn == SHUFFLE_FN and source == 51:
            check(args, [side, False, source], "wrong_shuffle_side")
            return self.shuffle(side, source)
        raise ValueError("unverified_method:" + fn)
