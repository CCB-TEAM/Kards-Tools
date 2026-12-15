"""Closed direct entries from separately held-out shared and native method hypotheses."""
from collections import Counter
from collections.abc import Mapping

from .. import alignment, bytecode, class_fields, helper_evidence, inventory, pool
from .. import native_signatures as native, shared_signatures as shared
from ..bytecode import require
from ..storage import digest
from . import _evidence, _paths, _probe, _projection


def _selection(available, targets):
    if targets is None:
        return available
    requested = [targets] if isinstance(targets, str) else list(targets)
    require(set(requested) <= available and len(set(requested)) == len(requested), "invalid_body_targets")
    return set(requested)


def input_summary(cards, catalog, shared_proof, native_proof, *, targets=None):
    source = shared_proof["inputs"]
    available = set(source["targets"])
    require(source == native_proof["inputs"] == shared.input_summary(cards, catalog, targets=source["targets"]),
            "different_signature_populations")
    for proof, scope in ((shared_proof, "external_shared_only"), (native_proof, "native_imports_only")):
        require(proof["proof_sha256"] == digest({k: v for k, v in proof.items() if k != "proof_sha256"})
                and proof["groups"].keys() == available and proof["binding_scope"] == scope
                and proof["eligible"] is proof["default_enabled"] is proof["execution_verified"] is False
                and proof["validation"]["grouping"] == "one_complete_card"
                and not available.intersection(proof["validation"]["cards"]), "invalid_signature_proof")
    for tag in ("registry_sha256", "manifest_sha256", "targets_sha256", "catalog_sha256", "steam_build"):
        require(shared_proof["source"][tag] == native_proof["source"][tag], "signature_build_mismatch")
    return dict(targets=sorted(_selection(available, targets)), source_sha256=digest(source),
                shared_sha256=shared_proof["proof_sha256"], native_sha256=native_proof["proof_sha256"])


def _one(item, manifest, evidence, shared_proof, native_proof):
    body = inventory.read_record(item, manifest)
    _, _, routines = shared._consumer(body, item, item["steam_build"])
    fields = class_fields.inspect_record(body, routines)
    default = _evidence.numeric_default(body, item, fields)
    # A cheap prefilter may only reject. Every surviving candidate goes back through
    # both signature modules and the original bytes before any binding is consumed.
    allowed, hints = set(), None
    for proof in (shared_proof, native_proof):
        group = proof["groups"][item["id"]]
        require(group["sha256"] == item["sha256"] and group["methods_sha256"] == digest(group["methods"]),
                "signature_body_record_changed")
        allowed.update((v.get("opcode", 0x45), int(slot)) for slot, v in group["methods"].items()
                       if v["compiler_candidate"])
    entries, rejected = {}, []
    for method in fields["methods"]:
        try:
            require(class_fields._suggest(method, fields, evidence.methods)["name"], "ambiguous_entry")
            fn = routines[method.get("graph", method["index"])]
            graph = _paths.scope(fn, method)
            symbols = {v[1:3] for expr in graph.body.values() for v in bytecode.walk(expr) if v[0] == "call"}
            require(symbols, "no_effect_calls")
            require(symbols <= allowed, "unresolved_callee")
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            rejected.append(dict(wrapper=method["index"], kind=method["kind"], issue=str(exc)[:120]))
            continue
        if hints is None:
            hints = shared.bindings(shared_proof, item, body, allow_context=True, manifest=manifest)
            hints.update(native.bindings(native_proof, item, body, allow_context=True, manifest=manifest))
        try:
            candidate, graph = _projection.Builder(item, fields, routines, evidence, method, hints, default).build()
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            rejected.append(dict(wrapper=method["index"], kind=method["kind"], issue=str(exc)[:120]))
            continue
        require(candidate["name"] not in entries, "duplicate_projected_body")
        candidate["trial"] = dict(status="not_run")
        entries[candidate["name"]] = candidate, graph
    return entries, rejected


def totals(cards):
    entries = [e for row in cards.values() for e in row["entries"].values()]
    confirmed = [e for e in entries if e["trial"]["status"] == "observed"]
    cases = [s for e in confirmed for s in e["trial"]["cases"]]
    return dict(targets=len(cards), candidates=sum(bool(c["entries"]) for c in cards.values()),
                entries=len(entries), events=sum(e["kind"] == "event" for e in entries),
                overrides=sum(e["kind"] == "override" for e in entries),
                conditional=sum(e["conditional"] for e in entries),
                structural=sum(not e["conditional"] for e in entries),
                calls=sum(len(e["effects"]) for e in entries),
                explicit_extra_inputs=sum(bool(e["external_inputs"]) for e in entries),
                serialized_defaults=sum(e["default"] is not None for e in entries),
                observed_entries=len(confirmed), direct_cases=len(cases),
                altered_default_cases=sum(s["case"]["override"] is not None for s in cases),
                outcomes=dict(Counter(s["outcome"] for s in cases)),
                trial_status=dict(Counter(e["trial"]["status"] for e in entries)),
                rejected=dict(Counter(r["issue"] for row in cards.values() for r in row["rejected"])))


def observe(cards, catalog, shared_proof, native_proof, helpers=None, *, manifest=inventory.STEAM,
            home=alignment.HOME, index=None, targets=None, seed=1, include_programs=False, run_trials=True):
    """Accept strict provenance on both proofs. No card changes grade, status or activation."""
    require(type(seed) is int and 0 <= seed < 2**64 and type(include_programs) is type(run_trials) is bool,
            "invalid_signature_body_arguments")
    manifest, home = pool._local(manifest), pool._local(home)
    build, _, rows, _ = pool._members(cards.values() if isinstance(cards, Mapping) else cards, catalog, None)
    inputs = input_summary(rows, catalog, shared_proof, native_proof, targets=targets)
    _, origin = helper_evidence.reviewed_export(manifest)
    if helpers is None:
        from ..pipeline import helper_status
        helpers = helper_status(manifest)
    require(origin == helpers.get("source") and all(p["source"].get(k) == v
            for p in (shared_proof, native_proof) for k, v in origin.items()), "changed_signature_library")
    if index is None:
        index, _ = alignment.load_index(home)
    withheld = set(shared_proof["inputs"]["targets"])
    samples, registry, listing = _evidence.learn(rows, withheld, manifest, build, helpers, index)
    require(registry == shared_proof["source"]["registry_sha256"]
            and listing == shared_proof["source"]["manifest_sha256"]
            and len(samples.cards) == native_proof["summary"]["training_cards"], "different_signature_training")
    items, plans, results = {}, {}, {}
    for k in inputs["targets"]:
        item = items[k] = dict(rows[k], steam_build=build)
        rebuilt, blocked = _one(item, manifest, samples, shared_proof, native_proof)
        results[k] = dict(sha256=item["sha256"], entries={n: e for n, (e, _) in rebuilt.items()}, rejected=blocked,
                          whole_card=False, execution_verified=False, eligible=False)
        plans.update({(k, n): v for n, v in rebuilt.items()})
    driver = _probe.trials(items, plans, manifest, home, seed) if run_trials else None
    for entry, _ in plans.values():
        require(digest(entry["program"]) == entry["program_sha256"], "projected_body_changed")
        if not include_programs:
            del entry["program"]
    source = dict(origin, manifest_sha256=listing, registry_sha256=registry, catalog_sha256=catalog["sha256"],
                  targets_sha256=digest(sorted((k, row["sha256"]) for k, row in results.items())))
    result = dict(source=source, inputs=inputs, training=samples.summary(), seed=seed, kernel=driver,
                  cards=results, summary=totals(results), execution_verified=False, eligible=False,
                  normal_play_verified=False, direct_event_only=True, default_enabled=False)
    result["proof_sha256"] = digest(result)
    return result


def inspect_report(report, shared_proof, native_proof, **kwargs):
    return observe(report["cards"], report["catalog"], shared_proof, native_proof, **kwargs)
