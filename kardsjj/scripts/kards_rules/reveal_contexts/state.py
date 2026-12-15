"""Small independent, typed fixture ledger. Does not read observed state as expected state."""
from ..bytecode import require
from ..catalog_contexts.filters import draw
from ..pool_choices import _shuffle
from ..storage import canonical


def check(actual, expected, code):
    require(canonical(actual) == canonical(expected), code)


def ref(uid):
    return dict(id=uid)


def fixture(uid, name, side, zone, slot, profiles):
    hq = name == "fixture_hq"
    c = dict(id=uid, name=name, owner=side, zone=zone, slot=slot,
             cost=0 if hq else 2, operation=0 if hq else 1, raw=0 if hq else 1, attack=0 if hq else 2,
             defense=20 if hq else 8, max=20 if hq else 8, armor=0, entered=-1,
             cipher=0, effect_type=0, seen=False, revealed=False, guarded=False,
             words=["Covert"] if name == "fixture_covert" else [], fields={}, abilities={}, variables={}, buffs=[])
    if name not in ("fixture_hq", "fixture_unit", "fixture_covert"):
        m = profiles[name]
        s = m["stats"]
        c.update(cost=s["cost"], attack=s["attack"], defense=s["defense"], max=s["defense"],
                 operation=s["operation_cost"], raw=s["operation_cost"], words=sorted(m["keywords"]),
                 armor=m["heavy_armor"], effect_type=m["effect_type"], cipher=m["cipher"])
    return c


class State:
    def __init__(self, profiles, scene, seed):
        self.profiles, self.scene = profiles, scene
        self.cards = {}
        self.random = []
        side = scene["owner"]
        zone = scene["zone"]
        self.data = dict(active=scene["active"], turn=9, front=side if zone == 7 else 0, kredits=[12, 12],
                         maximum=[12, 12], hq=[20, 20], spent=0, cards=[], decks=[[], []],
                         played=[], seed=seed & 0xffffffff, cursor=0)
        for team, offset in ((side, 0), (3-side, 40)):
            self.add(offset+1, "fixture_hq", team, team+4, 0)
            other = team != side and scene["case"] == "other"
            self.add(offset+2, "fixture_covert" if other else "fixture_unit", team, team+4, 1)
            for i in range(3):
                self.add(offset+3+i, "fixture_unit", team, team+2, i)["seen"] = scene["known"] or i == 2
                if scene["case"] != "empty" or team != scene["deck_side"]:
                    self.add(offset+6+i, "fixture_unit", team, team, i)
                    self.data["decks"][team-1].append(offset+6+i)
        c = self.add(31, scene["name"], side, zone, 2 if zone == side+4 else 0 if zone == 7 else 3)
        if zone >= 5:
            c["entered"] = self.data["turn"] - scene["age"]
        if scene["mark"]:
            c["fields"]["turnEntered"] = dict(type=3, value=str(c["entered"]))
        if scene["case"] == "suppressed":
            c["words"] = sorted(c["words"] + ["Suppressed"])
        c["variables"] = {key: scene["case"] == "flagged" for key in scene["flags"]}
        if zone == side+4 and "Guard" in c["words"] and "Covert" not in c["words"]:
            self.cards[2]["guarded"] = True
        if scene["parent"]:
            self.add(51, scene["parent"], scene["actor"], scene["actor"]+2, 3)

    def add(self, uid, name, owner, zone, slot):
        require(uid not in self.cards and owner in (1, 2), "unbound_instance")
        card = fixture(uid, name, owner, zone, slot, self.profiles)
        self.cards[uid] = card
        self.data["cards"].append(card)
        return card

    def get(self, item):
        require(isinstance(item, dict) and set(item) == {"id"} and type(item["id"]) is int
                and item["id"] in self.cards, "unbound_reference")
        return self.cards[item["id"]]

    def hand(self, side):
        return sorted((c for c in self.cards.values() if c["zone"] == side+2), key=lambda c: c["slot"])

    def board(self, side=None, *, units=False, covert=False):
        return [ref(i) for i, c in self.cards.items()
                if c["zone"] in (5, 6, 7) and c["defense"] > 0 and (side is None or c["owner"] == side)
                and (not units or c["name"] != "fixture_hq") and (covert or "Covert" not in c["words"])]

    def shuffle(self, values, label):
        items, seed = _shuffle(values, self.data["seed"], False)
        self.random.append(dict(method=label, before=list(values), after=items, count=len(values)))
        self.data.update(seed=seed, cursor=self.data["cursor"] + len(values))
        return items

    def pick(self, values, label):
        result = draw(self.data["seed"], values)
        count = len(result["ranges"])
        self.random.append(dict(method=label, pool=values, selected=result["selected"], count=count))
        self.data.update(seed=result["end"], cursor=self.data["cursor"] + count)
        return result["selected"]

    def arrange(self, side, deck):
        self.data["decks"][side-1] = deck
        for i, uid in enumerate(deck):
            self.cards[uid]["slot"] = i

    def reveal(self, uid):
        c = self.cards[uid]
        require("Covert" in c["words"] and not c["revealed"], "already_revealed")
        c["words"].remove("Covert")
        c["revealed"] = True

    def expose(self, actor, count):
        ids = [c["id"] for c in self.hand(3-actor) if not c["seen"]]
        if not ids:
            return []
        selected = self.shuffle(ids, "unseen")[:count]
        for uid in selected:
            self.cards[uid]["seen"] = True
        return selected

    def play(self):
        actor = self.cards[51]
        side = actor["owner"]
        require(actor["zone"] == side+2 and self.data["active"] == side, "invalid_actor")
        self.data["kredits"][side-1] -= actor["cost"]
        actor.update(zone=side+4, entered=self.data["turn"], slot=len(
            [c for c in self.cards.values() if c["zone"] == side+4]))

    def buff(self, ref_, issuer, key, amount, kind):
        target = self.get(ref_)
        require(issuer == 31 and type(amount) is int and kind in (0, 1)
                and target["zone"] in (5, 6, 7) and "Covert" not in target["words"], "unsupported_buff")
        existing = target["buffs"]
        if not existing:
            existing.append(dict(id=issuer, temporary=kind == 0, attack=0, defense=0, operation=0, cost=0))
        require(len(existing) == 1 and existing[0]["id"] == issuer
                and existing[0]["temporary"] == (kind == 0), "multiple_buff_sources")
        existing[0][key] += amount
        target[key] += amount
        if key == "defense":
            target["max"] += amount
        if key == "operation":
            target["raw"] += amount
            require(target["raw"] >= 0, "operation_underflow")

    def damage(self, ref_, amount):
        c = self.get(ref_)
        require(type(amount) is int and 0 < amount < c["defense"] and c["zone"] in (5, 6, 7)
                and c["armor"] == 0 and not c["words"], "lethal_or_protected")
        c["defense"] -= amount
        if c["name"] == "fixture_hq":
            self.data["hq"][c["owner"]-1] -= amount
        return c["defense"]
