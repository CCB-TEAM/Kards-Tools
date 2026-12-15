"""Explicit weather order in hand, delayed by four real EndTurn transitions."""
from collections import Counter

from .. import alignment, inventory, kernel_bridge as bridge, more_helpers, pool, static_evidence
from ..bytecode import require
from ..storage import digest
from ..turn_contexts import _group
from . import _driver, evidence, fixtures


MODES = ("official", "official", "client", "client")
VARIANTS = ("native", "skip_all", "skip_last", "skip_turn", "single")


def context_info(home=alignment.HOME):
    return dict(driver_sha256=_driver.signature(bridge._home(home)), modes=list(MODES),
                variants=list(VARIANTS), scope="explicit_play_from_hand")


def summary(result):
    groups = result["groups"]
    rows = [s for g in groups.values() for s in g["samples"]]
    positive = [s for s in rows if s["accepted"]]
    possible = result.get("slot_scope")
    observed = {n for g in groups.values() if g["accepted"] for n in g["predicate"]["dependencies"]}
    return dict(tested=len(groups), cases=len(rows), checked=sum(s["checked"] for s in rows),
                accepted=len(positive), mirrors=len(positive)//2, effect_cards=sum(g["accepted"] for g in groups.values()),
                negative=sum(s["negative_verified"] for s in rows),
                overflow=sum(s["negative_verified"] and s["scene"]["mode"] == "full" for s in rows),
                isolated=sum(bool(s["issues"]) for s in rows),
                variants=sum(len(list(fixtures.arms(s["scene"]))) for s in rows),
                different_picks=sum(s["scene"]["picks"][0] != s["scene"]["picks"][1] for s in positive),
                sensitive_cards=sum(g["accepted"] and g["predicate"]["uncertainty"]["range_change"]
                                    for g in groups.values()),
                changed_menus=sum(g["accepted"] and g["predicate"]["uncertainty"]["limited_change"]
                                    for g in groups.values()),
                bounded_union_matches=bool(possible and not possible["unknown"] and observed == set(possible["possible"])),
                official_client_differences=len(result["differences"]),
                issues=dict(Counter(k for s in rows for k in s["issues"])),
                unavailable={k: g["issues"] or g["status"] for k, g in groups.items() if not g["accepted"]})


def _execute(groups, data, home, seed):
    driver = _driver.signature(home)
    restored = {}
    required = {n for n in data.get("ir", {}) if data["subscriptions"][n]}
    for start in range(0, len(data["trials"]), 14):
        trials = data["trials"][start:start+14]
        batch = [s for t in trials for s in fixtures.arms(t)]
        live = []
        for j, source in enumerate(("entries", "alternate")):
            labels = data["facets"][j]["labels"]["labels"]
            runs, version = _driver.invoke(home, seed, data[source], batch, data["ir"], labels)
            require(len(runs) == 2 and version == driver, "changed_weather_driver")
            for run in runs:
                require(run["tags"] == {k: sorted(v) for k, v in labels.items()}
                        and len(run["results"]) == len(batch) and run["restores"].keys() == required,
                        "unbound_weather_batch")
                for name, returns in run["restores"].items():
                    pg = data["programs"][name]
                    entry = pg["steps"][0]
                    wanted = {key: entry["to"] for key in pg["entrypoints"]} if entry["op"] == "pushFlow" else {}
                    require(returns == wanted and restored.setdefault(name, returns) == returns,
                            "changed_weather_dispatch")
                live.append(run["results"])
        offset = 0
        for trial in trials:
            end = offset+len(list(fixtures.arms(trial)))
            sample = evidence.assess(trial, [r[offset:end] for r in live], data)
            groups[trial["id"]]["samples"].append(sample)
            offset = end
        del runs, live
    return driver, restored


def observe(cards, catalog, helpers, *, seed, manifest=inventory.STEAM, home=alignment.HOME, targets=None):
    manifest, home = pool._local(manifest), pool._local(home)
    rows = {r["id"]: r for r in cards}
    require(len(rows) == len(cards), "duplicate_weather_subject")
    db = pool.build_pool(cards, catalog, home=home)
    require(db["complete"] and db["build"] == inventory._build(manifest) == helpers["source"]["steam_build"],
            "unverified_weather_pool")
    available = {n for n, r in rows.items() if r.get("official_id") and r.get("compiled") and r.get("grade") == "red"
                 and not r.get("executable") and fixtures.matches(r)}
    names = sorted(bridge._explicit_names(sorted(available) if targets is None else targets, seed))
    require(set(names) <= available and len(set(names)) == len(names), "invalid_weather_subject")
    groups = {n: _group(n, rows[n]) for n in names}
    data = fixtures.prepare(names, rows, db, seed, helpers, home, manifest)
    driver, restored = _execute(groups, data, home, seed)
    for n, g in groups.items():
        g.update(seed=seed, basic=data.get("witness"), status=data["failures"].get(n, "sampled"),
                 predicate=data.get("facts", {}).get(n), program_sha256=rows[n]["program_sha256"],
                 cases_sha256=digest([s["scene"] for s in g["samples"]]), **evidence.LIMITS)
        evidence.pair(g)
        for sample in g["samples"]:
            if sample["accepted"]:
                evidence.validate(sample, rows[n])
    require(_driver.signature(home) == driver and static_evidence.load_reference(home)["pinned"]
            and inventory._build(manifest) == db["build"] and alignment.load_index(home)[1] == more_helpers.IR_DIGEST,
            "weather_inputs_changed")
    result = dict(build=db["build"], seed=seed, groups=groups, driver_sha256=driver, source=helpers["source"],
                  mode_order=list(MODES), perturbation_order=list(VARIANTS), catalog_sha256=db["catalog_sha256"],
                  restored_returns=restored, differences=data["differences"],
                  isolated_inputs=[{k: f[k] for k in ("summary", "tag_sha256", "isolated_sha256", "driver_sha256")}
                                   for f in data["facets"]],
                  projection_sha256=digest(data.get("entries")), alternate_sha256=digest(data.get("alternate")),
                  programs_sha256=digest(data["programs"]), subscriptions=data.get("subscriptions", {}),
                  slot_scope=data.get("slot_scope"),
                  program_hashes={k: digest(pg) for k, pg in data["programs"].items()},
                  projection_limits={k: v for k, v in data.get("issues", {}).items() if v},
                  unavailable=data["failures"], registration_inferred=True, **evidence.LIMITS)
    result["summary"] = summary(result)
    return result
