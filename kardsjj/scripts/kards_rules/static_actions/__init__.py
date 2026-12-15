"""Current declarations plus isolated KLink actions. No rule or grade is changed."""
from collections.abc import Mapping

from .. import alignment, inventory, pool
from ..bytecode import require
from ..choice_sources import tags as tag_slots
from ..static_children import profiles as children
from ..storage import digest
from . import _driver, audit, scenes


def _prior(row):
    # Optional report annotations. They do not influence trial generation,
    # expected results, or which subjects are allowed.
    innate = (row.get("innate") or {}).get("trial") or {}
    return dict(deployment=(row.get("deployment") or {}).get("ok") is True,
                actions=(row.get("unit_actions") or {}).get("ok") is True,
                innate=bool(innate), innate_basic=innate.get("basic_verified") is True,
                creation=bool((row.get("child_checks") or {}).get("available")))


def _subjects(rows, index, tags, manifest):
    by_id = {item["id"]: item for item in rows if item.get("official_id")}
    # This build and official catalog have a reviewed 156-row denominator.
    # Do not silently lose a row whose "no local functions" flag is stale.
    targets = {key for key, row in by_id.items()
               if row["static"].get("has_local_functions") is False}
    require(index["candidates"].keys() == targets and len(targets) == 156, "unexpected_static_membership")
    groups = {}
    for key, candidate in index["candidates"].items():
        row = by_id[key]
        value = scenes.classify(row, candidate, legacy_tags=tags.get(key, ()))
        # Slot numbers are local to one export. A matching count never names
        # the label and equal numbers on two cards cannot be joined.
        fields = (tag_slots.read_slots(dict(row, steam_build=index["build"]), manifest)
                  if "tag" in candidate["opaque"] or key in tags else [])
        value.update(local_tag_slots=fields, same_tag_count=len(fields) == len(value["legacy_tags"]),
                     label_verified=False)
        value.update(prior=_prior(row), paths=[], **audit.NO_RULE)
        groups[key] = value
    return groups


def observe(cards, catalog, *, manifest=inventory.STEAM, home=alignment.HOME, seed=27198077):
    """Read the local sources and run paired offline actions with the original engine.

    cards is the complete official or full client analysis list. The observed
    traces describe the specified states only. They do not supply executable IR.
    """
    home, manifest = pool._local(home), pool._local(manifest)
    rows = list(cards.values() if isinstance(cards, Mapping) else cards)
    index = children.audit(rows, catalog, manifest=manifest, home=home)
    tags = children._tags(home)
    groups = _subjects(rows, index, tags, manifest)
    profiles, opponents, tests = scenes.plan(groups, seed)
    signature = _driver.signature(home)
    source = {k: v for k, v in index.items() if k not in ("candidates", "eligible", "effect_verified")}
    source.update(driver_sha256=signature, cases_sha256=digest(tests), profiles_sha256=digest(profiles),
                  verified_opponents=opponents, hq="static_hq_fixture", programs=0)
    paths = []
    for expected, raw in zip(tests, _driver.invoke(home, profiles, tests), strict=True):
        trial, first, second = raw
        require(digest(trial) == digest(expected), "out_of_order_trial")
        proof = audit.path(expected, profiles, first, second)
        paths.append(proof)
        groups[expected["id"]]["paths"].append(proof)
    audit.pair(tests, paths)
    require(signature == _driver.signature(home) and source["profiles_sha256"] == digest(profiles)
            and source["cases_sha256"] == digest(tests)
            and digest(index) == digest(children.audit(rows, catalog, manifest=manifest, home=home)),
            "static_action_sources_changed")
    source.update(traces_sha256=digest([p["trace_sha256"] for p in paths]))
    for value in groups.values():
        trials = value["paths"]
        value["locally_matched"] = bool(trials) and all(p["matched"] and p["mirrored"] for p in trials)
        value["outcome_changes"] = sorted({p["omit"] for p in trials
                                          if p.get("comparison", {}).get("delta") == "outcome"})
    result = dict(build=index["build"], seed=seed, scope="isolated_deployment_and_combat",
                  repeats=2, source=source, groups=groups, summary=audit.totals(groups),
                  inheritance_verified=False, label_verified=False, **audit.NO_RULE)
    result["report_sha256"] = digest(result)
    return result


def inspect_report(report, manifest=inventory.STEAM, home=alignment.HOME):
    """Convenience adapter for an existing report. No writes or cache changes."""
    return observe(report["cards"], report["catalog"], manifest=manifest, home=home, seed=report["seed"])
