"""Budgeted one-turn analysis for annotated offline tracker positions."""

from time import perf_counter

from .rules import BOARD, actions, advance, counter_for, number, prepare, require

__all__ = ["solve", "options", "simulate"]
_IDENTITY = ("type", "card", "target", "target2", "choice", "slot", "beforeHq")


def options(state):
    """The UI may branch only from supported, full offline records."""
    try:
        s = prepare(state, "full")[0]
        choices = []
        for a in actions(s):
            counter = counter_for(s, a["type"])
            if counter:
                choices.append(dict(a, label=a["label"] + "（将被 " + counter["name"] + " 抵消）"))
            elif "outcomes" in a:
                choices.extend(dict(a, outcome=n, label=a["label"] + f"（模拟随机结果 {n} 点）")
                               for n in a["outcomes"])
            else:
                choices.append(a)
        return choices
    except (KeyError, TypeError, ValueError, AttributeError):
        return []


def _apply(s, requested):
    for candidate in actions(s):
        if all(candidate.get(k) == requested.get(k) and type(candidate.get(k)) is type(requested.get(k))
               for k in _IDENTITY):
            if "outcome" in requested:
                require("outcomes" in candidate and not counter_for(s, candidate["type"]), "该动作没有随机结果")
            return advance(s, candidate, requested.get("outcome"))
    raise ValueError("该行动、目标、落位或选项在当前局面不可用")


def simulate(state, action):
    """Re-enumerate from the saved position. Never trust caller-supplied costs."""
    try:
        return _apply(prepare(state, "full")[0], action)[0]
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("缺少完整局面或行动信息") from exc


def _key(s):
    # Static fields are constant within one solve. Slots are significant for
    # adjacency, and each card has an independent, persistent instance ID.
    return (s["my"]["credits"], s["enemy"]["hq"], s["my"].get("hqSlot"), s["enemy"].get("hqSlot"),
            tuple((c["id"], c["zone"], c["slot"], c["moves"], c["attacks"], c["attack"], c["defense"],
                   tuple(c["tags"]), c["armed"]) for c in s["cards"] if c["zone"] in (*BOARD, "hand")))


def _search(root, report, deadline, max_nodes, optimistic):
    """Enumerate once per reachable state. Stop at the absolute HQ cap."""
    best, route, seen = 0, [], set()
    hp = root["enemy"]["hq"]
    stochastic = False

    def visit(s, path):
        nonlocal best, route, stochastic
        if perf_counter() >= deadline:
            raise TimeoutError("已达时间上限，不能排除其他路线")
        key = _key(s)
        if key in seen:
            return
        if report["nodes"] >= max_nodes:
            raise TimeoutError("已达节点上限，不能排除其他路线")
        seen.add(key)
        report["nodes"] += 1
        if hp - s["enemy"]["hq"] > best:
            best, route = hp - s["enemy"]["hq"], path
        if best == hp:
            return
        for action in actions(s):
            outcomes = action.get("outcomes", [None])
            branch, step = advance(s, action, outcomes[-1 if optimistic else 0])
            if len(outcomes) > 1 and "counter" not in step:
                stochastic = True
            visit(branch, path + [step])
            if best == hp:
                return

    try:
        visit(root, [])
    except (TimeoutError, RecursionError) as exc:
        report["reasons"].append(str(exc) if isinstance(exc, TimeoutError) else "到达安全搜索深度")
    # A route is evidence only after a fresh pass over the recorded state.
    current = root
    for step in route:
        current, replayed = _apply(current, step)
        require(step == replayed, "路线复验时结算不一致")
    require(hp - current["enemy"]["hq"] == best, "路线复验时总部伤害不一致")
    return best, route, stochastic


def solve(state, mode="full", *, max_nodes=20000, timeout_ms=450):
    """Return provable damage (capped by remaining HQ) and a replayed route.

    Randomness here can only subtract HQ health. No supported transition
    changes cost, legal targets or damage as a function of remaining health.
    Thus the all-minima and all-maxima searches bound *every* outcome, even
    when more than one random order can be played. A higher roll can only
    end a winning sequence sooner. Do not generalize this to random targets.
    """
    start = perf_counter()
    r = dict(status="unknown", complete=False, lethal=False, verified=False,
             damage=0, possibleDamage=0, steps=[], reasons=[], conditions=[], nodes=0)
    try:
        require(number(max_nodes) and number(timeout_ms), "搜索预算无效")
        s, hidden = prepare(state, mode)
        # No supported effect draws a card, recycles a discard or reads a deck.
        s["cards"] = [c for c in s["cards"] if c["zone"] in (*BOARD, "hand")]
        hp = s["enemy"]["hq"]
        deadline = start + timeout_ms / 1000
        low, safe, random = _search(s, r, deadline, max_nodes, False)
        high, chance = low, safe
        if random and low < hp and not r["reasons"]:
            possible, alternative, _ = _search(s, r, deadline, max_nodes, True)
            if possible > low:
                high, chance = possible, alternative
        r.update(complete=not hidden and not r["reasons"], possibleDamage=high,
                 damage=0 if hidden else low)
        if hidden:
            r["reasons"].append("敌方手牌中可能存在未公开的反制")
            r["conditions"].append("对方没有能干预这条路线的隐藏反制")
        if high > low or random and r["reasons"] and low < hp:
            r["reasons"].append("随机总部伤害会影响结果，仅按最低值确认伤害")
        if not hidden and low == hp:
            r.update(status="confirmed", steps=safe, lethal=True, verified=True)
        elif mode == "public" and high == hp:
            r.update(status="conditional", steps=chance)
            if low < hp:
                r["conditions"].extend(f"第 {i} 步随机伤害达到 {step['outcome']} 点"
                                       for i, step in enumerate(chance, 1)
                                       if len(step.get("outcomes", [])) > 1 and "outcome" in step)
        elif r["complete"] and high < hp:
            r.update(status="none", steps=safe, verified=True)
        elif not hidden and high < hp:
            r.update(steps=safe, verified=bool(safe))
    except ValueError as exc:
        r["reasons"].append(str(exc))
    except (KeyError, TypeError, AttributeError, RecursionError):
        r["reasons"].append("局面缺少完整的已验证字段")
    if mode == "public":
        r["steps"] = [{k: v for k, v in step.items() if k not in ("card", "target", "target2", "counter")}
                      for step in r["steps"]]
    r["elapsedMs"] = round((perf_counter() - start) * 1000, 2)
    return r
