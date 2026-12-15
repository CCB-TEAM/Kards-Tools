"""Leave one complete record out. A sole prediction remains conditional on the vocabulary."""
from collections import Counter, defaultdict

from .. import pool, symbol_evidence as symbols
from ..bytecode import require
from ..storage import digest
from ._branch import PRIORITY


def matching(anchors, token, words):
    require(token not in anchors and symbols._ordered(anchors), "unusable_record_anchors")
    return sorted(w for w in words if symbols._ordered({**anchors, token: w.lower()}))


def _score(counts, options, actual):
    counts["records"] += 1
    if not actual:
        counts["no_reference"] += 1
    else:
        counts["reference"] += 1
        if actual in options:
            counts["contains_reference"] += 1
    if len(options) == 1:
        counts["single"] += 1
        if actual:
            counts["agreement" if options[0] == actual else "disagreement"] += 1
    else:
        counts["ambiguous" if options else "empty"] += 1


def _scorecard():
    return Counter({k: 0 for k in (
        "records", "reference", "no_reference", "single", "agreement", "disagreement",
        "ambiguous", "empty", "contains_reference")})


def _terms(groups, reference, held_out):
    for key, group in groups.items():
        if key == held_out:
            continue
        if "119" in group["custom"]:
            label = reference.get(key, {}).get("customName1")
            if label:
                yield label
                yield from label.split(";")
        for site in group["attributes"]:
            if site.get("slot") == 119 and site.get("literal"):
                yield site["literal"]


def classify(groups, anchors, reference, branch):
    base = set(branch["query_literals"])
    full = base | set(branch["mutation_literals"])
    baseline, holdout = _scorecard(), _scorecard()
    names, by_token = [], defaultdict(set)
    for key in sorted(anchors):
        group = groups[key]
        custom = group["custom"]
        old = reference.get(key, {})
        group["legacy_custom"] = {s: old.get("customName" + str(int(s)-118)) for s in custom}
        if "119" not in custom:
            continue
        token = custom["119"]
        actual = group["legacy_custom"]["119"]
        narrow = matching(anchors[key], token, base)
        vocabulary = full | set(_terms(groups, reference, key))
        options = matching(anchors[key], token, vocabulary)
        _score(baseline, narrow, actual)
        _score(holdout, options, actual)
        if actual:
            by_token[token].add(actual)
        group["custom1_candidates"] = options
        group["held_out_card"] = True
        if PRIORITY in options:
            names.append(key)
    result = dict(label=PRIORITY, id=None, slot=119, index=None, compatible=len(names),
                  shared_routine=branch["routine"], shared_query_pc=branch["query_pc"],
                  closed_vocabulary_only=True, label_verified=False, default_enabled=False, eligible=False)
    if len(names) == 1:
        key = names[0]
        group = groups[key]
        token = group["custom"]["119"]
        # This is a counterexample to open-world identification. A new spelling
        # in the same gap is feasible without changing the compiled program.
        possible = matching(anchors[key], token, {PRIORITY, "A_Unknown_Symbol"})
        if (group["custom1_candidates"] == [PRIORITY] and token < group["blueprint_index"]
                and not group["has_local_functions"] and group["kind"] in pool.UNIT and len(possible) == 2):
            result.update(id=key, index=token, sha256=group["sha256"], category=group["category"],
                          blueprint_index=group["blueprint_index"], asset_index=group["asset_index"],
                          reference_agrees=group["legacy_custom"]["119"] == PRIORITY,
                          held_out_card=True, ambiguous_if_vocabulary_grows=True)
    stats = dict(queries_only=dict(baseline), leave_card_out=dict(holdout),
                 reused_index_conflicts=len([t for t in by_token.values() if len(t) > 1]),
                 maximum_different_references=max(map(len, by_token.values()), default=0),
                 direct_literal_sha256=digest(sorted(full)), label_verified=False)
    return result, stats
