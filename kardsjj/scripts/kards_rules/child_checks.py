"""Admit a passive definition only for an observed creation, never for play or combat."""
from . import static_children as probes
from .analysis import recompile
from .bytecode import require
from .storage import digest

BOARD = probes.evidence.BOARD


def plan(rows, roster):
    # Save only facts needed to reconstruct the inputs if a worker is restarted.
    subjects = {row["id"]: {k: row[k] for k in ("segments", "compiled", "has_hand_entry", "entries",
                                                  "local_events", "literal_cards", "program_sha256") if k in row}
                for row in rows if row.get("official_id") and
                (row.get("static", {}).get("has_local_functions") is False or
                 (row.get("has_hand_entry") and row.get("literal_cards")))}
    return dict(subjects=subjects, static_sha256=digest(roster))


def run(payload, items, catalog, manifest, home, seed, reference):
    from .diagnostics import roster_for_task
    _, rows = roster_for_task(payload, items, catalog, manifest, home, reference)
    for row in rows:
        row.update(payload["subjects"].get(row["id"], {}))
    result = probes.observe(rows, catalog, home=home, manifest=manifest, seed=seed)
    require(result["build"] == catalog["steam_build"] and result["seed"] == seed
            and probes.summary(result)["tested"] > 0, "静态生成试验来源或数量不符")
    return result


def inputs(rows, result):
    """Create a throwaway view for derived.plan and triggers.plan exclusively."""
    if not result:
        return rows, {}
    general = probes.accepted(result)
    board = probes.accepted(result, restricted=True, methods=[BOARD])
    require(general.items() <= board.items(), "静态子项的一般与后排范围不一致")
    expanded = []
    for row in rows:
        name = row["id"]
        if name in board:
            require(row.get("official_id") and row.get("segments") == 0 and row.get("compiled") is False
                    and row["sha256"] == board[name] == row["static"]["sha256"], "静态子项不是本机当前的无指令单位")
        if name in general and not row["static"].get("eligible_for_probe"):
            row = dict(row, static=dict(row["static"], eligible_for_probe=True))
        expanded.append(row)
    return expanded, {k: v for k, v in board.items() if k not in general}


def restrict(results, jobs, audit, items, manifest, index, helpers):
    """A support-only proof cannot leak into a different scenario during resume."""
    for key, job in jobs.items():
        if not key.startswith("derived/support/"):
            continue
        name = key.split("/", 2)[2]
        require(set(job["subjects"]) == {name} and audit, "限定后排生成必须单独核验")
        if name not in results:
            continue  # A failed worker has already been recorded. Do not manufacture its result.
        trial = results[name]
        allowed = False
        if trial.get("ok"):
            try:
                entry = recompile(items[name], manifest, index, job["subjects"][name]["sha256"], helpers=helpers)
                allowed = probes.receipt(audit, trial, entry)
            except (ValueError, KeyError, IndexError, TypeError):
                pass
            if not allowed:
                trial.update(ok=False, status="support_creation_unconfirmed", error="未能核对限定的己方后排生成路径",
                             missing=sorted(set(trial.get("missing", [])) | {"SpawnCardOnBattlefield<后排生成范围>"}))
        trial["restricted_creation"] = allowed


def attach(report, audit):
    if not audit:
        return
    rows = {r["id"]: r for r in report["cards"] if r.get("official_id")}
    summary = probes.summary(audit)
    records = audit["candidates"]
    for name, candidate in records.items():
        row = rows[name]
        require(row["sha256"] == candidate["sha256"], "衍生卡验证版本不同")
        checks = audit["results"].get(name, {}).get("methods", {})
        row["child_checks"] = dict(scope=candidate["scope"], opaque=candidate["opaque"],
                                    available=sorted(k for k, v in checks.items() if v["available"]),
                                    blocked_by=candidate["blocked_by"],
                                    proofs={k: v["proof_sha256"] for k, v in checks.items() if v["available"]})
    parents, restricted = set(), set()
    for row in report["cards"]:
        for trial in (row.get("trial", {}), *row.get("triggers", {}).values(), *row.get("scenes", {}).values()):
            if not trial.get("ok") or not trial.get("derived"):
                continue
            names = set(trial.get("requestedSpawns", [])) & records.keys()
            added = sorted(k for k in names if records[k]["scope"] in {"passive", "restricted"})
            if not added:
                continue
            if any(records[k]["scope"] == "restricted" for k in added):
                require(trial.get("restricted_creation") is True, "限定子项缺少实际后排生成记录")
                restricted.add(row["id"])
            parents.add(row["id"])
            trial["checked_children"] = added
            row["child_inputs"] = sorted(set(row.get("child_inputs", [])) | set(added))
    report["child_checks"] = dict(summary, parents=sorted(parents), support_only=sorted(restricted),
                                  report_sha256=audit["report_sha256"], source=audit["source"])
