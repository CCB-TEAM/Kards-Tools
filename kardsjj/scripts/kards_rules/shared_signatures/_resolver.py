"""Report independent declaration matches separately from learned alias hypotheses."""
from collections import Counter

from ..bytecode import require
from ..storage import digest
from . import _learning as learn, _physical


def _evaluated(guess, validation, group):
    comparison = validation["methods"].get(guess.route, {}).get(guess.name, {})
    status = "supported"
    if guess.support < 2 or comparison.get("cards", 0) < 2:
        status = "insufficient_examples"
    elif comparison.get("wrong"):
        status = "holdout_disagreement"
    elif any(t["route"] == guess.route and guess.name in (t["observed"], t["predicted"])
             for batch in validation["challenges"].values() for t in batch["failures"]):
        status = "cohort_disagreement"
    elif guess.route == "shape" and any(
            len(site.shape) == 1 or site.shape ==
            (("self", "object"), ("var", "bool"), ("var", "object"))
            for site in group.sites):
        # The same role can disappear when the user excludes the program that
        # exposed the collision. Retain both counterexample families even then.
        status = "indistinct_query_form"
    elif guess.route == "shape" and any(
            len(s.shape) == 6 and s.shape[-3:] == (("const", "byte"), ("const", "bool"), ("var", "bool"))
            or len(s.shape) == 4 and s.shape[1][1] == "string_like" and s.shape[2][1] == "num"
            and s.shape[3] == ("var", "bool") for s in group.sites):
        # Stat changes and integer array updates have incompatible effects
        # with exactly the same argument types. Require independent evidence.
        status = "indistinct_mutation_form"
    return dict(name=guess.name, route=guess.route, support=guess.support, status=status,
                declarations=list(guess.candidates), held_cards=comparison.get("cards", 0),
                held_calls=comparison.get("calls", 0), wrong_calls=comparison.get("wrong", 0))


def _contract(guess, corpus, group):
    expected = learn.directions(corpus.lib, guess["declarations"])
    old = corpus.outputs(guess["name"])
    if expected is None:
        return dict(status="signature_ambiguous", observed=old)
    agreement = len(old) == 1 and tuple(old[0]["positions"]) == expected
    referenced = sorted(i for i in expected if any(s.occurrences[i] > 1 for s in group.sites))
    result = dict(status="matched" if agreement else "adapter_required", outputs=list(expected),
                  referenced_elsewhere=referenced, observed=old)
    if not agreement and len(guess["declarations"]) == 1:
        adapter = corpus.lib.adapters.get(guess["declarations"][0])
        if (adapter and adapter["label"] == guess["name"] and adapter["slots"] == list(expected)
                and {tuple(v["positions"]) for v in old} == {(), expected}):
            unused = not referenced and all(set(expected) <= set(s.temporary) for s in group.sites)
            result.update(adapter=adapter, unused_temporaries=unused)
    return result


def _pick(trials, contradicted):
    # A weaker role must never overturn a surviving physical declaration.
    primary = [t for t in trials if t["route"] == "declaration"]
    if primary and primary[0]["status"] == "supported":
        return primary[0], "declaration"
    candidates = {t["name"] for t in trials if t["status"] == "supported"}
    if (len(candidates) > 1 or (primary and candidates and primary[0]["name"] not in candidates)):
        return None, "contradictory_routes"
    if contradicted:
        return None, "ambiguous_pattern"
    if not candidates:
        return None, "insufficient_evidence"
    available = [t for t in trials if t["status"] == "supported"]
    return min(available, key=lambda t: (t["route"] == "shape", -t["held_cards"])), "conditional"


def method(group, model, corpus, validation):
    aliases = [_evaluated(g, validation, group) for g in corpus.guesses(group, model)]
    conflicts = [role for role in group.patterns
                 if role == "paired_second" or len(corpus.patterns[role]) > 1]
    winning, status = _pick(aliases, conflicts)
    info = dict(receiver=group.receiver, declaration_candidates=list(group.declarations),
                pre_order_candidates=list(group.raw), patterns=list(group.patterns), conflicting_patterns=conflicts,
                alternatives=aliases, route=status, name=None, declaration=None, signature=None, contract=None,
                sites=_physical.trace(group), compiler_candidate=False, eligible=False, execution_verified=False)
    if not winning:
        return info
    contract = _contract(winning, corpus, group)
    unique = len(winning["declarations"]) == 1
    declaration = winning["declarations"][0] if unique else None
    info.update(name=winning["name"], evidence=winning["route"], declaration=declaration,
                signature=corpus.lib.signatures[declaration] if unique else None,
                contract=contract, compiler_candidate=unique and contract["status"] == "matched")
    return info


def render(targets, model, corpus, validation):
    cards = {}
    for key, (item, groups) in sorted(targets.items()):
        methods = {str(idx): method(group, model, corpus, validation) for idx, group in groups.items()}
        named = [v["name"] for v in methods.values() if v["name"]]
        duplicate = {n for n, count in Counter(named).items() if count > 1}
        # Resolve aliases jointly. Two distinct local keys cannot be substituted
        # for a single library function even if they matched different motifs.
        for v in methods.values():
            if v["name"] in duplicate:
                v.update(compiler_candidate=False, route="repeated_alias")
        # The unresolved neighboring calls must also fit the proposed order.
        ordered = [[v["declaration"]] if v["compiler_candidate"] else v["declaration_candidates"]
                   for v in methods.values()]
        try:
            _physical.reduce_order(ordered, corpus.lib.ranks)
        except ValueError:
            for v in methods.values():
                if v["compiler_candidate"] and v["route"] != "declaration":
                    v.update(compiler_candidate=False, route="inconsistent_alias_order")
        cards[key] = dict(sha256=item["sha256"], select_target=item["static"]["select_target"],
                          methods=methods, methods_sha256=digest(methods), eligible=False,
                          whole_card=False, execution_verified=False)
    return cards


def totals(cards):
    stats = Counter(cards=len(cards), with_calls=0, calls=0, methods=0, unique_before_order=0,
                    unique_declarations=0, supported_aliases=0, adapter_required=0, conditional=0,
                    structural=0, compiler_candidates=0, with_structural=0, with_candidate=0, adapters_unused=0,
                    all_shared_structural=0, all_shared_candidates=0, unresolved=0)
    possible, blocked, names = Counter(), Counter(), Counter()
    for group in cards.values():
        methods = list(group["methods"].values())
        stats["with_calls"] += bool(methods)
        stats["methods"] += len(methods)
        enough = []
        for v in methods:
            calls = len(v["sites"])
            stats["calls"] += calls
            stats["unique_before_order"] += calls * int(len(v["pre_order_candidates"]) == 1)
            stats["unique_declarations"] += calls * int(len(v["declaration_candidates"]) == 1)
            stats["supported_aliases"] += calls * int(v["route"] in ("declaration", "conditional"))
            stats["adapter_required"] += calls * int((v["contract"] or {}).get("status") == "adapter_required")
            stats["adapters_unused"] += calls * int((v["contract"] or {}).get("unused_temporaries", False))
            enough.append(bool(v["compiler_candidate"]))
            if not v["compiler_candidate"]:
                reason = (v["contract"] or {}).get("status") or v["route"]
                if reason == "matched":
                    reason = "ambiguous_declaration" if v["declaration"] is None else v["route"]
                blocked[reason] += calls
                possible[tuple(v["declaration_candidates"])] += calls
                continue
            require(v["route"] in ("declaration", "conditional"), "unvalidated_alias")
            stats["structural" if v["route"] == "declaration" else "conditional"] += calls
            names[v["name"]] += calls
        direct = [v["route"] == "declaration" and v["compiler_candidate"] for v in methods]
        stats["with_candidate"] += any(enough)
        stats["with_structural"] += any(direct)
        stats["all_shared_structural"] += bool(direct) and all(direct)
        stats["all_shared_candidates"] += bool(enough) and all(enough)
    stats["compiler_candidates"] = stats["structural"] + stats["conditional"]
    stats["unresolved"] = stats["calls"] - stats["compiler_candidates"]
    require(stats["unresolved"] == sum(blocked.values()), "unbalanced_alias_counts")
    return dict(stats, blocked=dict(sorted(blocked.items())), methods_by_calls=dict(names.most_common()),
                remaining=[dict(declarations=list(ids), calls=n) for ids, n in possible.most_common()],
                eligible=False, execution_verified=False)
