"""Offline, event-specific evidence for local countermeasure, destruction and deployment observers."""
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
    counters = [s for s in successes if s["scene"]["counter"]]
    overview.update(direct_plays=sum(s["active"]["fn"] == "PlayCard" for s in successes),
                    destruction_trials=sum(s["active"]["fn"] == "Destroy" for s in successes),
                    counter_plays=len(counters), counter_play_cards=len({s["scene"]["name"] for s in counters}),
                    synthetic_counters=sum(s["active"]["fn"] == "GotchaTriggered" for s in successes),
                    repeated_effects=sum(s["settlement"]["extra"] > 0 for s in successes))
    return overview


def _execute(home, seed, prepared):
    scenes = list(declarations.scenes(prepared))
    core = prepared["programs"]
    identity = _driver.signature(home)

    def run(mode, requests):
        batch, version = _driver.invoke(home, seed, core,
                                        prepared["definitions"], requests, mode=mode)
        require(version == identity and batch["mode"] == mode
                and len(batch["cases"]) == len(requests), "incomplete_counter_run")
        return batch

    records, restored = [], None
    # Bound the peak size of simultaneous raw event snapshots.
    for offset in range(0, len(scenes), 48):
        block = scenes[offset:offset+48]
        controls = [arm for scene in block for arm in (scene, dict(scene, muted=True))]
        native = [run(mode, controls) for mode in MODES]
        variants = [run(mode, block) for mode in VARIANTS]
        repairs = _restores(native + variants, core)
        require(restored is None or restored == repairs, "changed_dispatch_returns")
        restored = repairs
        for i, scene in enumerate(block):
            active = [r["cases"][2*i] for r in native]
            muted = [r["cases"][2*i+1] for r in native]
            scalar = [r["cases"][i] for r in variants]
            records.append(evidence.assess(prepared, scene, active, muted, scalar, seed))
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
    for group in groups.values():
        evidence.pair(group)
        if group["source"].get("event") == declarations.COUNTER:
            natural = any(s["accepted"] and s["scene"]["counter"] for s in group["samples"])
            if natural:
                group["limitations"].append("counter_turn_boundary_fixture")
            else:
                group["limitations"].extend(["armed_fixture_dispatch_only", "counter_activation_unverified"])
        if group["source"].get("tag"):
            group["limitations"].append("synthetic_tag_in_fixture_only")
        if group["source"].get("hand_id_perturbed"):
            group["limitations"].append("unused_spawn_result_instance_or_id")
    for name, profile in prepared["profiles"].items():
        item = dict(rows[name], steam_build=prepared["source"]["steam_build"])
        require(fingerprint(analysis.read_record(item, manifest)) == profile["sha256"], "card_input_changed")
    require(declarations.check_source(home, manifest, helpers) == prepared["source"]
            and _driver.signature(home) == identity, "counter_inputs_changed")
    result = dict(build=prepared["source"]["steam_build"], seed=seed, groups=groups,
                  driver_sha256=identity, catalog_sha256=prepared["catalog_sha256"],
                  programs_sha256=digest(prepared["programs"]), definitions_sha256=digest(prepared["definitions"]),
                  source=prepared["source"], restored_returns=restored, witnesses=prepared["parents"],
                  available=prepared["available"], historical_only=prepared["history"],
                  unavailable=prepared["failed"], mode_order=list(MODES), perturbation_order=list(VARIANTS),
                  registration_inferred=True, live_verified=False, eligible=False,
                  effect_verified=False, output_verified=False)
    result["summary"] = summary(result)
    return result
