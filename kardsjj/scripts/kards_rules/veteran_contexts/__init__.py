"""Pair current parent programs against the same fixture with the actual upgrade template withheld."""
from collections import Counter, defaultdict

from .. import alignment, inventory, kernel_bridge as bridge, more_helpers, pool, static_evidence
from .. import veteran_profiles as vp, veteran_trials as vt
from ..bytecode import require
from ..storage import digest
from . import _driver, fixtures, verification


def context_info(home=alignment.HOME):
    return {"driver_sha256": _driver.signature(bridge._home(home)), "modes": list(_driver.MODES)}


def _projection(sample):
    """Remove only mirrored locations and ownership. Everything else must agree."""
    target = sample["target"]
    owner = sample["scene"]["owner"]

    def mirror(unit):
        require(unit["owner"] == owner and unit["zone"] in (4 + owner, 7), "invalid_mirror_zone")
        return {**unit, "zone": "support" if unit["zone"] == 4 + owner else "front", "owner": "actor"}

    return dict(name=target["name"], variant=target["variant"], event=target["event"],
                entry=target["entry"], pc=target["pc"], self_event=target["self_event"],
                phase=[mirror(target[key]) for key in ("before", "applied", "after_callback")],
                final=[mirror(sample["settlement"][key]) for key in ("armed", "control")],
                created=sample["settlement"]["created"], active_credits=sample["experiment"]["active_credits"],
                idle_credits=sample["experiment"]["idle_credits"])


def _pair(group):
    by_action = defaultdict(list)
    for sample in group["samples"]:
        sample.update(accepted=False, grade="red")
        sample.pop("mirror_sha256", None)
        scene = sample["scene"]
        by_action[scene["mode"], scene["zone"], scene["witness"]].append(sample)
    for (mode, _, _), pair in by_action.items():
        if not any(s["checked"] for s in pair):
            continue
        try:
            require(len(pair) == 2 and {s["scene"]["owner"] for s in pair} == {1, 2}
                    and all(s["checked"] and not s["issues"] for s in pair), "other_side_unverified")
            if mode == "order":
                negatives = [s for s in group["samples"] if s["negative_verified"]]
                require(len(negatives) == 2 and {s["scene"]["owner"] for s in negatives} == {1, 2},
                        "negative_target_unverified")
            stamp = digest(_projection(pair[0]))
            require(stamp == digest(_projection(pair[1])), "asymmetric_settlement")
            for sample in pair:
                sample.update(accepted=True, grade="yellow", mirror_sha256=stamp)
        except verification.ERRORS as exc:
            for sample in pair:
                sample["issues"].append(str(exc) or "missing_mirror")
    count = sum(x["accepted"] for x in group["samples"])
    group.update(accepted=bool(count), accepted_count=count, checked_count=sum(x["checked"] for x in group["samples"]),
                 observed=sum(x["transition_observed"] for x in group["samples"]))


def summary(result):
    groups = result["groups"]
    trials = [s for g in groups.values() for s in g["samples"]]
    passed = [x for x in trials if x["accepted"]]
    return dict(tested=len(groups), pairs=result["relation"]["count"], cases=len(trials),
                observed=sum(s["transition_observed"] for s in trials),
                checked=sum(s["checked"] for s in trials), accepted=len(passed),
                effect_cards=sum(g["accepted"] for g in groups.values()),
                negative=sum(s["negative_verified"] for s in trials),
                templates=len({x["target"]["variant"] for x in passed}),
                events=dict(Counter(x["target"]["event"] for x in passed)),
                issues=dict(Counter(i for s in trials for i in s["issues"])),
                unavailable={k: g["status"] for k, g in groups.items() if not g["samples"]},
                effect_verified=False, output_verified=False)


def _blocked(record):
    """Do not mistake an engine subaction like ZActionMakeVeteran for an unresolved call."""
    if isinstance(record, list):
        return any(_blocked(x) for x in record)
    if isinstance(record, dict):
        if any(x in (vp.MAKE, vp.MAKE + "<未核对目标形态>") for x in (record.get("missing") or ())):
            return True
        return any(_blocked(x) for x in record.values() if isinstance(x, (list, dict)))
    return False


def _initial(key, rows):
    record = rows.get(key, {})
    previous = {k: record[k] for k in ("actions", "trial", "triggers", "histories", "contexts", "veteran_tests")
                if k in record and _blocked(record[k])}
    baseline = dict(grade=record.get("grade"), executable=record.get("executable"),
                    sections=sorted(previous), sha256=digest(previous))
    return dict(name=key, samples=[], baseline=baseline, status="no_supported_action", accepted=False,
                accepted_count=0, checked_count=0, observed=0, eligible=False, effect_verified=False,
                output_verified=False, ok=False)


def _restores(runs, programs):
    restored = runs[0]["restores"]
    require(all(r["restores"] == restored for r in runs) and restored.keys() == programs.keys(), "return_set_changed")
    for name, repairs in restored.items():
        pg = programs[name]
        for event, pc in repairs.items():
            require(event in pg["entrypoints"] and pg["steps"][0]["op"] == "pushFlow"
                    and pg["steps"][0]["to"] == pc
                    and any(s["i"] == pc and s["op"] == "return" for s in pg["steps"]), "unbound_return_address")
    return {k: v for k, v in restored.items() if v}


def observe(cards, catalog, helpers, *, seed, manifest=inventory.STEAM, home=alignment.HOME, targets=None):
    """Same input set as veteran_trials.observe. Return separate groups for each actual caller."""
    manifest, home = pool._local(manifest), pool._local(home)
    audit, profiles, rows = vp._inspect(cards, catalog, manifest, home)
    require(audit["relation"]["matched"] and audit["relation"]["fingerprint"] == vp.RELATION, "unbound_veterans")
    programs, proofs, failures = vt._programs(audit, profiles, rows, manifest, home, helpers)
    if targets is None:
        targets = [name for name in audit["coverage"][vp.MAKE]
                   if not rows[name].get("executable") and any(_blocked(rows[name].get(k))
                   for k in ("actions", "trial", "triggers", "histories", "contexts"))]
    names = sorted(bridge._explicit_names(targets, seed))
    require(len(set(names)) == len(names), "duplicate_veteran_source")
    groups = {k: _initial(k, rows) for k in names}
    keys = []
    for key in names:
        if key not in audit["coverage"][vp.MAKE] or key not in programs:
            groups[key]["status"] = "unbound_source"
        elif not profiles[key]["reference_match"] or profiles[key]["differing_fields"]:
            groups[key]["status"] = "source_static_changed"
        else:
            keys.append(key)
    definitions, staged = fixtures.prepare(keys, audit, profiles, programs, rows, helpers, manifest, home)
    scenes = fixtures.scenes(keys, audit, profiles, programs)
    runs, driver = _driver.invoke(home, seed, definitions, scenes, staged)
    require(len(runs) == len(_driver.MODES) and all(len(run["cases"]) == len(scenes) for run in runs)
            and len(scenes) % 2 == 0, "missing_veteran_replay")
    restores = _restores(runs, staged)
    for index in range(0, len(scenes), 2):
        scene = scenes[index]
        require(scenes[index + 1] == dict(scene, enabled=False), "unpaired_condition")
        active, inactive = ([run["cases"][i] for run in runs] for i in (index, index + 1))
        sample = verification.assess(scene, active, inactive, audit, profiles, programs, staged, proofs, helpers, seed)
        group = groups[scene["name"]]
        group["samples"].append(sample)
        group["status"] = "sampled"
    for group in groups.values():
        _pair(group)
    require(inventory._build(manifest) == audit["build"] and static_evidence.load_reference(home)["pinned"]
            and alignment.load_index(home)[1] == more_helpers.IR_DIGEST, "veteran_input_changed")
    result = dict(build=audit["build"], seed=seed, groups=groups, relation=audit["relation"], source=audit["source"],
                  mode_order=list(_driver.MODES), driver_sha256=driver, programs_sha256=digest(programs),
                  staged_sha256=digest(staged), definitions_sha256=digest(definitions),
                  input_sha256=audit["input_sha256"], unavailable=failures, restored_returns=restores,
                  registration_inferred=True, eligible=False, effect_verified=False, output_verified=False,
                  live_verified=False)
    result["summary"] = summary(result)
    return result
