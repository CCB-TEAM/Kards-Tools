"""Audit a previous catalog run without changing its verdict or its raw records."""
from collections import defaultdict
from copy import deepcopy

from .. import catalog_contexts as catalog, pool_choices as choices, pool_trials as pools
from ..alignment import HOME
from ..bytecode import require
from ..catalog_contexts import offers as supplementary
from ..pool_choices import _driver as choice_driver, validation as selection
from ..storage import digest
from . import _driver, lifetime


UNKNOWN = "unknown_trigger_registration"
MODES = ("offers", "draw", "followup")


def _case(name, mode, path):
    if mode == "draw":
        return dict(id=name, event=path["event"], option=path["option"], seed=path["seed"])
    return dict(id=name, index=path["index"])


def _inputs(pool, rows, programs, original, mode, home, observation):
    require(mode in MODES and original.get("mode", mode) == mode, "unrecognized_creation_mode")
    require(original["eligible"] is original["card_verified"] is original["live_equivalent"] is False
            and original["experimental"] is True and original["build"] == pool["build"]
            and original["catalog_sha256"] == pool["catalog_sha256"], "unverified_catalog")
    seeds = catalog._seeds([original["seed"]] if mode == "offers" else original["seeds"])
    subjects = {key: programs[key] for key in original["results"]}
    scopes = pools._scopes(pool)
    driver = choice_driver._signature(home) if mode == "offers" else catalog._driver.signature(home)
    require(original["driver_sha256"] == driver, "original_driver_changed")
    if mode == "draw":
        pre = catalog.plan(pool, rows, subjects, seeds=seeds)
        matches = pre["subjects"]
        required = set(pre["required"])
    else:
        if observation is None:
            observation = pools.observe(pool, subjects, home=home, seed=seeds[0])
        require(observation["matrix_matched"] and observation["seed"] == seeds[0]
                and observation["catalog_sha256"] == pool["catalog_sha256"]
                and observation["projection_sha256"] == digest(pools._checked(pool))
                and observation["driver_sha256"] == pools._driver._signature(home), "unverified_offer_roster")
        matches = dict(choices._certified(observation, subjects))
        for key, match in matches.items():
            checked = supplementary.compare(pool, subjects[key]["locals"][pools.CHOOSE],
                                            match["reads"][0], match["choice"])
            require(checked.get("matched") and checked == match["filters"], "offer_filter_changed")
        required = {key for seed in seeds for key in choices.required(observation, subjects, seed)}
    require(set(subjects) == set(matches), "unverified_source_program")
    entries, profiles, ir, dependencies = catalog._projection(pool, rows, programs, required | set(subjects))
    inputs = [entries, ir]
    if mode == "draw":
        inputs.insert(1, [_case(name, mode, path) for name in sorted(subjects)
                          for path in original["results"][name]["paths"]])
    require(digest(inputs) == original["input_sha256"], "prior_projection_not_reproduced")
    return dict(pool=pool, rows=rows, programs=programs, mode=mode, home=home, matches=matches, seeds=seeds,
                profiles=profiles, entries=entries, ir=ir, dependencies=dependencies, scopes=scopes)


def _candidate(env, name, path):
    mode = env["mode"]
    allowed = ["unresolved_dependencies"]
    if mode == "followup":
        allowed.append("extra_spawn_out_unverified")
    require(path["issues"] == allowed and not path["diagnostics"] and not path.get("accepted")
            and path["repeatable"] is True and path["waiting"] is False
            and path["eligible"] is False, "not_only_registration")
    pending = path["missing" if mode == "draw" else "dependencies"]
    require(pending and name not in pending and all(v == [UNKNOWN] for v in pending.values()),
            "other_dependency_issues")
    created = {c["name"]: c for c in path["creations"]}
    require(created and len(created) == len(path["creations"]) and name not in created
            and set(pending) <= created.keys(), "ambiguous_dependency")
    actual = {key: env["dependencies"].get(key, ["not_bound"]) for key in {name, *created}
              if env["dependencies"].get(key, ["not_bound"])}
    require(actual == pending, "changed_dependencies")
    for key in pending:
        require(env["rows"][key]["compiled"] is True and key in env["ir"] and key in env["profiles"],
                "no_verified_target_program")
    require(all(c["zone"] == "HandLeft" and c["owner"] == 1 and c in path["after"]["cards"]
                for c in created.values()), "left_receiving_hand")
    return created, pending


def _checked_original(env, raw, path, case, seed, helpers):
    name = case["id"]
    program = env["programs"][name]
    matches = env["matches"][name]
    if env["mode"] == "draw":
        match, = [c for c in matches if c["option"] == case["option"] and c["event"] == case["event"]]
        assessed = catalog.validation.assess(raw, raw, match, seed, env["pool"], env["scopes"], program,
                                             env["dependencies"], helpers)
        require(assessed["read_matched"] and assessed["draw_matched"] and assessed["settlement_matched"],
                "random_trial_not_verified")
    else:
        assessed = selection.assess(raw, raw, env["pool"], env["scopes"], matches, program,
                                    env["dependencies"], seed, case["index"])
        if env["mode"] == "followup":
            supplementary._receipt(assessed, raw, program, helpers)
            require(assessed["spawn_readback"], "extra_spawn_output_unverified")
            assessed.update(seed=seed, replay_sha256=digest(raw))
        require(assessed["pick_matched"] and assessed["created_matched"] and assessed["delta_matched"],
                "offer_not_verified")
    require(all(k in path and digest(path[k]) == digest(v) for k, v in assessed.items()),
            "prior_verdict_changed")


def _invoke(env, jobs, seed, audit_driver):
    trials = [job["trial"] for job, _ in jobs]
    watchers = [dict(id=job["trial"]["id"], targets=mask) for job, mask in jobs]
    result, driver = _driver.invoke(env["home"], env["entries"], trials, env["ir"], watchers,
                                    offer_seed=None if env["mode"] == "draw" else seed)
    require(driver == audit_driver and len(result["results"]) == len(jobs), "probe_mismatch")
    return result["results"]


def _compare(env, record, job, mask):
    raw = dict(record)
    evidence = raw.pop("lifetime")
    if env["mode"] == "offers":
        # The ordinary choices driver predates the extra frame readback.
        # Only the supplementary "followup" mode may contain such a write.
        require(raw.pop("extra_spawn") == [], "unexpected_followup")
    require(digest(raw) == job["output"]["original_sha256"], "different_settlement_or_trace")
    verified = lifetime.inspect(evidence, job["created"], mask, env["pool"], env["rows"],
                                env["profiles"], env["programs"])
    return raw, evidence, verified


def _error(exc):
    return str(exc) if type(exc) is ValueError else "incomplete_creation_evidence"


def _audit_batch(env, jobs, seed, helpers, signature):
    baseline = [(job, dict.fromkeys(job["created"], [])) for job in jobs]
    recorded = _invoke(env, baseline, seed, signature)
    controls = []
    for (job, empty), record in zip(baseline, recorded, strict=True):
        out = job["output"]
        try:
            raw, evidence, verified = _compare(env, record, job, empty)
            _checked_original(env, raw, job["path"], job["trial"], out["seed"], helpers)
            masks = lifetime.controls(verified, env["rows"], job["missing"])
            require(len(masks) > 1 and masks[0] == empty, "no_subscription_counterfactual")
            out.update(original_replayed=True, baseline=evidence, summary=verified,
                       evidence_sha256=digest(record), expected_controls=len(masks), controls=[])
            controls.extend((job, mask) for mask in masks)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            out["issue"] = _error(exc)
    if not controls:
        return
    observations = _invoke(env, controls, seed, signature)
    repetitions = _invoke(env, controls, seed, signature)
    for (job, mask), actual, replay in zip(controls, observations, repetitions, strict=True):
        out = job["output"]
        control = dict(mask=mask, matched=False, sha256=digest(actual), replay_sha256=digest(replay))
        out["controls"].append(control)
        try:
            require(control["sha256"] == control["replay_sha256"], "intervention_not_repeated")
            raw, evidence, verified = _compare(env, actual, job, mask)
            require(verified == out["summary"], "field_or_subscription_path_changed")
            if not any(mask.values()):
                require(control["sha256"] == out["evidence_sha256"], "baseline_changed")
            control.update(matched=True, raw_sha256=digest(raw),
                           matched_queries={key: [r["trigger"] for r in t["registration"] if r["matched"]]
                                            for key, t in evidence.items()},
                           requested={key: [q["function"] for q in t["lookups"]] for key, t in evidence.items()})
        except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            control["issue"] = _error(exc)
            out["issue"] = control["issue"]
    for job in jobs:
        out = job["output"]
        if (out["original_replayed"] and not out["issue"] and len(out["controls"]) == out["expected_controls"]
                and all(t["matched"] for t in out["controls"])):
            out.update(accepted=True, grade="yellow", registration_invariant=True,
                       basis="仅核对手牌创建至本次结算，所有可区分的触发登记均未执行目标程序或改变结果")


def audit(pool, rows, programs, original, home=HOME, *, mode="offers", helpers=None, observation=None):
    """Return a supplemental result for each previously recorded path.

    Original evidence is never edited. Only a missing *created* card's
    registration can be isolated. Trigger identity, unrelated metadata,
    future play and other controller states remain unresolved.
    """
    report = dict(mode=mode, results={}, eligible=False, card_verified=False, live_equivalent=False,
                  experimental=True, paths=0, candidates=0, accepted_count=0, controls=0,
                  input_sha256=original.get("input_sha256"))
    if not original.get("results") or not original.get("paths"):
        return report
    env = _inputs(pool, catalog._rows(rows), programs, original, mode, pools.static._local(home), observation)
    report["original_driver_sha256"] = original["driver_sha256"]
    report["driver_sha256"] = _driver.signature(env["home"])
    batches = defaultdict(list)
    for name, source in original["results"].items():
        group = report["results"][name] = dict(paths=[], eligible=False, card_verified=False)
        seen = set()
        for i, path in enumerate(source["paths"]):
            seed = original["seed"] if mode == "offers" else path["seed"]
            trial = _case(name, mode, path)
            option = trial["option" if mode == "draw" else "index"]
            require(seed in env["seeds"] and (seed, option) not in seen, "duplicate_or_wrong_trial")
            seen.add((seed, option))
            original_sha = path.get("raw_sha256" if mode == "draw" else "trace_sha256")
            out = dict(position=i, name=name, seed=seed, option=option, original_sha256=original_sha,
                       original_issues=deepcopy(path.get("issues", [])), original_replayed=False,
                       accepted=False, eligible=False, grade="red", issue=None, registration_invariant=False)
            group["paths"].append(out)
            report["paths"] += 1
            try:
                created, missing = _candidate(env, name, path)
                out["registration_unknown"] = sorted(missing)
                report["candidates"] += 1
                batches[seed if mode != "draw" else None].append(dict(
                    path=path, output=out, trial=trial, created=created, missing=missing))
            except (TypeError, ValueError, AttributeError, KeyError, IndexError) as exc:
                out["issue"] = _error(exc)
    require(report["paths"] == original["paths"], "missing_trials")
    for seed, jobs in batches.items():
        _audit_batch(env, jobs, seed, helpers, report["driver_sha256"])
    for group in report["results"].values():
        count = sum(p["accepted"] for p in group["paths"])
        group.update(accepted=bool(count), accepted_count=count)
        report["accepted_count"] += count
        report["controls"] += sum(len(p.get("controls", ())) for p in group["paths"])
    return report
