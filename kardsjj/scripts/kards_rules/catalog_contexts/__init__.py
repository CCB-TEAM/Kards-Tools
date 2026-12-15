"""Offline full-catalog -> filtered pool -> padded draw -> confirmed hand creation."""
from collections.abc import Mapping

from .. import pool_choices as choices, pool_trials as pools
from ..alignment import HOME
from ..bytecode import require
from ..storage import digest
from . import _driver, validation
from .filters import ENTRY, HAND, RANDOM, draw, predict


SEEDS = (27198077, 0, 1, 2, 3)


def _rows(rows):
    if isinstance(rows, Mapping):
        return rows
    names = {}
    for row in rows:
        require(row["id"] not in names, "duplicate_source")
        names[row["id"]] = row
    return names


def _seeds(seeds):
    values = tuple(seeds)
    require(values and all(type(n) is int and 0 <= n < 2**64 for n in values)
            and len({n & 0xffffffff for n in values}) == len(values), "invalid_or_duplicate_seed")
    return values


def _projection(pool, rows, programs, wanted):
    entries, profiles, ir, dependencies = pools._checked(pool), {}, {}, {}
    for key in sorted(set(wanted) & pool["definitions"].keys()):
        profile, source, issues = choices._profile(pool, rows, programs, key)
        dependencies[key] = issues
        if profile is not None:
            profiles[key] = profile
        if source is not None:
            ir[key] = source
    for item in entries:
        key = item["id"]
        item.update(import_id=pool["definitions"][key]["import_id"], profile=profiles.get(key))
    return entries, profiles, ir, dependencies


def plan(pool, rows, programs, *, seeds=SEEDS):
    """Choose source programs by their explicit entry and call chain, never by card ID.

    Recompile the returned required IDs that have code before calling observe.
    Data-only dependencies must pass the same static audit as pool_choices.
    """
    seeds = _seeds(seeds)
    rows = _rows(rows)
    entries = pools._checked(pool)
    scopes = pools._scopes(pool)
    jobs, required, issues = {}, set(), {}
    for name, program in sorted(programs.items()):
        try:
            fns = {step.get("fn") for step in program.get("steps", ())}
            if not {pools.ACTIVE, RANDOM, HAND} <= fns:
                continue
            profile, source, gaps = choices._profile(pool, rows, programs, name)
            if gaps:
                issues[name] = gaps
                continue
            require(profile and source and not profile["wait"] and not profile["select"], "requires_target")
            checked = program["definition"]
            options = profile["targets"]
            require(checked.get("chooseOneOptionCount", 0) == len(options)
                    and checked.get("chooseOneSelectTargets", []) == options
                    and (not options or options == [False, False]), "invalid_choice_metadata")
            relevant = [entry for entry in ENTRY if entry in program["entrypoints"]]
            require(len(relevant) == 1, "ambiguous_entry")
            entry = relevant[0]
            require((entry == "OnDestroyed" and not options and "Destruction" in profile["keywords"]
                     and pool["definitions"][name]["is_unit"] is True)
                    or (entry == "OnPlayedFromHand" and pool["definitions"][name]["kind"] == "order"),
                    "unconfirmed_entry")
            cases = [predict(pool, scopes, name, program, entry, choice)
                     for choice in (range(len(options)) if options else (None,))]
            jobs[name] = cases
            required.update(draw(seed, c["candidates"])["selected"] for seed in seeds for c in cases)
        except (TypeError, ValueError, KeyError, IndexError, AttributeError) as exc:
            issues[name] = [str(exc) if type(exc) is ValueError else "invalid_program"]
    return dict(subjects=jobs, required=sorted(required), issues=issues, seeds=list(seeds),
                projection_sha256=digest(entries))


def observe(pool, rows, programs, home=HOME, *, seeds=SEEDS, helpers=None, subjects=None):
    """Replay both real choices or the destruction event twice per seed.

    An eligible result refers only to the specified path. Live equivalence,
    unobserved branches and complete card correctness remain unclaimed.
    """
    rows, home = _rows(rows), pools.static._local(home)
    selected = programs if subjects is None else {key: programs[key] for key in subjects}
    info = plan(pool, rows, selected, seeds=seeds)
    jobs, seeds = info["subjects"], info["seeds"]
    report = dict(build=pool["build"], catalog_sha256=pool["catalog_sha256"],
                  projection_sha256=info["projection_sha256"], seeds=seeds, required=info["required"],
                  issues=info["issues"], results={}, eligible=False, card_verified=False, live_equivalent=False,
                  experimental=True, matrix_matched=False, paths=0, accepted_count=0, effect_cards=0)
    if not jobs:
        return report
    matrix = pools.run(pool, home=home, seed=seeds[0])
    require(matrix["matrix_matched"] and matrix["projection_sha256"] == info["projection_sha256"]
            and matrix["catalog_sha256"] == report["catalog_sha256"], "catalog_matrix_mismatch")
    report.update(matrix_matched=True, matrix_driver_sha256=matrix["driver_sha256"])
    entries, profiles, ir, issues = _projection(pool, rows, programs, set(jobs) | set(info["required"]))
    scopes = pools._scopes(pool)
    cases = [(case, seed) for options in jobs.values() for case in options for seed in seeds]
    trials = [dict(id=case["id"], event=case["event"], option=case["option"], seed=seed) for case, seed in cases]
    require(all(key in profiles and key in ir and not issues[key] for key in jobs), "unbound_source")
    first, driver = _driver.invoke(home, entries, trials, ir)
    second, again = _driver.invoke(home, entries, trials, ir)
    require(driver == again and first["restores"] == second["restores"], "catalog_driver_changed")
    report.update(driver_sha256=driver, input_sha256=digest([entries, trials, ir]))
    for (case, seed), original, replay in zip(cases, first["results"], second["results"], strict=True):
        name = case["id"]
        group = report["results"].setdefault(name, dict(
            name=name, paths=[], eligible=False, experimental=True, card_verified=False,
            program_sha256=digest(programs[name]), restored_returns=first["restores"][name]))
        result = validation.assess(original, replay, case, seed, pool, scopes, programs[name], issues, helpers)
        group["paths"].append(result)
        report["paths"] += 1
    for name, group in report["results"].items():
        ok = [p for p in group["paths"] if p["accepted"]]
        options = {p["option"] for p in ok}
        all_branches = options == {case["option"] for case in jobs[name]}
        group.update(accepted=bool(ok and all_branches), accepted_count=len(ok),
                     all_branches_sampled=all_branches, repeatable=all(p["repeatable"] for p in group["paths"]))
        report["accepted_count"] += len(ok)
        report["effect_cards"] += int(group["accepted"])
    return report


def offer_plan(pool, programs, home=HOME, *, seeds=SEEDS):
    from .offers import offer_plan as implementation
    return implementation(pool, programs, home, seeds=seeds)


def observe_offers(pool, rows, programs, home=HOME, *, seeds=SEEDS, helpers=None, subjects=None):
    from .offers import observe_offers as implementation
    return implementation(pool, rows, programs, home, seeds=seeds, helpers=helpers, subjects=subjects)
