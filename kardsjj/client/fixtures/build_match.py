"""Rebuild the small offline replay with python -B -m client.fixtures.build_match."""

from copy import deepcopy
import json
from pathlib import Path

from client.library import export


def card(uid, name, side, zone, slot, cost, *, role="ground", op=1, attack=1, defense=2,
         tags=(), kind="unit", effect=None):
    unit = kind == "unit"
    c = dict(id=uid, name=name, key="demo_" + uid, side=side, owner=side, zone=zone, slot=slot,
             kind=kind, cost=cost, op=op if unit else 0, attack=attack if unit else 0,
             defense=defense if unit else 0, moves=0, attacks=0, tags=list(tags), armed=False, known=False)
    if unit:
        c["role"] = role
    if effect is not None:
        c["effect"] = effect
    return c


def damage(amount):
    return {"type": "damage", "target": "hq", "amount": amount}


def build():
    # Only the marked decision is a rules-engine position. Other snapshots are
    # authored observations used to exercise tracking across unusual changes.
    m1 = card("m1", "先遣队", "my", "hand", 0, 2, role="tank", attack=3, defense=3)
    m2 = dict(m1, id="m2", slot=1)
    m3 = card("m3", "试探", "my", "deck", 0, 1, kind="order", effect=damage(1))
    m4 = card("m4", "集中行动", "my", "deck", 1, 1, kind="order", effect=damage(2))
    m5 = card("m5", "后备队", "my", "deck", 2, 6)
    e1 = card("e1", "联络队", "enemy", "hand", 0, 1, op=0, tags=["blitz"])
    e2 = card("e2", "阻断", "enemy", "hand", 1, 1, kind="counter", effect={"type": "cancel", "on": "order"})
    e3 = card("e3", "决胜时刻", "enemy", "deck", 0, 4, kind="order", effect=damage(4))
    e4 = card("e4", "机动组", "enemy", "hand", 2, 3)
    e5 = card("e5", "巡查组", "enemy", "deck", 1, 2)
    cards = [m1, m2, m3, m4, m5, e1, e2, e3, e4, e5]
    me = dict(name="我方", nation="英国", hq=4, credits=3, limit=3, hqSlot=0)
    them = dict(name="对方", nation="法国", hq=5, credits=0, limit=0, hqSlot=0)
    state = dict(turn=1, active="my", winner=None, my=me, enemy=them, cards=cards)
    events = []
    pack = dict(version=1, source="demo", build="offline-mini/1", title="换牌到终局 · 漏斩构造局",
                initial=deepcopy(state), events=events)

    def log(kind, label, focus=None, actor=None):
        step = dict(id=f"demo-{len(events)+1}", type="frame", action=kind, label=label,
                    side=actor or state["active"], state=deepcopy(state))
        if focus:
            step["card"] = focus["id"]
        events.append(step)

    def move(c, zone, *, side=None, **attrs):
        for other in cards:
            if other["side"] == c["side"] and other["zone"] == c["zone"] and other["slot"] > c["slot"]:
                other["slot"] -= 1
        dest = side or c["side"]
        slot = sum(x["side"] == dest and x["zone"] == zone for x in cards)
        c.update(side=dest, zone=zone, slot=slot, **attrs)

    def draw(c):
        assert c["zone"] == "deck" and c["slot"] == 0
        move(c, "hand")
        log("draw", "抽到 " + c["name"], c)

    def deploy(c):
        state[c["side"]]["credits"] -= c["cost"]
        ready = int("blitz" in c["tags"])
        move(c, "support", known=True, moves=ready, attacks=ready)
        log("deploy", "部署 " + c["name"], c)

    def end():
        state.pop("analysisReady", None)
        state.pop("analysisHandCounts", None)
        for c in cards:
            if c["side"] == state["active"]:
                c.update(moves=0, attacks=0)
        state[state["active"]]["credits"] = 0
        log("end", "结束回合")

    def turn(side, credits):
        state.update(turn=state["turn"] + 1, active=side)
        state[side].update(limit=credits, credits=credits)
        for c in cards:
            if c["side"] != side:
                continue
            if c["zone"] in ("support", "front"):
                c.update(moves=1, attacks=1)
            if c["armed"]:
                c.update(armed=False)
                c.pop("armedAt")
        log("turn", "回合开始")

    m2.update(zone="deck", slot=0)
    m3.update(zone="hand", slot=1)
    log("mulligan", "我方换下第二张先遣队，换入试探", m3)
    e4.update(zone="deck", slot=0)
    e3.update(zone="hand", slot=2)
    log("mulligan", "对方换下机动组，换入决胜时刻", e3, actor="enemy")
    m4["slot"], m5["slot"], m2["slot"] = 0, 1, 2
    log("shuffle", "我方洗牌")
    draw(m4)
    deploy(m1)
    generated = card("g1", "补给组", "my", "hand", 2, 3)
    cards.append(generated)
    log("create", "生成补给组", generated)
    copy = dict(m1, id="c1", origin=m1["id"], zone="hand", slot=3, known=False)
    cards.append(copy)
    log("copy", "复制场上的先遣队并加入手牌", copy)
    copy["cost"] = 1
    log("change", "复制牌费用降至 1", copy)
    generated.update(key="demo_supply", name="补给包", kind="order", op=0, attack=0, defense=0,
                     cost=1, effect={"type": "credits", "amount": 1})
    generated.pop("role")
    log("transform", "补给组变成补给包", generated)
    move(generated, "discard", known=True)
    log("discard", "弃置补给包", generated)
    deploy(copy)
    end()

    turn("enemy", 3)
    draw(e4)
    deploy(e1)
    move(e1, "front", moves=0, attacks=0)
    log("move", "联络队进入前线", e1)
    move(copy, "support", side="enemy")
    log("control", "对方取得复制牌控制权", copy)
    move(e1, "hand")
    log("return", "联络队回手", e1)
    deploy(e1)
    them["credits"] -= e2["cost"]
    e2.update(armed=True, armedAt=len(events) + 1)
    log("change", "对方启用反制「阻断」", e2)
    end()

    turn("my", 4)
    state["analysisReady"] = True
    # Independent reference counts after the draw. Never infer these by
    # recounting the same card list when checking for a missing hidden hand.
    state["analysisHandCounts"] = {"my": 3, "enemy": 3}
    draw(m5)
    end()  # Actual decision. The alternative four-action win is checked in tests.

    turn("enemy", 4)
    draw(e5)
    them["credits"] -= e3["cost"]
    move(e3, "discard", known=True)
    me["hq"] -= e3["effect"]["amount"]
    state["winner"] = "enemy"
    log("order", "对方使用决胜时刻，我方总部防御归零", e3)
    return export(pack)


if __name__ == "__main__":
    data = build()
    # One complete frame per line keeps the generated fixture easy to compare.
    frames = data.pop("events")
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))[:-1]
    text += ',\n"events":[\n' + ",\n".join(json.dumps(e, ensure_ascii=False, separators=(",", ":"))
                                             for e in frames) + "\n]}\n"
    Path(__file__).with_name("match.json").write_text(text, encoding="utf-8")
