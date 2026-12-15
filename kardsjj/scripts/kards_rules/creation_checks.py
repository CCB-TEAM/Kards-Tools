"""Keep narrow creation evidence apart from ordinary, fully bound offer results."""
from collections import Counter

from . import creation_evidence
from .bytecode import require
from .storage import digest


def collect(roster, rows, programs, batch, home, mode, helpers, observation=None):
    if not batch.get("paths"):
        return
    try:
        audit = creation_evidence.audit(roster, rows, programs, batch, home, mode=mode, helpers=helpers,
                                        observation=observation)
    except (KeyError, TypeError, IndexError, ValueError, RuntimeError, OSError) as exc:
        # Preserve the original settled results even if this optional check
        # cannot execute. Its failure is visible in the separate statistics.
        batch["audit_issue"] = str(exc)
        return
    batch["creation_audit"] = audit


def _check(key, mode, seed, path, entry, rows):
    raw = path.get("raw_sha256" if mode == "draw" else "trace_sha256")
    option = path["option" if mode == "draw" else "index"]
    require(entry["name"] == key and entry["option"] == option and entry["seed"] == seed
            and entry["original_sha256"] == raw and entry["original_issues"] == path.get("issues", [])
            and entry["eligible"] is False, "创建对照与原始路径不符")
    if not entry["accepted"]:
        return
    pending = path.get("missing" if mode == "draw" else "dependencies", {})
    expected = ["unresolved_dependencies"]
    if mode == "followup":
        expected.append("extra_spawn_out_unverified")
    require(raw and len(raw) == 64 and entry["issue"] is None and entry["grade"] == "yellow"
            and entry["original_replayed"] is entry["registration_invariant"] is True
            and path["issues"] == expected and not path["diagnostics"] and path["repeatable"] is True
            and path["waiting"] is False and not path.get("accepted") and not path.get("settled")
            and pending and set(pending) == set(entry["registration_unknown"])
            and all(issues == [creation_evidence.UNKNOWN] for issues in pending.values()),
            "仍有其他创建依赖或状态未核对")
    require(set(entry["summary"]) == {c["name"] for c in path["creations"]}
            and all(rows[name]["compiled"] for name in pending), "生成对象缺少确定的本机程序")
    if mode == "draw":
        require(path["read_matched"] and path["draw_matched"] and path["settlement_matched"], "抽取不完整")
    else:
        require(path["pick_matched"] and path["created_matched"] and path["delta_matched"]
                and (mode != "followup" or path["spawn_readback"]), "选择或生成未核对")
    controls = entry["controls"]
    masks = creation_evidence.lifetime.controls(entry["summary"], rows, pending)
    require(len(masks) == len(controls) == entry["expected_controls"] > 1 and
            [x["mask"] for x in controls] == masks and controls[0]["sha256"] == entry["evidence_sha256"]
            and all(c["matched"] is True and c["sha256"] == c["replay_sha256"] and c["raw_sha256"] == raw
                    for c in controls), "创建对照未覆盖全部可区分的触发登记")


def attach(cards, offers, catalog):
    rows = {r["id"]: r for r in cards}
    summary = {}
    for mode, batch in [*(("offers", v) for _, v in sorted(offers.items())), *sorted(catalog.items())]:
        audit = batch.get("creation_audit")
        if not audit and not batch.get("audit_issue"):
            continue
        stats = summary.setdefault(mode, dict(paths=0, candidates=0, accepted_count=0, controls=0,
                                              confirmed=[], added=[], issues=[], evidence=[]))
        if not audit:
            stats["issues"].append(batch["audit_issue"])
            continue
        require(audit["mode"] == mode and audit["input_sha256"] == batch["input_sha256"]
                and audit["original_driver_sha256"] == batch["driver_sha256"]
                and audit["eligible"] is audit["card_verified"] is audit["live_equivalent"] is False
                and audit["results"].keys() == batch["results"].keys(), "创建试验输入与原分支不同")
        counts = Counter()
        for key, group in sorted(audit["results"].items()):
            row = rows[key]
            originals = batch["results"][key]["paths"]
            accepted = 0
            for position, (entry, source) in enumerate(zip(group["paths"], originals, strict=True)):
                seed = batch["seed"] if mode == "offers" else source["seed"]
                require(position == entry["position"], "创建试验顺序错误")
                _check(key, mode, seed, source, entry, rows)
                counts["paths"] += 1
                counts["controls"] += len(entry.get("controls", []))
                counts["candidates"] += int("registration_unknown" in entry)
                counts["accepted_count"] += int(entry["accepted"])
                if "registration_unknown" not in entry:
                    continue
                row.setdefault("creation_checks", []).append(dict(entry, mode=mode, selected=source.get("selected")))
                accepted += int(entry["accepted"])
            require(group["accepted_count"] == accepted and group["accepted"] == bool(accepted),
                    "创建组计数不一致")
            if accepted and key not in stats["confirmed"]:
                stats["confirmed"].append(key)
                if not row["executable"]:
                    row.update(executable=True, grade="yellow",
                               reason="复现了本次创建至进入手牌的结果，改变可能的登记组合仍一致。后续使用待核对")
                    stats["added"].append(key)
        for field in ("paths", "candidates", "accepted_count", "controls"):
            require(counts[field] == audit[field], "生成路径及对照总数不符")
            stats[field] += counts[field]
        stats["evidence"].append(dict(input_sha256=audit["input_sha256"], driver_sha256=audit["driver_sha256"],
                                      original_driver_sha256=audit["original_driver_sha256"], sha256=digest(audit)))
    return summary
