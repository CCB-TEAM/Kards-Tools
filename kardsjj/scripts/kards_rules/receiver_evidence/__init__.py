"""Read-only evidence on which operand is consumed by each tested function."""

from collections import Counter, defaultdict
import json

from .. import alignment, analysis, bytecode, helper_evidence, inventory, kernel_bridge as bridge, linker
from ..bytecode import require
from ..storage import fingerprint
from . import audit, sites


REFERENCE_SHA = "95b223d680cfd073d752e70ba12dc3edf931a0b7c4b7ba986bbdb73b6c060bbb"


def _official(cards):
    rows = {}
    for row in cards.values() if isinstance(cards, dict) else cards:
        if row.get("category") not in ("active", "reserved", "spawnable"):
            continue
        name = row["id"]
        require(name not in rows, "duplicate_official_identity")
        if isinstance(cards, dict):
            require(cards.get(name) is row, "wrong_card_key")
        rows[name] = row
    return rows


def _structural_only(row, manifest):
    """An uncompiled structural control candidate has no aligned KLink names."""
    data = analysis.read_record(row, manifest)
    require(fingerprint(data) == row["sha256"], "record_changed")
    fns = bytecode.decode(data)
    program = linker.link_transfer(fns)
    inferred = program.symbols
    lookup = fns[program.guard].steps[0][1]
    result = []
    for ix, fn in fns.items():
        for pc, call in bytecode.calls(fn):
            query = inferred.name(call)
            if query not in sites.SIGNATURES:
                continue
            if query == sites.OPPOSITE:
                require(fn.steps[pc] is call and call[1] == 0x1C and len(call[3]) == 1,
                        "ambiguous_structural_call")
                role = "implicit"
            else:
                require(query == "GetSupportLineLocationBySide" and fn.steps[pc] == ("on", lookup, call)
                        and call[1] == 0x45 and len(call[3]) == 2, "ambiguous_structural_call")
                role = "same_as_target_lookup"
            require(call[3][-1][0] == "var" and fn.types.get(call[3][-1][1]) == "byte",
                    "ambiguous_structural_type")
            result.append(dict(segment=ix, pc=pc, receiver=role, method=query))
    require(result, "no_structural_match")
    return dict(status="structural_only", tested=False, sites=result)


def _stats(entries, rows):
    names = {s["id"] for s in entries}
    places = Counter(s["receiver"] for s in entries if "receiver" in s)
    warnings = defaultdict(set)
    for site in entries:
        for warning in site.get("warnings", ()):
            warnings[warning].add(site["id"])
    return dict(sites=len(entries), cards=len(names), grades=dict(Counter(rows[n].get("grade", "unknown") for n in names)),
                receiver=dict(places), argument=dict(Counter(s["argument"] for s in entries if s.get("argument"))),
                origin=dict(Counter(s["origin"] for s in entries if s.get("origin"))),
                status=dict(Counter(s["status"] for s in entries)),
                warnings={label: dict(cards=len(ids), yellow=sum(rows[n].get("grade") == "yellow" for n in ids))
                          for label, ids in warnings.items()})


def _aggregate(entries, rows, probes, details):
    methods, cards, isolate = defaultdict(list), defaultdict(set), defaultdict(list)
    for site in entries:
        name, method = site["id"], site["method"]
        methods[method].append(site)
        cards[name].add(method)
        receipt = probes.get(site.get("shape"), {})
        site["status"] = receipt.get("status", "blocked")
        if "reason" in receipt:
            site["reason"] = receipt["reason"]
        if receipt.get("warnings"):
            site["warnings"] = sorted(receipt["warnings"])
        if site["status"] == "offline_pair":
            continue
        for entry, pc in site["events"].items():
            isolate[name].append(dict(**{k: v for k, v in site.items() if k != "events"},
                                      entry=entry, entry_pc=pc, program_sha256=rows[name]["program_sha256"],
                                      conflicts=receipt.get("conflicts", [])))
    stats = _stats(entries, rows)
    stats.update(shapes=len(probes), shape_status=dict(Counter(p["status"] for p in probes.values())),
                 synthetic_cases=sum(r.get("cases", 0) for r in probes.values()),
                 isolated_cards=len(isolate), isolated_yellow=sum(rows[n].get("grade") == "yellow" for n in isolate),
                 whole_cards_verified=0)
    return dict(summary=stats, by_method={q: _stats(methods[q], rows) for q in sorted(methods)},
                cards={n: sorted(v) for n, v in cards.items()}, isolate=dict(isolate),
                **(dict(sites=entries, receipts=probes) if details else {}))


def run(cards, *, helpers, manifest=inventory.STEAM, home=alignment.HOME, seed=1, index=None, details=False):
    """Run against report cards and their own helper contracts.

    The query label is an inference. offline_pair means the isolated shape
    matched the measured host contract. It does not establish reachability,
    initialized variables, an actual target, or any card's complete behavior.
    """
    rows = _official(cards)
    home = bridge._home(home)
    bridge._explicit_names(list(rows), seed)
    body, meta = helper_evidence.reviewed_export(manifest)
    build = meta["steam_build"]
    require(helpers["source"] == meta, "helper_identity_changed")
    definitions = sites.library_evidence(body)
    lock = home / "BotData/upstream.lock.json"
    require(json.loads(lock.read_bytes())["data"]["card-ir.json"] == REFERENCE_SHA, "reference_not_pinned")
    pinned, old_hash = alignment.load_index(home)
    require(old_hash == REFERENCE_SHA and (index is None or pinned == index), "reference_changed")
    signature = audit._driver.signature(home)
    entries, shapes, failed, structural = [], {}, {}, {}
    compiled = 0
    for name, row in sorted(rows.items()):
        if row.get("official_status") != "matched" or row.get("status") != "matched":
            continue
        item = dict(row, steam_build=build)
        try:
            require(row.get("steam_build", build) == build, "build_changed")
            if not row.get("compiled"):
                if row.get("parsed") and sites.OPPOSITE in row.get("dependencies", ()):
                    structural[name] = _structural_only(item, manifest)
                continue
            compiled += 1
            checked = list(sites.inspect(item, manifest, pinned, helpers))
            for site, block in checked:
                if block:
                    shapes.setdefault(site["shape"], (site, block))
                entries.append(site)
        except (ValueError, TypeError, IndexError, KeyError, AttributeError) as exc:
            failed[name] = str(exc) if isinstance(exc, ValueError) else "unverified_source"
    probes, checked_hash = audit.run(shapes, home, seed)
    require((not probes or checked_hash == signature) and audit._driver.signature(home) == signature
            and bridge._sha(home / "BotData/card-ir.json") == old_hash
            and helper_evidence.reviewed_export(manifest)[1] == meta, "receiver_inputs_changed")
    out = _aggregate(entries, rows, probes, details)
    out["summary"].update(official=len(rows), compiled=compiled, structural_only=len(structural), failed=len(failed))
    return dict(**out, build=build, seed=seed, helpers=definitions, reference_sha256=old_hash,
                probe_sha256=signature, structural=structural, failed=failed,
                scope="call_shape_only", repeat_runs=2, label_inferred=True,
                live_verified=False, effect_verified=False)


def sites_for(report, row, entry=None):
    """Only exact affected functions. A graph statement can have multiple roots."""
    name = row if isinstance(row, str) else row["id"]
    return [s for s in report["isolate"].get(name, ())
            if entry is None or entry in (s["entry"], s["entry_pc"])]


def _trace_site(name, site, trial, entry):
    method, pc = site["method"], site["pc"]
    label = entry if entry is not None else trial.get("event")
    guard = site["entry"] == "CanPlayFromHand"
    if label is not None and label not in (site["entry"], site["entry_pc"]):
        if not (guard and label == "OnPlayedFromHand"):
            return "outside"
    if not guard and trial.get("entry") is not None and trial["entry"] != site["entry_pc"]:
        return "outside" if label is None else "unknown"
    steps = trial.get("steps")
    calls = trial.get("guardCalls" if guard else "calls")
    outputs = trial.get("outputs") or ()
    matching = [o for o in outputs if isinstance(o, dict) and o.get("index") == pc and o.get("fn") == method]
    invoked = any(c == method or c.startswith(method + "(" + name + "#") for c in calls or () if isinstance(c, str))
    at_step = isinstance(steps, list) and pc in steps
    if guard:
        if invoked and matching:
            return "hit"
        if not invoked and not matching and isinstance(calls, list) and trial.get("truncated") is False:
            return "skipped"
    elif at_step and (matching or invoked):
        return "hit"
    elif (isinstance(steps, list) and not at_step and not matching and trial.get("truncated") is False
          and (site["entry_pc"] in steps or trial.get("entryReached") is False)):
        return "skipped"
    return "unknown"


def path_status(report, row, trial, entry=None):
    """Return hit, skipped, outside or unknown. Only count actual observed hits.

    Never match by card, by a function name alone, or by a coincident logical
    address from a different routine. A compact receipt may lack a usable trace.
    """
    name = row if isinstance(row, str) else row["id"]
    if name in report.get("failed", {}) or trial.get("name", name) != name:
        return "unknown"
    affected = sites_for(report, name)
    if not affected:
        return "outside"
    if isinstance(row, dict) and any(row.get("program_sha256") != s["program_sha256"] for s in affected):
        return "unknown"
    checks = {_trace_site(name, s, trial, entry) for s in affected}
    return next(label for label in ("hit", "unknown", "skipped", "outside") if label in checks)


def touches(report, row, trial, entry=None):
    return path_status(report, row, trial, entry) == "hit"
