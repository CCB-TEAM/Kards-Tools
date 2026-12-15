"""Conditional compiler hints for external shared methods, with whole-card exclusions."""
from collections import Counter
from collections.abc import Mapping
from functools import lru_cache

from .. import alignment, analysis, asset_registry, bytecode, compiler, helper_evidence, inventory, pool
from .. import static_evidence as static
from ..bytecode import require
from ..inherited_actions import lineage
from ..storage import digest
from . import _learning, _physical, _resolver


@lru_cache(maxsize=1)
def _reviewed(raw):
    return _physical.library(raw)


def _consumer(body, item, build):
    require(item.get("steam_build", build) == build == static.BUILD
            and item.get("identity_kind") == "named" and not item.get("record_source")
            and item.get("parent_verified") is True and item.get("native_parent_class") == lineage.PARENT,
            "unreviewed_shared_consumer")
    current = dict(item, steam_build=build)
    fields = static.parse_record(current, body)
    profile = item.get("static")
    if profile:
        require(all(digest(fields[k]) == digest(profile[k]) for k in
                    ("id", "sha256", "stats", "select_target", "has_local_functions")), "stale_consumer_fields")
    routines = bytecode.decode(body)
    require(fields["has_local_functions"] == bool(routines) and
            item.get("segments", len(routines)) == len(routines), "consumer_function_count_changed")
    return current, fields, routines


def _choose(rows, targets):
    if targets is None:
        return {k for k, r in rows.items() if r["static"].get("has_local_functions") is True
                and not r.get("compiled") and not r.get("generated")}
    ids = [targets] if isinstance(targets, str) else list(targets)
    require(len(ids) == len(set(ids)) and set(ids) <= rows.keys()
            and all(rows[k]["static"].get("has_local_functions") is True for k in ids),
            "invalid_shared_targets")
    return set(ids)


def _inputs(rows, catalog, selected):
    records = [(k, r["sha256"], r["static"]["select_target"]) for k, r in rows.items()]
    programs = [(k, r["program_sha256"]) for k, r in rows.items() if k not in selected and r.get("compiled")]
    return dict(steam_build=catalog["steam_build"], catalog_sha256=catalog["sha256"],
                targets=sorted(selected), cards=len(rows), training_inputs=len(programs),
                cards_sha256=digest(sorted(records)), training_inputs_sha256=digest(sorted(programs)))


def input_summary(cards, catalog, *, targets=None):
    """Small reproducible queue input. Pass explicit targets for reduced row sets."""
    if isinstance(cards, Mapping):
        cards = cards.values()
    _, _, rows, _ = pool._members(cards, catalog, None)
    return _inputs(rows, catalog, _choose(rows, targets))


def _scan(rows, selected, manifest, build, lib, index, helpers):
    pak, paths, meta = asset_registry._source(manifest)
    require(meta["steam_build"] == build, "shared_version_mismatch")
    training, targets, exclusions = {}, {}, Counter()
    with pak.open("rb", buffering=0) as stream:
        data, _, source = asset_registry._locate(stream)
        archive = asset_registry._Archive(data)
        records, _ = archive.records()
        for key, row in sorted(rows.items(), key=lambda pair: pair[1]["offset"]):
            if key not in selected and not row.get("compiled"):
                exclusions["unlabelled_or_unselected"] += 1
                continue
            lineage.parents(archive, records, key, row, paths[key])
            body = inventory._entry(stream, row["offset"], row["size"])
            item, fields, routines = _consumer(body, row, build)
            if key in selected:
                # No access to index[key], its program, or even its dependency names.
                groups = _physical.extract(body, routines, lib, select_target=fields["select_target"])
                targets[key] = (item, groups)
                continue
            try:
                program, names, _ = compiler.compile_current(item, routines, index.get(key), helpers, training=True)
            except (ValueError, KeyError, TypeError, IndexError):
                exclusions["not_training_alignment"] += 1
                continue
            analysis._apply_profile(program, fields)
            require(digest(program) == item["program_sha256"], "stale_shared_program")
            groups = _physical.extract(body, routines, lib, select_target=fields["select_target"],
                                       detached=names.detached)
            training[key] = _learning.compare(groups, names, program)
    require((pak, paths, meta) == asset_registry._source(manifest), "shared_source_changed")
    require(targets.keys() == selected and training and not training.keys() & selected
            and sum(exclusions.values()) + len(targets) + len(training) == len(rows), "mixed_target_group")
    return training, targets, dict(exclusions), source["sha256"], meta["manifest_sha256"]


def _training_digest(rows, data):
    return digest(sorted((key, rows[key]["sha256"], rows[key]["program_sha256"],
                          sorted((idx, label.name, label.outputs) for idx, label in sample.labels.items()))
                         for key, sample in data.items()))


def observe(cards, catalog, helpers=None, *, manifest=inventory.STEAM, home=alignment.HOME, index=None, targets=None):
    """Scan one or more specified cards while excluding their entire programs from the model."""
    manifest, home = pool._local(manifest), pool._local(home)
    if isinstance(cards, Mapping):
        cards = cards.values()
    build, _, rows, _ = pool._members(cards, catalog, None)
    selected = _choose(rows, targets)
    raw, source = helper_evidence.reviewed_export(manifest)
    require(source["steam_build"] == build == static.BUILD, "unreviewed_shared_version")
    if helpers is None:
        from ..pipeline import helper_status
        helpers = helper_status(manifest)
    require(helpers.get("source") == source, "shared_alignment_source_changed")
    if index is None:
        index, _ = alignment.load_index(home)
    lib = _reviewed(raw)
    training, pending, exclusions, registry, listing = _scan(rows, selected, manifest, build, lib, index, helpers)
    corpus = _learning.Corpus(training, lib)
    validation = _learning.validate(corpus, training)
    model = corpus.model()
    groups = _resolver.render(pending, model, corpus, validation)
    aliases = {k: dict(declarations=list(v), cards=model.support[k], observed=corpus.outputs(k))
               for k, v in model.aliases.items()}
    evidence = dict(source, registry_sha256=registry, manifest_sha256=listing, catalog_sha256=catalog["sha256"],
                    programs_sha256=_training_digest(rows, training),
                    targets_sha256=digest(sorted((k, g["sha256"]) for k, g in groups.items())))
    signatures = Counter(tuple(s) for s in lib.signatures.values())
    stats = _resolver.totals(groups)
    stats.update(shared_methods=len(lib.pins), signature_shapes=len(signatures),
                 single_signature_methods=sum(n == 1 for n in signatures.values()),
                 labels=len(aliases), unique_labels=len(model.unique), excluded=exclusions)
    declarations = {str(i): dict(signature=lib.signatures[i], name_index=lib.ranks[i],
                                 outputs=[j for j, p in enumerate(params) if p[1]],
                                 array_shapes={str(j): list(lib.arrays[i, j]) for j in range(len(params))
                                               if (i, j) in lib.arrays})
                    for i, params in sorted(lib.pins.items())}
    result = dict(source=evidence, inputs=_inputs(rows, catalog, selected),
                  summary=stats, groups=groups, validation=validation, aliases=aliases,
                  declarations=declarations, patterns=corpus.patterns_summary(), eligible=False,
                  execution_verified=False, default_enabled=False, binding_scope="external_shared_only")
    result["proof_sha256"] = digest(result)
    return result


def inspect_report(report, **kwargs):
    return observe(report["cards"], report["catalog"], **kwargs)


def bindings(proof, item, body, *, allow_context=False, allow_unused_adapters=False, manifest=inventory.STEAM):
    """Return proposed labels keyed by (opcode, card-local name), never executable IR."""
    require(type(allow_context) is type(allow_unused_adapters) is bool
            and proof["eligible"] is proof["execution_verified"]
            is proof["default_enabled"] is False and proof["binding_scope"] == "external_shared_only"
            and digest({k: v for k, v in proof.items() if k != "proof_sha256"}) == proof["proof_sha256"],
            "stale_shared_proof")
    key = item["id"]
    require(key in proof["groups"], "unreviewed_binding_target")
    entry = proof["groups"][key]
    require(item["sha256"] == entry["sha256"] and digest(entry["methods"]) == entry["methods_sha256"],
            "stale_shared_target")
    raw, source = helper_evidence.reviewed_export(pool._local(manifest))
    require(all(v == proof["source"][k] for k, v in source.items()), "shared_library_changed")
    _, fields, routines = _consumer(body, item, source["steam_build"])
    require(fields["select_target"] == entry["select_target"], "shared_target_gate_changed")
    library = _reviewed(raw)
    methods = _physical.extract(body, routines, library, select_target=fields["select_target"])
    require({str(j) for j in methods} == entry["methods"].keys(), "shared_method_set_changed")
    result = {}
    for i, group in methods.items():
        hint = entry["methods"][str(i)]
        require(hint["sites"] == _physical.trace(group) and hint["receiver"] == group.receiver
                and hint["declaration_candidates"] == list(group.declarations), "shared_sites_changed")
        idx = hint["declaration"]
        contracts = hint["contract"]
        unused = (allow_unused_adapters and hint["route"] == "declaration" and contracts
                  and contracts.get("unused_temporaries") is True and idx in library.adapters)
        if not unused and (not hint["compiler_candidate"] or
                           (not allow_context and hint["route"] != "declaration")):
            continue
        if unused:
            require(contracts["status"] == "adapter_required" and contracts["adapter"] == library.adapters[idx]
                    and all(slot in s.temporary and s.occurrences[slot] == 1
                            for s in group.sites for slot in contracts["outputs"]), "consumed_adapter_output")
        alias, route = hint["name"], hint["evidence"]
        held = proof["validation"]["methods"][route][alias]
        comparison = [a for a in hint["alternatives"] if a["name"] == alias and a["route"] == route]
        require(proof["aliases"][alias]["cards"] >= 2 and idx in proof["aliases"][alias]["declarations"]
                and proof["aliases"][alias]["observed"] == contracts["observed"]
                and held["cards"] >= 2 and held["wrong"] == 0
                and len(comparison) == 1 and comparison[0]["declarations"] == [idx]
                and comparison[0]["status"] == "supported" and comparison[0]["support"] >= 2,
                "shared_alias_not_supported")
        require(idx in group.declarations and hint["signature"] == library.signatures[idx]
                and list(_learning.directions(library, [idx])) == contracts["outputs"]
                and (unused or contracts["status"] == "matched") and (hint["route"] == "conditional" or
                (hint["route"] == "declaration" and group.declarations == (idx,))), "shared_output_mismatch")
        result[0x45, i] = dict(name=hint["name"], declaration=idx, receiver=group.receiver,
                               signature=list(hint["signature"]), outputs=list(contracts["outputs"]),
                               sites=_physical.trace(group), evidence=hint["evidence"],
                               adapter=contracts["adapter"]["strategy"] if unused else None,
                               conditional=hint["route"] == "conditional", eligible=False, execution_verified=False)
    return result
