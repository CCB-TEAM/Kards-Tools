"""Receipt-level evidence for local predicates, never a grade for a card.

plan(cards, index) limits expensive recompilation to likely candidates. Pass the
freshly recompiled programs to run(programs, cards), which checks their hashes
and invokes the actual offline KLink query APIs twice in new processes.
"""
from collections import Counter, defaultdict
import re

from .. import kernel_bridge as bridge
from ..alignment import HOME
from ..bytecode import require
from ..storage import canonical, digest
from . import _driver
from .predict import predict, shape
from .scenes import COST, DAMAGE, FORMALS, HAND, PLAY, generate, source


def _rows(cards):
    if isinstance(cards, dict):
        require(all(key == row["id"] for key, row in cards.items()), "wrong_card_key")
        return cards
    rows = {}
    for card in cards:
        name = card["id"]
        require(name not in rows, "duplicate_card")
        rows[name] = card
    return rows


def _candidate(row):
    return (row.get("grade") == "red" and row.get("compiled") is True
            and row.get("category") in ("active", "reserved", "spawnable")
            and row.get("official_status") == "matched" and row.get("parent_verified") is True
            and re.fullmatch(r"card_(?:event|unit)_[A-Za-z0-9_]+", row["id"]))


def plan(cards, index):
    """A symbol-index hint only. The recompiled local body remains authoritative."""
    selected = {}
    for name, row in _rows(cards).items():
        if _candidate(row):
            queries = [q for q in FORMALS if q in index.get(name, {}).get("locals", {})]
            if queries:
                selected[name] = queries
    return selected


def _check(receipt, second, expected, seed):
    require(canonical(receipt) == canonical(second), "replay_changed")
    require("error" not in receipt, "host_exception")
    require(receipt["handled"] is True and receipt["unchanged"] is True and receipt["pending"] is False
            and receipt["scripted"] is False and type(receipt["programs_executed"]) is int
            and receipt["programs_executed"] == 1, "unexpected_dispatch")
    require(all(type(receipt[k]) is int for k in ("seed", "consumed_count", "actions", "faults"))
            and receipt["seed"] == seed & 0xFFFFFFFF and receipt["consumed_count"] == 0
            and receipt["actions"] == 0 and receipt["faults"] == 0 and not receipt["unimplemented_calls"]
            and not receipt["unsupported_ops"] and not receipt["variant_fallbacks"]
            and not receipt["diagnostics"], "dirty_runtime")
    for field, value in expected.items():
        require(canonical(receipt[field]) == canonical(value), "mismatch:" + field)


def _evidence(steps, query, checks, runs, seed):
    key = FORMALS[query][1][0]
    outputs = defaultdict(set)
    distinct = {}
    reads, costs, covered = set(), defaultdict(list), set()
    for index, variant, expected in checks:
        first = runs[0][index]
        try:
            _check(first, runs[1][index], expected, seed)
        except ValueError as exc:
            # The disagreement is useful as a regression case, but neither
            # side establishes the actual game result. Keep no raw game text.
            if str(exc).startswith("mismatch:"):
                blocked = _blocked(str(exc))
                observed = first["returns"][0]["outputs"][key]
                blocked["counterexample"] = dict(owner=expected["before"]["active"],
                                                 target=expected["target"], inputs=variant,
                                                 expected=expected["returns"][0]["outputs"][key],
                                                 actual=observed if type(observed) in (bool, int) else None)
                return blocked
            raise
        covered.update(first["trace"])
        owner = first["before"]["active"]
        value = first["returns"][0]["outputs"][key]
        for slot in first["writes"]:
            name = slot["fn"]
            reads.add(name)
            if name in COST:
                require(slot["receiver"] == first["target"] == 51, "wrong_cost_receiver")
                costs[name].append((owner, variant, value, slot["value"]))
        # Missing targets and synthetic out-of-game costs are diagnostic controls
        # only. They cannot by themselves prove either side of a condition.
        if variant.get("cost", 2) > 99 or first["target"] is None and "GetTargetedCard" in reads:
            continue
        outputs[owner].add(value)
        distinct.setdefault(value, dict(owner=owner, target=first["target"], inputs=variant,
                                        value=value, path=first["trace"]))
    require(set(outputs) == {1, 2} and outputs[1] == outputs[2], "unbalanced_mirrors")
    changing = len(outputs[1]) > 1
    literal = (query == DAMAGE and len(outputs[1]) == 1 and min(outputs[1]) > 0
               and steps[0]["op"] == "set" and steps[0]["dst"] == "damage"
               and steps[0]["src"] == {"int": min(outputs[1])} and all(x["op"] == "return" for x in steps[1:]))
    required = {s["i"] for s in steps if s["op"] not in ("return", "jump")}
    unseen = sorted(required - covered)
    if unseen:
        status = "partial_paths"
    elif changing:
        status = "conditional"
    elif literal:
        status = "explicit_constant"
    else:
        status = "no_signal"
    cost_proofs = {}
    for fn, entries in costs.items():
        for owner in (1, 2):
            # Freeze every synthetic detail other than the cost itself.
            pairs, edge = defaultdict(set), False
            for side, variant, value, actual in entries:
                if owner != side or variant["kind"] != "infantry":
                    continue
                if variant.get("cost", 2) == 103:
                    edge = actual == (99 if fn == COST[0] else 103)
                else:
                    pairs[digest({k: v for k, v in variant.items() if k != "cost"})].add(value)
            require(edge and any(len(group) > 1 for group in pairs.values()), "cost_did_not_control_result")
        cost_proofs[fn] = dict(read_count=len(entries), raw=103, actual=99 if fn == COST[0] else 103)
    return dict(status=status, query_verified=status in ("conditional", "explicit_constant"),
                samples=len(checks), replay_equal=True, outputs=sorted(outputs[1]),
                reads=sorted(reads), costs=cost_proofs, examples=list(distinct.values()), missing_pc=unseen,
                host_restored_override=any(s.get("dst_scope") == "instance" for s in steps),
                observations_sha256=digest([runs[0][i] for i, _, _ in checks]))


def _blocked(reason):
    return dict(status="blocked", query_verified=False, reason=reason)


def _summary(results):
    methods = [e for item in results.values() for e in item.values()]
    return dict(cards=len(results), methods=len(methods), samples=sum(e.get("samples", 0) for e in methods),
                by_status=dict(Counter(e["status"] for e in methods)),
                by_query={q: dict(Counter(item[q]["status"] for item in results.values() if q in item))
                          for q in FORMALS},
                cards_with_evidence=sum(any(e["query_verified"] for e in item.values()) for item in results.values()),
                cost_methods=dict(Counter(fn for e in methods if e["query_verified"] for fn in e.get("costs", {}))),
                whole_cards_verified=0, live_verified=0)


def run(programs, cards, *, seed=1, home=HOME):
    """Check all three query types present in supplied current red-card programs."""
    bridge._explicit_names(programs, seed)
    rows = _rows(cards)
    selected = plan(rows, programs)
    results = {name: {} for name in selected}
    profiles, payload, scenes, staged = {}, {}, [], {}
    for name, queries in sorted(selected.items()):
        program, row = programs[name], rows[name]
        for query in queries:
            try:
                require(digest(program) == row["program_sha256"], "program_changed")
                face = source(row, program)
                steps = shape(program, query)
                checks = []
                pending = []
                for variant, scene in generate(face, query, steps, profiles):
                    predicted = predict(scene, profiles, steps)
                    checks.append((len(scenes) + len(pending), variant, predicted))
                    pending.append(scene)
                staged[name, query] = steps, checks
                scenes.extend(pending)
                body = payload.setdefault(name, dict(locals={}, local_inputs={}, local_outputs={}))
                for field in body:
                    body[field][query] = program[field][query]
            except ValueError as exc:
                results[name][query] = _blocked(str(exc))
            except (KeyError, TypeError, IndexError, AttributeError):
                results[name][query] = _blocked("malformed_method")
    signature = None
    if scenes:
        used = {c["name"] for s in scenes for c in s["cards"]}
        runs, signature = _driver.invoke(bridge._home(home), seed, payload, [profiles[n] for n in sorted(used)], scenes)
        require(len(runs) == 2 and all(len(r) == len(scenes) for r in runs), "incomplete_replay")
        for (name, query), (steps, checks) in staged.items():
            try:
                results[name][query] = _evidence(steps, query, checks, runs, seed)
            except ValueError as exc:
                results[name][query] = _blocked(str(exc))
            except (KeyError, TypeError, IndexError, AttributeError):
                results[name][query] = _blocked("malformed_receipt")
    for name, items in results.items():
        for evidence in items.values():
            evidence.update(program_sha256=rows[name].get("program_sha256"), static_sha256=rows[name].get("sha256"),
                            scope="synthetic_local_query", live_verified=False, effect_verified=False,
                            depends_on_symbols=True, inferred_defaults=rows[name].get("inferred_defaults"))
    return dict(build="27198077", seed=seed, probe_sha256=signature, summary=_summary(results), results=results)
