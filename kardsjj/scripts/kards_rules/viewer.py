"""Render a local, immutable, self-contained report. Never embed the source report."""
import base64
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile


TEMPLATE = Path(__file__).with_name("viewer.html")
GRADES = ("green", "blue", "yellow", "red")
COUNTS = ("total", "matched", "missing", "conflict")
PRIVATE = re.compile(
    r"(?:[a-z]:[\\/]|\\\\|://|/(?:home|Users|private|tmp)/|[\w.-]+@[\w.-]+"
    r"|\b(?:account|steamid|playerid|password|token|authorization|session|secret|api[_-]?key)\w*\s*[:=]"
    r"|\bbearer\s+\S+"
    r"|\b\d{16,}\b)", re.I)


def _text(value, limit=140):
    if not isinstance(value, str):
        return ""
    value = value[:2048]
    if PRIVATE.search(value):
        return "已隐藏本机信息"
    value = " ".join(value.split())
    return value if len(value) <= limit else value[:limit] + "…"


def _number(value):
    return value if type(value) is int and abs(value) < 2**53 else None


def _counts(row, keys):
    return {k: n for k in keys if (n := _number(row.get(k))) is not None}


def _list(value):
    return value if isinstance(value, (tuple, list)) else ()


def _names(items, limit=40):
    # Legacy traces may append argument values in parentheses. Keep only the call names.
    return [item for value in _list(items)[:limit] if isinstance(value, str)
            and (item := _text(value.partition("(")[0]))]


def _board(row, *, control=False):
    if not isinstance(row, dict) or not row:
        return None
    data = dict(_counts(row, ("kredits", "cost", "actor")), zone=_text(row.get("zone"), 24))
    pieces = _list(row.get("units"))
    data["n"] = len(pieces) if "units" in row else None
    if control:
        # Only the generated fixture's A/B/F labels and coordinates are needed.
        data["units"] = [dict(id=u["id"], **_counts(u, ("owner", "location", "slot")))
                         for u in pieces if isinstance(u, dict) and isinstance(u.get("id"), str)
                         and re.fullmatch(r"[ABF]\d{0,2}", u["id"])]
    return data


def _control(control):
    normal = control.get("normal") or {}
    trace = _list(normal.get("trace"))
    calls = _list(normal.get("calls"))
    return dict(
        matrix=_counts(control.get("matrix") or {}, ("boards", "orders", "ok", "illegal", "forced_order")),
        targets=_names(control.get("targets"), 4),
        bindings=[_text(x) for x in _list(control.get("bindings"))[:4]],
        illegal=len(_list(control.get("illegal"))),
        before=_board(normal.get("before"), control=True),
        after=_board(normal.get("after"), control=True),
        trace=[dict(fn=_text(t.get("fn")), target=t.get("target") if t.get("target") in ("A", "B") else "",
                    state=_board(t.get("state"), control=True),
                    site=[_number(x) for x in _list(t.get("site"))[:2]]) for t in trace[:10]],
        calls=[[_number(c[0]), _number(c[1]), _text(c[2])] for c in calls[:64] if len(_list(c)) >= 3],
        n_calls=len(calls), unresolved=len(_list(control.get("unresolved_other_paths"))))


def _trial(trial):
    def flag(key):
        return trial.get(key) if isinstance(trial.get(key), bool) else None

    result = dict(status=_text(trial.get("status")), ok=trial.get("ok") is True,
                before=_board(trial.get("before")), after=_board(trial.get("after")),
                repeatable=flag("repeatable"), same=flag("baseline_equivalent"),
                guard=_names(trial.get("guardCalls")), calls=_names(trial.get("calls")),
                events=_names(trial.get("events")), n_calls=len(_list(trial.get("calls"))),
                truncated=trial.get("truncated") is True)
    result["target"] = _number(trial.get("target"))
    result["changes"] = _changes(trial)
    experiment = trial.get("experiment") or {}
    if experiment.get("matched") is True and experiment.get("verified_creation") is True:
        result["writeCheck"] = dict(count=len(_list(experiment.get("unread"))),
                                    owners=[_number(k) for k in _list(experiment.get("sources"))[:18]])
    if experiment.get("observer_assumed_false") is True:
        result["labelProjection"] = True
    return result


def _changes(trial):
    """Summarize only the synthetic board, never embed hidden names or deck IDs."""
    before, after = trial.get("before") or {}, trial.get("after") or {}
    changes = []
    for result in _list(trial.get("evidence")):
        if not isinstance(result, dict):
            continue
        if result.get("zone") in ("hands", "decks") and _number(result.get("count")):
            zone = "手牌" if result["zone"] == "hands" else "牌库"
            side = {1: "我方", 2: "对方"}.get(_number(result.get("side")), "未知方")
            changes.append(f"生成请求 {result['count']} 张 → {side}{zone}")
        if _number(result.get("spawned")) and _number(result.get("method")):
            changes.append(f"生成单位 {result['spawned']} · 入场方式 {result['method']}")
    for key, label in (("hq", "总部防御"), ("hands", "手牌"), ("decks", "牌库")):
        a, b = _list(before.get(key)), _list(after.get(key))
        if len(a) != 2 or len(b) != 2:
            continue
        for side, title in enumerate(("我方", "对方")):
            old, new = ((_number(a[side]), _number(b[side])) if key == "hq"
                        else (len(_list(a[side])), len(_list(b[side]))))
            if old is not None and new is not None and old != new:
                changes.append(f"{title}{label} {old} → {new}")
    if before.get("flags") != after.get("flags"):
        changes.append("内部计数或标记已变化")
    old_units = {u.get("id"): u for u in _list(before.get("units")) if isinstance(u, dict)}
    for unit in _list(after.get("units")):
        if not isinstance(unit, dict) or (key := _number(unit.get("id"))) is None:
            continue
        old = old_units.pop(key, None)
        if not old:
            changes.append(f"单位 {key} 入场")
            continue
        for attr, title in (("attack", "攻击"), ("defense", "防御"), ("pinned", "压制"), ("owner", "控制方")):
            a, b = _number(old.get(attr)), _number(unit.get(attr))
            if a is not None and b is not None and a != b:
                changes.append(f"单位 {key} {title} {a} → {b}")
    for key in old_units:
        if _number(key) is not None:
            changes.append(f"单位 {key} 离场")
    return changes[:16]


def _side_result(arm):
    return dict(played=arm.get("played") is True, active=arm.get("active") is True,
                sides=[v for v in _list(arm.get("sides")) if _number(v) in (1, 2)],
                kredits=[_number(v) for v in _list(arm.get("kredits"))[:2]],
                damage=[_counts(change, ("target", "before", "after")) for change in _list(arm.get("damage"))[:3]])


def _path(title, row):
    return dict(title=_text(title), ok=row.get("ok") is True, status=_text(row.get("status")),
                fields=row.get("counterOnly") is True, missing=_names(row.get("missing"), 8),
                reached=row.get("entryReached") is True, repeatable=row.get("repeatable") is True,
                target=_number(row.get("target")), changes=_changes(row),
                calls=_names(row.get("calls"), 25), n_calls=len(_list(row.get("calls"))))


AREAS = {1: "我方牌库", 2: "对方牌库", 3: "我方手牌", 4: "对方手牌",
         5: "我方支援", 6: "对方支援", 7: "前线", 8: "弃牌区", 9: "牌库"}


def _paired_play(sample):
    normal = sample.get("control") or {}
    # Compare two paid actions. Suppress hidden identities, tags and raw field values.
    changes = _changes(dict(before=normal.get("after"), after=sample.get("after")))
    old = {p["id"]: p for p in _list(normal.get("affected")) if isinstance(p, dict) and _number(p.get("id"))}
    for p in _list(sample.get("affected")):
        if not isinstance(p, dict) or not (prev := old.get(_number(p.get("id")))):
            continue
        uid = p["id"]
        for k, word in (("operation", "行动费"), ("kredits", "费用"), ("slot", "格位"), ("location", "牌区")):
            a, b = _number(prev.get(k)), _number(p.get(k))
            if a is not None and b is not None and a != b:
                if k == "location":
                    a, b = AREAS.get(a, a), AREAS.get(b, b)
                changes.append(f"实例 {uid} {word} {a} → {b}")
        if _list(prev.get("keywords")) != _list(p.get("keywords")):
            labels = {"Shock": "冲击", "Blitz": "闪击", "Guard": "守护", "Veteran": "老练",
                      "Alpine": "山地", "Ambush": "伏击", "Bond": "协力", "Fury": "奋战",
                      "Pinned": "压制", "Deployment": "部署", "Destruction": "亡语"}
            before_words = set(_names(prev.get("keywords")))
            after_words = set(_names(p.get("keywords")))
            actions = [tag + "、".join(labels[v] for v in sorted(words) if v in labels)
                       for tag, words in (("增加", after_words - before_words), ("移除", before_words - after_words))
                       if words & labels.keys()]
            changes.append(f"实例 {uid} " + ("，".join(actions) or "关键词变化"))
        if prev.get("customAbility") != p.get("customAbility"):
            changes.append(f"实例 {uid} 附加能力变化")
    target = _number(sample.get("target"))
    piece = next((p for p in _list(sample.get("checkedInputs")) if isinstance(p, dict)
                  and target is not None and p.get("cardId") == target), {})
    return dict(target=target, query=sample.get("expected") is True, kind=_text(piece.get("type")),
                owner=_number(piece.get("owner")), paid=_number((sample.get("delta") or {}).get("paid")),
                changes=changes[:12], ids=[n for n in _list((sample.get("delta") or {}).get("ids")) if _number(n)],
                methods=_names(sample.get("calls")), total=len(_list(sample.get("calls"))),
                extra=(sample.get("experiment") or {}).get("matched") is True)


def _upgrade(sample):
    target, settle = sample.get("target") or {}, sample.get("settlement") or {}
    def stats(item):
        return [_number((item or {}).get(k)) for k in ("attack", "defense")]
    return dict(name=_text(target.get("name")), variant=_text(target.get("variant")),
                scene=_text((sample.get("scene") or {}).get("zone")),
                event=_text(target.get("event")), at=_number(target.get("pc")), start=stats(target.get("before")),
                after=stats(settle.get("armed")), skip=stats(settle.get("control")),
                actions=_names((sample.get("baseline") or {}).get("actions")))


def _operands(label, entry):
    variants = _list(entry.get("variants"))
    totals = (entry.get("operator_comparison") or {}).get("totals", {})
    projections = []
    for v in variants:
        t = v.get("trial", {})
        projections.append(dict(operators=_names(v.get("operators")), cases=len(_list(t.get("cases"))),
            changed=_number(t.get("receiver_pairs", {}).get("changed_effect")) or 0,
            tested=_number(t.get("tested_edges")) or 0, total=2*len(_list(v.get("branches"))),
            external=len(_list(v.get("external_inputs"))), missing=_number(t.get("unfilled_damage_outputs")) or 0))
    example = []
    if len(variants) == 2 and totals.get("changed_effect"):
        paired = zip(*[_list(v.get("trial", {}).get("cases")) for v in variants])
        for a, b in paired:
            if not a.get("alternate") and not a.get("mirror") and a.get("after_sha256") != b.get("after_sha256"):
                example = [[_number(n) for n in _list(c.get("hq"))[:2]] for c in (a,b)]
                break
    return dict(event=_text(label), variants=projections, example=example,
                changes=_number(totals.get("changed_effect")) or 0)


def _change_text(uid, key, old, now):
    label = {"attack":"攻击", "defense":"防御", "heavy_armor":"重甲", "cost":"费用", "operation":"行动费",
             "zone":"区域", "pinned_turns":"压制回合", "max":"指挥点槽", "credits":"指挥点", "cipher":"情报",
             "capacity":"前线容量", "slot":"格位", "card_seen":"已看见", "seen":"已看见"}.get(key)
    subject = f"实例 {uid} " if uid is not None else ""
    if key == "zone":
        names = {1:"牌库", 2:"牌库", 3:"手牌", 4:"手牌", 5:"支援", 6:"支援", 7:"前线", 8:"弃牌"}
        if _number(old) is None:
            return subject + "新建于" + names.get(_number(now), "其他区域")
        return subject + names.get(_number(old),"原区域") + " → " + names.get(_number(now),"其他区域")
    if label and _number(now) is not None and _number(old) is not None:
        return f"{subject}{label} {old} → {now}"
    if key == "words":
        return subject + "关键词 " + ("、".join(_names(now, 6)) or "已移除")
    if key == "abilities" and isinstance(now,dict):
        return subject + "获得能力 " + ("、".join(_names(list(now),6)) or "已移除")
    if key in ("fields","variables"):
        return subject + "内部字段变化"
    if key in ("seen","card_seen"):
        return subject + ("已展示" if now else "已隐藏")
    if key in ("restrictions","expiring","credits","created"):
        return subject + {"restrictions":"行动限制变化","expiring":"限时效果到期",
                          "credits":"可用指挥点变化","created":"生成实例"}[key]
    return ""


EXTRA_EVENTS = ("catalog_battle", "catalog_delivery", "battlefield", "weather", "conditional", "entry", "forecast", "progress", "targeted", )


def _new_event(sample, family, result):
    scene, outcome = sample["scene"], sample["settlement"]
    changes = []
    def add(uid, name, value):
        if len(_list(value)) == 2 and (line := _change_text(uid, name, value[0], value[1])):
            changes.append(line)
    if family == "turn":
        delta = sample["difference"]["final_vs_control"]
        for key, values in delta.get("units",{}).items():
            for field, pair in values.items():
                add(_number(int(key)) if str(key).isdigit() and len(str(key))<10 else None,field,pair)
        for key, values in delta.items():
            if key != "units":
                add(None,key,values)
        result.update(**_counts(sample["target"], ("turn","active")), methods=_names(
                      [v.get("fn") for v in _list(outcome.get("writes"))]))
    elif family == "targeted":
        result.update(**_counts(outcome,("cost","target","credits_before","credits_after","history_steps")),
                      method=_text(outcome["effect"]),receiver=_text(outcome["before"]["name"]))
        for field in ("attack","defense","zone"):
            a,b = outcome["before"].get(field),outcome["after"].get(field)
            if a!=b:
                add(result["target"],field,[a,b])
    elif family == "progress":
        result.update(action=_text(outcome["action"]),kind=_text(outcome["kind"]),
                      **_counts(outcome,("actor","target","amount")),reversed=scene.get("prior_blitz") is True,
                      random=bool(outcome["random"]))
        for delta in _list(outcome["changes"]):
            for field,pair in delta.get("values",{}).items():
                add(_number(delta.get("id")),field,pair)
    elif family == "forecast":
        result.update(**_counts(outcome,("cost","steps","trigger_steps")),actor=_text(scene["id"]),
                      pc=_number(sample["target"]["pc"]),choice=_text(outcome["choice"]),
                      offered=_names(outcome["offered"]),observer=_text(outcome.get("observer")),
                      conflict=outcome["slot_sensitive"] is True,instance=_number(outcome["weather"]["id"]),
                      slots=[_number(n) for n in _list(outcome["capacity"])])
    elif family == "entry":
        result.update(**_counts(outcome,("actor","price","discount","cost","attack","defense","giver")),
                      joint=scene["mode"]=="joint",drawn=len(_list(outcome["drawn"])),
                      suppressed=len(_list(outcome["suppressed"])),templates=_names(outcome["templates"]))
    elif family == "conditional":
        result.update(**_counts(outcome,("cost","spent")), kind=_text(sample["target"]["axis"]["kind"]),
                      pack=_text(scene.get("pack")), steps=len(_list(sample["target"]["steps"])),
                      hq=[_number(v) for v in _list(outcome["hq"])], foe=_number(scene["rival"]),
                      methods=_names(sample["target"]["calls"]), tagged=bool(outcome["synthetic_tag"]),
                      marked=bool(outcome["inferred_hand_edge"]), staged=bool(outcome["staged_hand"]))
        if outcome["limits"][0] != outcome["limits"][1]:
            add(None,"max",outcome["limits"])
        for item in _list(outcome["units"]):
            add(_number(item["id"]),item["field"],[item["before"],item["after"]])
    elif family == "weather":
        deliveries = _list(outcome["arms"]["native"]["deliveries"])
        result.update(paid=_number(outcome["payment"]["paid"]),
                      picked=_names([v.get("name") for v in _list(outcome["selected"])]),
                      received=[dict(name=_text(v["name"]), **_counts(v,("turn","created","slot","cost")),
                                     held=v.get("received") is True) for v in deliveries])
    elif family == "battlefield":
        result.update(cost=_number(outcome["cost"]), removed=_number(outcome.get("removed")),
                      granted=_names(outcome.get("grants")),
                      spawned=[dict(**_counts(t,("turn","method","slot","id","pc")), name=_text(t["name"]),
                                    own=t["side"]=="owner") for t in _list(outcome.get("spawned"))])
    elif family == "catalog_delivery":
        active = outcome["official"]["native"]
        result.update(paid=_number(active["payment"]["paid"]),
                      cards=_names([v["name"] for v in _list(active["selected"])]),
                      reserve=outcome["differences"]["reserve_affects_hand"] is True,
                      tagged=any(t.get("changed_hand") for t in _list(outcome["differences"]["tags"])))
    elif family == "catalog_battle":
        result.update(cost=_number(outcome.get("cost")),
                      combo=[_number(n) for n in _list(outcome.get("combo"))],
                      changed=sample["pool_test"].get("list_changed") is True,
                      units=[dict(name=_text(t["key"]), **_counts(t,("id","zone","slot")))
                             for t in _list(outcome.get("generated"))])
    elif family == "combat":
        result.update(**_counts(outcome,("actor","defender","paid")),tag=_text(scene.get("prior_tag")),
                      credits=[_number(v) for v in _list(outcome["credits"])],
                      interrupted=outcome.get("interrupted") is True,
                      strikes=[{q["field"]:_number(q.get("amount")) for q in _list(row)
                                if q.get("field") in ("damageAttacker","damageDefender")}
                               for row in _list(outcome["strikes"])])
        for change in _list(outcome["changes"]):
            uid=_number(change["id"])
            for name, pair in change["values"].items():
                if name=="created":
                    changes.append(f"生成实例 {uid}")
                elif name in ("max","remaining","attacks") and len(_list(pair))==2:
                    label = {"max":"防御上限","remaining":"剩余攻击次数","attacks":"已攻击次数"}[name]
                    changes.append(f"实例 {uid} {label} {_number(pair[0])} → {_number(pair[1])}")
                else:
                    add(uid,name,pair)
    elif family == "hand_catalog":
        alt = outcome["sensitivity"]
        result.update(paid=_number(outcome["cost"]), seed=_number(scene.get("seed")),
                      steps=_number(outcome["steps"]), discarded=_number(outcome["effects"].get("discarded")),
                      eligible=[_number(n) for n in _list(alt["counts"])],
                      alternative=_names(alt["client"]),
                      alternate_counts=[_number(n) for n in _list(alt["alternate_counts"])],
                      picked=[dict(key=_text(v["name"]), **_counts(v, ("created_id","base_cost","final_cost",
                                   "base_operation","final_operation","final_location")))
                              for v in _list(outcome["selected"])])
    elif family == "hand_target":
        result.update(paid=_number(outcome["cost"]),
                      picks=[dict(**_counts(q, ("selected", "event_target")), key=_text(q["name"]),
                                  choices=[_number(v) for v in _list(q["candidates"])])
                             for q in _list(outcome["replies"])],
                      generated=[dict(key=_text(g["key"]), id=_number(g["id"])) for g in _list(outcome["generated"])],
                      prices=[_counts(v, ("id","old","new")) for v in _list(outcome["price"])],
                      drawn=[_number(v) for v in _list(outcome["drawn"])],
                      discarded=[_number(v) for v in _list(outcome["discarded"])])
    elif family in ("summon", "pool_spawn"):
        result.update(paid=_number(outcome.get("cost")), seed=_number(scene.get("seed")),
                      removed=[_number(v) for v in _list(outcome.get("removed", outcome.get("discarded")))],
                      units=[dict(key=_text(v["key"]), **_counts(v, ("id","zone","slot","pc")),
                                  blitz=v.get("blitz") is True)
                             for v in _list(outcome.get("generated"))])
        if family == "pool_spawn":
            result.update(draws=[dict(**_counts(d, ("count", "index")), skip=d.get("skip") is True)
                                 for d in _list(outcome["selections"])],
                          alternative=_names(outcome["sensitivity"]["alternate"]),
                          alternate_counts=[_number(n) for n in _list(outcome["sensitivity"]["counts"])],
                          differs=outcome["sensitivity"]["list_changed"] is True,
                          choice_changed=outcome["sensitivity"]["result_changed"] is True,
                          steps=_number(outcome["steps"]), query_steps=_number((outcome.get("gate") or {}).get("steps")))
    elif family == "deck":
        result.update(pack=_text(scene.get("pack")), paid=_number(outcome.get("cost")),
                      obtained=[_number(n) for n in _list(outcome["received"])],
                      burned=[_number(n) for n in _list(outcome["burned"])],
                      positions=[dict(id=_number(p["actual"]), start=_number(p["before"]["slot"]),
                                      end=_number(p["after"]["slot"])) for p in _list(outcome["physical"])])
    elif family in ("draw", "self_draw", "exit", "movement"):
        if family == "movement":
            result.update(actor=_number(outcome["actor"]), blocked=outcome.get("blocked") is True,
                          zones=[_number(x) for x in _list(outcome.get("zones"))],
                          slots=[_number(x) for x in _list(outcome.get("slots"))],
                          credits=[_number(x) for x in _list(outcome.get("credits"))])
        if family == "self_draw":
            result.update(kind=_text(outcome["kind"]), case=_text(scene["case"]))
        for unit in _list(outcome.get("changes")):
            for field, pair in unit["values"].items():
                if field == "created" and isinstance(pair, dict):
                    add(_number(unit["id"]), "zone", [None, pair.get("zone")])
                else:
                    add(_number(unit["id"]),field,pair)
        result.update(parent=_text(scene.get("parent")),paid=_number(outcome.get("paid")),
                      methods=_names([q.get("fn") for q in _list(sample["target"].get("calls"))]))
    else:
        for item in _list(outcome.get("changes")):
            add(_number(item["id"]), item["field"], [item.get("before"), item.get("after")])
        p = sample["payment"]
        result.update(**_counts(p,("before","paid","after")), witness=_text(scene.get("witness")),
                      activation=_names(list(sample["experiment"]["bindings"])), tag=_text(scene.get("tag")),
                      methods=_names([q.get("fn") for q in _list(outcome.get("operations"))]))
    return dict(result,changes=list(dict.fromkeys(changes))[:12],entry=_number(sample["target"].get("entry")))


def _callback(sample, family):
    scene, outcome = sample["scene"], sample["settlement"]
    result = dict(event=_text(sample["target"].get("event")), fields=sample.get("counterOnly") is True)
    if family in (*EXTRA_EVENTS, "turn", "draw", "paid", "deck", "self_draw", "combat", "movement", "hand_catalog", "hand_target", "exit", "summon", "pool_spawn"):
        return _new_event(sample, family, result)
    if family == "damage":
        control = sample["experiment"]["withheld"]
        return dict(result, **_counts(outcome, ("input", "calculated", "settled", "dealer", "target")),
                    baseline=_number(control.get("settled")), numeric=sample["target"].get("numeric") is True,
                    mode=_text(scene.get("mode")), methods=_names(outcome.get("reactions")))
    changes = []
    for change in _list(outcome.get("changes")):
        values = change["values"]
        uid = _number(change["id"])
        if "created" in values:
            changes.append(f"生成实例 {uid}")
        if zone := values.get("zone"):
            zones = {1:"牌库", 2:"牌库", 3:"手牌", 4:"手牌", 5:"支援", 6:"支援", 7:"前线"}
            if len(zone) == 2 and all(_number(i) in zones for i in zone):
                changes.append(f"实例 {uid} {zones[zone[0]]} → {zones[zone[1]]}")
        if words := values.get("words"):
            changes.append(f"实例 {uid} 关键词 {'、'.join(_names(words[-1])) or '已移除'}")
        for key, label in (("attack", "攻击"), ("defense", "防御"), ("max", "防御上限"),
                           ("operation", "行动费"), ("cost", "费用")):
            pair = _list(values.get(key))
            if len(pair) == 2 and all(_number(n) is not None for n in pair):
                changes.append(f"实例 {uid} {label} {pair[0]} → {pair[1]}")
    if family == "counter":
        act = outcome.get("activation") or {}
        result.update(synthetic=outcome.get("synthetic_counter") is True, counter=_text(scene.get("counter")),
                      activation=[_number(i) for i in _list(act.get("credits"))], intercepted=bool(act.get("intercepted")),
                      resolutions=_number(outcome.get("resolutions")), extra=_number(outcome.get("extra")))
    return dict(result, parent=_text(scene.get("parent")), changes=changes[:16],
                entry=_number(sample["target"].get("entry")), paid=_number(outcome.get("paid")),
                methods=_names([c.get("fn") for c in _list(sample["target"].get("calls"))]))


def _card(row, control):
    card = {k: _text(row.get(k)) for k in ("id", "title_zh", "title", "kind", "faction", "status",
                                           "category", "import_id", "edition")}
    card.update(_counts(row, ("cost", "operation_cost", "attack", "defense", "statements", "segments")))
    card.update({k: row.get(k) is True for k in ("extracted", "parsed", "compiled", "executable")})
    card["compiled"] = bool(row.get("generated", card["compiled"] or control))
    grade = row.get("grade")
    card.update(grade=grade if grade in GRADES else "red", official=bool(row.get("official_id")),
                reason=_text(row.get("reason"), 280),
                assumptions=[_text(t) for t in _list(row.get("assumptions"))[:6]])
    for key in ("sha256", "program_sha256"):
        if re.fullmatch("[a-fA-F0-9]{64}", str(row.get(key, ""))):
            card[key] = row[key][:12]
    # An entry list and a branch count are sufficient for the overview. Do not
    # include raw expression trees, program bodies, asset paths or card text.
    entries = row.get("entries") or {}
    card["entries"] = [[_text(k), _number(v)] for k, v in sorted(entries.items())]
    card["branches"] = sum(s.get("op") in ("unless", "pop_unless") for f in row.get("flow", [])
                           for s in f.get("flow", []))
    if _number(row.get("class_bindings")):
        card["classBindings"] = row["class_bindings"]
        card["links"] = [[_number(n) for n in path] for path in _list(row.get("local_links"))[:64]
                         if len(_list(path)) == 3]
    if symbols := _list(row.get("symbol_candidates")):
        card["symbols"] = dict(total=len(symbols),
            unique=sum(s.get("status") == "unique" for s in symbols),
            exclusive=sum(s.get("exclusive") is True for s in symbols),
            confirmed=[[_number(x.get("reference")), _text(x.get("name")), _number(x.get("count"))]
                       for x in symbols if x.get("exclusive") is True][:32])
    if fields := row.get("class_fields"):
        card["declarations"] = dict(edges=len(_list(fields.get("local_calls"))),
            operations=len(_list(fields.get("operations"))),
            entries=[dict(index=_number(m.get("index")), name=_text(m.get("name")),
                          entry=_number(m.get("entry")), support=_number(m.get("support")))
                     for m in _list(fields.get("methods"))[:64] if m.get("status") == "inferred"])
    if links := _names(row.get("declared_cards"), 64):
        card["related"] = dict(ids=links, matched=row.get("relations_corroborated") is True)
    if values := row.get("explicit_receivers"):
        card["receivers"] = [dict(body=_text(s.get("body")), pc=_number(s.get("pc")), method=_text(s.get("fn")))
                             for s in _list(values)[:24]]
    if data := row.get("receiver_checks"):
        card["receiverReads"] = _names(data.get("methods"))
        card["receiverSites"] = [dict(**_counts(t, ("pc", "consumer_pc")), entry=_text(t.get("entry")),
                                      consumer=_text(t.get("consumer")), conflicts=len(_list(t.get("conflicts"))))
                                 for t in _list(data.get("isolate"))]
    if data := row.get("receiver_scenarios"):
        pairs = _list(data.get("cases"))
        card["sidePairs"] = dict(status=_text(data.get("status")), total=len(pairs),
            counts=_counts(data.get("counts", {}), ("effect", "branch", "guard_only", "same_side", "skipped")),
            cases=[dict(**_counts(t, ("owner", "subject", "active")), label=_text(t.get("case")),
                        kind=_text(t.get("result")), original=_side_result(t["original"]),
                        candidate=_side_result(t["candidate"])) for t in pairs
                   if t.get("result") in ("effect", "branch", "guard_only")])
    if data := row.get("collection_sources"):
        card["arraySources"] = []
        for d in _list(data.get("sources")):
            piece = d.get("segment") or {}
            trial, compared = piece.get("trial") or {}, d.get("comparison") or {}
            variants = _list(d.get("alternatives"))
            card["arraySources"].append(dict(**_counts(d, ("owner", "writer_pc", "length_pc")),
                name=_text(d.get("name")), method=_text(piece.get("mode")), status=_text(d.get("status")),
                sole=d.get("sole_typed_routine") is True, candidates=_names(sorted(d.get("candidates", {}))),
                repeats=len(_list(trial.get("cases"))) if trial.get("repeatable") else 0,
                variants=[_text(v.get("name")) for v in variants],
                differentOrder=sum(t["same_targets"] and not t["same_order"] for t in _list(compared.get("cases"))),
                differentSet=sum(not t["same_targets"] for t in _list(compared.get("cases")))))
    if data := row.get("entry_collections"):
        card["loops"] = []
        for p in _list(data.get("parts"))[:48]:
            trial, draw = p.get("trial") or {}, p.get("draw") or {}
            card["loops"].append(dict(**_counts(p, ("owner", "length_pc", "branch_pc", "read_pc")),
                kind=_text(p.get("element_type")), body=_text(p.get("body")),
                repeat=trial.get("repeatable") is True, cases=len(_list(trial.get("cases"))),
                producer=_text(draw.get("producer")), trigger=_text(draw.get("closed_event")),
                draws=[dict(full=t.get("full_hand") is True, count=len(_list(t.get("items"))),
                            prior=len(_list(t.get("prior"))), saved=len(_list(t.get("output"))))
                       for t in _list((draw.get("trial") or {}).get("cases"))]))
    if data := row.get("hand_replies"):
        card["replies"] = dict(total=len(_list(data.get("samples"))), empty=_text(data.get("empty")),
            paths=[dict(_paired_play(t), selected=_number(t.get("hand_id")), fields=t.get("counterOnly") is True,
                        offered=[v for v in _list(t.get("expected_ids")) if _number(v)],
                        entry=_number(next(iter(_list(t.get("selectionEvents"))), {}).get("entry")))
                   for t in _list(data.get("samples")) if t.get("accepted") is True])
    if host := (row.get("static") or {}).get("exile_faction"):
        if row.get("catalog_exile") == host:
            card["exileHost"] = _text(host)
    if data := row.get("selection_contexts"):
        paths = _list(data.get("paths"))
        card["selectionReplies"] = dict(total=len(paths),played=sum(p.get("played") is True for p in paths),
            picks=sum(len(_list(p.get("records"))) for p in paths),
            paths=[dict(**_counts(p["payment"], ("available","cost","paid","remaining")),
                        owner=_number(p["scene"].get("owner")), played=p.get("played") is True,
                        clean=p.get("clean_path") is True, local=bool(p.get("local")),
                        options=[_number(q.get("count")) for q in _list(p.get("queries"))],
                        chosen=[dict(name=_text(q.get("name")),callback=q.get("callback") is True,
                                    **_counts(q,("index","created_id","base_cost","final_cost","base_operation","final_operation")))
                                for q in _list(p.get("records"))])
                   for p in paths if p.get("matched") and p["scene"].get("owner")==1])
    if group := row.get("current_entries"):
        result = group["result"]
        card["newGraph"] = dict(**_counts(result, ("cases", "matched", "accepted", "negative", "isolated")),
            instructions=_number(group.get("instructions")), unresolved=_names(group["unresolved"]),
            entries=_names(list(group["entries"]) + _list(group["local_events"])),
            gaps=[dict(code=_text(k), cases=_number(v)) for k,v in result.get("reasons", {}).items()],
            paths=[dict(event=_text(t["scene"]["event"]), layout=_text(t["scene"]["mode"]),
                        option=_number(t["scene"]["choice"]), pick=_number(t["scene"]["pick"]),
                        usesChoice="WhichChooseOne" in t["calls"], methods=_names(t["calls"]),
                        outputs=_number(t["outputs"]), positions=[_number(i) for i in _list(t["path"])[:64]],
                        **_counts(t, ("before","after","paid","entry")),
                        selected=_names(t["selected"]), source=_counts(t["source"],("zone","slot","side")),
                        created=[dict(name=_text(c["name"]), **_counts(c,("id","zone","side","slot")))
                                 for c in _list(t["created"])],
                        returned=bool(t["returned"]), damage=[_counts(v,("id","amount")) for v in t["damage"]],
                        drawn=[dict(name=_text(v["name"]), id=_number(v["id"])) for v in _list(t["drawn"])],
                        ids=len(t["returns"]["instance_to_id"]), absent=len(t["returns"]["missing"]))
                   for t in _list(group["samples"]) if t["accepted"] and t["scene"]["owner"] == 1])
    if group := row.get("inherited_actions"):
        binding, legacy = group["lookup"], group["legacy_action"]
        paths = _list(group["paths"])
        card["nativeParent"] = dict(tier=_text(group["tier"]), matches=group["minimal_inputs_matched"] is True,
            cases=sum(_number(p.get("modes")) or 0 for p in paths),
            paired=sum((_number(p.get("modes")) or 0) for p in paths if p.get("matched")),
            base=_text(binding.get("base")), hands=binding["exposed_hand"] is True,
            shared=_names(binding["shared_methods"]), differences=len(legacy["different"]),
            sensitive=_names(legacy["sensitive"]), available=legacy["available"] is True)
    if group := row.get("static_actions"):
        paths = _list(group["paths"])
        card["basicUnit"] = dict(total=len(paths), matched=sum(
            p.get("matched") is True and p.get("mirrored") is True for p in paths),
            strikes=sum(len(_list(p["outcome"].get("strikes"))) for p in paths if p.get("matched")),
            changes=_names(group["outcome_changes"]),
            controls=sum(p.get("omit") is not None for p in paths), blocked=_names(group["blocked_by"]))
    for family in (*EXTRA_EVENTS, "damage", "reveal", "counter", "turn", "draw", "paid", "self_draw", "deck",
                   "combat", "movement", "hand_catalog", "hand_target", "exit", "summon", "pool_spawn"):
        if group := row.get(family + "_contexts"):
            samples = _list(group.get("samples"))
            field = {"paid":"paidObserver", "deck":"deckDraw", "self_draw":"selfDraw",
                     "hand_catalog":"handCatalog", "hand_target":"handTarget", "pool_spawn":"poolSpawn"}.get(family, family)
            card[field] = dict(total=len(samples), negative=sum(s.get("negative_verified") is True for s in samples),
                isolated=sum(bool(s.get("issues") or s.get("overflow_only")) for s in samples),
                compared=sum(bool(s.get("pool_test",{}).get("positive")) for s in samples),
                different=sum(bool(s.get("pool_test",{}).get("result_changed")) for s in samples),
                paths=[_callback(s, family) for s in samples if s.get("accepted") is True
                       and (s.get("scene") or {}).get("owner") == 1])
    query = row.get("entry_guard", {})
    if argument := query.get("entry"):
        trial = argument["trial"]
        card["queryCheck"] = dict(verified=trial.get("query_verified") is True, **_counts(trial, ("samples",)),
            support=_number(argument["support"]), restored=trial.get("host_restored_override") is True,
            methods=_names([c["name"] for c in _list(argument["effects"])]),
            rows=[dict(kind=_text(k["kind"]), owner=_text(k["owner"]), ok=k["accepted"] is True)
                  for k in _list(trial.get("outcomes"))], empty=len(_list(trial.get("missing_target"))))
    if (pair := query.get("dual")) and pair.get("status") == "dispatch_only":
        card["pairCheck"] = dict(full=pair["full_dispatch"] is True, missing=_number(pair["unknown_sites"]),
                                 paths=len(_list(pair["outcomes"])))
    if projections := row.get("signature_bodies", {}).get("entries"):
        card["directEntries"] = []
        for name, section in projections.items():
            trial = section["trial"]
            card["directEntries"].append(dict(
                name=_text(name), kind=_text(section["kind"]), pc=_number(section["entry"]),
                conditional=section["conditional"] is True, explicit=len(_list(section["external_inputs"])),
                steps=len(_list(section["addresses"])), methods=_names([m["name"] for m in _list(section["effects"])]),
                state=_text(trial["status"]), count=len(_list(trial.get("cases"))),
                **_counts(trial, ("edges","tested_edges")),
                outcomes=_counts(trial.get("outcomes", {}), ("damage","same_object_no_change","same_row_unchanged",
                                "rows_exchanged_position_differs","exchanged","same_row_changed"))))
    if data := row.get("native_signatures"):
        card["nativeCalls"] = [dict(
            name=_text(m["name"]) if m.get("compiler_candidate") else "",
            route=_text(m["route"]), opcode=_number(m["opcode"]), arity=_number(m["arity"]),
            sites=[_counts(pos,("routine","pc")) for pos in _list(m["sites"])],
            assignment=m.get("assignment") is True, consensus=m.get("consensus_outputs") is not None,
            outputs=[_number(slot) for slot in _list(m.get("consensus_outputs"))])
            for m in data["methods"].values()]
    if changes := row.get("current_recovery"):
        card["recovered"] = [dict(**_counts(m,("routine","pc")),kind=_text(m["kind"]),
                                   omitted=_names(m.get("omitted")),copies=len(_list(m.get("mapping"))),
                                   arguments=len(_list(m.get("arguments")))) for m in _list(changes)]
    if data := row.get("external_signatures"):
        methods = []
        for meta in data["methods"].values():
            status = meta.get("route")
            if (meta.get("contract") or {}).get("status") == "adapter_required":
                status = "adapter_required"
            label = _text(meta["name"]) if meta.get("compiler_candidate") else ""
            methods.append(dict(name=label, method=_number(meta.get("declaration")) if label else None,
                                status=_text(status),signature=_names(meta.get("signature")) if label else [],
                                sites=[_counts(loc, ("routine","pc")) for loc in _list(meta["sites"])],
                                candidates=len(_list(meta["declaration_candidates"]))))
        card["sharedCalls"] = methods
    if data := row.get("name_evidence"):
        details = lambda item: dict(pc=_number(item.get("pc")), routine=_number(item.get("routine")),
                                    local=_text(item.get("local")), graph=item.get("graph") is True,
                                    skip=item.get("skip_custom_always") is True)
        card["randomNames"] = dict(confirmed=[details(d) for d in _list(data.get("random_sites"))],
                                   suggested=[details(d) for d in _list(data.get("tentative_sites"))],
                                   priority=data.get("priority_candidate") is True,
                                   custom=len(data.get("custom",{})), tags=len(_list(data.get("tags"))),
                                   methods=_names(list((data.get("ordered_hypothesis") or {}).values())))
    if data := row.get("conversions"):
        samples = _list(data.get("samples"))
        card["conversions"] = dict(total=len(samples), negative=sum(s.get("negative_verified") is True for s in samples),
            paths=[dict(template=_text(t["settlement"].get("template")), mode=_text(t["scene"].get("mode")),
                        scene=_text(t["scene"].get("zone")), event=_text(t["target"].get("event")),
                        before=[i for i in _list(t["settlement"].get("selected")) if _number(i)],
                        after=[i for i in _list(t["settlement"].get("created")) if _number(i)],
                        positions=[_counts(unit, ("zone", "slot", "owner")) for unit in _list(t["settlement"].get("receipts"))],
                        altered=bool(t["experiment"].get("scalar")))
                   for t in samples if t.get("accepted") is True and (t.get("scene") or {}).get("owner") == 1])
    if group := row.get("predicate_tests"):
        samples = _list(group.get("samples"))
        card["paid"] = dict(total=len(samples), negative=sum(s.get("expected") is False for s in samples),
                            rejected=sum(s.get("rejected") is True for s in samples),
                            paths=[_paired_play(s) for s in samples if s.get("accepted") is True],
                            gaps=sorted({k for s in samples for k in _names(s.get("missing")) if not k.startswith("fixture_")}))
    if group := row.get("upgrades"):
        samples = _list(group.get("samples"))
        card["upgrades"] = dict(total=len(samples), passed=sum(s.get("accepted") is True for s in samples),
            paths=[_upgrade(s) for s in samples if s.get("accepted") is True and (s.get("scene") or {}).get("owner")==1],
            negative=sum(s.get("negative_verified") is True for s in samples),
            gaps=sorted({k for s in samples for k in _names(s.get("issues"))}))
    if info := row.get("child_checks"):
        card["child"] = dict(scope=_text(info.get("scope")), available=_names(info.get("available")),
                            opaque=_names(info.get("opaque")), blocked=_names(info.get("blocked_by")))
    if inputs := _names(row.get("child_inputs")):
        card["childInputs"] = inputs
        card["supportOnly"] = (row.get("trial") or {}).get("restricted_creation") is True
    if veteran := row.get("veteran_tests"):
        modes = defaultdict(list)
        for case in _list(veteran):
            modes[_text(case.get("mode"))].append(case)
        card["veteran"] = dict(variant=_text(row.get("veteran_variant")), source=_text(row.get("veteran_source")),
            modes=[dict(mode=label, total=len(cases), repeated=sum(v.get("repeatable") is True for v in cases),
                        checked=sum(v.get("checked") is True for v in cases),
                        upgrades=sum(v.get("upgraded") is True for v in cases),
                        gaps=sorted({k for v in cases for k in _names(v.get("issues"))}))
                   for label, cases in sorted(modes.items())])
    if checks := _list(row.get("creation_checks")):
        card["interventions"] = [dict(mode=_text(t.get("mode")), selected=_text(t.get("selected")),
                                      seed=str(t["seed"]) if type(t.get("seed")) is int else "",
                                      controls=len(_list(t.get("controls"))), accepted=t.get("accepted") is True,
                                      option=_number(t.get("option")), issue=_text(t.get("issue")))
                                 for t in checks[:60]]
    if bindings := _list(row.get("output_changes")):
        card["bindings"] = [dict(method=_text(b.get("method")), pc=_number(b.get("pc")),
                                 routine=_number(b.get("target")), strategy=_text(b.get("handling")),
                                 old=[_number(i) for i in _list(b.get("previous"))[:8]],
                                 new=[_number(i) for i in _list(b.get("current"))[:8]],
                                 early=b.get("may_skip") is True) for b in bindings[:64]]
    if entries := _list((row.get("novel_entries") or {}).get("entries")):
        card["isolated"] = []
        for entry in entries[:24]:
            trial = entry.get("trial") or {}
            cases = list((trial.get("cases") or {}).values())
            card["isolated"].append(dict(name=_text(entry.get("name")), status=_text(trial.get("status")),
                calls=_names([x.get("name") for x in _list(entry.get("effects"))]), cases=len(cases),
                entered=sum(x.get("entered") is True for x in cases),
                rejected=sum(x.get("status") == "credit_rejected" for x in cases),
                external=len(_list(entry.get("external_inputs"))),
                missing=sorted({k for v in cases for k in _names(v.get("missing"))})))
    if checks := row.get("query_checks"):
        card["queries"] = [dict(name=_text(k), status=_text(t.get("status")),
            tested=t.get("query_verified") is True, samples=_number(t.get("samples")),
            outputs=[v for v in _list(t.get("outputs")) if type(v) is bool or _number(v) is not None],
            reads=_names(t.get("reads")), conflict=bool(t.get("counterexample")))
            for k, t in sorted(checks.items())]
    if checks := row.get("entry_conditions"):
        card["conditions"] = []
        for name, entry in sorted(checks.items()):
            trial = entry.get("trial") or {}
            cases = []
            for case in _list(trial.get("tests"))[:16]:
                cases.append(dict(health=[_number(n) for n in _list(case.get("health"))],
                                  after=[_number(n) for n in _list(case.get("targets_after"))],
                                  created=len(_list(case.get("created"))),
                                  choice=_number(case.get("choice")),
                                  positions=[[_number(p.get(k)) for k in ("requested","after_move","final")]
                                             for p in _list(case.get("positions"))],
                                  steps=[[_number(s.get("pc")), s.get("value") is True]
                                         for s in _list(case.get("conditions"))[:16]]))
            card["conditions"].append(dict(name=_text(name), family=_text(entry.get("family")),
                support=_text(entry.get("holdout_support")), holdouts=_number(entry.get("holdouts")),
                status=_text(trial.get("status")), observed=_number(trial.get("tested_edges")),
                edges=2 * len(_list(entry.get("branches"))), caveats=_names(trial.get("caveats")),
                controls=len(_list(trial.get("legacy_controls"))), cases=cases))
    if extensions := row.get("entry_extensions"):
        card["extensions"] = []
        for _, entry in sorted(extensions.items())[:24]:
            trial = entry.get("trial") or {}
            card["extensions"].append(dict(
                name=_text(entry.get("name")), holdouts=_number(entry.get("holdouts")),
                status=_text(trial.get("status")), scope=_text(trial.get("scope")),
                repeated=trial.get("repeatable") is True, static=_names(trial.get("static_only")),
                uninitialized=len(_list(entry.get("uninitialized_temporaries"))),
                objects=len(_list(trial.get("objects"))),
                paths=[dict(index=_number(t.get("index")), selected=_text(t.get("selected")),
                            instance=_number(t.get("created_id"))) for t in _list(trial.get("paths"))[:32]]))
    if experiments := row.get("catalog_tests"):
        card["catalogPaths"] = []
        for key, experiment in experiments.items():
            for path in _list(experiment.get("paths"))[:24]:
                card["catalogPaths"].append(dict(draw=key == "draw",
                    option=_number(path.get("option" if key == "draw" else "index")),
                    seed=str(path["seed"]) if type(path.get("seed")) is int else "",
                    selected=_text(path.get("selected")), size=_number(path.get("candidate_count")),
                    readback=path.get("spawn_readback") is True, accepted=path.get("accepted") is True,
                    event=_text(path.get("event")),
                    missing=_names(list(path.get("missing") or path.get("dependencies") or {}), 6)))
    if data := row.get("operand_sources"):
        card["operands"] = [_operands(label, e) for label, e in data.get("entries", {}).items()]
    if changes := _list(row.get("receiver_changes")):
        card["newReceiver"] = [dict(_counts(t, ("pc", "parameter")), event=_text(t.get("event")),
            method=_text(t.get("method")), paired=t.get("paired_outputs") is True) for t in changes]
    if changes := _list(row.get("guard_changes")):
        card["guards"] = [dict(_counts(c, ("entry", "combine", "gate", "branch", "comparisons_checked")),
                               event=_text(c.get("event")), previous=[_number(n) for n in _list(c.get("previous"))],
                               values=[_number(n) for n in _list(c.get("values"))],
                               comparisons=[_number(n) for n in _list(c.get("comparisons"))]) for c in changes]
    if changes := _list(row.get("scalar_changes")):
        def literal(value):
            return ("是" if value else "否") if type(value) is bool else _number(value)
        card["refresh"] = [dict(method=_text(p.get("method")), pc=_number(p.get("pc")),
                               slot=_number(p.get("parameter")), previous=literal(p.get("previous")),
                               current=literal(p.get("current"))) for p in changes[:64] if isinstance(p, dict)]
    if offers := row.get("offers"):
        card["offers"] = [dict(seed=str(t["seed"]) if type(t.get("seed")) is int else "",
                               index=_number(t.get("index")), offered=_names(t.get("offered"), 3),
                               selected=_text(t.get("selected")), accepted=t.get("accepted") is True,
                               picked=t.get("pick_matched") is True, created=t.get("created_matched") is True,
                               delta=t.get("delta_matched") is True, issues=_names(t.get("issues"), 8),
                               dependencies=[[_text(k), _names(v, 6)]
                                             for k, v in list((t.get("dependencies") or {}).items())[:10]])
                          for t in _list(offers.get("paths"))[:24]]
    if fields := row.get("tag_fields"):
        card["tagFields"] = dict(count=len(_list(fields.get("slots"))), status=_text(fields.get("status")),
                                 kernel=_names(fields.get("kernel")), reference=_names(fields.get("reference")))
    if data := row.get("choice_sources"):
        cases = _list(data.get("cases"))
        groups = []
        for case in cases:
            if not case.get("matched"):
                continue
            selected = case["observed"]
            marker = case["scene"]
            groups.append(dict(**_counts(case, ("steps", "consumed", "guard_masks")),
                **_counts(marker, ("seed", "owner")), faction=_text(marker.get("faction")),
                flag=("text" if marker["as_text"] else "absent" if marker["value"] is None else
                      "yes" if marker["value"] else "no") if marker.get("flag") else "",
                filled=bool(marker.get("markers")), order=selected["keep"] is True, mark=selected["mark"] is True,
                null=case.get("null_list") is True, ids=_names(selected["names"], 120),
                count=len(selected["names"]), instances=[_number(k) for k in selected["ids"][:120]],
                tags=_names(list(case["queries"])), uncertain=len(case["unresolved"]),
                draws=[_counts(d, ("low", "high", "value", "extra")) for d in case["draws"]]))
        card["independentChoices"] = dict(total=len(cases), ok=data["status"] == "observed", paths=groups)
    if lookup := row.get("pool_trial"):
        card["poolRead"] = dict(ok=lookup.get("read_matched") is True,
            choice=lookup.get("choice_matched") is True,
            tests=[dict(method=_text(t.get("function")), ok=t.get("read_matched") is True,
                        choice=t.get("choice_matched") is True,
                        count=len(_list((t.get("choice") or {}).get("ids"))) if t.get("choice_matched") else None)
                   for t in _list(lookup.get("trials"))[:12]])
    if row.get("trial"):
        card["trial"] = _trial(row["trial"])
    if row.get("triggers"):
        card["triggers"] = [_path(event, t) for event, t in row["triggers"].items()]
    if groups := row.get("contexts"):
        paths = []
        for event, group in groups.items():
            for t in _list(group.get("samples")):
                paths.append(dict(_path(event, t), scene=_text(t.get("context")), ok=t.get("accepted") is True,
                                  paired=t.get("paired") is True, notes=_text(t.get("basis")),
                                  matched=(t.get("experiment") or {}).get("matched") is True))
        card["contexts"] = sorted(paths, key=lambda t: (not t["ok"], not t["paired"]))
    if row.get("counter_only"):
        card["fields"] = True
    if row.get("histories"):
        card["histories"] = [
            {**_path(t.get("event"), t), "scene": _text(t.get("scene")),
             "setup": t.get("setupAccepted") is True, "setupCalls": _names(t.get("setupCalls"), 25),
             "setupTarget": _number(t.get("setupTarget"))}
            for _, t in sorted(row["histories"].items(), key=lambda pair: (not pair[1].get("ok"), pair[0]))]
    if row.get("actions"):
        card["actions"] = []
        for _, t in sorted(row["actions"].items(), key=lambda pair: (not pair[1].get("ok"), pair[0])):
            path = _path(t.get("event"), t)
            path.update(scene=_text(t.get("scene")), local=t.get("localEntry") is True,
                        assigned=_names(t.get("outputAssignments"), 6))
            if t.get("isCalculation"):
                path.update(_counts(t, ("inputAmount", "settledAmount", "dealerId", "receiverId")))
                path["confirmedReturn"] = t.get("ok") is True and t.get("returnedChange") is True
            card["actions"].append(path)
    if row.get("local_events"):
        card["localEvents"] = [[_text(k), _number(v)] for k, v in sorted(row["local_events"].items())]
    if row.get("scenes"):
        card["scenes"] = [_path(label, t) for label, t in row["scenes"].items()]
    if choices := (row.get("choices") or {}).get("paths"):
        card["choices"] = []
        for i, t in enumerate(choices):
            branch = _number(t.get("choiceIndex"))
            title = f"路径 {i+1}" if branch is None else f"选择 {branch+1} · 路径 {i+1}"
            card["choices"].append({**_path(title, t), "accepted": t.get("choiceVerified") is True})
    if tree := row.get("picker"):
        card["picker"] = []
        card["treeComplete"] = tree.get("tree_complete") is True
        for i, t in enumerate(_list(tree.get("paths"))[:64]):
            # Only display the answer's position. Never expose the deck or the offered cards.
            replies = []
            for reply in _list(t.get("replies"))[:4]:
                index = _number(reply.get("index"))
                count = len(_list(reply.get("offers")))
                if index is not None and 0 <= index < count:
                    source = {"deck": "牌库", "pool": "候选池"}.get(reply.get("kind"), "未知来源")
                    replies.append(f"{source} {index+1}/{count}")
            title = f"路径 {i+1}" + (" · " + " → ".join(replies) if replies else "")
            card["picker"].append({**_path(title, t), "accepted": t.get("choiceVerified") is True})
    if rng := row.get("randomness"):
        card["random"] = dict(same=rng.get("repeatable") is True and rng.get("same_registry") is True,
                              varied=rng.get("varied") is True, checked=bool(rng.get("consistent")), samples=[])
        for sample in _list(rng.get("samples"))[:4]:
            audit = sample.get("randomAudit") or {}
            visible = _counts(sample, ("seed", "cursorBefore", "cursorAfter"))
            visible.update(_counts(audit, ("ranges", "shuffles")))
            visible.update(ok=rng.get("status") == "checked" and audit.get("traceConsistent") is True,
                           full=audit.get("fullZonePools") is True, draws=len(_list(audit.get("draws"))),
                           pools=[_counts(p, ("index", "inputCount", "effectiveCount"))
                                  for p in _list(audit.get("pools"))[:8] if isinstance(p, dict)],
                           issues=_names(audit.get("issues"), 4))
            card["random"]["samples"].append(visible)
    card["registry"] = row.get("record_source") == "registry"
    for key in ("reaction", "response"):
        reaction = row.get(key)
        if not reaction:
            continue
        toggle = reaction.get("toggle") or {}
        card[key] = dict(toggled=reaction.get("toggled") is True, issue=_text(reaction.get("issue")),
            repeatable=reaction.get("repeatable") is True, **_counts(toggle, ("initial", "cost", "refund")),
            samples=[dict(scene=_text(s.get("scene")), trigger=s.get("paired") is True,
                          effect=s.get("otherStateDiffers") is True, accepted=s.get("accepted") is True,
                          control=s.get("matchedControl") is True, methods=_names(s.get("triggerEvents")),
                          changes=[k for k in ("kredits","resources","units","hq","hands","decks","discards",
                                              "prevented_draw","hand_cost") if k in (s.get("settlement") or {})],
                          reads=len(_list((s.get("experiment") or {}).get("reads"))),
                          created=_text(((s.get("experiment") or {}).get("creation") or {}).get("name")),
                          rolled=bool((s.get("experiment") or {}).get("random")),
                          missing=_names(s.get("missing"), 6), status=_text(s.get("status")))
                     for s in _list(reaction.get("samples"))[:64]])
    if dep := row.get("deployment"):
        card["deployment"] = dict(ok=dep.get("ok") is True, **_counts(dep, ("scenarios", "legal", "illegal")))
    if unit := row.get("unit_actions"):
        card["unit"] = dict(basic=unit.get("basic_verified") is True,
                            repeated=unit.get("repeated") is True,
                            verified=_names(unit.get("verified_keywords"), 20),
                            unsupported=_names(unit.get("unsupported"), 20),
                            skills=[dict(name=_text(k), scope=_text(v.get("scope")), n=_number(v.get("samples")),
                                         ok=v.get("verified") is True,
                                         issue=next((_text(i.get("reason")) for i in _list(v.get("issues"))
                                                     if isinstance(i, dict)), ""))
                                    for k, v in sorted(unit.get("checks", {}).items()) if isinstance(v, dict)])
    if extra := row.get("innate"):
        trial = extra.get("trial") or {}
        card["innate"] = dict(scope=_text(extra.get("scope")), blockers=_names(extra.get("blocked_by"), 10),
            basic=trial.get("basic_verified") is True, model=trial.get("model_matched") is True,
            repeated=trial.get("repeated") is True, checks=[
                [_text(k), _number(v.get("cases")), len(_list(v.get("issues")))]
                for k, v in sorted(trial.get("checks", {}).items()) if isinstance(v, dict)])
    if (profile := row.get("static")) and "stats" in profile:
        card["attributes"] = dict(keys=_names(profile.get("keywords"), 20),
                                  armor=_number(profile.get("heavy_armor")), triggers=_number(profile.get("trigger_count")),
                                  diff=_names(profile.get("differing_fields"), 12))
    if control:
        card["control"] = _control(control)
    return card


def _project(report):
    from .position_trials import display as position_display
    demo = report.get("control") or {}
    if demo.get("passed") is not True or str(demo.get("build")) != str(report.get("build")):
        demo = {}
    cards, dependencies, gaps = [], defaultdict(set), defaultdict(set)
    for row in report["cards"]:
        key = row["id"]
        case = row.get("control") or (demo.get("cards") or {}).get(key)
        if case and (case.get("id", key) != key or
                     (row.get("sha256") and case.get("sha256") != row["sha256"])):
            case = None
        cards.append(_card(row, case))
        dependencies[key].update(_text(x) for x in _list(row.get("dependencies")))
        gaps[key].update("执行/" + _text(x) for x in _list((row.get("trial") or {}).get("missing")))
        gaps[key].update("新参数/" + _text(x.get("name")) for x in _list(row.get("changes")))
    for group, bucket in (("dependencies", dependencies), ("blockers", gaps)):
        for fn, consumers in (report.get(group) or {}).items():
            for key in _list(consumers):
                if key in bucket:
                    bucket[key].add(_text(fn))
    for row, card in zip(report["cards"], cards, strict=True):
        card["deps"] = sorted(dependencies[row["id"]] - {""})
        card["gaps"] = sorted(gaps[row["id"]] - {""})
    for item in _list(report.get("unlocated_official")):
        card = _card(dict(id=item["id"], official_id=True, grade="red", status=item["status"],
                          reason="官网快照有此编号，当前安装清单中未找到"), None)
        cards.append({**card, "deps": [], "gaps": [], "outside": True})
    build = str(report.get("build", ""))
    return dict(build=build if re.fullmatch(r"\d{1,14}", build) else "未确认", cards=cards,
                positions=position_display.project(report, _text, _counts),
                deploymentVerified="primitive:ordinary-support-deployment" in _list(
                    (report.get("primitive_version") or {}).get("verified_primitives")),
                pool=_counts(report.get("pool") or {}, ("ordinary_active", "total")),
                catalog=_counts(report.get("catalog") or {}, COUNTS),
                delta=_counts({k: len(_list(v)) for k, v in (report.get("delta") or {}).items()},
                              ("added", "lost")),
                observations=_counts(report.get("observations") or {}, ("attempted", "before", "after")))


def _render(report):
    payload = json.dumps(_project(report), ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False)
    safe = payload.translate({ord(c): f"\\u{ord(c):04x}" for c in "<>&\u2028\u2029"})
    html = TEMPLATE.read_text("utf-8")
    for tag in ("style", "script"):
        body = html.split(f"<{tag}>", 1)[1].split(f"</{tag}>", 1)[0]
        signature = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
        html = html.replace(f"@{tag.upper()}_HASH@", signature)
    return html.replace("@REPORT_DATA@", safe).encode("utf-8")


def write_viewer(path, report):
    """Publish a complete HTML file once. Rewriting identical bytes is a no-op."""
    return _publish(Path(path), _render(report))


def _publish(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(prefix=".partial-", dir=path.parent, delete=False)
    temp = Path(handle.name)
    try:
        with handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temp, path)
        except FileExistsError:
            if path.is_symlink() or not path.is_file() or path.read_bytes() != raw:
                raise ValueError(f"已有不同内容，拒绝覆盖报告 {path}") from None
    finally:
        temp.unlink(missing_ok=True)
    return path


def export_report(data, report):
    """Give every rendering its own immutable name, independent of the working directory."""
    build, run = report["build"], report["run_id"]
    if not re.fullmatch(r"[0-9]+-[0-9a-f]{20}", run) or run.partition("-")[0] != build:
        raise ValueError("查看页的批次编号与版本不一致")
    root = Path(data).resolve()
    folder = (root / build / run).resolve()
    if not folder.is_relative_to(root):
        raise ValueError("查看页路径超出报告目录")
    # Source files may have changed while a long-running worker held an older
    # exporter in memory. Name the page after the exact bytes that will be linked.
    raw = _render(report)
    version = hashlib.sha256(raw).hexdigest()[:16]
    return _publish(folder / ("cards-" + version + ".html"), raw)
