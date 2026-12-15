"""Paired end-of-turn and start-of-turn windows inside the real offline scheduler."""
from collections import Counter

from .. import alignment, inventory, kernel_bridge as bridge, more_helpers, pool, static_evidence
from ..bytecode import require
from ..storage import digest
from ..veteran_contexts import _restores
from . import _driver, bindings, evidence, fixtures


MODES = ("native", "native")
VARIANTS = ("display0", "display1", "display0")
LEGACY = ("legacy", "legacy")


def context_info(home=alignment.HOME):
    return dict(driver_sha256=_driver.signature(bridge._home(home)), modes=list(MODES), variants=list(VARIANTS),
                unchanged=list(LEGACY), events=list(fixtures.EVENTS))


def _group(name, row):
    history = {k: row[k] for k in ("trial", "histories", "contexts", "triggers", "scenes", "actions") if row.get(k)}
    return dict(name=name, baseline=dict(grade=row.get("grade"), executable=row.get("executable"),
                sections=sorted(history), sha256=digest(history)), status="no_current_definition", samples=[],
                eligible=False, accepted=False, ok=False, effect_verified=False, output_verified=False)


def summary(result):
    groups = result["groups"]
    rows = [r for g in groups.values() for r in g["samples"]]
    accepted = [s for s in rows if s["accepted"]]
    return dict(tested=len(groups), cases=len(rows), observed=sum(s["transition_observed"] for s in rows),
                negative=sum(s["negative_verified"] for s in rows), checked=sum(s["checked"] for s in rows),
                accepted=len(accepted), mirrors=len(accepted)//2, effect_cards=sum(g["accepted"] for g in groups.values()),
                counter_only_cards=sum(g["counter_only"] for g in groups.values()),
                board_or_resource_cards=sum(g["accepted"] and not g["counter_only"] for g in groups.values()),
                negative_with_temp_changes=sum(s["negative_verified"] and s["transition_observed"] for s in rows),
                counter_only=sum(s["counter_only"] for s in accepted),
                choices=sum(bool(s["settlement"]["choices"]) for s in accepted),
                prior=dict(Counter(s["experiment"]["prior"]["kind"] for s in accepted if s["experiment"].get("prior"))),
                events=dict(Counter(s["scene"]["event"] for s in accepted)),
                bindings=dict(Counter(s["experiment"]["binding"]["kind"] for s in accepted
                                      if s["experiment"].get("binding"))),
                interventions=sum(bool(s["experiment"]["trials"]) for s in accepted),
                issues=dict(Counter(issue for s in rows for issue in s["issues"])),
                unavailable={n: g["status"] for n, g in groups.items() if not g["samples"]},
                effect_verified=False, output_verified=False)


def _execute(home, seed, data, cases, helpers):
    version = _driver.signature(home)
    results, restored = [], None

    def run(scenes, modes, *, programs=None, definitions=None):
        steps = data["staged"] if programs is None else programs
        profiles = list(data["definitions"].values()) if definitions is None else definitions
        runs, observed = _driver.invoke(home, seed, profiles, scenes, steps, modes=modes)
        require(observed == version and len(runs) == len(modes)
                and all(len(batch["cases"]) == len(scenes) for batch in runs), "incomplete_turn_run")
        return runs

    def selected(indices):
        return [r for i in indices for r in arms[i:i+2]]

    for offset in range(0, len(cases), 64):
        block = cases[offset:offset+64]
        arms = [arm for case in block for arm in (case, dict(case, enabled=False))]
        native = run(arms, MODES)
        first = native[0]["cases"]
        even = range(0, len(arms), 2)
        missing = [i for i in even if any(r.get("missing") for r in first[i:i+2])]
        names = [i for i in even if arms[i]["name"] in data["opaque"]]
        baseline = [i for i in even if first[i].get("reveals") or arms[i]["name"] in data["tag_sites"]]
        patched = run(selected(missing), VARIANTS) if missing else []
        original = run([arms[i] for i in baseline], LEGACY, programs=data["unbound"]) if baseline else []
        masked = []
        if names:
            for label in ("None", "turn_probe_opaque"):
                profiles = [{k: label if k in ("label_one", "label_two") and v else v for k, v in d.items()}
                            for d in data["definitions"].values()]
                masked.extend(run(selected(names), ("native",), definitions=profiles))
        markers = _restores(native+patched+original+masked, data["staged"])
        require(restored is None or markers == restored, "unstable_dispatch_return")
        restored = markers
        for i in even:
            pair = [[r["cases"][i+j] for r in native] for j in range(2)]
            trials = [r["cases"][2*missing.index(i):2*missing.index(i)+2] for r in patched] if i in missing else []
            legacy = [r["cases"][baseline.index(i)] for r in original] if i in baseline else []
            masks = [r["cases"][2*names.index(i):2*names.index(i)+2] for r in masked] if i in names else []
            results.append(evidence.assess(arms[i], *pair, trials, legacy, masks, data, helpers, seed))
        del native, first, patched, original, masked
    return results, version, restored or {}


def observe(cards, catalog, helpers, *, seed, manifest=inventory.STEAM, home=alignment.HOME, targets=None):
    manifest, home = pool._local(manifest), pool._local(home)
    rows = {r["id"]: r for r in cards}
    db = pool.build_pool(cards, catalog, home=home)
    require(db["complete"] and db["build"] == inventory._build(manifest) == helpers["source"]["steam_build"],
            "wrong_turn_source")
    candidates = fixtures.candidates(rows)
    available = set(fixtures.candidates(rows, True))
    names = sorted(bridge._explicit_names(candidates if targets is None else targets, seed))
    require(len(set(names)) == len(names), "duplicate_turn_source")
    groups = {n: _group(n, rows.get(n, {})) for n in names}
    keys = [n for n in names if n in available]
    data = fixtures.prepare(keys, rows, db, catalog, helpers, manifest, home)
    cases = fixtures.plan(keys, data)
    records, driver, restores = _execute(home, seed, data, cases, helpers)
    for n, issue in data["failures"].items():
        groups[n]["status"] = issue
    for n, events in data["unsupported"].items():
        groups[n].update(status="unregistered_turn", unsupported=events)
    for sample in records:
        group = groups[sample["scene"]["name"]]
        group["status"] = "sampled"
        group["samples"].append(sample)
    for group in groups.values():
        evidence.pair(group)
    require(inventory._build(manifest) == db["build"] and static_evidence.load_reference(home)["pinned"]
            and alignment.load_index(home)[1] == more_helpers.IR_DIGEST and _driver.signature(home) == driver,
            "turn_inputs_changed")
    result = dict(build=db["build"], seed=seed, source=helpers["source"], catalog_sha256=db["catalog_sha256"],
                  groups=groups, driver_sha256=driver, restored_returns=restores, mode_order=list(MODES),
                  perturbation_order=list(VARIANTS), originals=list(LEGACY), programs_sha256=digest(data["programs"]),
                  definitions_sha256=digest(data["definitions"]), staged_sha256=digest(data["staged"]),
                  registrations=data["tags"], dormant=data["dormant"], unsupported=data["unsupported"],
                  tag_sites=data["tag_sites"], binding_dependencies=bindings.dependency_info(),
                  witnesses=data["witnesses"], veteran_witness=data["veteran_witness"],
                  unavailable=data["failures"], limitations=data["limits"],
                  registration_inferred=True, eligible=False, live_verified=False,
                  effect_verified=False, output_verified=False)
    result["summary"] = summary(result)
    return result
