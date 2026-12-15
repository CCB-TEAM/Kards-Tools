"""Independent yellow candidates for typed events and fixed choice callbacks."""
from collections import Counter
from pathlib import Path

from .. import (alignment, asset_registry, helper_evidence, inventory, kernel_bridge,
                novel_candidates as novel, result_slots, symbol_evidence)
from ..bytecode import require
from . import literals, recovery, trials, validation


def _summary(cards, attempted, rejected):
    entries = [v for c in cards.values() for v in c["entries"].values()]
    observations = [e["trial"] for e in entries]
    direct = [r for r in observations if r["status"] == "observed"]
    return dict(input_cards=attempted, cards=len(cards), entries=len(entries),
                families=dict(Counter(validation.family(x) for x in entries)),
                trial_status=dict(Counter(t["status"] for t in observations)),
                observed_entries=len(direct), choice_paths=sum(len(t.get("paths", [])) for t in direct),
                spawned=sum(len(t.get("objects", [])) for t in direct),
                movement_draws=sum(t["scope"] == "moved_and_drew" for t in direct),
                static_only=sorted({k for t in direct for k in t["static_only"]}),
                uninitialized_inputs=sum(len(x.get("uninitialized_temporaries", [])) for x in entries),
                skipped_methods=dict(rejected))


def inspect_extensions(manifest=inventory.STEAM, home=alignment.HOME, *, inventory_result=None,
                       seed=1, include_programs=False, run_trials=True):
    """Rebuild and optionally try the new paths. Programs are for private in-memory use only."""
    require(type(seed) is int and 0 <= seed < 2**64, "invalid_seed")
    home = Path(home).resolve()
    data = inventory_result if inventory_result is not None else inventory.scan(manifest)
    if "registry" not in data:
        data = asset_registry.augment(data, manifest)
    version = asset_registry._source(manifest)[2]
    require(all(data["registry"]["source"].get(k) == v for k, v in version.items()), "client_changed")
    index = {i["id"]: i for i in data["cards"] if i["status"] == "matched"}
    refs, checksum = alignment.load_index(home)
    helpers = helper_evidence.inspect_helpers(manifest)
    proof = result_slots.inspect(manifest)["methods"]
    library = symbol_evidence._library(helper_evidence._read(manifest))
    samples, fresh, changed = novel._load(data, manifest, refs, helpers)
    require(not samples.keys() & (fresh.keys() | changed.keys()), "training_leak")
    names, blocked = literals.catalog({k: row.export for k, row in samples.items()} | fresh | changed, index, manifest)
    ranking = literals.compare(names, samples)
    held = validation.validate(samples, library, proof, names)
    evidence = recovery.learn(samples, library, proof)
    source = dict(data["source"], reference_sha256=checksum, helper_sha256=helper_evidence.DIGEST)
    if run_trials:
        source["kernel"] = trials.info(home)
    result = dict(source=source, validation=held, rank_diagnostics=dict(ranking, rejected=blocked),
                  lookup_evidence=dict(cards=evidence.lookup_cards, calls=evidence.lookup_count),
                  declarations={k: v["slots"] for k, v in evidence.verified.items()},
                  seed=seed, grade="yellow", execution_verified=False, bindings_reusable=False, active_cards=0)
    for label, prefix, group in (("cards", "", fresh), ("changed_cards", "changed_", changed)):
        cards, rejected = {}, Counter()
        for key, export in group.items():
            eligible = list(validation.candidates(evidence, export, names.get(key)))
            counts = Counter(e["name"] for _, issue, e, _ in eligible if not issue)
            entries = {}
            for _, issue, entry, program in eligible:
                if issue:
                    rejected[issue] += 1
                    continue
                family = validation.family(entry)
                match = held["groups"].get(family, {})
                if match.get("selected", 0) < 2 or match.get("wrong") or counts[entry["name"]] != 1:
                    rejected["insufficient_holdout_or_duplicate"] += 1
                    continue
                if entry["external_inputs"]:
                    rejected["unverified_input"] += 1
                    continue
                entry.update(holdouts=match["selected"], trial=dict(status="not_run"))
                if entry["name"] == recovery.SELECTOR:
                    try:
                        caller, program = validation.attach_selector(export, evidence, program)
                    except ValueError as exc:
                        entry["trial"] = dict(status="caller_blocked", issue=str(exc))
                    else:
                        entry["caller_sha256"] = caller["projected_sha256"]
                entry["program_sha256"] = novel._digest(program)
                if run_trials and entry["trial"]["status"] == "not_run":
                    try:
                        entry["trial"] = trials.observe(key, entry, program, index, samples,
                                                         home, seed, source["kernel"], manifest)
                    except (ValueError, TypeError, KeyError, IndexError, RuntimeError, OSError) as exc:
                        entry["trial"] = dict(status="unconfirmed", issue=str(exc)[:240])
                if include_programs:
                    entry["program"] = program
                entries[entry["name"]] = entry
            if entries:
                cards[key] = dict(sha256=export.item["sha256"], entries=entries, whole_card=False)
        result[label] = cards
        result[prefix + "summary"] = _summary(cards, len(group), rejected)
    require(asset_registry._source(manifest)[2] == version
            and kernel_bridge._sha(home / "BotData/card-ir.json") == checksum, "source_changed")
    if run_trials:
        require(source["kernel"] == trials.info(home), "kernel_changed")
    return result
