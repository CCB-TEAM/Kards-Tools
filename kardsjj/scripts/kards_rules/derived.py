"""Experiments with explicit dependencies for generated cards.

Unresolved identity lists, absent IR, keyword-only definitions that have not
been independently checked, and unfinished choices are never approximated.
"""
from collections import Counter

from .analysis import recompile
from .bytecode import require
from .experimental import probe_experimental
from .kernel_bridge import INERT
from .storage import digest
from .validation import observed, unknowns, unresolved_dependencies


ZONES = {"SpawnCardInHandBySide": "hands", "SpawnCardInDeckBySide": "decks"}
MULTI = "SpawnMultipleCardsOnBattlefield"
GLOBAL_POOLS = {"GetAllActiveStaticCards", "GetAllStaticCards", "GetRandomBritishAir",
                "CheckHasUnitToSpawn", "Forecast", "GetAllForecastCards"}


def _descriptor(row):
    scope = row.get("hand_scope", {})
    methods = scope.get("functions") if scope.get("complete") else None
    refs = scope.get("literals", []) if scope.get("complete") else row["literal_cards"]
    return dict(id=row["id"], sha256=row["program_sha256"], refs=refs,
                abi=[c for c in row.get("abi_changes", []) if methods is None or c["name"] in methods])


def plan(rows, priority, *, board_only=None):
    """Keep source cards and explicit descendants separate from the generic fixture."""
    by_id = {c["id"]: c for c in rows}
    dynamic = {c["id"]: c["program_sha256"] for c in rows if c.get("compiled")}
    static = {c["id"] for c in rows if c.get("static", {}).get("eligible_for_probe")
              and not c.get("segments")}
    batches, taken = {}, set()
    board_only = board_only or {}
    for row in sorted(rows, key=lambda r: (r["id"] not in priority, r["id"])):
        if not row["has_hand_entry"]:
            continue
        key = row["id"]
        descriptor = _descriptor(row)
        deps = set(descriptor["refs"])
        changed = bool(descriptor["abi"])
        methods = row.get("hand_scope", {}).get("functions", row.get("dependencies", []))
        if not changed and not (deps and set(methods) &
                                {"SpawnCardInHandBySide", "SpawnCardInDeckBySide"}):
            continue
        taken.add(key)
        if changed and not deps and not GLOBAL_POOLS.intersection(methods):
            # In the default fixture a target or a card in a zone can only be a
            # member of this independently verified subset. Validate actual
            # evaluated requests below, even when the same name occurs twice.
            deps = static.intersection(INERT)
            descriptor.update(refs=sorted(deps), from_fixture=True)
        refs = deps - {key}
        absent = refs - dynamic.keys() - static
        label = "entry" if changed else "zone"
        limited = set()
        if (changed and absent and refs == absent and refs <= board_only.keys()
                and {c["name"] for c in descriptor["abi"]} == {"SpawnCardOnBattlefield"}
                and not (set(methods) & (set(ZONES) | GLOBAL_POOLS))):
            # Keep the full raw outcome for child_checks.restrict. These subjects
            # must not share a worker fixture or become inputs to scene_plans.
            require(all(board_only[k] == by_id[k]["sha256"] == by_id[k]["static"]["sha256"]
                        and not by_id[k].get("segments") for k in refs), "限定静态目标的指纹不一致")
            limited, absent = refs, set()
            label = "support/" + key
        if absent or not deps:
            label = "blocked"
        bucket = batches.setdefault(label, {"subjects": {}, "extra": {}, "static": [], "missing": {}})
        bucket["subjects"][key] = descriptor
        if label == "blocked":
            bucket["missing"][key] = sorted(absent) if absent else ["SpawnCard<目标由当前局面决定>"]
            continue
        bucket["extra"].update({name: dynamic[name] for name in refs if name in dynamic})
        bucket["static"] = sorted(set(bucket["static"]) | (refs & static) | limited)
    for bucket in batches.values():
        # A card may be both a producer and a dependency. Its program must be
        # loaded once, and it is still named as a dependency when relevant.
        for ref in bucket["static"]:
            require(by_id[ref]["sha256"] == by_id[ref]["static"]["sha256"], "静态目标指纹不一致")
    return {"derived/" + key: value for key, value in batches.items()}, taken


def scene_plans(jobs, basic, trials, deployments):
    """Repeat unresolved creation paths with real fixture targets or more free slots."""
    entry = basic.get("derived/entry", {})
    eligible = {k: desc for k, desc in entry.get("subjects", {}).items()
                if (trials.get(k, {}).get("status") in ("no_legal_target", "play_rejected",
                    "effect_not_observed", "no_effect_calls", "dependency_trace_incomplete")
                    or (trials.get(k, {}).get("ok") and any(x["name"] == MULTI for x in desc["abi"])))
                and trials[k].get("repeatable") and not trials[k].get("faults")}
    if not eligible:
        return {}
    extra = {}
    for label, payload in jobs.items():
        if not label.startswith("scenes/") or not payload.get("scene"):
            continue
        scene = payload["scene"]
        units = {k for zone in ("left", "right", "hand", "deck") for k in scene[zone]}
        if not units or not all(deployments.get(k, {}).get("ok") for k in units):
            continue
        group = {k: dict(desc, refs=sorted(units)) if desc.get("from_fixture") else desc
                 for k, desc in eligible.items()}
        refs = {k for desc in group.values() for k in desc["refs"]}
        extra[label.replace("scenes/", "scenes/entry-")] = dict(
            subjects=group, scene=scene, entry_trial=True, missing={},
            static=sorted(units | (refs & set(entry["static"]))),
            extra={k: v for k, v in entry["extra"].items() if k in refs})
    return extra


def _failure(key, status, error, missing=()):
    return dict(name=key, derived=True, ok=False, status=status, error=error, missing=list(missing),
                eligible=False, experimental=True, old_ok=False)


def verify_entry(row, desc, methods):
    """Require observed board IDs, the actual creation flag and the receiving method."""
    if not row.get("after") or not row.get("before") or not row.get("dependencies"):
        return False
    if not set(row["dependencies"]) <= set(desc["refs"]):
        return False
    introduced = {u["id"]: u for u in row["after"]["units"]}
    for u in row["before"]["units"]:
        introduced.pop(u["id"], None)
    for zone in ("hands", "decks", "discards"):
        for side in row["before"].get(zone, []):
            for card_id in side:
                introduced.pop(card_id, None)
    expected = {(x["name"], x["value"]) for x in desc["abi"]}
    seen = set()
    calls = Counter(item.partition("(")[0] for item in row.get("calls", []))
    for record in row.get("evidence", []):
        if record.get("fn") == MULTI and record.get("multiSummary") is True:
            continue
        if record.get("fn") in ZONES or record.get("fn") in (
                "DamageCard", "JSON_SetInt", "JSON_SetBool", "JSON_SetString", "selectTargetFromHand"):
            continue
        fn, flag, who = record.get("fn"), record.get("flag"), record.get("spawned")
        if (type(flag) is not bool or (fn, flag) not in expected or calls[fn] < 1 or not methods
                or record.get("method") != methods.get(str(flag).lower()) or who in seen
                or who not in introduced or introduced[who].get("name") not in desc["refs"]):
            return False
        seen.add(who)
    return bool(seen) and seen == {i for i, u in introduced.items() if u["name"] in desc["refs"]}


def _multi(row, desc, stamp, produced, requests):
    """Check one support-line call, including the independently predicted cutoff."""
    side, names = stamp.get("side"), stamp.get("names")
    if (type(side) is not int or side not in (1, 2) or stamp.get("frontline") is not False
            or stamp.get("makeVeteran") is not False or stamp.get("bound") is not True
            or not names or not set(names) <= set(desc["refs"]) or not produced
            or stamp.get("ids") != produced or type(stamp.get("offset")) is not int
            or stamp["offset"] < 0 or stamp["offset"] + len(produced) != len(requests)
            or requests[stamp["offset"]:] != names[:len(produced)]):
        return False
    def support(board):
        return {u["id"]: u["slot"] for u in board["units"] if u.get("location") == 4 + side
                and u.get("owner") == side}
    before, after = support(row["before"]), support(row["after"])
    expected = min(4 - len(before), len(names))
    if (len(produced) != expected or stamp.get("used") != 1 + len(before)
            or stamp.get("remaining") != 1 + len(after) or set(after) - set(before) != set(produced)
            or not set(before.items()) <= set(after.items())
            or sorted(after.values()) != list(range(1, len(after) + 1))):
        return False
    requests.extend(names[len(produced):])
    return True


def verify_creation(row, desc, methods):
    """Join a VM request, a real creation event and a unique final destination by ID."""
    before, after = row.get("before"), row.get("after")
    if not before or not after or not row.get("created"):
        return False
    def positions(board):
        for unit in board.get("units", ()):
            yield unit["id"], ("board", unit.get("owner"), unit.get("name"))
        for zone in ("hands", "decks", "discards"):
            for side, cards in enumerate(board.get(zone, ()), 1):
                for cid in cards:
                    yield cid, (zone, side, None)
    old = {i for i, _ in positions(before)}
    places = list(positions(after))
    current = dict(places)
    created = {c.get("id"): c.get("name") for c in row["created"]}
    if (len(current) != len(places) or len(created) != len(row["created"])
            or any(type(i) is not int or i <= 0 or i in old for i in created)
            or set(created.values()) != set(row.get("dependencies", []))
            or not set(created.values()) <= set(desc.get("refs", []))):
        return False
    requested, seen, board = [], set(), False
    calls = Counter(c.partition("(")[0] for c in row.get("calls", []))
    measured = Counter()
    multiple, summaries = [], 0
    for record in row.get("evidence", []):
        fn = record.get("fn")
        if fn == MULTI and record.get("multiSummary") is True:
            summaries += 1
            if summaries != 1 or not _multi(row, desc, record, multiple, requested):
                return False
        elif fn in ZONES:
            zone, side = record.get("zone"), record.get("side")
            ids = record.get("ids", [])
            name = record.get("key")
            if (zone != ZONES[fn] or type(side) is not int or side not in (1, 2)
                    or not ids or type(record.get("count")) is not int or len(ids) != record["count"]
                    or type(record.get("spawner")) is not int or record["spawner"] <= 0
                    or (zone == "hands" and len(ids) != 1)):
                return False
            for cid in ids:
                if (type(cid) is not int or cid in seen or created.get(cid) != name
                        or current.get(cid) != (zone, side, None)):
                    return False
                seen.add(cid)
            requested.append(name)
            measured[fn] += 1
        elif "spawned" in record:
            board = True
            cid = record["spawned"]
            if (type(cid) is not int or cid in seen or cid not in created
                    or type(record.get("spawner")) is not int or record["spawner"] <= 0):
                return False
            place = current.get(cid)
            if not place or place[0] != "board" or place[2] != created[cid]:
                return False
            seen.add(cid)
            requested.append(created[cid])
            measured[fn] += 1
            if fn == MULTI:
                multiple.append(cid)
    if seen != set(created) or requested != row.get("requestedSpawns"):
        return False
    if calls[MULTI] != summaries:
        return False
    if any(measured[fn] != calls[fn] for fn in ZONES):
        return False
    for fn in {change["name"] for change in desc.get("abi", [])}:
        if fn != MULTI and calls[fn] != measured[fn]:
            return False
    if board:
        return verify_entry(row, desc, methods)
    return not any(calls[change["name"]] for change in desc.get("abi", []))


def run(payload, items, manifest, index, home, seed, helpers):
    subjects = payload["subjects"]
    if payload["missing"]:
        return {k: _failure(k, "missing_dependency", "未能确定所有衍生卡定义", deps)
                for k, deps in payload["missing"].items()}
    programs, failures, proofs = {}, {}, {}
    sources = {k: d["sha256"] for k, d in subjects.items()}
    for key, sha in {**sources, **payload["extra"]}.items():
        try:
            programs[key] = recompile(items[key], manifest, index, sha, helpers=helpers, proofs=proofs)
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            failures[key] = str(exc)
    results, keys = {}, []
    for key, desc in subjects.items():
        unavailable = sorted(({key} | set(desc["refs"])) & failures.keys())
        if unavailable:
            results[key] = _failure(key, "compile_changed", failures[unavailable[0]], unavailable)
        else:
            keys.append(key)
    if not keys:
        return results
    entry = bool(subjects[keys[0]]["abi"])
    mode = "both" if helpers.get("counter_outputs") else "baseline"
    extra = {k for k in payload["extra"] if k not in failures}
    options = dict(home=home, seed=seed, mode=mode, dependencies=sorted(extra))
    if payload["static"]:
        options["static_dependencies"] = payload["static"]
    if payload.get("scene"):
        options["scene"] = payload["scene"]
    try:
        batches = [probe_experimental(keys, programs, **options) for _ in range(2)]
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        # A single unavailable descendant must not disable unrelated parents.
        if len(keys) == 1:
            results[keys[0]] = _failure(keys[0], "unbound_input", str(exc))
            return results
        for batch in (keys[:len(keys)//2], keys[len(keys)//2:]):
            requested = {k: subjects[k] for k in batch}
            refs = set().union(*(set(d["refs"]) for d in requested.values()))
            smaller = dict(subjects=requested, extra={k: v for k, v in payload["extra"].items() if k in refs},
                           static=sorted(refs & set(payload["static"])), missing={})
            if payload.get("scene"):
                smaller.update(scene=payload["scene"], static=payload["static"])
            results.update(run(smaller, items, manifest, index, home, seed, helpers))
        return results
    for key, row, replay in zip(keys, *batches, strict=True):
        desc = subjects[key]
        require(key == row["name"] == replay["name"], "衍生卡试验顺序异常")
        same = digest(row) == digest(replay)
        paid = (row.get("before") and row.get("after") and row["before"]["cost"] == items[key]["cost"]
                and row["before"]["kredits"] - row["after"]["kredits"] == row["before"]["cost"])
        valid = (same and (paid or not any(c["name"] == MULTI for c in desc["abi"]))
                 and observed(row, experimental=True, dependencies=desc["refs"])
                 and verify_creation(row, desc, helpers.get("spawn", {}).get("methods", {})))
        result = dict(row, ok=bool(valid), derived=True, eligible=False, repeatable=same,
                      payment_matched=bool(paid),
                      declared=desc["refs"], verified_static=sorted(set(desc["refs"]) & set(payload["static"])),
                      observed_sha256=digest(row), from_fixture=desc.get("from_fixture", False),
                      missing=sorted(set(unknowns(row)) | set(unresolved_dependencies(row, desc["refs"]))),
                      old_ok=False)
        if not same:
            result.update(status="repeat_mismatch", error="相同输入两次试算结果不一致")
        elif valid:
            result.update(status="derived_entry_observed" if entry else "derived_zone_observed")
        elif row.get("ok"):
            result.update(status="dependency_trace_incomplete", error="缺少可核对的目标、生成位置或触发轨迹")
            if not result["missing"]:
                result["missing"] = ["SpawnCard<请求与实际去向未逐一对应>"]
        results[key] = result
    if mode == "both":
        from .creation_returns import exercise
        exercise(results, subjects, programs, proofs, helpers.get("spawn", {}).get("methods", {}), options)
    return results
