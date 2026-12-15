"""Offline, partial selection evidence. Never changes a grade or an active rule."""
from collections.abc import Mapping

from .. import alignment, inventory, pool_choices, pool_trials
from ..bytecode import require
from ..storage import digest
from . import _driver, audit, plans, queries


def _plan(pool, programs, evidence, home, seed):
    plans.checked(pool, programs, evidence, home, seed)
    labels = plans.labels(evidence, home)
    shapes = {k: plans.Shape.from_program(programs[k]) for k in sorted(evidence["groups"])}
    tests = [test for k, shape in shapes.items()
             for test in plans.cases(k, shape, pool, labels, evidence["groups"][k], seed)]
    needed = plans.dependencies(pool, programs, evidence, labels, tests)
    return needed, labels, shapes, tests


def required(pool, programs, *, evidence, home=alignment.HOME, seed=27198077):
    """Return subject, fixture and candidate IDs, including possible second replies."""
    home = pool_trials.static._local(home)
    pool_trials._checked(pool)
    return _plan(pool, programs, evidence, home, seed)[0]


def _indexed(rows):
    result = {}
    for item in rows.values() if isinstance(rows, Mapping) else rows:
        key = item["id"]
        require(key not in result, "duplicate_metadata")
        result[key] = item
    return result


def _inputs(entries, pool, programs, rows, needed, shapes):
    profiles, ir, dependencies = {}, {}, {}
    for key in needed:
        profile, source, issues = pool_choices._profile(pool, rows, programs, key)
        require("unbound_metadata" not in issues and "program_not_recompiled" not in issues,
                "unbound_source_or_dependency")
        dependencies[key] = issues
        if source is not None:
            ir[key] = source
        if profile is not None:
            profiles[key] = profile
        if key in shapes:
            shape = shapes[key]
            require(source and profile and profile["select"] is shape.target and not profile["targets"]
                    and profile["wait"] is programs[key]["definition"]["waitForHandTarget"],
                    "unbound_selection_profile")
    for item in entries:
        key = item["id"]
        item.update(import_id=pool["definitions"][key]["import_id"], profile=profiles.get(key))
    return profiles, ir, dependencies


def run(pool, programs, *, rows, evidence, home=alignment.HOME, seed=27198077):
    """Run validated source programs in two independent, local KLink processes.

    evidence is the exact choice_sources.compare result. A subject without
    OnPlayedFromHand still receives its explicit no-selection control.
    """
    home = pool_trials.static._local(home)
    entries = pool_trials._checked(pool)
    needed, labels, shapes, cases = _plan(pool, programs, evidence, home, seed)
    rows = _indexed(rows)
    for k, tag in evidence["tag_fields"].items():
        require(rows[k]["sha256"] == tag["sha256"], "tag_input_changed")
    profiles, ir, dependencies = _inputs(entries, pool, programs, rows, needed, shapes)
    runs, token = _driver.invoke(home, seed, entries, cases, ir, labels["labels"])
    for actual in runs:
        queries.equal(actual["tags"], {k: sorted(v) for k, v in labels["labels"].items()},
                      "different_kernel_labels")
        require(len(actual["results"]) == len(cases), "truncated_trials")
    queries.equal(runs[0]["restores"], runs[1]["restores"], "changed_return_pins")
    groups = {}
    for key, shape in shapes.items():
        pg = programs[key]
        controls = dict(selects_from_play=bool(shape.call), catalog=shape.catalog,
                        target=shape.target, live_list=shape.live, filter_cost_pcs=list(shape.costs),
                        branch_balance=shape.remaining, needs_prior=shape.preflag, queue_flag=shape.loop,
                        observed_special_dispatch=shape.effect,
                        selector_elsewhere=(not shape.call and bool(plans.only(pg["steps"], pool_choices.SELECT))))
        groups[key] = dict(program_sha256=digest(pg), sha256=rows[key]["sha256"], paths=[],
                           restored_returns=runs[0]["restores"][key], **controls,
                           eligible=False, execution_verified=False, label_verified=False)
    replay = queries.Replay(dict(pool, selection_profiles=profiles), programs, evidence, labels)
    for case, a, b in zip(cases, runs[0]["results"], runs[1]["results"], strict=True):
        key = case["id"]
        proof = audit.path(case, shapes[key], replay, a, b, dependencies, rows[key].get("offers"))
        groups[key]["paths"].append(proof)
    audit.check_control(groups)
    stats = audit.totals(groups)
    require(stats["matched"] and stats["picks"], "no_checked_selection")
    return dict(build=pool["build"], seed=seed, scope="isolated_play_and_reply", eligible=False,
                live_verified=False, execution_verified=False, label_verified=False, repeats=2,
                source=dict(driver_sha256=token, isolated_sha256=digest(evidence), cases_sha256=digest(cases),
                            input_sha256=digest([ir, entries]), catalog_sha256=pool["catalog_sha256"],
                            definitions=len(entries), dependencies=len(needed), profiles=len(profiles),
                            recompiled=len(ir)), groups=groups, summary=stats)


def inspect_report(report, manifest=inventory.STEAM, home=alignment.HOME):
    """Re-read the report's local sources. Never change the report or the inputs."""
    from .. import analysis, diagnostics, pipeline, static_evidence
    keys = [r["id"] for r in report["cards"] if r.get("official_id")]
    require(len(set(keys)) == len(keys) and report["build"] == inventory._build(inventory._paths(manifest)[0]),
            "incompatible_local_report")
    rows = _indexed(c for c in report["cards"] if c.get("official_id"))
    items = {k: dict(v, steam_build=report["build"]) for k, v in rows.items()}
    groups = {k: v["choice_sources"] for k, v in rows.items() if "choice_sources" in v}
    tags = {k: v["tag_fields"] for k, v in rows.items() if "tag_fields" in v}
    evidence = dict(report["choice_sources"], groups=groups, tag_fields=tags)
    index, _ = alignment.load_index(home)
    seed = report["seed"]
    helpers = pipeline.helper_status(manifest)
    reference = static_evidence.load_reference(home)
    payload = dict(static_sha256=digest(report["pool"]))
    pool, current = diagnostics.roster_for_task(payload, items, report["catalog"], manifest, home, reference)
    for row in current:
        # The initial selector report predates two diagnostic exile fields.
        # Neither enters the pool or the staged Profile. Pin every stored
        # field and allow only those newly observed, unused keys.
        live, old = row["static"], rows[row["id"]]["static"]
        require(old.keys() <= live.keys() and live.keys() - old.keys() <= {"exile_code", "exile_faction"}
                and plans.same(old, {k: live[k] for k in old}), "stale_static_row")
    def load(key):
        return analysis.recompile(items[key], manifest, index, rows[key]["program_sha256"], helpers=helpers)
    programs = {key: load(key) for key in groups}
    for k in required(pool, programs, evidence=evidence, home=home, seed=seed):
        if k not in programs and rows[k].get("compiled"):
            programs[k] = load(k)
    return run(pool, programs, rows=rows, evidence=evidence, home=home, seed=seed)
