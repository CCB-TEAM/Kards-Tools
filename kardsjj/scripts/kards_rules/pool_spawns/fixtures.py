"""Construct small mirrored fixtures from verified roster attributes, without ID lists."""
from .. import analysis, catalog_contexts, pool_choices, pool_trials
from ..bytecode import require
from ..inherited_actions.lineage import _reservation
from ..storage import digest
from .predict import BATTLE, EVENT, PREDICATE, Generation


def matches(row):
    return (row.get("kind") == "order" and set(row.get("entries", ())) == {EVENT}
            and {BATTLE, "GetRandomCard", "GetAllActiveStaticCards"} <= set(row.get("dependencies", ())))


def alternatives(rows, db, manifest):
    """A second pool using only same-build class flags. Never activate it silently."""
    cards = {}
    for key, entry in db["definitions"].items():
        item = rows[key]
        flag = _reservation(analysis.read_record(item, manifest), item)
        require(type(flag) is bool, "unreadable_reserve")
        cards[key] = dict(entry, reserved=flag)
    alternate = dict(db, definitions=cards)
    scopes = {(False, reserve): sorted(k for k, v in cards.items() if v["ordinary"] and
              (reserve or not v["reserved"])) for reserve in (False, True)}
    differences = sorted(k for k, v in cards.items() if v["reserved"] != db["definitions"][k]["reserved"])
    return alternate, scopes, differences


def _target(rows, db, kind):
    def score(k):
        return abs(rows[k]["cost"] - 2), len(db["definitions"][k]["keywords"]), k
    candidates = [k for k, r in rows.items() if r.get("is_data_only") and r["kind"] == kind
                  and db["definitions"][k]["category"] == "active" and db["definitions"][k]["ordinary"]
                  and not k.endswith(("_vet", "_bal", "_alt", "_gold"))
                  and not pool_choices._profile(db, rows, {}, k)[2]]
    require(candidates, "no_ordinary_witness")
    return min(candidates, key=score)


def scenarios(name, program, witnesses, seed):
    select = program["definition"]["selectTargetOnPlayedFromHand"]
    require(type(select) is bool and select == (PREDICATE in program.get("locals", {})), "target_signature")
    target = None
    if select:
        tests = [s.get("fn") for s in program["locals"][PREDICATE]]
        target = witnesses["infantry" if "IsInfantry" in tests else "tank"]
    seeds = list(dict.fromkeys((seed, 0, 1, 2, 3, 4)))
    for owner in (1, 2):
        base = dict(id=name, owner=owner, seed=seed, target=target, front=False, enemy=False, short=False)
        for i, value in enumerate(seeds):
            yield dict(base, seed=value, front=bool(target) and bool(i % 2))
        yield dict(base, short=True)
        if target:
            yield dict(base, enemy=True)
            other = next(k for k in witnesses.values() if k != target)
            yield dict(base, target=other, front=True)


def predict(program, db, scopes, case, alpines, priority=()):
    def evaluate(predicate):
        return Generation(program, db, scopes, case, alpines=alpines, priority=priority).inspect(predicate)
    gate = evaluate(True) if case["target"] else None
    positive = not case["short"] and (gate is None or gate["allowed"])
    return gate, evaluate(False) if positive else None


def compare(reference, alternative):
    gate, outcome = reference
    other_gate, other = alternative
    def choices(info):
        return [s["input"] for s in info["draws"]] if info else []
    def selections(info):
        return [s["selected"] for s in info["draws"]] if info else []
    return dict(gate_changed=bool(gate and gate["allowed"] != other_gate["allowed"]),
                list_changed=choices(outcome) != choices(other),
                result_changed=selections(outcome) != selections(other),
                alternate=selections(other), counts=[len(q) for q in choices(other)])


def prepare(names, rows, db, manifest, index, helpers, seed, priority=()):
    scopes = pool_trials._scopes(db)
    alternate, second, changes = alternatives(rows, db, manifest)
    require(second[False, True] == scopes[False, True], "alternative_membership")
    alpines = {k: "Alpine" in r["static"]["keywords"] for k, r in rows.items()}
    witnesses = {kind: _target(rows, db, kind) for kind in ("tank", "infantry")}
    programs, cases, unavailable = {}, [], {}
    required = set(witnesses.values())
    def load(key):
        row = rows[key]
        programs[key] = analysis.recompile(row, manifest, index, row["program_sha256"], helpers=helpers)
        return programs[key]
    for key in names:
        require(matches(rows[key]), "not_pool_generation")
        pg = load(key)
        required.add(key)
        for trial in scenarios(key, pg, witnesses, seed):
            try:
                expected = predict(pg, db, scopes, trial, alpines)
                control = predict(pg, alternate, second, trial, alpines)
                sensitivity = compare(expected, control)
                if priority and expected[1] and any(not d["skip"] for d in expected[1]["draws"]):
                    contrast = predict(pg, db, scopes, trial, alpines, priority)
                    sensitivity["priority_changed"] = compare(expected, contrast)["result_changed"]
                required.update(s["selected"] for case in (expected, control)
                                for s in (case[1] or {}).get("draws", ()))
                cases.append((trial, expected, sensitivity, control))
            except (ValueError, TypeError, IndexError, KeyError, AttributeError) as exc:
                unavailable.setdefault(key, []).append(dict(trial=trial, reason=str(exc)))
    for key in sorted(required - programs.keys()):
        if rows[key]["compiled"]:
            load(key)
    # Include Alpine on every static template, even ones not drawn in these
    # trials. It participates in a full-catalog filter before the first draw.
    entries, profiles, ir, issues = catalog_contexts._projection(db, rows, programs, rows)
    require(all((("Alpine" in p["keywords"]) if (p := profiles.get(k)) else False) == alpines[k]
                for k in alpines), "alpine_projection")
    contrast = [dict(e, reserved=alternate['definitions'][e['id']]['reserved']) for e in entries]
    return dict(cases=cases, entries=entries, issues=issues, programs=programs, ir=ir, changes=changes,
                alternate=contrast, second=second,
                unavailable=unavailable, scopes=scopes, witnesses=witnesses,
                projection_sha256=digest(entries), priority=list(priority))
