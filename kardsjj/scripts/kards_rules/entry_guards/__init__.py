"""Build-only, isolated evidence for direct local target predicates."""
from collections import Counter
from collections.abc import Mapping

from .. import alignment, class_fields, helper_evidence, inventory, pool, shared_signatures as shared
from ..bytecode import require
from ..passive_events.scenes import PLAY
from ..signature_bodies import input_summary
from ..storage import digest
from . import _layout, _pairs, _projection, _training, _trial


def _one(item, manifest, corpus, shared_proof, native_proof, library):
    key = item["id"]
    body = inventory.read_record(item, manifest)
    _, profile, routines = shared._consumer(body, item, item["steam_build"])
    for proof in (shared_proof, native_proof):
        group = proof["groups"][key]
        require(group["sha256"] == item["sha256"] and group["methods_sha256"] == digest(group["methods"])
                and group["select_target"] is profile["select_target"], "changed_guard_consumer")
    fields = class_fields.inspect_record(body, routines)
    methods = [m for m in fields["methods"] if _layout.declaration(routines[m["index"]])]
    result = dict(sha256=item["sha256"], status="no_declaration", entry=None, dual=None,
                  whole_card=False, eligible=False, execution_verified=False)
    if not methods:
        return result, profile
    try:
        require(len(methods) == 1, "ambiguous_query_declaration")
        method = methods[0]
        result["wrapper"] = method["index"]
        suggestion = class_fields._suggest(method, fields, corpus.declarations)
        require(suggestion["name"] == PLAY, "unverified_query_name")
        result["entry_support"] = suggestion["support"]
        result["dual"] = _pairs.inspect(item, body, routines, method, shared_proof, native_proof,
                                        manifest, library)
        require(result["dual"] is None, "dual_callbacks_unresolved")
        layout = _layout.Layout(fields, routines[method["index"]], method)
        result.update(shape_sha256=layout.bare, layout_sha256=layout.exact,
                      names_without_literals=len(corpus.bare[layout.bare]),
                      names_with_literals=len(corpus.exact[layout.exact]))
        labels, support = corpus.find(layout)
        entry = _projection.build(item, body, layout, labels, support, shared_proof, native_proof, manifest)
        result.update(status="projected", entry=entry)
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        result.update(status="blocked", reason=str(exc)[:120])
    return result, profile


def totals(cards):
    entries = [c["entry"] for c in cards.values() if c["entry"]]
    trials = [e["trial"] for e in entries]
    duals = [c["dual"] for c in cards.values() if c["dual"]]
    dispatches = [d for d in duals if d["status"] == "dispatch_only"]
    return dict(targets=len(cards), declarations=sum(r["status"] != "no_declaration" for r in cards.values()),
                dual_calls=len(duals), dual_dispatches=len(dispatches),
                full_dispatches=sum(d["full_dispatch"] for d in dispatches),
                dual_paths=sum(len(d["outcomes"]) for d in dispatches),
                unresolved_local_sites=sum(d["unknown_sites"] for d in dispatches),
                projected=len(entries), calls=sum(e["calls"] for e in entries),
                temporary_overrides=sum(bool(e["member_writes"]) for e in entries),
                alternatives_rejected=sum(c.get("other_hypothesis") is not None for e in entries for c in e["effects"]),
                ambiguous_without_literals=sum(r.get("names_without_literals", 0) > 1 for r in cards.values()
                                               if r["entry"]),
                blocked=dict(Counter(r["reason"] for r in cards.values() if r["status"] == "blocked")),
                trial_status=dict(Counter(t["status"] for t in trials)),
                samples=sum(t.get("samples", 0) for t in trials),
                null_controls=sum(len(t.get("missing_target", ())) for t in trials),
                observed_queries=sum(t.get("query_verified") is True for t in trials),
                verified_cards=0, normal_play_verified=0)


def observe(cards, catalog, shared_proof, native_proof, helpers=None, *, manifest=inventory.STEAM,
            home=alignment.HOME, index=None, targets=None, seed=1, include_programs=False, run_trials=True):
    require(type(seed) is int and 0 <= seed < 2**64 and type(include_programs) is type(run_trials) is bool,
            "invalid_query_arguments")
    manifest, home = pool._local(manifest), pool._local(home)
    build, _, rows, _ = pool._members(cards.values() if isinstance(cards, Mapping) else cards, catalog, None)
    inputs = input_summary(rows, catalog, shared_proof, native_proof, targets=targets)
    raw, origin = helper_evidence.reviewed_export(manifest)
    library = _pairs.library(raw)
    if helpers is None:
        from ..pipeline import helper_status
        helpers = helper_status(manifest)
    require(origin == helpers.get("source") and all(proof["source"].get(k) == v
            for proof in (shared_proof, native_proof) for k, v in origin.items()), "changed_query_library")
    if index is None:
        index, _ = alignment.load_index(home)
    withheld = set(shared_proof["inputs"]["targets"])
    corpus, audit, registry, listing = _training.learn(rows, withheld, manifest, build, helpers, index)
    require(registry == shared_proof["source"]["registry_sha256"]
            and listing == shared_proof["source"]["manifest_sha256"], "changed_query_environment")
    results, plans = {}, {}
    for k in inputs["targets"]:
        item = dict(rows[k], steam_build=build)
        results[k], profile = _one(item, manifest, corpus, shared_proof, native_proof, library)
        if results[k]["entry"]:
            plans[k] = profile, results[k]["entry"]
    driver = _trial.run(plans, seed, home) if run_trials else None
    for _, entry in plans.values():
        require(digest(entry["program"]) == entry["program_sha256"], "changed_query_program")
        if not include_programs:
            del entry["program"]
    source = dict(origin, manifest_sha256=listing, registry_sha256=registry, catalog_sha256=catalog["sha256"],
                  targets_sha256=digest(sorted((k, row["sha256"]) for k, row in results.items())))
    result = dict(source=source, inputs=inputs, validation=audit, seed=seed, kernel=driver,
                  cards=results, summary=totals(results), pair_library=library, execution_verified=False, eligible=False,
                  normal_play_verified=False, direct_query_only=True, default_enabled=False)
    result["proof_sha256"] = digest(result)
    return result


def _proof(report, key, field):
    proof = {k: v for k, v in report[key].items() if k not in ("receipts_sha256", "consumers")}
    proof["groups"] = {r["id"]: r[field] for r in report["cards"] if field in r}
    return proof


def inspect_report(report, shared_proof=None, native_proof=None, **kwargs):
    if shared_proof is None:
        shared_proof = _proof(report, "signature_checks", "external_signatures")
    if native_proof is None:
        native_proof = _proof(report, "native_signature_checks", "native_signatures")
    return observe(report["cards"], report["catalog"], shared_proof, native_proof, **kwargs)
