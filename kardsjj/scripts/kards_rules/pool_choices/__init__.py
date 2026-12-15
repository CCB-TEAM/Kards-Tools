"""Replay dynamic offers in the real offline play path, never a server call.

Only previously verified complete GetChooseSpawnCards filters are eligible.
A matched pick records an actual choice. A matched settlement additionally
requires all state changes and dependencies explainable in that scenario.
"""
from collections.abc import Mapping
import struct

from .. import pool_trials as pools
from ..alignment import HOME
from ..storage import digest


ROW_FIELDS = ("id", "sha256", "static", "compiled", "program_sha256", "is_data_only")
SELECT = "selectCardToDraw"
SPAWN = "SpawnCardInHandBySide"


def _shuffle(ids, seed, keep):
    """KLink UeRandomStream including its final one-element draw and float32 rounding."""
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise ValueError("invalid_seed")
    items, state = list(ids), seed & 0xffffffff
    if not keep:
        for i in range(len(items)):
            state = (state * 196314165 + 907633515) & 0xffffffff
            scaled = (state >> 9) * 2**-23 * (len(items) - i)
            j = i + int(struct.unpack("<f", struct.pack("<f", scaled))[0])
            items[i], items[j] = items[j], items[i]
    return items, state


def _selector(program):
    calls = [s for s in program.get("steps", ()) if s.get("fn") == SELECT and s.get("op") == "call"]
    if len(calls) != 1 or "OnPlayedFromHand" not in program.get("entrypoints", {}):
        return None
    call = calls[0]
    if (not pools._out(call, 3) or call.get("recv") != dict(var="cardFunction", scope="instance")
            or call["args"][0] != dict(var="cardID", scope="instance")
            or not all(set(arg) == {"bool"} and arg["bool"] is False for arg in call["args"][1:3])):
        return None
    return call


def _literal_spawns(program):
    result = []
    for step in program.get("steps", ()):
        if step.get("fn") == SPAWN and len(step.get("args", ())) > 1:
            name = step["args"][1].get("name")
            if isinstance(name, str):
                result.append(name)
    return result


def _certified(observation, programs):
    if not observation.get("matrix_matched"):
        return
    for name, row in sorted(observation.get("results", {}).items()):
        if not row.get("choice_matched") or name not in programs or row.get("program_sha256") != digest(programs[name]):
            continue
        matches = [t for t in row.get("trials", ()) if t.get("function") == pools.CHOOSE and t.get("local")
                   and t.get("choice_matched") and t.get("choice_output_written") and t.get("read_matched")
                   and t.get("clean") and len(t.get("reads", ())) == 1 and t["reads"][0].get("matched")]
        if len(matches) == 1:
            yield name, matches[0]


def required(observation, programs, seed=27198077):
    """IDs that can actually be created by the tested pick or literal follow-ups."""
    names = set()
    for name, match in _certified(observation, programs):
        if not _selector(programs[name]):
            continue
        choice = match["choice"]
        shuffled, _ = _shuffle(choice["ids"], seed, choice["keep"])
        names.update(shuffled[:3])
        names.update(_literal_spawns(programs[name]))
    return sorted(names)


def _profile(pool, rows, programs, name):
    raw = rows.get(name) or {}
    fields = raw.get("static") or {}
    card = pool["definitions"][name]
    issues = []
    if (raw.get("id") != name or fields.get("id") != name or not raw.get("sha256")
            or fields.get("sha256") != raw["sha256"] or fields.get("steam_build") != pool["build"]
            or any(fields.get("stats", {}).get(k) != card[k] for k in ("kind", "faction", "cost", "card_set"))):
        return None, None, ["unbound_metadata"]
    source = None
    if raw.get("compiled") is True:
        pg = programs.get(name)
        if not pg or digest(pg) != raw.get("program_sha256"):
            issues.append("program_not_recompiled")
        else:
            source = {k: v for k, v in pg.items() if k != "definition"}
    elif raw.get("is_data_only") is not True or fields.get("has_local_functions") is not False:
        issues.append("uncompiled_dependency")
    if (fields.get("trigger_count") != 0 or fields.get("suppression_trigger_count") != 0
            or fields.get("trigger_indices") or fields.get("suppression_trigger_indices")):
        issues.append("unknown_trigger_registration")
    if fields.get("custom_name_indices") or fields.get("custom_name_indices") is None:
        issues.append("unknown_custom_name")
    if fields.get("reference_match") is not True or fields.get("reference_pinned") is not True:
        issues.append("unconfirmed_static_fields")
    used = {"range", "keywords", "heavy_armor", "cipher", "target_tax"}
    if used & pool["unknown"].get(name, {}).keys() or used - card.keys():
        issues.append("incomplete_fields")
        return None, source, issues
    for key in ("select_target", "wait_for_hand_target", "choice_targets", "effect_type", "innate_abilities"):
        if key not in fields:
            return None, source, issues + ["missing_metadata"]
    profile = {k: card[k] for k in sorted(used)}
    profile.update(effect_type=fields["effect_type"], wait=fields["wait_for_hand_target"],
                   select=fields["select_target"], targets=fields["choice_targets"],
                   innate=fields["innate_abilities"])
    if (any(type(profile[k]) is not bool for k in ("select", "wait"))
            or not isinstance(profile["targets"], list)
            or any(type(x) is not bool for x in profile["targets"])
            or type(profile["effect_type"]) is not int or not isinstance(profile["innate"], dict)):
        return None, source, issues + ["invalid_metadata"]
    return profile, source, issues


def run(pool, programs, observation, *, rows, home=HOME, seed=27198077):
    """Play each qualifying card at exact cost on an empty board; try every offer twice.

    rows accepts inspect_card results or a mapping by ID, reduced to ROW_FIELDS.
    A change of seed requires a new observation and corresponding dependencies.
    """
    from . import _driver, validation
    from ..pool_trials.filters import compare

    result = dict(results={}, issues=[], build=pool.get("build"), seed=seed,
                  experimental=True, eligible=False, card_verified=False, live_equivalent=False,
                  exact_cost=True, empty_deck=True, paths=0, picks=0, creations=0, deltas=0, settled=0)
    try:
        entries = pools._checked(pool)
        scopes = pools._scopes(pool)
        if (not observation.get("matrix_matched") or observation.get("build") != pool["build"]
                or observation.get("seed") != seed or observation.get("catalog_sha256") != pool["catalog_sha256"]
                or observation.get("projection_sha256") != digest(entries)):
            raise ValueError("unverified_roster")
        home = pools.static._local(home)
        if observation.get("driver_sha256") != pools._driver._signature(home):
            raise ValueError("pool_probe_changed")
        if not isinstance(rows, Mapping):
            source_rows = {}
            for row in rows:
                if row["id"] in source_rows:
                    raise ValueError("duplicate_card_row")
                source_rows[row["id"]] = row
            rows = source_rows
        good = dict(_certified(observation, programs))
        planned = {n for n, row in observation["results"].items() if row.get("choice_matched")}
        for name in sorted(planned):
            row = result["results"][name] = dict(paths=[], issues=[], eligible=False, card_verified=False)
            if name not in good or name not in pool["definitions"]:
                row["issues"].append("changed_program")
                good.pop(name, None)
                continue
            trial = good[name]
            check = compare(pool, programs[name]["locals"][pools.CHOOSE], trial["reads"][0], trial["choice"])
            if not check.get("matched") or check != trial.get("filters") or len(trial["choice"]["ids"]) < 3:
                row["issues"].append("incomplete_filter")
                del good[name]
        wanted = set(required(observation, programs, seed)) | set(good)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        result["issues"].append(str(exc) if type(exc) is ValueError else "invalid_input")
        return result
    dependencies, ir, profiles = {}, {}, {}
    for name in sorted(wanted & pool["definitions"].keys()):
        profile, source, issues = _profile(pool, rows, programs, name)
        dependencies[name] = issues
        if profile is not None:
            profiles[name] = profile
        if source is not None:
            ir[name] = source
    for item in entries:
        key = item["id"]
        item.update(import_id=pool["definitions"][key]["import_id"], profile=profiles.get(key))
    trials = []
    for name in good:
        profile = profiles.get(name)
        if (name not in ir or not profile or profile["select"] or profile["targets"]
                or profile["wait"] != programs[name].get("definition", {}).get("waitForHandTarget")):
            result["results"][name]["issues"].append("unbound_play_metadata")
            continue
        indices = range(3) if _selector(programs[name]) else [0]
        trials.extend(dict(id=name, index=index) for index in indices)
    if not trials:
        return result
    first, signature = _driver.invoke(home, seed, entries, trials, ir)
    repeated, again = _driver.invoke(home, seed, entries, trials, ir)
    if signature != again or first["restores"] != repeated["restores"]:
        raise ValueError("choice_driver_changed")
    result.update(driver_sha256=signature, input_sha256=digest([entries, ir]), catalog_sha256=pool["catalog_sha256"])
    for planned, data, repeat in zip(trials, first["results"], repeated["results"], strict=True):
        name = planned["id"]
        if data["id"] != name or repeat["id"] != name:
            raise ValueError("wrong_choice_source")
        path = validation.assess(data, repeat, pool, scopes, good[name], programs[name],
                                 dependencies, seed, planned["index"])
        row = result["results"][name]
        row["paths"].append(path)
        row["restored_returns"] = first["restores"][name]
        result["paths"] += 1
        for key, flag in (("picks", "pick_matched"), ("creations", "created_matched"),
                          ("deltas", "delta_matched"), ("settled", "settled")):
            result[key] += int(path[flag])
    return result
