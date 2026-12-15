"""Check scoped static card reads in isolated KLink, never grade a card effect.

run(pool) compares the same catalog under old and candidate set/reserve gates.
observe(pool, programs) additionally enters the supplied explicit functions on a
fresh in-memory self, outside normal play. It returns actual reads and choices.
"""
from .. import catalog, pool as static
from ..alignment import HOME
from ..storage import digest
from . import _driver


ACTIVE = "GetAllActiveStaticCards"
ALL = "GetAllStaticCards"
CHOOSE = "GetChooseSpawnCards"
SCOPES = ((False, False), (False, True), (True, False), (True, True))


def _checked(pool):
    """Recheck the immutable roster at the .NET boundary, including exact suffixes."""
    build = pool.get("build")
    if (pool.get("complete") is not True or pool.get("issues") or build not in static.POOL_ID
            or pool.get("categories") != static.COUNTS[build]):
        raise ValueError("unknown_or_incomplete_pool")
    cards = pool["definitions"]
    snapshot = catalog.load_snapshot(build)
    if not snapshot.get("available") or snapshot["sha256"] != pool.get("catalog_sha256"):
        raise ValueError("unbound_pool_catalog")
    roster = {x["id"]: x for x in snapshot["cards"]}
    if proof := pool.get("rarity_evidence"):
        from ..rarity import comparison
        actual = comparison(build, snapshot["sha256"], roster, cards)
        if any(proof.get(k) != v for k, v in actual.items()):
            raise ValueError("rarity_evidence_changed")
    identity = digest(sorted(tuple(x[k] for k in (*static.IDENTITY, "reserved")) for x in roster.values()))
    if identity != static.POOL_ID[build] or cards.keys() != roster.keys():
        raise ValueError("pool_roster_conflict")
    entries = []
    for name in sorted(roster):
        card, face = cards[name], roster[name]
        edition = static.EDITION_NAMES.get(face["edition"], face["edition"])
        category = ("spawnable" if edition == "OnlySpawnable" else "reserved" if face["reserved"] else "active")
        required = {k: face[k] for k in (*static.IDENTITY, "reserved", *static.FACE) if k in face}
        required.update(card_set=edition, category=category, is_unit=face["kind"] in static.UNIT,
                        ordinary=edition not in ("Special", "OnlySpawnable"))
        uncertain = pool["unknown"].get(name, {})
        if any(k in uncertain or type(card.get(k)) is not type(v) or card[k] != v for k, v in required.items()):
            raise ValueError("unverified_projection")
        entries.append({key: card[key] for key in ("id", "reserved", "card_set", *static.FACE, "rarity")
                        if key in card and key not in uncertain})
    return entries


def _scopes(pool):
    """Independent reference from official status; do not use the legacy lists."""
    result = {}
    for special, reserve in SCOPES:
        categories = ["active"] + ["reserved"] * reserve + ["spawnable"] * special
        check = static.query(pool, {} if special else {"ordinary": True}, categories=categories)
        if not check["ok"]:
            raise ValueError("ambiguous_membership")
        result[special, reserve] = sorted(check["ids"])
    return result


def _compare(groups, scopes):
    if [(r["special"], r["reserve"]) for r in groups] != list(SCOPES):
        raise ValueError("missing_pool_matrix")
    result = []
    for row in groups:
        special, reserve = row["special"], row["reserve"]
        expected, got = scopes[special, reserve], row["ids"]
        result.append(dict(special=special, reserve=reserve, expected=len(expected), count=len(got),
                           missing=len(set(expected)-set(got)), extra=len(set(got)-set(expected)),
                           duplicates=len(got)-len(set(got)), ordered_sha256=digest(got),
                           repeat=row["repeat"], matched=(got == expected and row["repeat"] is True)))
    return result


def _calls(steps):
    return [s for s in steps if s.get("op") == "call" and s.get("fn") in (ACTIVE, ALL)]


def _targets(name, program):
    blocks = []
    if _calls(program.get("steps", ())):
        blocks.extend((key, False, program["steps"]) for key in program.get("entrypoints", {}))
    blocks.extend((key, True, steps) for key, steps in program.get("locals", {}).items() if _calls(steps))
    return [(dict(id=name, function=fn, local=local), steps) for fn, local, steps in blocks]


def _out(step, index):
    args = step.get("args") or []
    if len(args) == index + 1 and args[index].get("scope") == "local":
        slot = args[index].get("var")
        if slot and step.get("outs") == [dict(param=index, slot=slot)]:
            return slot
    return None


def _binding(name, reserved, steps, flags, raw):
    """Accept literal flags or a verified IsCardReserved(self.name) output only."""
    candidates = [s for s in _calls(steps) if s["i"] == raw["index"] and s["fn"] == ACTIVE]
    if len(candidates) != 1 or raw["written"] is not True or not raw["slot"] or _out(candidates[0], 2) != raw["slot"]:
        return False
    a, b, _ = candidates[0]["args"]
    if (type(raw["special"]) is not bool or type(raw["reserve"]) is not bool
            or set(a) != {"bool"} or a["bool"] is not raw["special"]):
        return False
    if set(b) == {"bool"} and b["bool"] is raw["reserve"]:
        return True
    if raw["reserve"] is not reserved or set(b) != {"var", "scope"} or b["scope"] != "local" or not b["var"]:
        return False
    writes = [f for f in flags if f["slot"] == b["var"]]
    if (len(writes) != 1 or writes[0]["written"] is not True or writes[0]["name"] != name
            or writes[0]["value"] is not reserved):
        return False
    producer = [s for s in steps if s["i"] == writes[0]["index"] and s.get("fn") == "IsCardReserved"]
    return (len(producer) == 1 and _out(producer[0], 1) == b["var"]
            and producer[0]["args"][0] == {"var": "name", "scope": "instance"})


def _interpret(pool, scopes, row, steps, matrix_ok):
    name = row["id"]
    reads = []
    for raw in row["reads"]:
        flags = raw["special"], raw["reserve"]
        bound = _binding(name, pool["definitions"][name]["reserved"], steps, row["flags"], raw)
        ids = raw["ids"]
        reads.append(dict(index=raw["index"], slot=raw["slot"], special=flags[0], reserve=flags[1],
                          bound=bound, count=len(ids or []), ordered_sha256=digest(ids),
                          matched=bool(matrix_ok and bound and ids == scopes.get(flags))))
    clean = not any(row[k] for k in ("error", "faults", "unsupported", "missing", "diagnostics"))
    result = dict(function=row["function"], local=row["local"], reads=reads, flags=row["flags"],
                  steps=row["steps"], clean=clean, read_matched=clean and bool(reads) and all(r["matched"] for r in reads),
                  issues={k: row[k] for k in ("error", "faults", "unsupported", "missing", "diagnostics") if row[k]},
                  choice_matched=False)
    if row["choice"] is not None:
        from .filters import compare
        result["choice"] = row["choice"]
        result["choice_output_written"] = row["raw_choice"] == row["choice"]
        if result["read_matched"] and result["choice_output_written"] and len(reads) == 1:
            result["filters"] = compare(pool, steps, reads[0], row["choice"])
            result["choice_matched"] = result["filters"]["matched"]
    return result


def run(pool, *, home=HOME, seed=27198077):
    """Compare real dispatch membership and ordering in the four flag combinations."""
    return observe(pool, {}, home=home, seed=seed)


def observe(pool, programs, *, home=HOME, seed=27198077):
    """programs maps exact official IDs to freshly recompiled IR, never inherited KLink IR."""
    report = dict(build=pool.get("build"), seed=seed, scope="official_snapshot", experimental=True,
                  card_verified=False, live_equivalent=False, eligible=False, matrix_matched=False,
                  direct_entry=True, selection_verified=False, read_matches=0, choice_matches=0,
                  all_static_matched=False, results={}, issues=[])
    try:
        entries = _checked(pool)
        scopes = _scopes(pool)
    except (TypeError, KeyError, AttributeError, ValueError, OSError) as exc:
        report["issues"].append(str(exc) if type(exc) is ValueError else "invalid_pool")
        return report
    selected, plan = {}, []
    for name, program in programs.items():
        row = report["results"][name] = dict(read_matched=False, choice_matched=False,
                                             card_verified=False, trials=[], issues=[])
        if name not in pool["definitions"]:
            row["issues"].append("not_in_snapshot")
            continue
        try:
            targets = _targets(name, program)
            row["program_sha256"] = digest(program)
            row["explicit_calls"] = sum(len(_calls(b)) for b in (program.get("steps", ()),
                                                                   *program.get("locals", {}).values()))
        except (TypeError, ValueError, KeyError, AttributeError):
            row["issues"].append("invalid_program")
            continue
        if not targets:
            row["issues"].append("no_explicit_entry")
            continue
        if any(s["fn"] == ALL for _, block in targets for s in _calls(block)):
            row["issues"].append("GetAllStaticCards_unsupported")
            continue
        selected[name] = {k: v for k, v in program.items() if k != "definition"}
        plan.extend(targets)
    output, signature = _driver.invoke(static._local(home), seed, entries, [t for t, _ in plan], selected)
    candidate = _compare(output["candidate"]["groups"], scopes)
    database_match = output["database"] == sorted(pool["definitions"])
    report.update(driver_sha256=signature, catalog_sha256=pool["catalog_sha256"],
                  projection_sha256=digest(entries), count=len(entries), database_matched=database_match,
                  matrix_matched=database_match and all(g["matched"] for g in candidate), candidate=candidate,
                  legacy_gates=_compare(output["legacy"]["groups"], scopes),
                  all_static_implemented=output["candidate"]["all_static_implemented"])
    if not report["matrix_matched"]:
        report["issues"].append("candidate_roster_mismatch")
    for (target, steps), item in zip(plan, output["observations"], strict=True):
        if any(item[k] != v for k, v in target.items()):
            raise ValueError("pool_trial_mismatch")
        row = report["results"][item["id"]]
        row["trials"].append(_interpret(pool, scopes, item, steps, report["matrix_matched"]))
    for row in report["results"].values():
        # One reached call is useful evidence, never a claim about every path.
        row["read_matched"] = any(t["read_matched"] for t in row["trials"])
        row["choice_matched"] = any(t["choice_matched"] for t in row["trials"])
    report.update(read_matches=sum(t["read_matched"] for t in report["results"].values()),
                  choice_matches=sum(t["choice_matched"] for t in report["results"].values()))
    return report
