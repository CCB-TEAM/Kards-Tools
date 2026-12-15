"""Replay exact deck references on current compiled programs with paired original-kernel controls."""
from collections import Counter

from .. import alignment, inventory, kernel_bridge as bridge, more_helpers, pool, static_evidence
from ..bytecode import require
from ..choice_sources import tags
from ..storage import digest
from ..turn_contexts import MODES, VARIANTS, _group
from ..veteran_contexts import _restores
from . import _driver, evidence, fixtures


def context_info(home=alignment.HOME):
    return dict(driver_sha256=_driver.signature(bridge._home(home)), modes=list(MODES), variants=list(VARIANTS),
                events=list(fixtures.EVENTS), function=fixtures.DRAW)


def summary(result):
    groups = result["groups"]
    accepted = [g for g in groups.values() if g["accepted"]]
    samples = [s for g in groups.values() for s in g["samples"]]
    valid = [s for g in accepted for s in g["samples"]]
    positives = [s for s in valid if s["accepted"]]
    return dict(tested=len(groups), cases=len(samples), effect_cards=len(accepted),
                accepted=len(positives), mirrors=len(positives)//2, checked=sum(r["checked"] for r in samples),
                observed=sum(r["transition_observed"] for r in samples),
                physical=sum(len(r["settlement"]["received"]) for r in valid),
                burned=sum(len(r["settlement"]["burned"]) for r in valid),
                denied=sum(r["denied"] for r in valid), negative=sum(r["negative_verified"] for r in valid),
                full=sum(r["scene"]["pack"] == "full" for r in valid),
                empty=sum(r["scene"]["pack"] == "empty" for r in valid),
                paid=sum(r["settlement"]["cost"] > 0 for r in valid),
                repeated_draws=sum(len(r["settlement"]["physical"]) > 1 for r in valid),
                random_draws=sum("rng" in d for r in valid for d in r["settlement"]["draws"]),
                same_name=sum(g["identities"]["same_name"] for g in accepted),
                inferred_tags=sum(g["predicate"]["family"] == "tag" for g in accepted),
                interventions=sum(bool(r["experiment"]["trials"]) for r in valid),
                events=dict(Counter(g["predicate"]["event"] for g in accepted)),
                families=dict(Counter(g["predicate"]["family"] for g in accepted)),
                issues=dict(Counter(i for s in samples for i in s["issues"])),
                incomplete={k: g["issues"] for k, g in groups.items() if g["issues"]},
                unavailable={k: g["status"] for k, g in groups.items() if not g["samples"]},
                effect_verified=False, output_verified=False)


def _execute(home, seed, data, cases, helpers):
    identity = _driver.signature(home)
    results, restored = [], None

    def run(scenes, modes, alt=None):
        profiles = list(data["definitions"].values())
        if alt:
            profiles = [{k: alt if k in ("label_one", "label_two") and v else v for k, v in p.items()}
                        for p in profiles]
        runs, version = _driver.invoke(home, seed, profiles, scenes, data["staged"], modes=modes)
        require(version == identity and len(runs) == len(modes)
                and all(len(r["cases"]) == len(scenes) for r in runs), "incomplete_deck_batch")
        return runs

    for offset in range(0, len(cases), 48):
        arms = [s for case in cases[offset:offset+48] for s in (case, dict(case, enabled=False))]
        native = run(arms, MODES)
        even = range(0, len(arms), 2)
        missing = [i for i in even if any(r["missing"] for r in native[0]["cases"][i:i+2])]
        labels = [i for i in even if arms[i]["name"] in data["opaque"]]
        trials = run([s for i in missing for s in arms[i:i+2]], VARIANTS) if missing else []
        masks = []
        if labels:
            for alternate in ("None", "deck_opaque_alternative"):
                masks += run([s for i in labels for s in arms[i:i+2]], ("native",), alternate)
        checksum = _restores(native+trials+masks, data["staged"])
        require(restored is None or restored == checksum, "changed_dispatch")
        restored = checksum
        for i in even:
            pair = [[batch["cases"][i+j] for batch in native] for j in range(2)]
            probes = [r["cases"][2*missing.index(i):2*missing.index(i)+2] for r in trials] if i in missing else []
            changes = [r["cases"][2*labels.index(i):2*labels.index(i)+2] for r in masks] if i in labels else []
            results.append(evidence.assess(arms[i], *pair, probes, changes, data, helpers, seed))
        del native, trials, masks
    return results, identity, restored or {}


def observe(cards, catalog, helpers, *, seed, manifest=inventory.STEAM, home=alignment.HOME, targets=None):
    manifest, home = pool._local(manifest), pool._local(home)
    rows = {r["id"]: r for r in cards}
    require(len(rows) == len(cards), "duplicate_card_records")
    db = pool.build_pool(cards, catalog, home=home)
    require(db["complete"] and db["build"] == inventory._build(manifest) == helpers["source"]["steam_build"],
            "unverified_deck_source")
    available = set(fixtures.candidates(rows, True))
    requested = fixtures.candidates(rows) if targets is None else targets
    names = sorted(bridge._explicit_names(requested, seed))
    require(len(set(names)) == len(names), "duplicate_deck_name")
    keys = [n for n in names if n in available]
    groups = {n: _group(n, rows.get(n, {})) for n in names}
    data = fixtures.prepare(keys, rows, db, catalog, helpers, manifest, home)
    cases = fixtures.plan(keys, data)
    records, signature, restored = _execute(home, seed, data, cases, helpers)
    for k in keys:
        groups[k].update(status=data["failures"].get(k, "sampled"), current_cost=rows[k]["cost"],
                         predicate=data["predicates"].get(k), program_sha256=rows[k]["program_sha256"])
    for r in records:
        groups[r["scene"]["name"]]["samples"].append(r)
    for group in groups.values():
        evidence.pair(group)
    require(inventory._build(manifest) == db["build"] and static_evidence.load_reference(home)["pinned"]
            and alignment.load_index(home)[1] == more_helpers.IR_DIGEST and _driver.signature(home) == signature,
            "deck_inputs_changed")
    result = dict(build=db["build"], seed=seed, source=helpers["source"], catalog_sha256=db["catalog_sha256"],
                  groups=groups, driver_sha256=signature, restored_returns=restored, mode_order=list(MODES),
                  perturbation_order=list(VARIANTS), programs_sha256=digest(data["programs"]),
                  definitions_sha256=digest(data["definitions"]), staged_sha256=digest(data["staged"]),
                  registrations=data["tags"], dormant=data["dormant"], overrides=data["overrides"],
                  roles=data["roles"], tag_reference=tags.TABLE, tag_slots=data["slot_counts"],
                  inferred_labels=data["labels"], label_verified=False, unavailable=data["failures"],
                  registration_inferred=True, eligible=False, live_verified=False,
                  effect_verified=False, output_verified=False)
    result["summary"] = summary(result)
    return result
