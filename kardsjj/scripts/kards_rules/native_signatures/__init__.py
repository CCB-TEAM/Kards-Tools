"""Read-only, cross-card hypotheses for 0x1C and 0x68 negative imports."""
from collections import Counter
from collections.abc import Mapping

from .. import alignment, analysis, asset_registry, compiler, helper_evidence, inventory, pool
from .. import shared_signatures as shared, static_evidence as static
from ..bytecode import require
from ..inherited_actions import lineage
from ..storage import digest
from . import _audit, _extract, _model, _report
from ._report import reconstruct, totals


input_summary = shared.input_summary


def _scan(rows, selected, manifest, build, index, helpers):
    pak, paths, meta = asset_registry._source(manifest)
    require(meta["steam_build"] == build, "native_source_mismatch")
    training, pending, skipped = {}, {}, Counter()
    with pak.open("rb", buffering=0) as stream:
        data, _, source = asset_registry._locate(stream)
        registry = asset_registry._Archive(data)
        records, _ = registry.records()
        for key, row in sorted(rows.items(), key=lambda pair: pair[1]["offset"]):
            if key not in selected and not row.get("compiled"):
                skipped["unlabelled_or_unselected"] += 1
                continue
            lineage.parents(registry, records, key, row, paths[key])
            body = inventory._entry(stream, row["offset"], row["size"])
            item, fields, routines = shared._consumer(body, row, build)
            if key in selected:
                # Even an explicitly targeted old card is read only from its own current export.
                groups = _extract.extract(body, item, fields, routines)
                pending[key] = (item, fields["select_target"], groups)
                continue
            try:
                program, names, _ = compiler.compile_current(item, routines, index.get(key), helpers, training=True)
            except (ValueError, KeyError, TypeError, IndexError):
                skipped["not_training_alignment"] += 1
                continue
            analysis._apply_profile(program, fields)
            require(digest(program) == row["program_sha256"], "stale_native_program")
            groups = _extract.extract(body, item, fields, routines, detached=names.detached)
            training[key] = _extract.compare(groups, names, program)
    require((pak, paths, meta) == asset_registry._source(manifest), "native_source_changed")
    require(pending.keys() == selected and training and not training.keys() & selected
            and len(rows) == len(training) + len(pending) + sum(skipped.values()), "mixed_native_targets")
    return training, pending, dict(skipped), source["sha256"], meta["manifest_sha256"]


def _training_digest(rows, training):
    return digest(sorted((key, rows[key]["sha256"], rows[key]["program_sha256"],
                          sorted((i, v.name, v.library, v.directions, v.aliases) for i, v in sample.labels.items()))
                         for key, sample in training.items()))


def observe(cards, catalog, helpers=None, *, manifest=inventory.STEAM, home=alignment.HOME, index=None, targets=None):
    manifest, home = pool._local(manifest), pool._local(home)
    build, _, rows, _ = pool._members(cards.values() if isinstance(cards, Mapping) else cards, catalog, None)
    selected = shared._choose(rows, targets)
    _, source = helper_evidence.reviewed_export(manifest)
    require(source["steam_build"] == build == static.BUILD, "unreviewed_native_version")
    if helpers is None:
        from ..pipeline import helper_status
        helpers = helper_status(manifest)
    require(helpers.get("source") == source, "native_alignment_source_changed")
    if index is None:
        index, _ = alignment.load_index(home)
    training, pending, skipped, registry, listing = _scan(rows, selected, manifest, build, index, helpers)
    corpus = _model.Corpus(training)
    validation = _audit.validate(corpus, training)
    labels = _report.aliases(corpus)
    groups = _report.render(pending, corpus, validation, labels)
    evidence = dict(source, registry_sha256=registry, manifest_sha256=listing, catalog_sha256=catalog["sha256"],
                    programs_sha256=_training_digest(rows, training),
                    targets_sha256=digest(sorted((k, g["sha256"]) for k, g in groups.items())))
    stats = totals(groups)
    stats.update(training_cards=len(training), labels=len(labels), excluded=skipped,
                 order_pairs=sum(len(v) >= 2 and not corpus.before.get(pair[::-1])
                                 for pair, v in corpus.before.items()))
    proof = dict(inputs=shared._inputs(rows, catalog, selected), source=evidence, groups=groups, aliases=labels,
                 summary=stats, validation=validation, binding_scope="native_imports_only", eligible=False,
                 execution_verified=False, default_enabled=False)
    proof["proof_sha256"] = digest(proof)
    return proof


def inspect_report(report, **kwargs):
    return observe(report["cards"], report["catalog"], **kwargs)


def bindings(proof, item, body, *, allow_context=False, manifest=inventory.STEAM):
    """Re-read the current call sites before returning proposed labels, never executable steps."""
    require(digest({k: v for k, v in proof.items() if k != "proof_sha256"}) == proof["proof_sha256"],
            "stale_native_proof")
    _, source = helper_evidence.reviewed_export(pool._local(manifest))
    require(all(proof["source"].get(k) == v for k, v in source.items()), "native_build_changed")
    current, fields, routines = shared._consumer(body, item, source["steam_build"])
    result = reconstruct(proof, current, allow_context=allow_context)
    group = proof["groups"][current["id"]]
    methods = _extract.extract(body, current, fields, routines)
    require(fields["select_target"] == group["select_target"]
            and {str(i) for i in methods} == group["methods"].keys(), "changed_native_method_set")
    for index, g in methods.items():
        m = group["methods"][str(index)]
        require((g.opcode, g.scope, g.arity, g.library, g.events, g.overrides, g.assigned)
                == (m["opcode"], m["scope"], m["arity"], m["library_index"],
                    m["events"], m["overrides"], m["assignment"])
                and m["sites"] == _extract.trace(g), "changed_native_sites")
    return result
