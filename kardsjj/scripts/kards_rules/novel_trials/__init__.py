"""In-memory checks of isolated candidate methods. Never enables or publishes a card."""
from collections import Counter
from pathlib import Path

from .. import (alignment, asset_registry, helper_evidence, inventory, kernel_bridge,
                novel_candidates as novel, symbol_evidence)
from ..bytecode import require
from . import contracts, probe, scenes


def _prepare(item, body, entry, library, seed, programs, cases):
    contract = contracts.check(item, body, entry, library)
    source = f"trial_source_{len(programs)}"
    card = entry["program"]["definition"]
    cost = card["kredits"]
    require(type(cost) is int and 0 <= cost <= 12, "fixture_cost")
    start = len(cases)
    batch = []
    for name, args in scenes.variants(entry["name"], cost):
        scenes.binding_values(entry["name"], args)
        short = name == "insufficient"
        batch.append(dict(index=start + len(batch), source=source, entry=entry["name"], inputs=entry["inputs"],
                          arguments=args, capture=contract[1], mirror=name == "mirror", insufficient=short,
                          cost=cost, kredits=cost - int(short), is_order=card["type"] == "order",
                          seed=seed, variant=name))
    programs[source] = entry["program"]
    cases.extend(batch)
    return contract, batch


def _assess(batch, observations, entry, contract):
    rows = {}
    for case in batch:
        raw = observations[case["index"]]
        base = dict(arguments=case["arguments"], entered=raw.get("programs_executed") == 1,
                    pcs=raw.get("pcs", []), events=raw.get("events", []), slots=raw.get("slots", {}),
                    cost=case["cost"], kredits=case["kredits"], warnings=raw.get("warnings", []))
        if case["insufficient"]:
            base.update(can_play=raw.get("can_play"), played=raw.get("played"), reason=raw.get("reason"))
        try:
            status, missing, nulls = scenes.assess(case, raw, entry, contract)
            base.update(status=status, missing=missing, unwritten_unused=nulls)
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            base.update(status="mismatch", reason=str(exc), observation=raw)
        rows[case["variant"]] = base
    outcomes = {r["status"] for r in rows.values()}
    status = ("mismatch" if "mismatch" in outcomes else
              "dependency_gap" if "dependency_gap" in outcomes else "projection_matched")
    return dict(status=status, cases=rows, inputs=entry["inputs"], external_inputs=entry["external_inputs"],
                operations_covered_by_holdout=entry["operations_covered_by_holdout"],
                matched_holdouts=entry["matched_holdouts"], projected_sha256=entry["projected_sha256"])


def _summary(cards):
    entries = [e for card in cards.values() for e in card["entries"].values()]
    cases = [row for e in entries for row in e.get("cases", {}).values()]
    return dict(cards=len(cards), entries=len(entries), cases=len(cases), entered=sum(r["entered"] for r in cases),
                entry_status=dict(Counter(e["status"] for e in entries)),
                case_status=dict(Counter(r["status"] for r in cases)),
                missing=dict(Counter(x for r in cases for x in r.get("missing", []))),
                unwritten_unused=dict(Counter(x for r in cases for x in r.get("unwritten_unused", []))))


def inspect_trials(manifest=inventory.STEAM, home=alignment.HOME, *, inventory_result=None, candidates=None, seed=1):
    """Probe entry arguments and observable changes. Optional candidates must include in-memory programs.

    Returned records contain only metadata and observations. No private program
    bodies leave the disposable directory. A successful direct invocation never
    implies that a legal way to invoke this entry has been established.
    """
    require(type(seed) is int and 0 <= seed < 2**64, "seed")
    home = Path(home).resolve()
    fingerprint = asset_registry._source(manifest)[2]
    data = inventory_result if inventory_result is not None else inventory.scan(manifest)
    if "registry" not in data:
        data = asset_registry.augment(data, manifest)
    if candidates is None:
        candidates = novel.inspect_candidates(manifest, home, inventory_result=data, include_programs=True)
    source = candidates["source"]
    require(all(data["registry"]["source"].get(k) == v for k, v in fingerprint.items())
            and all(source.get(k) == v for k, v in data["source"].items())
            and source["helper_sha256"] == helper_evidence.DIGEST
            and source["reference_sha256"] == kernel_bridge._sha(home / "BotData/card-ir.json"), "source_changed")
    require(candidates["active_cards"] == 0 and candidates["execution_verified"] is False, "activated_candidates")
    library = symbol_evidence._library(helper_evidence._read(manifest))
    index = {r["id"]: r for r in data["cards"]}
    programs, cases, queued = {}, [], []
    result = dict(cards={}, changed_cards={}, seed=seed, source=dict(source), scope="direct_entry",
                  execution_verified=False, whole_card=False, active_cards=0, grade="yellow")
    for group in ("cards", "changed_cards"):
        for key, card in candidates[group].items():
            if not card["entries"]:
                continue
            item = index[key]
            require(item["sha256"] == card["sha256"], "source_record_changed")
            reader = asset_registry if item.get("record_source") == "registry" else inventory
            body = reader.read_record(item, manifest)
            rows = {}
            result[group][key] = dict(sha256=item["sha256"], entries=rows, whole_card=False)
            for entry in card["entries"]:
                name = entry["name"]
                require("program" in entry, "include_programs_required")
                require(name not in rows, "duplicate_entry")
                try:
                    contract, batch = _prepare(item, body, entry, library, seed, programs, cases)
                except (ValueError, KeyError, TypeError, IndexError) as exc:
                    rows[name] = dict(status="blocked", reason=str(exc))
                else:
                    rows[name] = dict(status="queued")
                    queued.append((rows, entry, contract, batch))
    if cases:
        observations, info = probe.run(home, programs, cases)
        result["source"]["kernel"] = info
        for rows, entry, contract, batch in queued:
            rows[entry["name"]] = _assess(batch, observations, entry, contract)
    require(asset_registry._source(manifest)[2] == fingerprint, "client_changed")
    result["summary"] = _summary(result["cards"])
    result["changed_summary"] = _summary(result["changed_cards"])
    return result
