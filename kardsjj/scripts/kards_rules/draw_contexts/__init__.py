"""Offline, event-specific evidence for draw, hand creation and discard events."""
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
    overview.update(direct_plays=sum(s["active"]["fn"] == "PlayCard" for s in successes),
                    covered_by_event=dict(Counter(event for g in result["groups"].values()
                                                  for event in g["accepted_events"])),
                    procedures=sum(len(g["accepted_events"]) for g in result["groups"].values()),
                    paired_draw_and_spawn=sum({declarations.DRAW, declarations.SPAWN} <= set(g["accepted_events"])
                                              for g in result["groups"].values()),
                    legacy_exile=sum(s["experiment"]["experimental_exile"] for s in successes),
                    opaque_unread=sum(bool(s["scene"]["opaque"]) for s in successes),
                    explicit_flag=sum(bool(s["scene"]["flags"]) for s in successes))
    return overview


def _execute(home, seed, prepared):
    scopes = {False: [], True: []}
    for scene in declarations.scenes(prepared):
        desc = prepared["tested"][scene["name"]]["events"][scene["event"]]
        scopes[desc["exile"]].append(scene)
    core = prepared["programs"]
    identity = _driver.signature(home)
    records, restored = [], None

    def run(mode, requests):
        nonlocal restored
        batch, version = _driver.invoke(home, seed, core, prepared["definitions"], requests, mode=mode)
        require(version == identity and batch["mode"] == mode
                and len(batch["cases"]) == len(requests), "incomplete_draw_run")
        repairs = _restores([batch], core)
        require(restored is None or restored == repairs, "changed_dispatch_returns")
        restored = repairs
        return batch["cases"]

    def arms(cases, i):
        return [r[2*i] for r in cases], [r[2*i+1] for r in cases]

    for exile, scenes in scopes.items():
        for offset in range(0, len(scenes), 48):
            block = scenes[offset:offset+48]
            controls = [arm for scene in block for arm in (scene, dict(scene, muted=True))]
            native = [run(mode, controls) for mode in MODES]
            current = [run("current", controls) for _ in MODES] if exile else native
            variants = [run(mode, block) for mode in VARIANTS]
            for i, scene in enumerate(block):
                scalar = [r[i] for r in variants]
                records.append(evidence.assess(prepared, scene, *arms(current, i), scalar, seed,
                                               legacy=arms(native, i) if exile else None))
            del native, current, variants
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
        group["unavailable_events"] = prepared["gaps"].get(name, {})
        if group["source"].get("opaque"):
            group["limitations"].append("opaque_attribute_not_read_in_this_call")
        if group["source"].get("exile"):
            group["limitations"].append("exile_field_predicate_experimental")
        if group["source"].get("salvage"):
            group["limitations"].append("explicit_salvage_in_fixture")
        if group["source"].get("flags"):
            group["limitations"].append("flag_key_and_activation_unverified")
        if declarations.ATTEMPT in group["accepted_events"]:
            group["limitations"].append("discard_attempt_not_standard_play")
    for name, profile in prepared["profiles"].items():
        item = dict(rows[name], steam_build=prepared["source"]["steam_build"])
        require(fingerprint(analysis.read_record(item, manifest)) == profile["sha256"], "card_input_changed")
    require(declarations.check_source(home, manifest, helpers) == prepared["source"]
            and _driver.signature(home) == identity, "draw_inputs_changed")
    result = dict(build=prepared["source"]["steam_build"], seed=seed, groups=groups,
                  driver_sha256=identity, catalog_sha256=prepared["catalog_sha256"],
                  programs_sha256=digest(prepared["programs"]), definitions_sha256=digest(prepared["definitions"]),
                  source=prepared["source"], restored_returns=restored, witnesses=prepared["parents"],
                  available=prepared["available"], historical_only=prepared["history"],
                  unavailable=prepared["failed"], exile=prepared["exile"], mode_order=list(MODES),
                  perturbation_order=list(VARIANTS), entry_gaps=prepared["gaps"],
                  registration_inferred=True, live_verified=False, eligible=False,
                  effect_verified=False, output_verified=False)
    result["summary"] = summary(result)
    return result
