"""Shared parent declarations and negative controls for missing card diagnostics."""
from collections.abc import Mapping

from .. import alignment, inventory, kernel_bridge, pool, static_actions
from ..bytecode import require
from ..static_actions.audit import NO_RULE
from ..static_children import profiles as children
from ..storage import digest
from . import _driver, bindings, contrasts, controls, lineage


def _sources(home, manifest, rows, catalog):
    index = children.audit(rows, catalog, manifest=manifest, home=home)
    groups = static_actions._subjects(rows, index, children._tags(home), manifest)
    classes, registry = lineage.inspect(rows, catalog, manifest, index, home)
    pairs, lookups, shared = bindings.inspect(rows, catalog, manifest, home, groups)
    by_id = {row["id"]: row for row in rows if row.get("official_id")}
    for key, group in groups.items():
        metadata = classes[key]
        raw = by_id[key]["static"]
        callbacks = dict(trigger_indices=raw["trigger_indices"],
                         suppression_trigger_indices=raw["suppression_trigger_indices"],
                         deployment=raw["has_deployment"], destruction=raw["has_destruction"])
        group.update(declaration=metadata, lookup=lookups[key], callbacks=callbacks,
                     local_custom_slots=raw["custom_name_indices"],
                     tier=lineage.tier(group, metadata, pairs.get(key)),
                     inherited_program_verified=False, native_implementation_verified=False)
    source = {k: v for k, v in index.items() if k not in ("candidates", "eligible", "effect_verified")}
    source.update(classes=registry, fallback=shared, dispatch_sha256=_driver.signature(home),
                  candidates_sha256=digest(groups))
    return groups, pairs, index, source


def _matrix(home, groups, pairs, profiles, tests):
    # Hold compact per-trial receipts, never the full matrix of raw states.
    records = {}
    inputs = {}
    for t in tests:
        key = t["id"], t["test"], t["owner"]
        require(key not in inputs, "duplicate_observation")
        inputs[key] = t
        records[key] = {}
    for mode in controls.MODES:
        cases = [t for t in tests if mode in controls.modes(t, pairs)]
        runs = _driver.trials(home, mode, profiles, cases, pairs)
        for expected, (trial, first, second) in zip(cases, runs, strict=True):
            require(digest(trial) == digest(expected), "wrong_control_order")
            result = controls.observe(mode, trial, profiles, pairs, first, second)
            records[trial["id"], trial["test"], trial["owner"]][mode] = result
    for key, t in inputs.items():
        name, test, side = key
        reverse = name, test, 3-side
        require(reverse in inputs and digest(dict(t, owner=3-side)) == digest(inputs[reverse]),
                "different_mirror_setup")
        proof = controls.compare(t, pairs, records[key], records[reverse])
        groups[name]["paths"].append(proof)
    for item in groups.values():
        paths = item["paths"]
        item["locally_matched"] = bool(paths) and all(r["matched"] for r in paths)
        item["minimal_inputs_matched"] = item["locally_matched"] and item["tier"] in ("basic", "reservation_only")


def observe(cards, catalog, *, manifest=inventory.STEAM, home=alignment.HOME, seed=27198077):
    """Run local declaration, lookup and physical-action checks, without promotions.

    The only executed programs here are isolated synthetic controls. Real,
    freshly recompiled programs go through a separate, lookup-only process.
    """
    home, manifest = pool._local(home), pool._local(manifest)
    rows = list(cards.values() if isinstance(cards, Mapping) else cards)
    groups, pairs, index, source = _sources(home, manifest, rows, catalog)
    profiles, opponents, tests = controls.plan(groups, seed)
    source.update(opponents=opponents, profiles_sha256=digest(profiles), cases_sha256=digest(tests),
                  libraries_sha256={k: digest(controls.library(k, profiles, pairs)) for k in controls.MODES})
    _matrix(home, groups, pairs, profiles, tests)
    source["legacy_comparison"] = contrasts.inspect(home, manifest, rows, groups, pairs,
                                                     profiles, tests, opponents, seed)
    require(source["dispatch_sha256"] == _driver.signature(home) and source["profiles_sha256"] == digest(profiles)
            and source["cases_sha256"] == digest(tests)
            and source["fallback"]["reference_sha256"] == kernel_bridge._sha(home / "BotData/card-ir.json")
            and digest(index) == digest(children.audit(rows, catalog, manifest=manifest, home=home)),
            "lookup_sources_changed")
    summary = controls.totals(groups)
    summary.update(empty_with_members=source["classes"]["empty_with_members"],
                   lookup_cases=2*len(groups), legacy_cases=source["legacy_comparison"]["cases"],
                   custom_trials=source["legacy_comparison"]["custom_trials"],
                   legacy_same=source["legacy_comparison"]["same_basic_actions"],
                   legacy_different=source["legacy_comparison"]["different_units"],
                   custom_sensitive=source["legacy_comparison"]["changed_dimensions"],
                   compiled_bases=source["fallback"]["compiled_bases"],
                   exposed_hands=source["fallback"]["exposed_hands"])
    result = dict(build=index["build"], seed=seed, source=source, groups=groups, summary=summary,
                  scope="native_parent_and_missing_program_controls", repeats=2,
                  inheritance_verified=False, native_implementation_verified=False, **NO_RULE)
    result["report_sha256"] = digest(result)
    return result


def inspect_report(report, manifest=inventory.STEAM, home=alignment.HOME):
    return observe(report["cards"], report["catalog"], manifest=manifest, home=home, seed=report["seed"])
