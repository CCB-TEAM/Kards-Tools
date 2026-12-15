"""Offline paid catalog orders, including conditional menus and withheld replies."""
from collections import Counter

from .. import alignment, inventory, kernel_bridge as bridge, more_helpers, pool, static_evidence
from ..bytecode import require
from ..storage import digest
from ..turn_contexts import _group
from . import _driver, evidence, fixtures


MODES = ("official", "official", "client", "client")
VARIANTS = ("native", "decline", "muted", "typed", "altered", "altered_typed")


def context_info(home=alignment.HOME):
    return dict(driver_sha256=_driver.signature(bridge._home(home)), modes=list(MODES), variants=list(VARIANTS),
                scope="paid_catalog_delivery")


def summary(result):
    groups = result["groups"]
    samples = [s for g in groups.values() for s in g["samples"]]
    accepted = [s for s in samples if s["accepted"]]
    deltas = [s["settlement"]["differences"] for s in samples if s.get("settlement")]
    return dict(tested=len(groups), cases=len(samples), checked=sum(s["checked"] for s in samples),
                accepted=len(accepted), mirrors=len(accepted)//2, effect_cards=sum(g["accepted"] for g in groups.values()),
                accepted_cards_received=sum(len(r["settlement"]["official"]["native"]["selected"]) for r in accepted),
                negative=sum(s["negative_verified"] for s in samples), isolated=sum(bool(s["issues"]) for s in samples),
                paid=sum(bool(s["settlement"]["official"]["native"]["payment"]["paid"]) for s in accepted),
                scenarios=result["scenarios"], official_client_differences=len(result["differences"]),
                reserve_sensitive=sum(d["reserve_affects_pool"] for d in deltas),
                changed_reserve_picks=sum(d["reserve_affects_hand"] for d in deltas),
                changed_tag_offers=sum(t["changed_offers"] for d in deltas for t in d["tags"]),
                changed_tag_picks=sum(t["changed_hand"] for d in deltas for t in d["tags"]),
                issues=dict(Counter(k for s in samples for k in s["issues"])),
                unavailable={k: g["issues"] or g["status"] for k, g in groups.items() if not g["accepted"]})


def _batch(trials, data):
    indices, batch, links = {}, [], []
    for case in trials:
        arms = {}
        for label, item in fixtures.arms(case, data["predicates"][case["id"]]):
            token = digest(item)
            if token not in indices:
                indices[token] = len(batch)
                batch.append(item)
            arms[label] = indices[token]
        links.append(arms)
    return batch, links


def _execute(groups, data, home, seed, helpers):
    token, restored, scenarios = _driver.signature(home), {}, 0
    for start in range(0, len(data["trials"]), 16):
        trials = data["trials"][start:start+16]
        batch, links = _batch(trials, data)
        required = {s["id"] for s in trials} | {k for k, events in data["registrations"].items() if events}
        scenarios += len(batch)
        observed = []
        for side, key in enumerate(("entries", "alternate")):
            labels = data["facets"][side]["labels"]["labels"]
            runs, driver = _driver.invoke(home, seed, data[key], batch, data["ir"], labels)
            require(len(runs) == 2 and driver == token, "unknown_delivery_kernel")
            for raw in runs:
                require(raw["tags"] == {k: sorted(v) for k, v in labels.items()}
                        and raw["restores"].keys() == required and len(raw["results"]) == len(batch),
                        "incomplete_delivery_batch")
                for n, returns in raw["restores"].items():
                    pg = data["programs"][n]
                    first = pg["steps"][0]
                    if returns:
                        require(first["op"] == "pushFlow" and set(returns) <= pg["entrypoints"].keys()
                                and set(returns.values()) == {first["to"]}, "unknown_delivery_dispatch")
                    require(restored.setdefault(n, returns) == returns, "unstable_dispatch")
                observed.append(raw["results"])
        for scene, positions in zip(trials, links, strict=True):
            matrix = [{k: r[i] for k, i in positions.items()} for r in observed]
            item = evidence.assess(scene, matrix, data, helpers)
            groups[scene["id"]]["samples"].append(item)
        del raw, matrix, runs, observed
    return token, restored, scenarios


def observe(cards, catalog, helpers, *, seed, manifest=inventory.STEAM, home=alignment.HOME, targets=None):
    manifest, home = pool._local(manifest), pool._local(home)
    rows = {r["id"]: r for r in cards}
    require(len(rows) == len(cards), "duplicate_delivery_subject")
    db = pool.build_pool(cards, catalog, home=home)
    require(db["complete"] and db["build"] == inventory._build(manifest) == helpers["source"]["steam_build"],
            "incomplete_delivery_pool")
    available = fixtures.subjects(cards)
    names = sorted(bridge._explicit_names(sorted(available) if targets is None else targets, seed))
    require(set(names) <= available and len(set(names)) == len(names), "invalid_delivery_subject")
    groups = {n: _group(n, rows[n]) for n in names}
    data = fixtures.prepare(names, rows, db, seed, helpers, home, manifest)
    driver, restored, scenarios = _execute(groups, data, home, seed, helpers)
    for name, group in groups.items():
        group.update(program_sha256=rows[name]["program_sha256"], seed=seed, basic=data.get("basic"),
                     predicate=data["predicates"].get(name), status=data["failures"].get(name, "sampled"),
                     cases_sha256=digest([s["scene"] for s in group["samples"]]), **evidence.LIMITS)
        evidence.pair(group)
        for sample in group["samples"]:
            if sample["accepted"]:
                evidence.validate(sample, rows[name])
    require(_driver.signature(home) == driver and static_evidence.load_reference(home)["pinned"]
            and inventory._build(manifest) == db["build"] and alignment.load_index(home)[1] == more_helpers.IR_DIGEST,
            "changed_delivery_input")
    result = dict(build=db["build"], seed=seed, groups=groups, driver_sha256=driver, source=helpers["source"],
                  mode_order=list(MODES), perturbation_order=list(VARIANTS), catalog_sha256=db["catalog_sha256"],
                  restored_returns=restored, differences=data["differences"], scenarios=scenarios,
                  isolated_inputs=[{k: f[k] for k in ("summary", "tag_sha256", "isolated_sha256", "driver_sha256")}
                                   for f in data.get("facets", [])],
                  projection_sha256=digest(data.get("entries")), alternate_sha256=digest(data.get("alternate")),
                  program_hashes={k: digest(pg) for k, pg in data["programs"].items()},
                  source_issues={k: v for k, v in data.get("issues", {}).items() if v},
                  observer_declarations=data.get("registrations", {}), slot_constraints=data.get("bounds", {}),
                  unavailable=data["failures"], registration_inferred=True, **evidence.LIMITS)
    result["summary"] = summary(result)
    return result
