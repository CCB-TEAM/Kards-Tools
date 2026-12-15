"""Test KLink's name fallback using current recompiled program lookups only."""
from collections import Counter

from .. import alignment, analysis, more_helpers, pool, veteran_profiles
from ..bytecode import require
from ..storage import digest
from . import _driver, controls


def names(program):
    return sorted(set(program.get("entrypoints", {})) |
                  {k for k in program.get("locals", {}) if k.startswith("On")
                   and not k.endswith("__DelegateSignature")})


def check(link, program, direct, actual, repeated):
    key, base = link["name"], link["base_name"]
    labels = names(program)
    expected = dict(name=key, legacy_base=base, resolved=key if direct else base if program else None,
                    direct=direct, names=[] if direct else labels,
                    hand=controls.HAND in labels, available=labels, shared=labels, own_script=False)
    require(digest(actual) == digest(repeated) == digest(expected), "unexpected_fallback_binding")
    return actual


def inspect(cards, catalog, manifest, home, groups):
    # Cross-check card relationships using current slot 51 and the pinned
    # public forward and reverse relation. Do not create a relation by suffix.
    relation = veteran_profiles.audit(cards, catalog, manifest=manifest, home=home)
    require(relation["relation"]["matched"], "unbound_veteran_relation")
    pairs = {v["variant"]: base for base, v in relation["results"].items() if v["variant"] in groups}
    require(len(set(pairs.values())) == len(pairs) and not set(pairs.values()).intersection(groups),
            "alias_is_also_a_subject")
    rows = {r["id"]: r for r in cards if r.get("official_id")}
    _, _, reserved = pool._legacy(home)
    index, ir_hash = alignment.load_index(home)
    require(ir_hash == more_helpers.IR_DIGEST, "changed_reference_ir")
    # Lazy import avoids registering another pipeline and lets the caller
    # integrate this module using the same helper checks as regular compiles.
    from .. import pipeline
    helpers = pipeline.helper_status(manifest)
    programs = {}
    for base in sorted(pairs.values()):
        row = rows[base]
        if row["compiled"]:
            item = dict(row, steam_build=relation["build"])
            pg = analysis.recompile(item, manifest, index, row["program_sha256"], helpers=helpers)
            programs[base] = {k: pg[k] for k in ("entrypoints", "steps", "locals", "local_inputs",
                                               "local_outputs", "instance_defaults") if k in pg}
    links = [dict(name=k, base_name=pairs.get(k, k)) for k in sorted(groups)]
    observed = {}
    for direct in (False, True):
        loaded = programs if not direct else programs | {k: {} for k in groups}
        results = _driver.lookup(home, loaded, links)
        for expected, (link, a, b) in zip(links, results, strict=True):
            require(link == expected, "out_of_order_lookup")
            key, base = link["name"], link["base_name"]
            require(set(a) == set(b) == {"lookup", "reserved"} and
                    a["reserved"] is b["reserved"] is (key in reserved or base in reserved),
                    "reservation_lookup_changed")
            row = check(link, programs.get(base, {}), direct, a["lookup"], b["lookup"])
            observed.setdefault(key, {})["with_empty_row" if direct else "without_row"] = row
    entries = {}
    counts = Counter()
    for key, results in observed.items():
        base = pairs.get(key)
        available = results["without_row"]["available"]
        counts.update(available)
        entries[key] = dict(base=base, base_recompiled=base in programs,
                            reserved=key in reserved or base in reserved, reserved_by_base=(
                                key not in reserved and base in reserved),
                            base_sha256=rows[base]["sha256"] if base else None,
                            program_sha256=rows[base]["program_sha256"] if base in programs else None,
                            shared_methods=available, exposed_hand=controls.HAND in available,
                            empty_row_resolves_self=results["with_empty_row"]["resolved"] == key,
                            empty_row_lists_methods=bool(results["with_empty_row"]["names"]),
                            empty_row_still_shares=bool(results["with_empty_row"]["shared"]),
                            execution_attempted=False, labels_verified=False, receipt_sha256=digest(results))
    stats = dict(related=len(pairs), compiled_bases=len(programs), missing_bases=len(pairs)-len(programs),
                 shared_entries=sum(counts.values()), exposed_hands=counts[controls.HAND],
                 empty_row_still_shares=sum(t["empty_row_still_shares"] for t in entries.values()),
                 reservation_fallbacks=sum(t["reserved_by_base"] for t in entries.values()),
                 variants_with_callbacks=sum(key in pairs and bool(groups[key]["blocked_by"]) for key in groups),
                 relation_sha256=relation["relation"]["fingerprint"], linked_ir_sha256=digest(programs),
                 reference_sha256=ir_hash, by_method=dict(sorted(counts.items())), executed_recompiled_programs=0)
    return pairs, entries, stats
