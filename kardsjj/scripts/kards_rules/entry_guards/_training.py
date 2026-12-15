"""Whole-card holdouts, including tests of the weaker unlabelled shape."""
from collections import Counter

from .. import analysis, asset_registry, bytecode, class_fields, compiler, inventory, shared_signatures as shared
from ..bytecode import require
from ..inherited_actions import lineage
from ..passive_events.scenes import PLAY
from ..storage import digest
from . import _layout, _projection


def learn(rows, withheld, manifest, build, helpers, index):
    pak, paths, meta = asset_registry._source(manifest)
    require(meta["steam_build"] == build, "changed_guard_build")
    corpus = _layout.Corpus()
    skipped = Counter()
    with pak.open("rb", buffering=0) as stream:
        data, _, origin = asset_registry._locate(stream)
        registry = asset_registry._Archive(data)
        records, _ = registry.records()
        for key, row in sorted(rows.items(), key=lambda kv: kv[1]["offset"]):
            if key in withheld or not row.get("compiled"):
                continue
            body = inventory._entry(stream, row["offset"], row["size"])
            routines = bytecode.decode(body)
            if not any(_layout.declaration(fn) for fn in routines.values()):
                continue
            lineage.parents(registry, records, key, row, paths[key])
            current, profile, routines = shared._consumer(body, row, build)
            try:
                program, symbols, _ = compiler.compile_current(current, routines, index.get(key), helpers, training=True)
            except (KeyError, IndexError, TypeError, ValueError):
                skipped["not_strictly_aligned"] += 1
                continue
            analysis._apply_profile(program, profile)
            require(digest(program) == row["program_sha256"], "stale_guard_reference")
            fields = class_fields.inspect_record(body, routines)
            corpus.training[key] = (row["sha256"], row["program_sha256"])
            for method in fields["methods"]:
                fn = routines[method["index"]]
                if not _layout.declaration(fn):
                    continue
                name = class_fields._label(method, symbols)
                corpus.declarations[class_fields._shape(method)][name].add(key)
                layout = None
                try:
                    layout = _layout.Layout(fields, fn, method)
                    labels = layout.labels(symbols, program)
                    expected = [r for r in program["locals"][name] if r["bo"] in layout.ordinal]
                    require([r["bo"] for r in expected] == list(layout.ordinal), "omitted_query_address")
                    corpus.add(key, layout, labels, digest(expected))
                except (KeyError, IndexError, TypeError, ValueError) as exc:
                    skipped[str(exc)[:96]] += 1
                    if layout:
                        corpus.unusable[layout.exact].add(key)
    require((pak, paths, meta) == asset_registry._source(manifest), "guard_training_source_changed")
    require(corpus.training and not withheld.intersection(corpus.training), "guard_holdout_leak")
    audit = evaluate(corpus)
    audit.update(training=len(corpus.training), programs_sha256=digest(corpus.training),
                 skipped=dict(sorted(skipped.items())))
    return corpus, audit, origin["sha256"], meta["manifest_sha256"]


def evaluate(corpus):
    records, counts = {}, Counter()
    for key, (layout, expected, actual_sha) in sorted(corpus.samples.items()):
        result = records[key] = dict(layout=layout.exact, shape=layout.bare,
                                     expected=[v[0] for v in expected.calls])
        for tag in ("bare", "exact"):
            votes = getattr(corpus, tag)[getattr(layout, tag)]
            match = corpus.predict(votes, key)
            if not match:
                result[tag] = "ambiguous" if len(votes) > 1 else "insufficient"
                continue
            prediction, support = match
            require(key not in support, "held_query_reused")
            result[tag + "_support"] = len(support)
            if prediction != expected:
                result[tag] = "wrong"
                result[tag + "_counterexample"] = [c[0] for c in prediction.calls]
            else:
                try:
                    proposal = class_fields._suggest(layout.method, layout.fields,
                        {shape: {word: keys - {key} for word, keys in variants.items() if keys - {key}}
                         for shape, variants in corpus.declarations.items()})
                    require(proposal["name"] == PLAY, "unverified_override")
                    projected, _, _ = _projection.steps(layout, prediction)
                    require(digest(projected) == actual_sha, "different_projected_query")
                    result[tag] = "matched"
                except (ValueError, TypeError, IndexError, KeyError) as exc:
                    result[tag] = "blocked"
                    result[tag + "_issue"] = str(exc)[:96]
            counts[f"{tag}_{result[tag]}"] += 1
            if tag == "exact" and result[tag] != "matched":
                corpus.failed.add(layout.exact)
    return dict(grouping="one_complete_card", minimum_cards=_layout.MIN_CARDS, cards=records,
                sample_count=len(records), exact_layouts=len(corpus.exact), bare_layouts=len(corpus.bare),
                mixed_bare=sum(len(v) > 1 for v in corpus.bare.values()),
                mixed_exact=sum(len(v) > 1 for v in corpus.exact.values()),
                counts=dict(sorted(counts.items())))
