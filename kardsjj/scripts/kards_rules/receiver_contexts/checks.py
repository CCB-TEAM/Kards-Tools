"""Predict fixture states independently of the measured engine results."""
from collections import Counter

from ..bytecode import require
from ..storage import canonical, digest
from .plans import ABILITY, ACTIVE, DESTROY, GUARD, LOCATION, OPPOSITE, PLAY, TARGET, number


def equal(actual, expected, why):
    # True is not an acceptable card id, integer 1 is not a boolean.
    require(canonical(actual) == canonical(expected), why)


def _fixture(profile, scene):
    owner = scene["owner"]
    state = dict(active=owner, turn=7, front=0, spent=0, pending=False, kredits=[12, 12],
                 maximum=[12, 12], hq=[20, 20], random=0)
    if scene["poor"]:
        state["kredits"][owner - 1] = profile["cost"] - 1
    cards = {}

    def piece(i, name, side, zone, slot):
        hq = name == "hq"
        cards[i] = dict(id=i, name=name, owner=side, origin=side, zone=zone, slot=slot,
                        under_enemy_control=False, cost=0 if hq else 3, attack=0 if hq else 4,
                        defense=20 if hq else 4, max_defense=20 if hq else 4,
                        kind="location" if hq else "infantry", faction_id=1 if name == "foreign" else 3,
                        used_triggers=[], select=False, is_suppressed=False, has_attacked_this_turn=False,
                        has_moved_this_turn=False, has_been_attacked_this_turn=False, keywords=[], fields={},
                        abilities={}, variables={}, target=None)
    for side in (1, 2):
        piece(number(side, 1), "hq", side, side + 4, 0)
        piece(number(side, 2), "infantry", side, side + 4, 1)
        piece(number(side, 3), "infantry", side, side + 2, 0)
        piece(number(side, 4), "infantry", side, side, 0)
        piece(number(side, 5), "foreign", side, side + 2, 1)
    piece(31, profile["name"], owner, owner + 2 if scene["play"] else 8 if profile["kind"] == "order"
          else owner + 4, 2)
    cards[31].update({key: profile[key] for key in ("attack", "defense", "cost", "kind", "select", "keywords")})
    cards[31].update(used_triggers=profile["triggers"], max_defense=profile["defense"])
    if scene["full"]:
        front = cards[scene["subject"]]
        side = front["owner"]
        front.update(zone=7, slot=0)
        state["front"] = side
        for slot in range(1, 5):
            if slot != 2 or side != owner:
                piece(60 + slot, "infantry", side, side + 4, slot)
    if scene["grant"]:
        cards[scene["subject"]]["abilities"]["destruction"] = [31]
    state["cards"] = [cards[k] for k in sorted(cards)]
    return state, cards


class Check:
    """Model only the exercised queries and state edits. Refuse any extra one."""

    def __init__(self, plan, scene, row, corrected):
        self.plan, self.scene, self.row, self.corrected = plan, scene, row, corrected
        self.owner, self.subject = scene["owner"], scene["subject"]
        self.program, self.site = plan["program"], plan["site"]
        self.state, self.cards = _fixture(plan["profile"], scene)
        self.calls, self.stores, self.effects, self.locals = [], [], [], []
        self.diagnostics = {}
        self.phase, self.entry = "play", PLAY
        self.source = self.cards[31]
        self.sampled = []

    def store(self, step, result):
        values = result if len(step["outs"]) > 1 else [result]
        for slot, value in zip(step["outs"], values, strict=True):
            self.stores.append(dict(phase=self.phase, pc=step["i"], fn=step["fn"], slot=slot["slot"], value=value))

    def call(self, fn, receiver, args, result):
        local = self.entry == GUARD
        idx = 0 if local else self.program["entrypoints"][self.entry]
        block = self.program["locals"][GUARD] if local else self.program["steps"]
        matches = [s for s in block if s.get("fn") == fn and s["i"] >= idx]
        # Some loop bodies and the shared support-line tail precede the entry.
        if not matches and fn in ("GetSupportLineLocationBySide", "IsLocationFull", "CustomAbilityAdd"):
            matches = [s for s in block if s.get("fn") == fn]
        require(matches, "missing_program_call")
        step = matches[0]
        explicit = fn == OPPOSITE and self.entry == self.site["entry"]
        changed = self.corrected and explicit
        if explicit:
            require(step["i"] == self.site["pc"], "wrong_instruction")
            self.sampled.append(receiver)
        original = 3 - self.owner if fn == OPPOSITE else result
        self.calls.append(dict(phase=self.phase, entry=self.entry, fn=fn, pc=step["i"], self=31,
                               receiver=receiver, owner=self.cards[receiver]["owner"] if receiver else None,
                               inputs=args, handled=True, explicit_site=explicit, changed=changed,
                               original=original, result=result))
        if fn not in ("CustomAbilityAdd", "LoseKreditSlot", "GainKreditSlot"):
            self.store(step, result)

    def opposite(self, receiver):
        predicted = 3 - (self.cards[receiver]["owner"] if receiver and self.corrected else self.owner)
        self.call(OPPOSITE, receiver, [], predicted)
        return predicted

    def target(self, phase, target):
        self.phase, self.entry = phase, GUARD
        self.call(TARGET, 31, [{"id": 31}], [True, {"id": target}])
        ok = self.opposite(target) == self.owner
        self.locals.append(dict(phase=phase, fn=GUARD, outputs=dict(canIt=ok, reason="" if ok else "enemy",
                                reasonParam1="", reasonParam2="", targetedCard={"id": target})))
        return ok

    def sweep(self, phase):
        # This engine scans the board for *any* playable target. Its failure
        # leaves the last checked targetOverride, which must not be hidden.
        for i in (1, 2, 41, 42):
            ok = self.target(phase, i)
            self.source["variables"]["targetOverride"] = None if ok else {"id": i}
            if ok:
                return True
        return False

    def damage(self, target, source):
        amount, c = self.plan["damage"], self.cards[target]
        self.call("DamageCard", 31, [dict(id=target), amount, source, False, False, False], False)
        self.effects.append(dict(fn="DamageCard", target=target, on_board=True, before=c["defense"],
                                 after=c["defense"] - amount, destroyed=False))
        c["defense"] -= amount
        if c["kind"] == "location":
            self.state["hq"][c["owner"] - 1] = c["defense"]

    def play(self):
        selected = self.source["select"]
        can_target, playable = None, None
        reason = ""
        if selected:
            if not self.subject:
                reason = "no_target"
            elif not self.target("target", self.subject):
                reason = "enemy"
            elif self.cards[self.subject]["zone"] not in (5, 6, 7):
                reason = "not_on_board"
            elif self.scene["poor"]:
                reason = "play_from_hand_not_enough_kredits_to_target"
            can_target = not reason
        equal(self.row["target_rejection"], reason, "wrong_target_rejection")
        if self.scene["play"]:
            playable = not self.scene["poor"] and (not selected or self.sweep("guard"))
        played = playable is True and can_target is not False
        equal([self.row["can_target"], self.row["can_play"], self.row["played"]],
              [can_target, playable, played], "wrong_target_or_availability")
        rejection = "kredit 不足" if self.scene["poor"] else "no_legal_play_target" if playable is False else ""
        equal(self.row["rejection"], rejection, "wrong_rejection")
        equal(self.row["guarded"], self.state, "unexpected_guard_effect")
        if not played:
            return
        if selected:
            require(self.sweep("play"), "lost_target")
        self.phase, self.entry = "play", PLAY
        self.source.update(zone=8, slot=0)
        self.state["kredits"][self.owner - 1] -= self.source["cost"]
        if selected:
            self.source["target"] = self.subject
            getter = next(s for s in self.program["steps"] if s.get("fn") == "GetPlayFromHandDamage")
            self.store(getter, self.plan["damage"])
            self.diagnostics["<local-ran:GetPlayFromHandDamage>"] = 1
            self.damage(self.subject, 31)
        else:
            if self.plan["slots"]:
                self.call("LoseKreditSlot", 31, [self.owner], None)
                self.state["maximum"][self.owner - 1] -= 1
            if self.plan["all_zones"]:
                self.source["variables"]["TempCard"] = {"id": 31}
                self.diagnostics["<local-ran:isAlreadyAffectedByOtherYamato>"] = 3
            for index in ((2, 3, 4) if self.plan["all_zones"] else (2,)):
                i = number(self.owner, index)
                self.call("CustomAbilityAdd", 31, ["destruction", i, 31, False, index != 2, False], False)
                self.cards[i]["abilities"]["destruction"] = [31]

    def destroy(self):
        target = self.cards[self.subject]
        side = target["owner"]
        self.phase = "destroy"
        self.entry = "OnDestroyed" if self.subject == 31 else DESTROY
        ev, = self.row["events"]
        start = next(i for i, s in enumerate(self.row["trace"]) if s["phase"] == self.phase)
        equal([ev["phase"], ev["self"], ev["subject"], ev["entry"], ev["start"], ev["end"]],
              ["destroy", 31, self.subject, self.entry, start, len(self.row["trace"])], "wrong_event")
        for card in self.cards.values():
            if card["zone"] == target["zone"] and card["slot"] > target["slot"]:
                card["slot"] -= 1
        target["zone"] = 8
        self.state["front"] = 0
        equal(ev["before"], self.state, "wrong_before_event")
        linked = target["abilities"].get("destruction") == [31]
        if self.plan["damage"]:
            self.call(ABILITY, self.subject, ["destruction", 31], linked)
            if linked:
                dest = self.opposite(self.subject)
                hq = number(dest, 1)
                self.call(LOCATION, 31, [dest], [dict(id=hq), hq])
                self.damage(hq, self.subject)
                if self.plan["slots"]:
                    self.call("GainKreditSlot", 31, [dict(id=self.subject), side], None)
                    self.state["maximum"][side - 1] += 1
        else:
            result = self.opposite(self.subject if self.entry == DESTROY else None)
            active = result == self.state["active"]
            self.call(ACTIVE, None, [result], active)
            if active:
                require(self.entry == DESTROY, "requires_pool")
                self.call(ABILITY, self.subject, ["destruction", 31], linked)
                if linked:
                    require(sum(c["zone"] == side + 4 for c in self.cards.values()) == 5, "requires_pool")
                    self.source["variables"].update(cardDestroyed=self.subject, tmpSide=side)
                    self.call("GetSupportLineLocationBySide", 31, [side], side + 4)
                    self.call("IsLocationFull", 31, [side + 4], True)
        equal(ev["after"], self.state, "wrong_after_event")

    def check(self, seed):
        row = self.row
        require("error" not in row, "probe_error")
        equal([row["candidate"], row["scene"], row["seed"], row["target_preserved"], row["transferred"]],
              [self.corrected, self.scene, seed, True, self.scene["transfer"]], "scene_changed")
        require(not any(row[k] for k in ("faults", "unimplemented_calls", "unsupported_ops",
                                          "variant_fallbacks", "scripted")), "kernel_diagnostic")
        equal(row["before"], self.state, "wrong_fixture")
        self.play()
        equal(row["played_state"], self.state, "wrong_play_effect")
        if self.scene["transfer"]:
            new = 3 - self.owner
            self.cards[self.subject].update(owner=new, zone=new + 4, slot=2, under_enemy_control=True)
        self.state["active"] = self.scene["active"]
        equal(row["prepared"], self.state, "wrong_transfer_or_preparation")
        if self.scene["destroy"]:
            self.destroy()
        else:
            require(not row["events"], "unexpected_event")
        equal(row["after"], self.state, "wrong_final_state")
        for key in ("calls", "stores", "effects", "locals", "diagnostics"):
            equal(row[key], getattr(self, key), "wrong_" + key)
        self.trace()
        return dict(can_target=row["can_target"], can_play=row["can_play"], played=row["played"],
                    receivers=self.sampled, sides=[c["result"] for c in self.calls if c["explicit_site"]],
                    damage=self.effects, kredits=self.state["kredits"], maximum=self.state["maximum"],
                    hq=self.state["hq"], active=next((c["result"] for c in self.calls if c["fn"] == ACTIVE), None),
                    full=any(c["fn"] == "IsLocationFull" for c in self.calls),
                    state_sha256=digest(row["after"]), trace_sha256=digest(row["trace"]))

    def trace(self):
        row, p = self.row, self.program
        visits = Counter((s["phase"], s["entry"], s["pc"]) for s in row["trace"])
        observed = Counter((c["phase"], c["entry"], c["pc"]) for c in self.calls)
        require(visits and all(visits[k] == count for k, count in observed.items()), "missing_call_trace")
        allowed = {name: {s["i"] for s in block} for name, block in p.get("locals", {}).items()}
        graph = {s["i"] for s in p["steps"]}
        allowed.update({name: graph for name in p["entrypoints"]})
        require(all(phase in ("target", "guard", "play", "destroy") and pc in allowed.get(entry, ())
                    for phase, entry, pc in visits), "unknown_instruction")
        checks = [s for s in row["trace"] if s["entry"] == self.site["entry"]]
        for pc in (self.site["pc"], self.site["consumer_pc"]):
            require(sum(s["pc"] == pc for s in checks) == len(self.sampled), "site_or_consumer_not_reached")
        require(visits["play", PLAY, p["entrypoints"].get(PLAY)] == int(row["played"]), "wrong_play_trace")
        roots = int(row["played"]) + int(self.scene["destroy"])
        if self.scene["destroy"]:
            require(visits["destroy", self.entry, p["entrypoints"][self.entry]] == 1, "wrong_event_trace")
        for name, block in p.get("locals", {}).items():
            count = len(self.locals) if name == GUARD else self.diagnostics.get("<local-ran:" + name + ">", 0)
            require(sum(s["entry"] == name and s["pc"] == block[0]["i"] for s in row["trace"]) == count,
                    "local_entry_mismatch")
            roots += count
        require(row["programs_executed"] == roots and row["steps_executed"] >= len(row["trace"]),
                "extra_program")
