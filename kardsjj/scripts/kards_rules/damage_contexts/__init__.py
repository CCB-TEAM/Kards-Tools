"""Paired one-directional damage transactions, not a test of attack legality."""
from collections import Counter

from .. import alignment, inventory, kernel_bridge as bridge, more_helpers, pool, static_evidence
from ..bytecode import require
from ..storage import digest
from ..veteran_contexts import _restores
from . import _driver, evidence, fixtures


MODES = ("native", "native")
TRIALS = ("display0", "display1", "display0")


def context_info(home=alignment.HOME):
    return dict(driver_sha256=_driver.signature(bridge._home(home)), modes=list(MODES),
                perturbation_order=list(TRIALS), callbacks=list(fixtures.EVENTS))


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
    numeric = [s for s in passed if s["target"]["numeric"]]
    return dict(tested=len(groups), cases=len(rows), observed=sum(s["transition_observed"] for s in rows),
                checked=sum(s["checked"] for s in rows), accepted=len(passed), mirrors=len(passed)//2,
                effect_cards=sum(g["accepted"] for g in groups.values()),
                negative=sum(s["negative_verified"] for s in rows), numeric=len(numeric),
                numeric_cards=len({s["scene"]["name"] for s in numeric}),
                notifications=len(passed)-len(numeric),
                notification_cards=len({s["scene"]["name"] for s in passed if not s["target"]["numeric"]}),
                outputs=dict(Counter(c["return_status"] for s in passed for c in s["target"]["calls"]
                                     if c.get("return_status"))),
                events=dict(Counter(s["target"]["event"] for s in passed)),
                issues=dict(Counter(i for s in rows for i in s["issues"])),
                interventions=sum(bool(s["experiment"]["trials"]) for s in passed),
                unavailable={k: g["status"] for k, g in groups.items() if not g["samples"]},
                effect_verified=False, output_verified=False)


def _execute(home, seed, data, cases, helpers):
    identity = _driver.signature(home)
    if not cases:
        return [], identity, {}
    inputs = data["staged"]
    arms = [arm for case in cases for arm in (case, dict(case, enabled=False))]

    def run(requests, modes, definitions=None):
        batch, actual = _driver.invoke(home, seed, definitions or list(data["definitions"].values()),
                                       requests, inputs, modes=modes)
        require(actual == identity and len(batch) == len(modes)
                and all(len(b["cases"]) == len(requests) for b in batch), "incomplete_damage_run")
        return batch

    native = run(arms, MODES)
    first = native[0]["cases"]
    changes = [i for i in range(0, len(arms), 2) if any(t.get("missing") for t in first[i:i+2])]
    index = {i: 2*j for j, i in enumerate(changes)}
    trials = run([a for i in changes for a in arms[i:i+2]], TRIALS) if changes else []
    opaque = [i for i in range(0, len(arms), 2) if arms[i]["name"] in data["opaque"]]
    opaque_ix = {i: 2*j for j, i in enumerate(opaque)}
    altered = []
    if opaque:
        for label in ("None", "damage_probe_opaque"):
            options = [{k: label if k in ("label_one", "label_two") and value else value
                        for k, value in d.items()} for d in data["definitions"].values()]
            altered.extend(run([arm for i in opaque for arm in arms[i:i+2]], ("native",), options))
    restored = _restores(native + trials + altered, inputs)
    samples = []
    for i in range(0, len(arms), 2):
        pair = [[r["cases"][i+j] for r in native] for j in range(2)]
        experiment = [[r["cases"][index[i]+j] for r in trials] if i in index else [] for j in range(2)]
        controls = [r["cases"][opaque_ix[i]:opaque_ix[i]+2] for r in altered] if i in opaque_ix else []
        samples.append(evidence.assess(arms[i], *pair, *experiment, data, helpers, seed, name_controls=controls))
    return samples, identity, restored


def observe(cards, catalog, helpers, *, seed, manifest=inventory.STEAM, home=alignment.HOME, targets=None):
    """Run only currently compiled official entries. Preserve prior rejection and all original programs."""
    manifest, home = pool._local(manifest), pool._local(home)
    db = pool.build_pool(cards, catalog, home=home)
    require(db["complete"] and inventory._build(manifest) == db["build"]
            and helpers["source"]["steam_build"] == db["build"], "wrong_damage_source")
    rows = {r["id"]: r for r in cards}
    candidates = {n for n, r in rows.items() if r.get("compiled") and r.get("official_id") and fixtures.entries(r)}
    if targets is None:
        targets = [n for n in candidates if not rows[n].get("executable")]
    keys = sorted(bridge._explicit_names(targets, seed))
    require(len(set(keys)) == len(keys), "duplicate_damage_source")
    groups = {n: _group(n, rows) for n in keys}
    names = [n for n in keys if n in candidates]
    data = fixtures.prepare(names, rows, db, helpers, manifest, home, catalog)
    scenes = fixtures.plan(names, rows, data)
    samples, identity, restored = _execute(home, seed, data, scenes, helpers)
    for name, reason in data["failures"].items():
        groups[name]["status"] = reason
    for name, mapping in data["unsupported"].items():
        groups[name].update(status="unsupported_callback", unsupported=mapping)
    for sample in samples:
        group = groups[sample["scene"]["name"]]
        group.update(status="sampled")
        group["samples"].append(sample)
    for group in groups.values():
        evidence.pair(group)
    require(inventory._build(manifest) == db["build"] and static_evidence.load_reference(home)["pinned"]
            and alignment.load_index(home)[1] == more_helpers.IR_DIGEST and _driver.signature(home) == identity,
            "damage_inputs_changed")
    result = dict(build=db["build"], seed=seed, groups=groups, driver_sha256=identity, source=helpers["source"],
                  programs_sha256=digest(data["programs"]), staged_sha256=digest(data["staged"]),
                  definitions_sha256=digest(data["definitions"]), catalog_sha256=db["catalog_sha256"],
                  veterans=data["veterans"], unbound_veterans=data["unbound_veterans"],
                  opaque_slots={key: sorted(value) for key, value in data["opaque"].items()},
                  restored_returns=restored, registrations=data["tags"], unsupported=data["unsupported"],
                  dormant=data["dormant"], unavailable=data["failures"], witness=data["witness"],
                  mode_order=list(MODES), perturbation_order=list(TRIALS),
                  registration_inferred=True, live_verified=False, eligible=False,
                  effect_verified=False, output_verified=False)
    result["summary"] = summary(result)
    return result
