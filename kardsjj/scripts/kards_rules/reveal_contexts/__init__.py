"""Offline, event-specific evidence for reveal, intel and shuffle operations."""
from collections import Counter
from copy import deepcopy

from .. import alignment, analysis, inventory, pool
from ..bytecode import require
from ..experimental.probe import _bind_outputs
from ..storage import digest, fingerprint
from ..veteran_contexts import _restores
from . import _driver, declarations, evidence

MODES = ("native", "native")
VARIANTS = ("spawn0", "spawn1", "spawn0")


def context_info(home=alignment.HOME):
    return dict(driver_sha256=_driver.signature(pool._local(home)),
                modes=list(MODES), perturbation_order=list(VARIANTS))


def _group(name, row, prepared):
    base = {k: row[k] for k in ("trial", "histories", "contexts", "triggers", "scenes", "actions") if row.get(k)}
    desc = prepared["tested"].get(name, {})
    model = prepared["models"].get(name, {})
    limits = ["synthetic_fixture", "trigger_name_inferred", "no_later_turn", "not_live_verified"]
    if model.get("literals"):
        limits.append("empty_display_only")
    if desc.get("required"):
        limits.append("immediate_creation_only")
    if "GetRandomCard" in desc.get("scope", {}).get("functions", []):
        limits.append("matching_order_nonlethal_only")
    if desc.get("flags"):
        limits.append("explicit_flag_state")
    return dict(name=name, baseline=dict(grade=row.get("grade"), executable=row.get("executable"),
                sections=sorted(base), sha256=digest(base)), status=prepared["failed"].get(name, "sampled"),
                source=desc, subscriptions=model.get("tags", []), unused=model.get("proofs", []), limitations=limits,
                empty_literals=model.get("literals", []), samples=[], accepted=False, eligible=False,
                effect_verified=False, output_verified=False, live_verified=False, ok=False)


def summary(result):
    groups = result["groups"]
    rows = [s for g in groups.values() for s in g["samples"]]
    passed = [s for s in rows if s["accepted"]]
    return dict(tested=len(groups), cases=len(rows), observed=sum(s["transition_observed"] for s in rows),
                matched=sum(s["experiment"]["matched"] for s in rows), checked=sum(s["checked"] for s in rows),
                accepted=len(passed), mirrors=len(passed)//2, negative=sum(s["negative_verified"] for s in rows),
                counter_only=sum(s["counterOnly"] for s in passed), direct_plays=sum(
                    s["scene"]["parent"] is not None for s in passed),
                events=dict(Counter(s["target"]["event"] for s in passed)),
                effect_cards=sum(g["accepted"] for g in groups.values()),
                counter_only_cards=sum(g["counterOnly"] for g in groups.values()),
                covered_by_event=dict(Counter(g["source"]["event"] for g in groups.values() if g["accepted"])),
                issues=dict(Counter(issue for sample in rows for issue in sample["issues"])),
                unavailable=result["unavailable"], historical_only=len(result["historical_only"]),
                effect_verified=False, output_verified=False)


def _execute(home, seed, prepared):
    scenes = list(declarations.scenes(prepared))
    core = prepared["programs"]
    identity = _driver.signature(home)
    trial = deepcopy(core)
    for name, program in trial.items():
        _bind_outputs(program, "spawn0")
        for old, new in zip(core[name]["steps"], program["steps"], strict=True):
            if old != new:
                require(old["fn"] == declarations.SPAWN and old["outs"] == [] and
                        new == dict(old, outs=[dict(param=10, slot=old["args"][10]["var"])]),
                        "unexpected_output_binding")
        require(core[name].get("locals") == program.get("locals"), "local_program_mutated")

    def run(mode, requests):
        batch, version = _driver.invoke(home, seed, core if mode == "native" else trial,
                                        prepared["definitions"], requests, mode=mode)
        require(version == identity and batch["mode"] == mode
                and len(batch["cases"]) == len(requests), "incomplete_reveal_run")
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
        if group["counterOnly"]:
            group["limitations"].append("counter_written_followup_unknown")
    for name, profile in prepared["profiles"].items():
        item = dict(rows[name], steam_build=prepared["source"]["steam_build"])
        require(fingerprint(analysis.read_record(item, manifest)) == profile["sha256"], "card_input_changed")
    require(declarations.check_source(home, manifest, helpers) == prepared["source"]
            and _driver.signature(home) == identity, "reveal_inputs_changed")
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
