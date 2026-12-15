"""Mirror real parent actions, withhold target definitions and audit the immediate transformation."""
from collections import Counter, defaultdict

from .. import alignment, inventory, kernel_bridge as bridge, more_helpers, pool, static_evidence
from ..bytecode import require
from ..storage import digest
from ..veteran_contexts import _restores
from . import _driver, declarations, evidence, fixtures
from .declarations import CONVERT, inspect_signatures


MODES = ("native", "native")
TAG_MODES = ("tag0", "tag1", "tag0")


def context_info(home=alignment.HOME):
    return dict(driver_sha256=_driver.signature(bridge._home(home)), modes=list(MODES), tag_modes=list(TAG_MODES))


def _mirror(sample):
    side = sample["scene"]["owner"]
    data = sample["settlement"]
    actor = lambda n: 3-n if side == 2 and n in (1, 2) else n

    def zone(value):
        return {1: 2, 2: 1, 3: 4, 4: 3, 5: 6, 6: 5}.get(value, value) if side == 2 else value

    return digest([sample["target"], data["selected"], data["created"], data["template"], data["cursor"],
                   data["credits"], [dict(c, owner=actor(c["owner"]), zone=zone(c["zone"])) for c in data["receipts"]],
                   [{**m, "from": zone(m["from"]), "to": zone(m["to"])} for m in data["moved"]]])


def _pair(group):
    collected = defaultdict(list)
    for row in group["samples"]:
        case = row["scene"]
        row.update(accepted=False, grade="red")
        row.pop("mirror_sha256", None)
        collected[(case["mode"], case["zone"], case["witness"])].append(row)
    for (mode, _, witness), pair in collected.items():
        if not any(r["checked"] for r in pair):
            continue
        try:
            require(len(pair) == 2 and {r["scene"]["owner"] for r in pair} == {1, 2}
                    and all(r["checked"] and not r["issues"] for r in pair), "unconfirmed_mirror")
            if mode in {"target", "observe"}:
                negative = collected.get((mode, "hq" if mode == "target" else "opposing", witness), [])
                require(len(negative) == 2 and {r["scene"]["owner"] for r in negative} == {1, 2}
                        and all(r["negative_verified"] and not r["issues"] for r in negative),
                        "unconfirmed_negative")
            stamp = _mirror(pair[0])
            require(stamp == _mirror(pair[1]), "opposing_settlement_mismatch")
            for sample in pair:
                sample.update(accepted=True, grade="yellow", mirror_sha256=stamp)
        except declarations.ERRORS as exc:
            for sample in pair:
                sample["issues"].append(str(exc) or "missing_mirror")
    samples = group["samples"]
    count = sum(s["accepted"] for s in samples)
    group.update(accepted=bool(count), accepted_count=count, checked_count=sum(s["checked"] for s in samples),
                 observed=sum(s["transition_observed"] for s in samples))


def _group(name, rows):
    row = rows.get(name, {})
    base = {k: row[k] for k in ("trial", "histories", "contexts", "triggers", "scenes", "actions") if row.get(k)}
    return dict(name=name, baseline=dict(grade=row.get("grade"), executable=row.get("executable"),
                sections=sorted(base), sha256=digest(base)), samples=[], status="no_current_definition",
                accepted=False, eligible=False, effect_verified=False, output_verified=False, ok=False)


def summary(result):
    groups = result["groups"]
    rows = [s for g in groups.values() for s in g["samples"]]
    passed = [s for s in rows if s["accepted"]]
    return dict(tested=len(groups), cases=len(rows), observed=sum(s["transition_observed"] for s in rows),
                checked=sum(s["checked"] for s in rows), accepted=len(passed), mirrors=len(passed)//2,
                effect_cards=sum(g["accepted"] for g in groups.values()),
                negative=sum(s["negative_verified"] for s in rows),
                templates=len({s["settlement"]["template"] for s in passed}),
                converted=sum(len(s["settlement"]["created"]) for s in passed),
                events=dict(Counter(s["target"]["event"] for s in passed)),
                issues=dict(Counter(i for s in rows for i in s["issues"])),
                interventions=sum("scalar" in s["experiment"] for s in passed),
                unavailable={k: g["status"] for k, g in groups.items() if not g["samples"]},
                effect_verified=False, output_verified=False)


def _execute(home, seed, prepared, cases):
    scenes = [arm for case in cases for arm in (case, dict(case, enabled=False), dict(case, muted=True))]
    tagged = [case for case in cases if case["mode"] == "deck"]
    inputs = prepared["programs"]
    identity = _driver.signature(home)
    if not scenes:
        return [], identity, {}

    def run(request, modes):
        batch, actual = _driver.invoke(home, seed, prepared["definitions"], request, inputs,
                                       prepared["options"], modes=modes)
        require(actual == identity and len(batch) == len(modes)
                and all(len(b["cases"]) == len(request) for b in batch), "incomplete_conversion_run")
        return batch

    native = run(scenes, MODES)
    trials = run(tagged, TAG_MODES) if tagged else []
    restores = _restores(native + trials, inputs)
    index = {digest(scene): i for i, scene in enumerate(tagged)}
    samples = []
    for i, case in enumerate(cases):
        arms = [[r["cases"][3*i+j] for r in native] for j in range(3)]
        perturb = [r["cases"][index[digest(case)]] for r in trials] if case["mode"] == "deck" else []
        samples.append(evidence.assess(case, *arms, perturb, prepared, seed))
    return samples, identity, restores


def observe(cards, catalog, helpers, *, seed, manifest=inventory.STEAM, home=alignment.HOME, targets=None):
    """Return additional observations only. The old failed trial and the input records stay intact."""
    manifest, home = pool._local(manifest), pool._local(home)
    declaration = inspect_signatures(manifest)
    require(helpers["source"] == declaration["source"], "wrong_shared_source")
    db = pool.build_pool(cards, catalog, home=home)
    require(db["build"] == declaration["source"]["steam_build"] and db["complete"], "incomplete_catalog")
    rows = {r["id"]: r for r in cards}
    candidates = {name for name, row in rows.items() if row.get("compiled") and row.get("official_id")
                  and CONVERT in row.get("dependencies", ())}
    if targets is None:
        targets = [n for n in candidates if not rows[n].get("executable")]
    keys = sorted(bridge._explicit_names(targets, seed))
    require(len(set(keys)) == len(keys), "duplicate_source")
    groups = {n: _group(n, rows) for n in keys}
    prepared = declarations.prepare([n for n in keys if n in candidates], rows, db, manifest, home, helpers)
    cases = fixtures.plan(prepared)
    checked, identity, restored = _execute(home, seed, prepared, cases)
    for key, issue in prepared["failed"].items():
        groups[key]["status"] = issue
    for item in checked:
        group = groups[item["scene"]["name"]]
        group.update(status="sampled")
        group["samples"].append(item)
    for group in groups.values():
        _pair(group)
    require(inventory._build(manifest) == db["build"] and static_evidence.load_reference(home)["pinned"]
            and alignment.load_index(home)[1] == more_helpers.IR_DIGEST, "conversion_inputs_changed")
    result = dict(build=db["build"], seed=seed, groups=groups, driver_sha256=identity,
                  programs_sha256=digest(prepared["programs"]), definitions_sha256=digest(prepared["definitions"]),
                  catalog_sha256=db["catalog_sha256"], declaration=declaration, restored_returns=restored,
                  witnesses=prepared["options"], unavailable=prepared["failed"], mode_order=list(MODES),
                  perturbation_order=list(TAG_MODES), registration_inferred=True, live_verified=False,
                  eligible=False, effect_verified=False, output_verified=False)
    result["summary"] = summary(result)
    return result
