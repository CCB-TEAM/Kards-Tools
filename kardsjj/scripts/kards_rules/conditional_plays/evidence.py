"""Match reconstructed entries to both engine arms, withholding every unpaired observation."""
from collections import defaultdict

from ..bytecode import require
from ..storage import digest
from ..turn_contexts.receipts import repair
from . import fixtures, payment
from .oracle import Replay


def _stamp(s):
    return digest({k: s[k] for k in ("scene", "experiment", "target", "settlement", "checked", "transition_observed",
                                     "negative_verified", "mirror_basis", "complete")})


def _visible(state):
    return dict(state, units=[dict(u, variables={}) for u in state["units"]])


def _summary(scene, pair, replay, data):
    active, control = pair
    name = scene["name"]
    changes = replay.changes if replay else []
    units = []
    for u, v in zip(control["after"]["units"], active["after"]["units"], strict=True):
        require(u["id"] == v["id"], "actor_changed")
        for k in ("attack", "defense", "zone", "slot", "flag", "words", "abilities"):
            if u[k] != v[k]:
                units.append(dict(id=u["id"], field=k, before=u[k], after=v[k]))
    dependencies = {e["name"] for e in scene["entities"] if e["id"] != 31}
    if any(c["fn"] == "MakeVeteran" for c in changes):
        dependencies.add(data["veterans"][name]["variant"])
    pos = active["setup"]
    steps = [s["pc"] for s in active["trace"][pos:] if "pc" in s]
    entry = data["programs"][name]["entrypoints"][scene["event"]]
    target = dict(source=31, event=scene["event"], entry=entry, steps=steps,
                  acted=active["acted"], axis=data["predicates"][name], calls=[r["fn"] for r in active["receipts"]
                                                                              if r["source"] == 31])
    outcome = dict(cost=active["before"]["credits"] - active["after"]["credits"],
                   spent=active["before"]["spent"], limits=[control["after"]["max"], active["after"]["max"]],
                   hq=active["before"]["hq"], changes=changes, units=units, dependencies=sorted(dependencies),
                   control_sha256=digest(control["after"]), final_sha256=digest(active["after"]),
                   oracle_sha256=digest(replay.state) if replay else None,
                   variable_only=not changes and bool(active["variables"]),
                   inferred_hand_edge=scene["mark"], synthetic_tag=bool(scene["navy"]),
                   staged_hand=bool(scene["move"]))
    return target, outcome


def assess(scene, active, muted, trials, data, helpers, seed):
    v, w = active[0], muted[0]
    exp = dict(active=[digest(r) for r in active], control=[digest(r) for r in muted],
               trials=[digest(p) for p in trials], outputs=[])
    record = dict(scene=scene, experiment=exp, checked=False, complete=False, accepted=False,
                  negative_verified=False, transition_observed=False, grade="red", issues=[],
                  ok=False, eligible=False, effect_verified=False, output_verified=False)
    try:
        require(len(active) == len(muted) == 2 and exp["active"][0] == exp["active"][1]
                and exp["control"][0] == exp["control"][1] and scene["enabled"]
                and all(digest(v[k]) == digest(w[k]) for k in ("initial", "before", "prepared", "setup", "legal")),
                "repeat_or_input_changed")
        live = payment.check(v, scene, data, seed)
        control = payment.check(w, dict(scene, enabled=False), data, seed)
        require(not w["missing"] and len(trials) == (3 if v["missing"] else 0), "unexpected_variant")
        for j, row in enumerate((v, w)):
            exp["outputs"].extend(repair(row, [p[j] for p in trials], data, helpers))
        replay = None
        if live:
            baseline, moves = live
            require(digest(baseline) == digest(control[0]), "different_windows")
            replay = Replay(baseline, scene, data, v["setup"])
            replay.compare(v)
            require(replay.moves == moves, "unexpected_force_move")
        visible = digest(_visible(v["after"])) != digest(_visible(w["after"]))
        target, settlement = _summary(scene, (v, w), replay, data)
        require(visible == bool(settlement["changes"]) and
                (not visible or target["steps"][0] == target["entry"]), "unconfirmed_visible_change")
        mirror = digest([target, settlement["changes"], settlement["limits"], settlement["spent"],
                         settlement["hq"], settlement["cost"], settlement["dependencies"]])
        record.update(target=target, settlement=settlement, complete=True, transition_observed=visible,
                      checked=visible, negative_verified=not visible, mirror_basis=mirror)
        record["record_sha256"] = _stamp(record)
    except fixtures.ERRORS as exc:
        record["issues"].append(str(exc) or "unknown_observation")
    return record


def _verify(s, group):
    require(s["complete"] and not s["issues"] and s["record_sha256"] == _stamp(s), "incomplete_observation")
    t, out, scene = s["target"], s["settlement"], s["scene"]
    played = scene["pack"] != "short"
    require(t["acted"] is played and t["axis"] == group["predicate"]
            and t["event"] == scene["event"] == fixtures.EVENT and t["source"] == 31
            and out["cost"] == (group["current_cost"] if played else 0)
            and s["checked"] == s["transition_observed"] == bool(out["changes"])
            and s["negative_verified"] != s["checked"], "unbound_observation")
    if played:
        require(t["steps"][0] == t["entry"] and out["oracle_sha256"] == out["final_sha256"],
                "missing_recalculation")
    else:
        require(not t["steps"] and not t["calls"] and not out["changes"]
                and out["control_sha256"] == out["final_sha256"], "short_play_not_rejected")
    if s["checked"]:
        require(out["final_sha256"] != out["control_sha256"] and
                (out["units"] or out["limits"][0] != out["limits"][1]), "no_visible_change")


def pair(group):
    by_pack = defaultdict(list)
    for s in group["samples"]:
        s.update(accepted=False, grade="red")
        s.pop("mirror_sha256", None)
        by_pack[s["scene"]["pack"]].append(s)
    group.update(accepted=False, accepted_count=0, issues=[])
    if not by_pack:
        return
    try:
        require(group["status"] == "sampled" and sorted(by_pack) == group["packs"] and "short" in by_pack,
                "missing_boundary")
        seen = []
        for pack, rows in by_pack.items():
            a, b = rows
            for r in rows:
                _verify(r, group)
            require({r["scene"]["owner"] for r in rows} == {1, 2}
                    and dict(a["scene"], owner=1) == dict(b["scene"], owner=1)
                    and a["scene"]["name"] == group["name"] and a["checked"] == b["checked"]
                    and a["mirror_basis"] == b["mirror_basis"], "unmatched_owner")
            if a["checked"]:
                seen.extend(rows)
        require(seen and any(r["target"]["acted"] and r["negative_verified"] for r in group["samples"]),
                "missing_effect_or_legal_control")
        for r in seen:
            r.update(accepted=True, grade="yellow", mirror_sha256=r["mirror_basis"])
        group.update(accepted=True, accepted_count=len(seen))
    except fixtures.ERRORS as exc:
        group["issues"] = [str(exc) or "incomplete_group"]


def validate(sample, row):
    t, out = sample["target"], sample["settlement"]
    require(sample["accepted"] and sample["record_sha256"] == _stamp(sample) and
            t["event"] == fixtures.EVENT and t["entry"] == row["entries"][fixtures.EVENT]
            and out["final_sha256"] == out["oracle_sha256"] != out["control_sha256"]
            and out["cost"] == row["cost"] and all(change["fn"] in row["dependencies"] for change in out["changes"]),
            "条件出牌与本机入口或结算记录不符")
