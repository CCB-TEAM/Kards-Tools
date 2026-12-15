"""Conditional plays, checked against a separate evaluator of each reached instruction."""
from collections import Counter

from .. import alignment, inventory, kernel_bridge as bridge, more_helpers, pool, static_evidence
from ..bytecode import require
from ..storage import digest
from ..targeted_contexts import MODES, VARIANTS, _execute
from ..turn_contexts import _group
from . import _driver, evidence, fixtures


def context_info(home=alignment.HOME):
    return dict(driver_sha256=_driver.signature(bridge._home(home)), modes=list(MODES),
                variants=list(VARIANTS), events=list(fixtures.EVENTS), functions=sorted(fixtures.FUNCTIONS))


def summary(result):
    groups = result["groups"]
    records = [s for g in groups.values() for s in g["samples"]]
    passed = [s for s in records if s["accepted"]]
    checked = [s for s in records if s["complete"]]
    return dict(tested=len(groups), cases=len(records), effect_cards=sum(g["accepted"] for g in groups.values()),
                accepted=len(passed), mirrors=len(passed)//2, checked=len(checked),
                negative=sum(s["negative_verified"] for s in checked),
                denied=sum(not s["target"]["acted"] for s in checked),
                variable_only=sum(s["settlement"]["variable_only"] for s in checked),
                steps=sum(len(s["target"]["steps"]) for s in checked),
                methods=dict(Counter(fn for s in checked for fn in s["target"]["calls"])),
                conditions=dict(Counter(g["predicate"]["kind"] for g in groups.values() if g["accepted"])),
                synthetic_tag=sum(s["settlement"]["synthetic_tag"] for s in passed),
                marked=sum(s["settlement"]["inferred_hand_edge"] for s in passed),
                staged=sum(s["settlement"]["staged_hand"] for s in passed),
                issues=dict(Counter(e for r in records for e in r["issues"])),
                incomplete={k:g["issues"] for k,g in groups.items() if g["issues"]},
                unavailable={k:g["status"] for k,g in groups.items() if not g["samples"]},
                effect_verified=False, output_verified=False)


def observe(cards, catalog, helpers, *, seed, manifest=inventory.STEAM, home=alignment.HOME, targets=None):
    manifest, home = pool._local(manifest), pool._local(home)
    rows = {r["id"]: r for r in cards}
    require(len(rows) == len(cards), "duplicate_conditional_record")
    db = pool.build_pool(cards, catalog, home=home)
    require(db["complete"] and db["build"] == inventory._build(manifest) == helpers["source"]["steam_build"],
            "unverified_conditional_source")
    requested = fixtures.candidates(rows) if targets is None else targets
    names = sorted(bridge._explicit_names(requested, seed))
    require(len(set(names)) == len(names), "duplicate_conditional_name")
    keys = sorted(set(names) & set(fixtures.candidates(rows, True)))
    groups = {n: _group(n, rows.get(n, {})) for n in names}
    data = fixtures.prepare(keys, rows, db, catalog, helpers, manifest, home)
    cases = fixtures.plan(keys, data)
    records, driver, restored = _execute(home, seed, data, cases, helpers, driver=_driver, judge=evidence.assess)
    for n in keys:
        groups[n].update(status=data["failures"].get(n, "sampled"), current_cost=rows[n]["cost"],
                         predicate=data["predicates"].get(n), program_sha256=rows[n]["program_sha256"],
                         packs=sorted({s["pack"] for s in cases if s["name"] == n}))
    for record in records:
        groups[record["scene"]["name"]]["samples"].append(record)
    for group in groups.values():
        evidence.pair(group)
    require(inventory._build(manifest) == db["build"] and static_evidence.load_reference(home)["pinned"]
            and alignment.load_index(home)[1] == more_helpers.IR_DIGEST and _driver.signature(home) == driver,
            "conditional_inputs_changed")
    result = dict(build=db["build"], seed=seed, source=helpers["source"], catalog_sha256=db["catalog_sha256"],
                  groups=groups, driver_sha256=driver, restored_returns=restored, mode_order=list(MODES),
                  perturbation_order=list(VARIANTS), programs_sha256=digest(data["programs"]),
                  definitions_sha256=digest(data["definitions"]), registrations=data["tags"], dormant=data["dormant"],
                  roles=data["roles"], unavailable=data["failures"], registration_inferred=True,
                  live_verified=False, eligible=False, effect_verified=False, output_verified=False)
    result["summary"] = summary(result)
    return result
