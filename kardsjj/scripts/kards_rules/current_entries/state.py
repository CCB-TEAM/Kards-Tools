"""Independent, bounded action settlement for recovered client graphs."""
from copy import deepcopy

from ..bytecode import require
from ..storage import digest
from ..veteran_trials.evidence import _expected
from .scenes import MOVE


def view(snapshot):
    board = {c["id"]: deepcopy(c) for c in snapshot["cards"]}
    require(len(board) == len(snapshot["cards"]), "duplicate_instance")
    return dict(deepcopy(snapshot), cards=board)


def relative(state, side):
    def other(n):
        return n if side == 1 or not n else 3-n
    return dict(state, active=other(state["active"]), front=other(state["front"]),
                cards=[dict(c, owner=other(c["owner"]),
                            zone=(c["zone"] + (1 if c["zone"] % 2 else -1))
                            if side == 2 and 1 <= c["zone"] <= 6 else c["zone"])
                       for c in sorted(state["cards"].values(), key=lambda v: v["id"])])


def unit(profile, uid, owner, zone, slot, **extra):
    data = _expected(profile, False)
    return dict(data, id=uid, owner=owner, zone=zone, slot=slot, name=profile["id"], attacks_this_turn=0,
                card_seen=False, choose_one=0, entered_play_on_turn=-1, fields={}, flag=False,
                has_moved_this_turn=False, is_salvaged=False) | extra


def initial(scene, definitions):
    owner = scene["owner"]
    state = dict(active=owner, turn=7, front=owner if scene["front"] else 0, hq=[20, 20],
                 credits=scene["balance"], opposing=10, cards={})
    board = state["cards"]
    for side, head, count in ((owner, 1, scene["slots"]), (3-owner, 41, scene["opposing"])):
        hq = min(scene["hq_index"], count)
        board[head] = unit(definitions["fixture_hq"], head, side, side+4, hq)
        for i in range(count+1):
            if i == hq:
                continue
            uid = head + 1 + i
            board[uid] = unit(definitions["fixture_infantry"], uid, side, side+4, i)
        for pos in range(4):
            uid = head + 10 + pos
            board[uid] = unit(definitions[("fixture_fighter", "fixture_tank")[pos % 2]], uid, side, side, pos)
    for pos in range(scene["hand"]):
        board[60+pos] = unit(definitions["fixture_order"], 60+pos, owner, owner+2, pos)
    for pos in range(scene["front"]):
        board[70+pos] = unit(definitions["fixture_infantry"], 70+pos, owner, 7, pos)
    move = scene["event"] == MOVE
    board[31] = unit(definitions[scene["name"]], 31, owner, owner+(4 if move else 2),
                     scene["slots"]+1 if move else scene["hand"], choose_one=scene["choice"],
                     entered_play_on_turn=5 if move else -1)
    return state


def base_action(scene, definitions, active, muted):
    state = initial(scene, definitions)
    require(digest(state) == digest(view(active["before"])) == digest(view(muted["before"])), "initial_state")
    who = state["cards"][31]
    move = scene["event"] == MOVE
    is_unit = definitions[who["name"]]["stats"]["kind"] != "order"
    price = who["operation"] if move else who["cost"]
    free = scene["front"] < 5 if move else not is_unit or scene["slots"] + 1 < 5
    accepted = free and price <= state["credits"]
    for row in (active, muted):
        require(row["acted"] is accepted and (row["legal"] is None if move else row["legal"] is accepted)
                and row["skips"] == int(accepted and row is muted), "action_admission")
        if not accepted:
            require(not row["actions"] and not row["created"] and not row["moved"] and
                    digest(row["after"]) == digest(row["before"]), "rejected_mutation")
    if accepted:
        state["credits"] -= price
        if move:
            who.update(zone=7, slot=scene["front"], has_moved_this_turn=True)
            state["front"] = who["owner"]
        else:
            who.update(zone=who["owner"]+4 if is_unit else 8, slot=scene["slots"]+1 if is_unit else 0,
                       entered_play_on_turn=state["turn"])
    require(digest(state) == digest(view(muted["after"])), "fee_or_ordinary_action")
    return state, accepted, price


class Settlement:
    def __init__(self, scene, definitions, state, known):
        self.scene, self.definitions, self.state = scene, definitions, state
        self.board = self.state["cards"]
        self.owner = scene["owner"]
        self.known = known
        self.created, self.issues, self.draws, self.damages = [], set(), [], []
        self.returned = []

    def zone(self, zone):
        return sorted((u for u in self.board.values() if u["zone"] == zone), key=lambda u: (u["slot"], u["id"]))

    def create(self, name, side, *, front=False, position=-1, blitz=False, hand=False, seen=False):
        require(name in self.definitions and side in (1, 2), "missing_definition")
        if name not in self.known:
            self.issues.add("child_program_unresolved")
        uid = 7001 + len(self.created)
        require(uid not in self.board, "duplicate_creation")
        zone = side+2 if hand else 7 if front else side+4
        existing = self.zone(zone)
        slot = len(existing) if position == -1 else position
        require(0 <= slot <= len(existing), "slot_out_of_range")
        if hand and slot >= 9:
            zone = 8
            self.issues.add("hand_capacity")
        if not hand and len(existing) >= 5:
            self.issues.add("row_capacity")
        card = unit(self.definitions[name], uid, side, zone, slot, card_seen=seen,
                    entered_play_on_turn=-1 if hand else self.state["turn"])
        if blitz:
            card["words"] = sorted(set(card["words"]) | {"Blitz"})
        self.board[uid] = card
        if not hand:
            for i, target in enumerate(self.zone(zone)):
                target["slot"] = i
            if position >= 0 and card["slot"] != position:
                self.issues.add("requested_slot_occupied")
            if front:
                self.state["front"] = side
        self.created.append(dict(id=uid, name=name, side=side, zone=zone, requested=position, slot=card["slot"]))
        return uid

    def to_hand(self, uid, *, seen):
        target = self.board[uid]
        hand = target["owner"] + 2
        slot = len(self.zone(hand))
        target.update(zone=hand if slot < 9 else 8, slot=slot if slot < 9 else len(self.zone(8)),
                      has_moved_this_turn=False, card_seen=seen)
        if slot >= 9:
            self.issues.add("hand_capacity")
        return target["zone"]

    def draw(self, side, number):
        deck = self.zone(side)
        require(len(deck) >= number > 0 and side == self.owner, "unverified_draw")
        ids = []
        for obj in deck[:number]:
            uid = obj["id"]
            ids.append(uid)
            self.draws.append(dict(id=uid, name=obj["name"], to=self.to_hand(uid, seen=False)))
        return ids

    def damage(self, uid, amount):
        require(uid in (1, 41) and 0 < amount < self.board[uid]["defense"], "unverified_damage")
        self.board[uid]["defense"] -= amount
        self.state["hq"][int(uid == 41)] -= amount
        self.damages.append(dict(id=uid, amount=amount))
