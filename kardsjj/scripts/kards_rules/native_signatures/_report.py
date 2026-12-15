"""Machine-readable, non-executable hints. Output positions never imply an effect."""
from collections import Counter
from itertools import combinations

from ..bytecode import require
from ..storage import digest
from . import _audit, _extract, _model


def aliases(corpus):
    entries = {}
    for name, template in sorted(corpus.aliases.items()):
        opcode, scope, arity = template.shape
        entries[name] = dict(opcode=opcode, scope=scope, arity=arity, cards=len(template.cards),
                             library=template.library, generated=list(template.positions),
                             annotations=[dict(outputs=list(d), cards=len(cards))
                                          for d, cards in sorted(template.reports.items())],
                             kinds={str(j): sorted(values) for j, values in sorted(template.kinds.items())},
                             stems=[dict(position=j, early=early, base=s, cards=len(cards))
                                    for (j, early), words in sorted(template.stems.items())
                                    for s, cards in sorted(words.items())])
    return entries


def _locals(method, alias):
    """A suffix of zero is part of the FName representation, never a literal '_0'."""
    result = []
    for site in method["sites"]:
        values = []
        for j in alias["generated"]:
            slot = site["variables"][j]
            require(slot and slot["temporary"], "native_output_not_local")
            options = [r for r in alias["stems"] if r["position"] == j and r["early"] is slot["early"]]
            if len(options) != 1 or options[0]["cards"] < 2:
                return None
            anchor = options[0]["base"]
            serial = slot["suffix"]
            require(type(serial) is int and serial >= 0, "invalid_native_serial")
            value = anchor if not serial else anchor + "_" + str(serial-1)
            values.append(dict(parameter=j if j < method["arity"] else None, index=slot["index"],
                               suffix=serial, base=anchor, name=value, kind=site["parameters"][j][1]))
        result.append(dict(routine=site["routine"], pc=site["pc"], values=values))
    return result


def _status(prediction, validation):
    opt, route = prediction.candidate, prediction.route
    if not opt:
        return ("order_conflict" if not prediction.consistent else
                "multiple" if prediction.ranked else "no_matching_signature")
    if not opt.consistent:
        return "annotation_conflict"
    if opt.extra:
        return "other_generated_arguments"
    if prediction.support < 2:
        return "insufficient_cards"
    if not _audit.supported(validation, route, opt.name):
        return "failed_or_insufficient_holdouts"
    return "supported"


def _conflicts(groups, predictions, corpus):
    """Avoid merging two viable conditional proposals into an impossible joint assignment."""
    excluded = set()
    for (i, left), (j, right) in combinations(predictions.items(), 2):
        a, b = left.candidate, right.candidate
        if not a or not b or left.support < 2 or right.support < 2:
            continue
        if corpus.compatible(a, b, groups[i], groups[j], frozenset()):
            continue
        for idx, p in ((i, left), (j, right)):
            if p.route in (*_model.CONTEXT, "neighbor"):
                excluded.add(idx)
    return excluded


def render(pending, corpus, validation, labels):
    groups = {}
    for key, (item, select_target, imports) in sorted(pending.items()):
        predictions = dict(corpus.predict(imports))
        excluded = _conflicts(imports, predictions, corpus)
        methods = {}
        for i, g in sorted(imports.items()):
            p = predictions[i]
            possible = _audit.consensus(p.typed)
            status = "incompatible_proposals" if i in excluded else _status(p, validation)
            opt = p.candidate
            method = dict(opcode=g.opcode, scope=g.scope, arity=g.arity, library_index=g.library,
                          events=g.events, overrides=g.overrides, sites=_extract.trace(g),
                          typed=sorted(o.name for o in p.typed), ranked=sorted(o.name for o in p.ranked),
                          assignment=g.assigned, consensus_outputs=list(possible) if possible is not None else None,
                          order_consistent=p.consistent, evidence=p.route, support=p.support,
                          hypothesis=opt.name if opt else None, status=status, name=None, outputs=None,
                          library=None, locals=[], route=None, compiler_candidate=False,
                          eligible=False, execution_verified=False)
            if status == "supported":
                values = _locals(method, labels[opt.name])
                if values is None:
                    method["status"] = "insufficient_stem_support"
                else:
                    route = p.route if p.route in ("loop", "typed", "rank") else "conditional"
                    method.update(route=route, name=opt.name, outputs=list(opt.outputs),
                                  library=opt.library, locals=values, compiler_candidate=True)
            methods[str(i)] = method
        groups[key] = dict(sha256=item["sha256"], select_target=select_target, methods_sha256=digest(methods),
                           methods=methods, whole_card=False, eligible=False, execution_verified=False)
    return groups


def totals(groups):
    counts = Counter(targets=len(groups), cards_with_imports=0, symbols=0, calls=0, candidates=0,
                     candidate_calls=0, structural_calls=0, conditional_calls=0, candidate_cards=0,
                     complete_import_sets=0, boolean_calls=0, candidate_boolean_calls=0,
                     annotation_consensus=0, consensus_boolean_calls=0, named_local_outputs=0,
                     conflicts=0, assigned_calls=0)
    statuses, routes, opcodes, matched = Counter(), Counter(), Counter(), Counter()
    for row in groups.values():
        methods = row["methods"]
        named = sum(m["compiler_candidate"] for m in methods.values())
        counts["symbols"] += len(methods)
        counts["candidates"] += named
        counts["candidate_cards"] += bool(named)
        counts["complete_import_sets"] += bool(named and named == len(methods))
        counts["cards_with_imports"] += bool(methods)
        counts["conflicts"] += any(not m["order_consistent"] for m in methods.values())
        for method in methods.values():
            n = len(method["sites"])
            opcode = f"0x{method['opcode']:02x}"
            counts["calls"] += n
            counts["assigned_calls"] += n * method["assignment"]
            opcodes[opcode] += n
            statuses[method["status"]] += n
            outputs = method["consensus_outputs"]
            positions = [method["arity"]] if method["assignment"] else outputs or []
            booleans = sum(any(site["parameters"][j][1] == "bool" for j in positions) for site in method["sites"])
            counts["boolean_calls"] += booleans
            if outputs is not None:
                counts["annotation_consensus"] += n
                counts["consensus_boolean_calls"] += booleans
            if method["compiler_candidate"]:
                matched[opcode] += n
                counts["candidate_calls"] += n
                counts["candidate_boolean_calls"] += sum(any(v["kind"] == "bool" for v in s["values"])
                                                         for s in method["locals"])
                counts["named_local_outputs"] += sum(len(s["values"]) for s in method["locals"])
                counts["conditional_calls" if method["route"] == "conditional" else "structural_calls"] += n
                routes[method["evidence"]] += n
    return dict(counts, status_calls=dict(statuses), evidence_calls=dict(routes), opcode_calls=dict(opcodes),
                candidate_opcode_calls=dict(matched))


def reconstruct(proof, item, *, allow_context=False):
    """For a caller that has already checked the complete proof hash, recheck this one group."""
    key = item["id"]
    require(type(allow_context) is bool and proof["binding_scope"] == "native_imports_only"
            and proof["eligible"] is proof["execution_verified"] is proof["default_enabled"] is False
            and item.get("steam_build", proof["source"]["steam_build"]) == proof["source"]["steam_build"]
            and key in proof["groups"], "unreviewed_native_target")
    group = proof["groups"][key]
    require(group["sha256"] == item["sha256"] and group["methods_sha256"] == digest(group["methods"])
            and group["whole_card"] is group["eligible"] is group["execution_verified"] is False,
            "changed_native_target")
    result, addresses, names = {}, set(), set()
    for raw, m in group["methods"].items():
        index, op = int(raw), m["opcode"]
        require(op in (0x1c, 0x68) and index < 0 and raw == str(index) and m["sites"]
                and m["eligible"] is m["execution_verified"] is False, "invalid_native_import")
        for site in m["sites"]:
            location = site["routine"], site["pc"]
            require(location not in addresses and len(site["parameters"]) == len(site["variables"])
                    == m["arity"] + int(m["assignment"]), "duplicated_or_changed_native_use")
            addresses.add(location)
        if not m["compiler_candidate"]:
            continue
        name, route, evidence = m["name"], m["route"], m["evidence"]
        alias = proof["aliases"][name]
        require(name not in names and m["status"] == "supported" and name == m["hypothesis"]
                and name in m["ranked"] and set(m["ranked"]) <= set(m["typed"])
                and alias["cards"] >= m["support"] >= 2 and alias["opcode"] == op
                and alias["scope"] == m["scope"] and alias["arity"] == m["arity"]
                and alias["library"] == m["library"] and bool(m["library"]) == bool(m["library_index"])
                and type(m["assignment"]) is bool and m["assignment"] == m["scope"].endswith("_assigned")
                and _audit.supported(proof["validation"], evidence, name), "unvalidated_native_candidate")
        names.add(name)
        require((route == "loop" and evidence == route and m["typed"] == [name]
                 and name in {s["loop"] for s in m["sites"]} and all(s["loop"] in (None, name) for s in m["sites"]))
                or (m["order_consistent"] and ((route == "typed" and evidence == route and m["typed"] == [name])
                    or (route == "rank" and evidence == route and m["ranked"] == [name])
                    or (route == "conditional" and evidence in (*_model.CONTEXT, "neighbor")))),
                "inconsistent_native_route")
        expected = [*m["outputs"], *([m["arity"]] if m["assignment"] else [])]
        require(len(alias["annotations"]) == 1 and m["outputs"] == alias["annotations"][0]["outputs"]
                and alias["generated"] == expected and m["locals"] == _locals(m, alias),
                "changed_native_destinations")
        if allow_context or route != "conditional":
            result[op, index] = dict(name=name, library=m["library"], outputs=m["outputs"],
                                     assignment=m["assignment"], sites=m["sites"], locals=m["locals"],
                                     evidence=evidence, conditional=route == "conditional",
                                     eligible=False, execution_verified=False)
    return result
