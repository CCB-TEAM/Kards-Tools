"""Isolated changes to veteran status, resource limits, attack and defense."""
from collections import Counter

from .. import alignment, analysis, inventory, pool
from ..bytecode import require
from ..reveal_contexts import _group, summary as _summary
from ..storage import digest, fingerprint
from ..veteran_contexts import _restores
from . import _driver, declarations, evidence

MODES = ("native", "native")
VARIANTS = ("spawn0", "spawn1", "spawn0")


def context_info(home=alignment.HOME):
    return dict(driver_sha256=_driver.signature(pool._local(home)),
                modes=list(MODES), perturbation_order=list(VARIANTS))


def summary(result):
    overview = _summary(result)
    successes = [s for g in result["groups"].values() for s in g["samples"] if s["accepted"]]
    overview.update(covered_by_event=dict(Counter(event for g in result["groups"].values()
                                                  for event in g["accepted_events"])),
                    procedures=sum(len(g["accepted_events"]) for g in result["groups"].values()),
                    multiple_events=sum(len(s["settlement"]["events"]) > 1 for s in successes),
                    overflow_only=sum(s.get("overflow_only", False) for g in result["groups"].values()
                                      for s in g["samples"]),
                    random_draws=sum(bool(s["settlement"]["random"]) for s in successes),
                    reversed=sum(s['scene']['prior_blitz'] for s in successes),
                    legacy_stat_changes=sum(bool(g['source'].get("refreshed")) for g in result["groups"].values()
                                            if g["accepted"]))
    overview["boundaries"] = dict(Counter(s["settlement"]["result"] for g in result["groups"].values()
                                          for s in g["samples"] if s["settlement"].get("result")
                                          not in ("effect", "neutral", None)))
    return overview


def _execute(home, seed, prepared):
    scenes = list(declarations.scenes(prepared))
    core = prepared["programs"]
    identity = _driver.signature(home)
    records, restored = [], None

    def run(mode, requests):
        nonlocal restored
        batch, version = _driver.invoke(home, seed, core, prepared["definitions"], requests, mode=mode)
        require(version == identity and batch["mode"] == mode
                and len(batch["cases"]) == len(requests), "incomplete_progress_run")
        repairs = _restores([batch], core)
        require(restored is None or restored == repairs, "changed_dispatch_returns")
        restored = repairs
        return batch["cases"]

    def arms(cases, i):
        return [r[2*i] for r in cases], [r[2*i+1] for r in cases]

    for offset in range(0, len(scenes), 36):
        block = scenes[offset:offset+36]
        controls = [arm for scene in block for arm in (scene, dict(scene, muted=True))]
        native = [run(mode, controls) for mode in MODES]
        variants = [run(mode, block) for mode in VARIANTS]
        for i, scene in enumerate(block):
            scalar = [r[i] for r in variants]
            records.append(evidence.assess(prepared, scene, *arms(native, i), scalar, seed))
        del native, variants
    return records, identity, restored or {}


def observe(cards, catalog, helpers, *, seed, manifest=inventory.STEAM, home=alignment.HOME, targets=None):
    """Accept raw current report cards. Never alter their grades, programs or history."""
    manifest, home = pool._local(manifest), pool._local(home)
    cards = list(cards.values()) if isinstance(cards, dict) else list(cards)
    prepared = declarations.prepare(cards, catalog, helpers, manifest, home, targets, seed)
    records, identity, restored = _execute(home, seed, prepared)
    rows = {row["id"]: row for row in cards}
    groups = {n: _group(n, rows.get(n, {}), prepared)
              for n in sorted(prepared["tested"].keys() | prepared["failed"].keys())}
    for sample in records:
        groups[sample["scene"]["name"]]["samples"].append(sample)
    for name, group in groups.items():
        evidence.pair(group)
        group["program_sha256"] = group["source"].get("sha256")
        if group["accepted"]:
            require(group["program_sha256"] == rows[name]["program_sha256"], "progress_program_changed")
            for s in group["samples"]:
                if s["accepted"]:
                    evidence.validate(s, rows[name])
        group["unavailable_events"] = prepared["gaps"].get(name, {})
        group["limitations"] = [k for k in group["limitations"] if k != "immediate_creation_only"]
        if any(s.get("overflow_only") for s in group["samples"]):
            group["limitations"].append("overflow_excluded_from_positive_evidence")
        limits = group["limitations"]
        if group["source"].get("refreshed"):
            limits.append("current_client_and_catalog_override_old_stats")
        if any(s["scene"]["wounded"] for s in group["samples"]):
            limits.append("prepared_damage")
        if any(s["scene"]["event"] == declarations.SLOT for s in group["samples"]):
            limits.append("unchanged_slot_excluded")
        if any(s["settlement"].get("result") == "suppressed_self" for s in group["samples"]):
            limits.append("suppressed_self_effect_excluded")
        if any(s["experiment"].get("different_child_entry") for s in group["samples"]):
            limits.append("different_child_entry_excluded")
        limits.append("direct_api_stimulus_not_paid_play")
    for name, profile in prepared["profiles"].items():
        item = dict(rows[name], steam_build=prepared["source"]["steam_build"])
        require(fingerprint(analysis.read_record(item, manifest)) == profile["sha256"], "card_input_changed")
    require(declarations.check_source(home, manifest, helpers) == prepared["source"]
            and _driver.signature(home) == identity, "progress_inputs_changed")
    result = dict(build=prepared["source"]["steam_build"], seed=seed, groups=groups,
                  driver_sha256=identity, catalog_sha256=prepared["catalog_sha256"],
                  programs_sha256=digest(prepared["programs"]), definitions_sha256=digest(prepared["definitions"]),
                  source=prepared["source"], veteran_pair_sha256=prepared["pair_sha256"],
                  restored_returns=restored, witnesses=prepared["witnesses"],
                  available=prepared["available"], historical_only=prepared["history"],
                  unavailable=prepared["failed"], mode_order=list(MODES),
                  perturbation_order=list(VARIANTS), entry_gaps=prepared["gaps"],
                  registration_inferred=True, live_verified=False, eligible=False,
                  effect_verified=False, output_verified=False)
    result["summary"] = summary(result)
    return result
