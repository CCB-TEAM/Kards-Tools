"""Complete current-client candidate graphs for post-game analysis.

No same-card legacy program is required, and no projected program is retained
in the report or used as a training label.
"""
from collections import Counter, defaultdict
from copy import deepcopy

from .. import alignment, analysis, compiler, diagnostics, entry_conditions, entry_extensions, revision
from ..bytecode import decode, require
from ..damage_contexts.fixtures import _anonymous
from ..storage import digest
from . import _driver, binding, evidence, scenes

KEY = "confirmation/current-entries"
MODES = ("both", "native", "both", "native")
PROOFS = ("novel_entries", "entry_extensions", "entry_conditions")


def _proofs(row):
    return {key: row[key] for key in PROOFS if key in row}


def plan(rows, jobs, build):
    if build != revision.BASE or "veteran-actions" not in jobs:
        return {}
    subjects = {r["id"]: dict(sha256=r["sha256"], declared_cards=r.get("declared_cards", []),
                              static_sha256=digest(r["static"]), **_proofs(r))
                for r in rows if r.get("official_id") and r.get("parsed") and not r.get("generated")
                and r.get("novel_entries", {}).get("source") == "new"
                and (r.get("entry_extensions") or r.get("entry_conditions"))}
    if not subjects:
        return {}
    return {KEY: dict(jobs["veteran-actions"], subjects=subjects)}


def projections(inv, manifest, home, seed):
    by_name = defaultdict(dict)
    for inspect in (entry_extensions.inspect_extensions, entry_conditions.inspect_conditions):
        result = inspect(manifest, home, inventory_result=inv, seed=seed, include_programs=True, run_trials=False)
        require(result["source"]["steam_build"] == inv["source"]["steam_build"] and
                result["bindings_reusable"] is False and result["active_cards"] == 0, "projection_inputs")
        for key, row in result["cards"].items():
            for event, info in row["entries"].items():
                require(event not in by_name[key], "ambiguous_candidate")
                by_name[key][event] = info
    return by_name


def _prepare(payload, rows, current, manifest, home, helpers, index):
    groups, programs, cases, known, rejected = {}, {}, [], set(), {}
    programs_by_key = payload["programs"]
    profiles = {p["id"]: p for p in _anonymous()}
    subjects = payload["subjects"]
    for name, subject in sorted(subjects.items()):
        row = rows[name]
        require(name not in index and name not in programs_by_key and row["sha256"] == subject["sha256"]
                and row["static"]["sha256"] == row["sha256"] and subject["static_sha256"] == digest(row["static"])
                and sorted(row["static"]["related_ids"]) == sorted(subject["declared_cards"]), "new_card_changed")
        try:
            item = dict(row, **_proofs(subject), parsed=True, generated=False, declared_cards=subject["declared_cards"])
            routines = decode(analysis.read_record(row, manifest))
            require(set(current[name]) == set(subject.get("entry_extensions", {})) |
                    set(subject.get("entry_conditions", {})), "changed_projections")
            pg = binding.compose(item, routines, current[name])
            batch = list(scenes.cases(name, pg))
            require(batch and len(batch) <= 1024, "scenario_budget")
            require(all(target in rows and rows[target].get("parent_verified")
                        and rows[target]["static"]["sha256"] == rows[target]["sha256"]
                        and not target.endswith("_vet") for target in compiler.literal_cards(pg)), "unknown_child")
        except evidence.ERRORS as exc:
            rejected[name] = str(exc) or "incomplete_graph"
            continue
        functions = sorted({v for s in pg["steps"] for v in (s.get("fn"), (s.get("src") or {}).get("math")) if v}
                           | {s["src"]["math"] for seq in pg["locals"].values() for s in seq
                              if s.get("src", {}).get("math")})
        programs[name] = pg
        groups[name] = dict(name=name, sha256=row["sha256"], program_sha256=digest(pg),
                            proofs_sha256=digest(_proofs(item)), entries=pg["entrypoints"],
                            local_events=sorted(pg["locals"]), instructions=len(pg["steps"])+sum(
                                len(steps) for steps in pg["locals"].values()),
                            effects=functions, targets=compiler.literal_cards(pg), conditions={
                                k: dict(holdouts=v.get("holdouts", 0),
                                        declaration_only=v.get("declaration_only", []),
                                        optional_text=bool(v.get("uninitialized_temporaries")))
                                for k,v in current[name].items()},
                            samples=[], whole_card_verified=False, live_verified=False, eligible=False)
        cases.extend(batch)
    children = {k for g in groups.values() for k in g["targets"]}
    for key in sorted(children | set(groups)):
        row = rows[key]
        profiles[key] = dict(row["static"], observers=[])
        if key in programs_by_key:
            programs[key] = analysis.recompile(row, manifest, index, programs_by_key[key]["program_sha256"],
                                               helpers=helpers)
            known.add(key)
        elif row.get("is_data_only") and row["static"]["has_local_functions"] is False:
            known.add(key)
    hq = dict(profiles["fixture_order"], id="fixture_hq",
              stats=dict(profiles["fixture_order"]["stats"], cost=0, defense=20))
    return (groups, rejected, programs, profiles, cases, profiles | {"fixture_hq": hq}, known)


def summary(groups, rejected):
    values = list(groups.values())
    samples = [t for g in values for t in g["samples"]]
    return dict(attempted=len(groups)+len(rejected), generated=len(groups), rejected=len(rejected),
                entries=sum(len(g["entries"])+len(g["local_events"]) for g in values),
                instructions=sum(g["instructions"] for g in values),
                effect_cards=sum(g["result"]["accepted"] > 0 for g in values),
                cases=len(samples), matched=sum(t["matched"] for t in samples),
                returned_objects=sum(len(t.get("returns", {}).get("instance_to_id", [])) for t in samples),
                withheld_writes=sum(len(t.get("returns", {}).get("missing", [])) for t in samples),
                accepted=sum(t["accepted"] for t in samples), negative=sum(
                    t["negative"] and t["paired"] for t in samples),
                isolated=sum(not t["paired"] for t in samples),
                reasons=dict(sorted(Counter(e for t in samples for e in t["issues"]).items())))


def run(payload, items, inv, manifest, index, home, seed, helpers, reference):
    roster, records = diagnostics.roster_for_task(payload, items, inv["catalog"], manifest, home, reference)
    require(roster["build"] == revision.BASE and roster["catalog_sha256"] == inv["catalog"]["sha256"],
            "current_graph_catalog")
    rows = {r["id"]: dict(r, steam_build=roster["build"]) for r in records}
    current = projections(inv, manifest, home, seed)
    groups, rejected, programs, profiles, cases, defs, known = _prepare(
        payload, rows, current, manifest, home, helpers, index)
    stamp = _driver.signature(home)
    if cases:
        runs, probe = _driver.invoke(home, seed, list(profiles.values()), cases, programs, modes=MODES)
        require(stamp == probe and len(runs) == len(MODES) and all(
            len(run["cases"]) == len(cases) and run["restores"] == runs[0]["restores"] for run in runs),
            "new_graph_probe_changed")
        for i in range(0, len(cases), 2):
            scene = cases[i]
            name = scene["name"]
            pair = [v["cases"][i:i+2] for v in runs]
            groups[name]["samples"].append(evidence.assess(scene, pair, defs, programs[name], known))
    for name, group in groups.items():
        group.update(result=evidence.reconcile(group["samples"]), unresolved=sorted(set(group["targets"])-known))
    return dict(build=roster["build"], seed=seed, catalog_sha256=roster["catalog_sha256"], driver_sha256=stamp,
                modes=list(MODES), profile_sha256=digest(profiles), programs_sha256=digest(programs),
                groups=groups, rejected=rejected, summary=summary(groups, rejected),
                proof_sha256=digest([groups, rejected]), whole_card_verified=False, live_verified=False, eligible=False)


def _verified(row, group):
    require(row["parsed"] and not row["generated"] and not row["executable"] and row["grade"] == "red"
            and row["sha256"] == group["sha256"] and row["id"] == group["name"]
            and row["novel_entries"]["source"] == "new" and digest(_proofs(row)) == group["proofs_sha256"]
            and group["targets"] == sorted(row.get("declared_cards", []))
            and group["eligible"] is group["live_verified"] is group["whole_card_verified"] is False,
            "新卡入口的来源、范围或依赖不同")
    samples = deepcopy(group["samples"])
    require(group["result"] == evidence.reconcile(samples) and samples == group["samples"], "缺少有效的镜像对照")
    for sample in samples:
        scene = sample["scene"]
        require(sample["execution_verified"] is sample["eligible"] is sample["output_verified"] is False
                and scene["name"] == row["id"] and scene["event"] in group["entries"] and scene["enabled"],
                "新卡场景与入口不一致")
        if sample["negative"]:
            require(not sample["paid"] and sample["opening_sha256"] == sample["final_sha256"] ==
                    sample["muted_sha256"] and not sample["accepted"], "拒绝行动仍改变状态")
        if not sample["accepted"]:
            continue
        created = sample["created"]
        ids = {c["id"] for c in created}
        require(sample["path"][0] == group["entries"][scene["event"]] == sample["entry"]
                and set(sample["calls"]) <= set(group["effects"])
                and sample["source"]["side"] == scene["owner"] and sample["before"] == scene["balance"]
                and len(ids) == len(created) and all(
                    c["name"] in group["targets"] and c["name"] not in group["unresolved"] and
                    c["side"] in (1, 2) and
                    c["zone"] in (c["side"]+2, c["side"]+4, 7) and
                    0 <= c["slot"] < (9 if c["zone"] in (3, 4) else 5)
                    and c["requested"] in (-1, c["slot"]) for c in created)
                and (created or sample["returned"] or sample["drawn"] or sample["damage"]),
                "额外结算或生成位置无法核实")


def attach(report, batch, *, seed, catalog):
    if not batch:
        return
    groups, rejected = batch["groups"], batch["rejected"]
    rows = {r["id"]: r for r in report["cards"] if r.get("official_id") and r.get("parsed")
            and r.get("novel_entries", {}).get("source") == "new"
            and (r.get("entry_extensions") or r.get("entry_conditions"))}
    require(batch["build"] == revision.BASE and batch["seed"] == seed and batch["catalog_sha256"] == catalog["sha256"]
            and batch["eligible"] is batch["whole_card_verified"] is batch["live_verified"] is False
            and tuple(batch["modes"]) == MODES and not groups.keys() & rejected.keys()
            and rows.keys() == groups.keys() | rejected.keys() and batch["summary"] == summary(groups, rejected)
            and batch["proof_sha256"] == digest([groups, rejected]), "新卡来源或计数不一致")
    for name, group in groups.items():
        _verified(rows[name], group)
    for name, group in groups.items():
        row = rows[name]
        # compiled retains its earlier meaning: a successfully aligned legacy schema.
        row.update(current_entries=group, generated=True, verified_alignment=False,
                   dependencies=sorted(set(row.get("dependencies", [])) | set(group["effects"])),
                   literal_cards=group["targets"], has_hand_entry=scenes.PLAY in group["entries"])
        if group["result"]["accepted"]:
            row.update(executable=True, grade="yellow", counter_only=False,
                       reason="现版入口拼接后在隔离内核中结算。只确认通过对照的行动")
        else:
            row.update(reason="本地指令已拼接，尚无满足依赖和位置要求的额外结算")
        row.setdefault("assumptions", []).append("事件名称、输出类型或可选文本仍有推断，未验证整张卡及衍生卡的后效")
    report["current_checks"] = {k:v for k,v in batch.items() if k != "groups"}
