"""Supplement previously checked offer filters with actual implicit spawn receipts."""
from .. import pool_choices as choices, pool_trials as pools
from ..alignment import HOME
from ..bytecode import require
from ..pool_choices import validation as offers
from ..pool_trials.filters import compare
from ..storage import digest
from . import SEEDS, _driver, _projection, _rows, _seeds
from .filters import HAND
from .validation import implicit


def offer_plan(pool, programs, home=HOME, *, seeds=SEEDS):
    """Recheck only the original complete filters with one explicit follow-up."""
    seeds = _seeds(seeds)
    selected = {name: p for name, p in programs.items()
                if choices._selector(p) and len(choices._literal_spawns(p)) == 1
                and pools.CHOOSE in p.get("locals", {})}
    if not selected:
        return dict(subjects={}, required=[], seeds=list(seeds), issues={})
    reference = pools.observe(pool, selected, seed=seeds[0], home=home)
    require(reference["matrix_matched"] and not reference["issues"], "incomplete_offer_reference")
    matches = {}
    issues = {}
    certified = dict(choices._certified(reference, selected))
    wanted = set()
    for name, program in selected.items():
        match = certified.get(name)
        if not match:
            issues[name] = ["unverified_filter"]
            continue
        choice = match["choice"]
        check = compare(pool, program["locals"][pools.CHOOSE], match["reads"][0], choice)
        if not check.get("matched") or check != match.get("filters") or len(choice["ids"]) < 3:
            issues[name] = ["changed_or_partial_filter"]
            continue
        matches[name] = match
        wanted.update(choices._literal_spawns(program))
        for seed in seeds:
            ordered, _ = choices._shuffle(choice["ids"], seed, choice["keep"])
            wanted.update(ordered[:3])
    return dict(subjects=matches, required=sorted(wanted), seeds=list(seeds), issues=issues,
                matrix_driver_sha256=reference["driver_sha256"])


def _receipt(path, raw, program, helpers):
    """The original verdict is immutable. A confirmed write cannot clear any other issue."""
    path.update(accepted=False, grade="red", spawn_readback=False, write_evidence=raw.get("extra_spawn"))
    try:
        require(path["repeatable"] and path["pick_matched"] and path["created_matched"]
                and path["delta_matched"] and not path["waiting"], "incomplete_offer_path")
        primary, secondary = path["creations"]
        call, = [s for s in program["steps"] if s.get("fn") == HAND]
        receipt, = raw["extra_spawn"]
        require(call["args"][1].get("name") == secondary["name"] and primary["id"] != secondary["id"]
                and primary["name"] == path["selected"], "wrong_followup")
        implicit(receipt, call, secondary, helpers)
        path["spawn_readback"] = True
        if (path["issues"] == ["extra_spawn_out_unverified"] and not path["diagnostics"]
                and not path["dependencies"]):
            path.update(accepted=True, grade="yellow")
    except (TypeError, ValueError, KeyError, IndexError, AttributeError) as exc:
        path["write_issue"] = str(exc) if type(exc) is ValueError else "invalid_receipt"


def observe_offers(pool, rows, programs, home=HOME, *, seeds=SEEDS, helpers=None, subjects=None):
    """Record each option, the literal second spawn and any remaining dependency issues."""
    rows, home = _rows(rows), pools.static._local(home)
    chosen = programs if subjects is None else {key: programs[key] for key in subjects}
    plan = offer_plan(pool, chosen, home, seeds=seeds)
    matches = plan["subjects"]
    result = dict(build=pool["build"], seeds=plan["seeds"], eligible=False, live_equivalent=False,
                  experimental=True, issues=plan["issues"], results={}, paths=0, readbacks=0, accepted_count=0,
                  card_verified=False, catalog_sha256=pool["catalog_sha256"])
    if not matches:
        return result
    entries, profiles, ir, dependencies = _projection(pool, rows, programs, set(matches) | set(plan["required"]))
    scopes = pools._scopes(pool)
    trials = []
    for key in matches:
        profile = profiles.get(key)
        if (key not in ir or not profile or profile["select"] or profile["targets"]
                or profile["wait"] != programs[key]["definition"].get("waitForHandTarget")):
            result["issues"][key] = ["unbound_play_metadata"]
            continue
        trials.extend(dict(id=key, index=i) for i in range(3))
        result["results"][key] = dict(paths=[], eligible=False, card_verified=False)
    if not trials:
        return result
    result.update(matrix_driver_sha256=plan["matrix_driver_sha256"], input_sha256=digest([entries, ir]))
    for seed in plan["seeds"]:
        original, signature = _driver.invoke(home, entries, trials, ir, offer_seed=seed)
        repeated, again = _driver.invoke(home, entries, trials, ir, offer_seed=seed)
        require(signature == again == result.setdefault("driver_sha256", signature)
                and original["restores"] == repeated["restores"], "offer_driver_changed")
        for trial, raw, replay in zip(trials, original["results"], repeated["results"], strict=True):
            key = trial["id"]
            require(raw["id"] == replay["id"] == key, "wrong_offer_subject")
            path = offers.assess(raw, replay, pool, scopes, matches[key], programs[key], dependencies,
                                 seed, trial["index"])
            _receipt(path, raw, programs[key], helpers)
            path.update(seed=seed, replay_sha256=digest(replay))
            result["results"][key]["paths"].append(path)
            result["paths"] += 1
            result["readbacks"] += int(path["spawn_readback"])
            result["accepted_count"] += int(path["accepted"])
    for group in result["results"].values():
        group["accepted_count"] = sum(path["accepted"] for path in group["paths"])
        group["accepted"] = bool(group["accepted_count"])
    return result
