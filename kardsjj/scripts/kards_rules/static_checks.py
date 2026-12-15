"""Check isolated basic-unit experiments without upgrading a card's rule grade."""
from . import analysis, diagnostics, revision, static_actions
from .bytecode import require
from .storage import digest

KEY = "static-actions"


def plan(jobs, build):
    if build != revision.BASE or "veteran-actions" not in jobs:
        return {}
    return {KEY: dict(static_sha256=jobs["veteran-actions"]["static_sha256"])}


def restore_empty(rows, manifest, reference):
    # Queue restarts can enter this task before inspection results are in memory.
    # Read the same export again and independently require an empty local function table.
    for row in rows:
        if row["kind"] in static_actions.pool.UNIT and row["static"].get("has_local_functions") is False:
            checked = analysis.inspect_card(row, manifest, {}, static_reference=reference)
            require(checked.get("segments") == 0 and checked["compiled"] is False
                    and digest(checked["static"]) == digest(row["static"]), "基础单位出现未核对的本地指令")
            row.update(segments=checked["segments"], compiled=checked["compiled"])


def run(payload, items, catalog, manifest, home, seed, reference):
    roster, rows = diagnostics.roster_for_task(payload, items, catalog, manifest, home, reference)
    restore_empty(rows, manifest, reference)
    result = static_actions.observe(rows, catalog, manifest=manifest, home=home, seed=seed)
    require(result["build"] == roster["build"] == revision.BASE and result["seed"] == seed and
            result["source"]["catalog_sha256"] == roster["catalog_sha256"] and
            result["source"]["driver_sha256"] == static_actions._driver.signature(home),
            "基础行动来源不一致")
    return result


def attach(report, batch):
    if not batch:
        return
    groups = batch["groups"]
    require(digest({k: v for k, v in batch.items() if k != "report_sha256"}) == batch["report_sha256"]
            and batch["seed"] == report["seed"] and batch["build"] == report["build"]
            and batch["source"]["catalog_sha256"] == report["catalog"]["sha256"]
            and batch["source"]["programs"] == 0 and batch["repeats"] == 2
            and batch["summary"] == static_actions.audit.totals(groups)
            and all(batch[k] is False for k in static_actions.audit.NO_RULE),
            "基础行动证据不完整")
    rows = {row["id"]: row for row in report["cards"] if row.get("official_id")
            and row.get("static", {}).get("has_local_functions") is False and row["kind"] in static_actions.pool.UNIT}
    require(groups.keys() == rows.keys(), "基础单位清单不完整")
    attached = {}
    for key, row in rows.items():
        group = groups[key]
        paths = group["paths"]
        require(group["id"] == key and group["sha256"] == row["sha256"]
                and all(group[k] is False for k in static_actions.audit.NO_RULE)
                and group["locally_matched"] == (bool(paths) and all(
                    p["matched"] and p["mirrored"] for p in paths)), "基础单位身份或镜像证据不一致")
        # Prior diagnostics arrive independently in the queue. Never let them seed a scene.
        attached[key] = dict(group, prior=static_actions._prior(row))
    for key, panel in attached.items():
        rows[key]["static_actions"] = panel
    report["static_actions"] = dict({k: v for k, v in batch.items() if k not in ("groups", "report_sha256")},
                                    raw_sha256=batch["report_sha256"], summary=static_actions.audit.totals(attached))
