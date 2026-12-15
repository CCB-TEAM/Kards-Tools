"""Strict evidence for an experiment on ordinary unit positions.

A missing card script is retained as a limitation, never counted as a successful
script. The experiment covers only the enumerated built-in actions.
"""
from collections import Counter

from .. import pool
from ..bytecode import require
from ..storage import digest
from . import model

REJECTIONS = {"guarded":"<attack-on-guarded-target>", "wrong_target":"<attack-on-non-board-target>",
              "opposing_front":"<frontline-blocked-by-opponent>", "front_full":"<frontline-blocked-full>"}
FIELDS = ("id","stats","keywords","innate_abilities","cipher","heavy_armor","target_tax","effect_type")


def roster(rows, build):
    subjects = {}
    for r in rows:
        inherited = r.get("inherited_actions", {})
        if not inherited.get("minimal_inputs_matched"):
            continue
        key = r["id"]
        local, action = r["static"], r["static_actions"]
        profile = {name:local[name] for name in FIELDS}
        meta, link = inherited["declaration"], inherited["lookup"]
        require(key not in subjects and r["official_id"] and r["official_status"] == r["status"] == "matched"
                and r["is_data_only"] and r["parent_verified"] and r["segments"] == 0 and not r["compiled"]
                and r["sha256"] == local["sha256"] == meta["sha256"] and local["status"] == "matched"
                and local["id"] == key and local["steam_build"] == build and local["reference_match"]
                and local["reference_pinned"] and not any(local[n] for n in (
                    "has_local_functions","has_deployment","has_destruction","wait_for_hand_target",
                    "select_target","trigger_count","suppression_trigger_count","unknowns","custom_name_indices",
                    "effect_type","choice_targets","trigger_indices","suppression_trigger_indices")),
                "position_identity_or_hidden_ability")
        require(all(profile["stats"][n]==r[n] for n in ("kind","attack","defense","range","cost",
                    "operation_cost","faction")) and pool.EDITION_NAMES.get(r["edition"],r["edition"])==profile["stats"]["card_set"]
                and all(g["id"] == key and g["sha256"] == r["sha256"] and
                    g["profile_sha256"] == digest(profile) == digest(g["profile"]) and
                    all(g[n] is True for n in ("data_only","direct_parent","locally_matched","reference",
                                                 "same_tag_count")) and not g["blocked_by"] and g["paths"]
                    and all(p["matched"] for p in g["paths"]) for g in (action,inherited)),
                "position_profile_not_matched")
        require(meta["parent"] == r["native_parent_class"] == "/Script/kards.BaseCardObject"
                and meta["is_data_only"] and meta["declared_native"] and not meta["members"]
                and meta["children"] == meta["function_entries"] == 0 and not inherited["local_custom_slots"]
                and inherited["tier"] in ("basic","reservation_only") and not link["base"]
                and not link["empty_row_lists_methods"] and link["empty_row_resolves_self"]
                and not link["empty_row_still_shares"] and inherited["contextual_slots"] ==
                    ([] if inherited["tier"]=="basic" else [26]),
                "position_parent_not_isolated")
        subjects[key] = dict(profile=profile, sha256=r["sha256"], category=r["category"],
                             title=r.get("title_zh") or r["title"], tier=inherited["tier"],
                             official_id=r["official_id"], source_sha256=digest([action["paths"], inherited["paths"]]))
    model.validate_profiles({k:v["profile"] for k,v in subjects.items()})
    return dict(sorted(subjects.items()))


def first_change(want, got, path="$"):
    """Return the first difference in chronological order, preserving JSON types."""
    if type(want) is not type(got):
        return path
    if isinstance(want,dict):
        for key in want:
            name = path+"."+key
            if key not in got:
                return name
            if diff := first_change(want[key],got[key],name):
                return diff
        if extra := sorted(got.keys()-want.keys()):
            return path+"."+extra[0]
    elif isinstance(want,list):
        if len(want)!=len(got):
            return path+".length"
        for i,(a,b) in enumerate(zip(want,got)):
            if diff := first_change(a,b,f"{path}[{i}]"):
                return diff
    elif want!=got:
        return path
    return None


def _dispatch(state, command):
    if state["ended"]:
        return False
    if command["op"]=="end":
        return True
    actor = model._unit(state,command["actor"])
    if not actor:
        return False
    if command["op"]=="play":
        return True
    if command["op"]=="move":
        return actor["zone"] == actor["side"]+4
    target = model._target(state,command["target"])
    return bool(target and actor["side"]!=target["side"])


def verify(predicted, actual, repeat):
    if delta := first_change(actual,repeat):
        raise ValueError("position_repeat:"+delta)
    clean = dict(missing={}, faults=0, unsupported={}, pending=False, spawned=False,
                 programs_executed=0, counters=0, final=None, last_choices=None)
    require(actual.keys()==clean.keys()|{"diagnostics","initial_choices","before","logs"}
            and type(actual["diagnostics"]) is dict
            and not first_change(clean,{k:actual[k] for k in clean}), "position_unsupported")
    for name in ("before","initial_choices"):
        if delta := first_change(predicted[name],actual[name]):
            raise ValueError("position_"+name+":"+delta)
    require(len(predicted["logs"]) == len(actual["logs"]), "position_steps")
    before, options = predicted["before"], predicted["initial_choices"]
    absent, denied, reasons, actions = Counter(), Counter(), Counter(), Counter()
    dispatched = 0
    for i,(entry, observed) in enumerate(zip(predicted["logs"],actual["logs"]),1):
        command = entry["command"]
        expected = {k:entry[k] for k in ("accepted","actions","strikes","after","options")}
        expected["dispatched"] = _dispatch(before,command)
        if delta := first_change(expected,observed):
            raise ValueError(f"position_step_{i}:"+delta)
        require(entry["accepted"] is (command in options), "position_inconsistent_permission")
        if entry["accepted"]:
            actions[command["op"]] += 1
            if command["op"]=="play":
                key = model._unit(before,command["actor"])["key"]
                absent[f"<card:{key}>"] += 1
        else:
            require(before==observed["after"] and options==observed["options"], "position_denied_mutation")
            reasons[entry["reason"]] += 1
            dispatched += int(observed["dispatched"])
            if observed["dispatched"] and (tag := REJECTIONS.get(entry["reason"])):
                denied[tag] += 1
        before, options = entry["after"], entry["options"]
    evidence = actual["diagnostics"]
    require(all(type(n) is int and 0<n<=absent[k]+denied[k] for k,n in evidence.items())
            and all(evidence.get(k)==v for k,v in absent.items()), "position_unknown_diagnostic")
    return dict(steps=len(predicted["logs"]), accepted=dict(actions), refused=dict(reasons),
                engine_refused=dispatched, missing_scripts=sum(absent.values()), finished=before["ended"],
                trace_sha256=digest(predicted), engine_sha256=digest(actual))
