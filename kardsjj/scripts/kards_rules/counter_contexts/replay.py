"""Predict all observed operations from the fixture, declarations and client code alone."""
from copy import deepcopy

from ..bytecode import require
from ..reveal_contexts import operations, replay
from ..reveal_contexts.state import check, ref
from .declarations import (ACTOR, BEFORE_PLAY, COUNTER, DEATH, DEPLOY, DRAW, HAND_SPAWN, ORDER_PLAY,
                           PLAY, TAG, TAG_READ)

IMPLICIT = {"IsLocatedOnBoard", "IsLocatedInHand", "IsSideActive", "GetOppositeSide", "getAndDecryptKredit",
            "ShouldGotchaTrigger"}
LIBRARY = {"GetLocationCardBySide", "DamageCard", "ChangeAttack", "ChangeDefense", "ChangeKreditCost",
           DRAW, "GiveShock", HAND_SPAWN, "GotchaTriggered"}


class Frame(replay.Frame):
    def expr(self, item):
        if set(item) == {"float"} and type(item["float"]) is float:
            return item["float"]
        if item == dict(var="K2Node_Event_cardPlayed_1", scope="local") and self.entry == BEFORE_PLAY:
            check(self.named, dict(cardPlayed=ref(51)), "ambiguous_play_input")
            return ref(51)
        if item.get("var") == "originalSide" and "ctx" in item and item["scope"] == "instance":
            card = self.m.state.get(self.expr(item["ctx"]))
            require(card["original"], "unknown_original_owner")
            return card["owner"]
        if item == dict(struct="/Script/GameplayTags.GameplayTag", array=[dict(name=TAG)]):
            return [TAG]
        return super().expr(item)

    def math(self, fn, args):
        if fn in ("BooleanOR", "Not_PreBool"):
            require(all(type(v) is bool for v in args) and len(args) == (2 if fn == "BooleanOR" else 1),
                    "untyped_guard")
            return any(args) if fn == "BooleanOR" else not args[0]
        return super().math(fn, args)

    def call(self, step):
        fn, pc, outputs = step["fn"], step["i"], step["outs"]
        slots = [o["param"] for o in outputs]
        require(slots == sorted(set(slots)) and slots and all(
            step["args"][o["param"]].get("var") == o["slot"] and step["args"][o["param"]]["scope"] == "local"
            for o in outputs), "unbound_output")
        args = [self.expr(a) for i, a in enumerate(step["args"]) if i not in slots]
        target = step.get("recv")
        if fn in IMPLICIT:
            require(target is None, "unexpected_receiver")
            receiver = None
        elif fn in LIBRARY:
            require(target == dict(var="cardFunction", scope="instance"), "missing_library_receiver")
            receiver = self.uid
        elif fn == TAG_READ:
            require(target == dict(var="countermeasureTriggering", scope="local"), "unknown_tag_receiver")
            receiver = self.m.state.get(self.expr(target))["id"]
            require(receiver == self.m.scene["subject"], "wrong_tag_subject")
        elif fn in ("IsOrder", "IsGotcha"):
            receiver = self.m.state.get(self.expr(target))["id"]
            require(self.entry in (ORDER_PLAY, BEFORE_PLAY) and receiver == 51 and not args,
                    "unknown_type_receiver")
        else:
            raise ValueError("unsupported_call:" + fn)
        result = self.m.invoke(self, fn, args, pc)
        pos = self.m.state.data
        self.m.calls.append(dict(entry=self.entry, source=self.uid, receiver=receiver, pc=pc, fn=fn, handled=True,
                                 inputs=args, result=result, seed=pos["seed"], cursor=pos["cursor"]))
        if result is None:
            require(fn in ("ChangeAttack", "ChangeDefense", "ChangeKreditCost", "GiveShock", "DamageCard",
                           "GotchaTriggered"), "missing_result")
            return
        values = [result] if len(slots) == 1 else result
        for out, value in zip(outputs, values, strict=True):
            self.values[out["slot"]] = value
            self.m.stores.append(dict(entry=self.entry, pc=pc, slot=out["slot"], value=value))


def _base(c):
    c.update(original=True, gotcha=0, base_cost=c["cost"])
    if c["armor"] > 0:
        c["words"] = sorted(set(c["words"]) | {"HeavyArmor"})
    return c


class Model(operations.Model):
    def __init__(self, prepared, scene, seed, mode):
        # Reuse the same owner-relative HQ, board, hand and deck fixture as the
        # other probes. No observed value may initialize this ledger.
        super().__init__(prepared, dict(scene, known=False, age=7, mark=False, parent=None), seed, mode)
        self.scene = scene
        state = self.state
        self.setup = []
        state.data.update(destroyed=[], unit_destroyed_this_turn=False, stop=False)
        for c in state.cards.values():
            _base(c)
        side = scene["actor"]
        zone = side + (4 if scene["event"] == DEATH else 2)
        name = scene["parent"]
        if not name:
            require(scene["event"] == COUNTER, "missing_witness")
            name = "fixture_counter"
            state.profiles = dict(state.profiles, fixture_counter=dict(
                stats=dict(cost=1, attack=0, defense=0, operation_cost=0),
                keywords=[], heavy_armor=0, effect_type=0, cipher=0))
        elif scene["counter"]:
            pair = prepared["parents"][COUNTER]
            require(name == pair["order"]["name"] and scene["counter"] == pair["countermeasure"]["name"],
                    "unexpected_counter_witness")
        else:
            require(name == prepared["parents"][scene["event"]]["name"], "wrong_witness")
        slot = sum(c["zone"] == zone for c in state.cards.values())
        actor = _base(state.add(51 if scene["counter"] else scene["subject"], name, side, zone, slot))
        if scene["counter"]:
            team = 3-side
            state.data.update(active=team, turn=8)
            armed = _base(state.add(scene["subject"], scene["counter"], team, team+2, len(state.hand(team))))
            armed["seen"] = scene["seen"]
            if scene["case"] == "play_suppressed":
                source = state.cards[31]
                source["words"] = sorted(source["words"] + ["Suppressed"])
        elif scene["event"] == COUNTER:
            actor.update(gotcha=1, seen=scene["seen"])
            if scene["tag"]:
                actor["fields"]["__customGameplayTags"] = dict(type=2, value=scene["tag"])
        elif scene["event"] == DEATH:
            actor["entered"] = 4

    def program(self, source, entry, inputs, named=None):
        decl = self.prepared["models"][self.state.cards[source]["name"]]
        p = decl["code"]
        graph = entry in p["entrypoints"]
        if graph:
            require(entry in (PLAY, ORDER_PLAY, BEFORE_PLAY, ACTOR[DEATH]), "unexpected_witness_entry")
        else:
            require(source == 31 and entry == self.scene["event"] and
                    list(inputs) == p["local_inputs"][entry], "unknown_local_inputs")
        steps = p["steps"] if graph else p["locals"][entry]
        pc = p["entrypoints"][entry] if graph else steps[0]["i"]
        indices = {step["i"]: i for i, step in enumerate(steps)}
        require(len(indices) == len(steps), "ambiguous_address")
        frame = Frame(self, source, entry, named or {}, decl, 0)
        frame.values.update(inputs or {})
        self.programs += 1
        pos = indices[pc]
        while len(self.trace) < 512:
            step = steps[pos]
            op, pc = step["op"], step["i"]
            self.trace.append(dict(entry=entry, source=source, pc=pc))
            pos += 1
            if op == "return":
                if graph or entry == COUNTER:
                    # No output requested by the engine, including a local qqq slot.
                    return {}
                value = frame.values["TriggerMultiple"]
                require(type(value) is int and value in (0, 1), "unknown_multiplicity")
                return dict(TriggerMultiple=value)
            if op == "jumpIfNot":
                decision = frame.expr(step["cond"])
                require(type(decision) is bool, "untyped_branch")
                if decision:
                    continue
            if op in ("jumpIfNot", "jump"):
                pos = indices[step["to"]]
            elif op == "set":
                value = frame.expr(step["src"])
                if step["dst_scope"] == "instance":
                    require(step["dst"] in self.scene["flags"] and type(value) is bool, "unexpected_write")
                    frame.card["variables"][step["dst"]] = value
                else:
                    require(step["dst_scope"] == "local", "unknown_scope")
                    frame.values[step["dst"]] = value
            elif op == "call":
                frame.call(step)
            else:
                raise ValueError("unexpected_instruction:" + op)
        raise ValueError("unbounded_trigger")

    def _window(self, source, entry, args, named, inputs=None, wanted=None):
        if source == 31 and "Suppressed" in self.state.cards[source]["words"]:
            return 0
        muted = source == 31 and entry == self.scene["event"] and self.scene["muted"]
        row = dict(source=source, entry=entry, args=args, named=named, inputs=inputs, wanted=wanted,
                   muted=muted, actor=51 if entry in (ORDER_PLAY, BEFORE_PLAY) else self.scene["subject"],
                   controller=self.state.cards[source]["owner"],
                   start=len(self.trace), begin=len(self.calls), before=deepcopy(self.state.data))
        outputs = {} if muted else self.program(source, entry, inputs, named)
        row.update(outputs=outputs, end=len(self.trace), finish=len(self.calls), after=deepcopy(self.state.data))
        self.events.append(row)
        return outputs.get("TriggerMultiple", 0)

    def parent_action(self):
        state, scene = self.state, self.scene
        if scene["counter"]:
            return self.play_against_counter()
        event = scene["event"]
        uid = scene["subject"]
        actor = state.cards[uid]
        instigator = 42 if scene["owner"] == scene["actor"] else 2
        if event == COUNTER:
            require(actor["gotcha"] == 1 and actor["zone"] == actor["owner"]+2, "not_armed")
            actor.update(gotcha=0, zone=8, entered=9)
            named = dict(countermeasureTriggering=ref(uid))
            self._window(31, event, [], named, named)
            return "GotchaTriggered", uid, [ref(uid), instigator, False, False, None], self.scalar("GotchaTriggered", uid)
        require(uid == 51, "wrong_parent_instance")
        if event == DEPLOY:
            state.play()
            state.data["played"].append(uid)
            named = dict(cardTriggered=ref(uid), instigatorID=uid)
            extra = self._window(31, event, [ref(uid), uid], named, named, ["TriggerMultiple"])
            for _ in range(1+extra):
                self.program(uid, ACTOR[event], None)
            return "PlayCard", uid, [uid], True
        require(event == DEATH, "unknown_trigger")
        actor["zone"] = 8
        state.data.update(unit_destroyed_this_turn=True, destroyed=[uid])

        def death(repeated):
            self._window(uid, ACTOR[event], [ref(instigator), repeated],
                         dict(killer=ref(instigator), TriggerNotDestroyed=repeated))
            named = dict(cardTriggered=ref(uid), instigatorID=instigator)
            return self._window(31, event, [ref(uid), instigator, False], named,
                                dict(named, SelfAlsoDestroyed=False), ["TriggerMultiple"])

        extra = death(False)
        for _ in range(extra):
            # KLink broadcasts the repeat too. Its return is not consumed recursively.
            death(True)
        return "Destroy", uid, [uid, instigator], None

    def verify(self, row):
        check(row["setup"], self.setup, "activation_mismatch")
        return super().verify(row)

    def play_against_counter(self):
        state, scene = self.state, self.scene
        uid, side = scene["subject"], scene["actor"]
        order, counter = state.cards[51], state.cards[uid]
        data = state.data
        require(data["active"] == counter["owner"] == 3-side and counter["zone"] == 5-side
                and order["zone"] == side+2, "invalid_play_setup")
        toggles = 2 if scene["case"].startswith("play_unarmed") else 1
        for i in range(toggles):
            cost = counter["cost"]
            data["kredits"][counter["owner"]-1] += cost if i else -cost
            counter["gotcha"] = 1-i
            counter["fields"]["kreditsPayed"] = dict(type=3, value=str(cost))
            self.setup.append(dict(played=True, pending=False, ordered=[] if i else [uid],
                                   id=uid, after=deepcopy(data)))
        data.update(active=side, turn=9)
        data["kredits"][side-1] -= order["cost"]
        order.update(zone=8, slot=0, entered=9)
        named = dict(cardPlayed=ref(51))
        if counter["gotcha"]:
            self._window(uid, ORDER_PLAY, [], named)
            require(data["stop"], "order_not_canceled")
        else:
            tags = self.prepared["models"][scene["name"]]["tags"]
            if BEFORE_PLAY in tags:
                self._window(31, BEFORE_PLAY, [ref(51)], named)
            data["played"].append(51)
            self.program(51, PLAY, None)
            if ORDER_PLAY in tags:
                self._window(31, ORDER_PLAY, [ref(51)], named)
            self._window(uid, ORDER_PLAY, [ref(51)], named)
        return "PlayCard", 51, [51], True

    def invoke(self, frame, fn, args, pc):
        state, c = self.state, frame.card
        side = c["owner"]
        if fn == "IsLocatedInHand":
            return c["zone"] == side+2
        if fn == "getAndDecryptKredit":
            return c["base_cost"]
        if fn in ("IsOrder", "IsGotcha"):
            require(self.scene["counter"] and self.prepared["profiles"][state.cards[51]["name"]]["stats"]["kind"]
                    == "order", "unknown_order_kind")
            return fn == "IsOrder"
        if fn == "ShouldGotchaTrigger":
            check(args, [ref(51)], "unexpected_counter_target")
            require(c["name"] == self.scene["counter"] and not state.cards[51]["words"], "unbound_gotcha_guard")
            return c["gotcha"] > 0 and side != state.data["active"] and c["zone"] == side+2
        if fn == "GotchaTriggered":
            uid = self.scene["subject"]
            check(args, [ref(uid), 51, True, False], "wrong_cancel_flags")
            require(c["id"] == uid and c["gotcha"] == 1 and c["zone"] == side+2 and
                    any(p["fn"] == fn and p["index"] == pc for p in frame.decl["proofs"]), "counter_not_ready")
            c.update(gotcha=0, zone=8, entered=9)
            named = dict(countermeasureTriggering=ref(uid))
            self._window(31, COUNTER, [], named, named)
            state.data["stop"] = True
            state.cards[51]["entered"] = 0
            return self.scalar(fn, uid)
        if fn == TAG_READ:
            check(args, [[TAG]], "unknown_tag")
            subject = state.cards[self.scene["subject"]]
            require(subject["name"] == "fixture_counter", "unconfirmed_tags")
            return subject["fields"].get("__customGameplayTags") == dict(type=2, value=TAG)
        if fn in ("GiveShock", "ChangeKreditCost"):
            require(any(x["fn"] == fn and x["index"] == pc for x in frame.decl["proofs"]), "unproven_unused_slot")
            if fn == "GiveShock":
                check(args, [31, 31], "wrong_shock_target")
                require(not c["words"] and c["zone"] in (5, 6, 7), "unverified_shock")
                c["words"].append("Shock")
                return self.scalar(fn, 31, numeric=True)
            check(args, [ref(31), 31, args[2], 1, False], "unsupported_cost_signature")
            amount = args[2]
            require(c["zone"] == side+2 and not c["buffs"] and type(amount) is int and c["cost"]+amount >= 0,
                    "unverified_cost_adjustment")
            c["base_cost"] += amount
            c["cost"] += amount
            c["buffs"].append(dict(id=31, temporary=False, attack=0, defense=0, operation=0, cost=amount))
            return self.scalar(fn, 31)
        if fn == DRAW:
            count = 2 if frame.uid == 51 else 1
            check(args, [frame.uid, side, count, False, False, 0.4000000059604645], "unverified_draw")
            deck = state.data["decks"][side-1]
            require(len(deck) >= count and len(state.hand(side))+count <= 9, "draw_outside_fixture")
            drawn = []
            for _ in range(count):
                uid = deck.pop(0)
                require(state.cards[uid]["name"] == "fixture_unit", "unbound_drawn_effects")
                state.cards[uid].update(zone=side+2, slot=len(state.hand(side)))
                drawn.append(uid)
            return drawn
        if fn == HAND_SPAWN:
            key, = self.prepared["tested"][self.scene["name"]]["required"]
            check(args, [side, key, 31, True, False, False, "", None, 0], "unsupported_hand_creation")
            n = len(state.hand(side))
            require(n < 9, "hand_full")
            _base(state.add(9001, key, side, side+2, n))["seen"] = True
            self.assumptions.add("unused_spawn_result_instance_or_id")
            if self.enabled:
                self.requested.append(key)
                self.effects.append(dict(fn=fn, spawner=31, count=1, side=side, key=key, ids=[9001], zone="hands"))
            return 9001 if self.high else ref(9001)
        return super().invoke(frame, fn, args, pc)
