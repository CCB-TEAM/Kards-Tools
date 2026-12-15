"""Reproduce GetChooseSpawnCards with both a constrained evaluator and isolated KLink."""
from collections import defaultdict
from .. import diagnostics, pool_trials, revision
from ..analysis import recompile
from ..bytecode import require
from ..storage import digest
from . import _driver, scenes, tags, verification


def plan(cards, index, roster, build):
    if build != revision.BASE or not roster.get("complete"):
        return {}
    names = {c["id"]: c["program_sha256"] for c in cards if c.get("official_id") and c.get("compiled")
             and "GetChooseSpawnCards" in index[c["id"]].get("locals", {})}
    return {"choice-sources": dict(subjects=names, static_sha256=digest(roster), build=build)} if names else {}


def compare(programs, pool, seed, items, home, manifest):
    legacy = tags.table(home)
    labels = sorted({label for group in legacy.values() for label in group})
    actual = pool_trials._checked(pool)
    scopes = pool_trials._scopes(pool)
    tests = [scene for key, pg in sorted(programs.items()) for scene in scenes.cases(key, pg, pool, seed)]
    runs, token = _driver.invoke(home, seed, actual, tests, programs, labels)
    require(digest(runs[0]["tags"]) == digest(runs[1]["tags"]) and
            all(len(tests) == len(t["results"]) for t in runs), "incomplete_comparison")
    signals, counts = tags.audit(items, manifest, legacy, runs[0]["tags"])
    evidence = dict(labels={t: set(v) for t, v in runs[0]["tags"].items()},
                    unknown={n for n, v in signals.items() if v["status"] != "same_count"})
    groups = defaultdict(list)
    for case, a, b in zip(tests, runs[0]["results"], runs[1]["results"], strict=True):
        name = case["id"]
        try:
            proof = verification.check(programs[name], case, pool, scopes, evidence, a, b)
        except (TypeError, ValueError, KeyError, IndexError, AttributeError) as exc:
            proof = dict(scene=case, matched=False, issue=str(exc)[:100])
        groups[name].append(proof)
    results = {}
    for name, cases in groups.items():
        complete = all(c["matched"] for c in cases)
        if complete:
            try:
                verification.compare(cases)
            except (KeyError, ValueError, TypeError):
                complete = False
        results[name] = dict(status="observed" if complete else "unconfirmed", program_sha256=digest(programs[name]),
                             cases=cases, execution_verified=False, bindings_reusable=False, eligible=False)
    summary = verification.summary(results)
    require(summary["matched_cards"] > 0, "没有可重现的选牌结果")
    return dict(groups=results, summary=summary, tag_fields=signals, tag_summary=counts,
                seed=seed, build=pool["build"], static_table_sha256=tags.TABLE, probe_sha256=token,
                repeats=2, scope="isolated_chooser", live_verified=False, eligible=False)


def run(payload, items, catalog, manifest, index, home, seed, helpers, reference):
    roster, rows = diagnostics.roster_for_task(payload, items, catalog, manifest, home, reference)
    require(payload["build"] == roster["build"] == revision.BASE, "选牌局面输入构建不同")
    programs = {k: recompile(items[k], manifest, index, sha, helpers=helpers) for k, sha in payload["subjects"].items()}
    return compare(programs, roster, seed, {r["id"]: items[r["id"]] for r in rows}, home, manifest)


def attach(report, result):
    if not result:
        return
    rows = {c["id"]: c for c in report["cards"] if c.get("official_id") and c["status"] == "matched"}
    require(result["build"] == revision.BASE and result["repeats"] == 2 and result["scope"] == "isolated_chooser"
            and result["eligible"] is result["live_verified"] is False
            and result["static_table_sha256"] == tags.TABLE and result["probe_sha256"]
            and result["summary"] == verification.summary(result["groups"])
            and result["tag_summary"]["records"] == len(rows)
            and not result["tag_summary"]["label_verified"], "选牌读取或分类证据不一致")
    for key, fields in result["tag_fields"].items():
        require(rows[key]["sha256"] == fields["sha256"] and fields["label_verified"] is False,
                "本地标签索引发生变化")
        rows[key]["tag_fields"] = fields
    for key, group in result["groups"].items():
        require(group["execution_verified"] is group["bindings_reusable"] is group["eligible"] is False
                and group["program_sha256"] == rows[key]["program_sha256"], "选牌指令来源变化")
        if group["status"] == "observed":
            require({c["scene"]["owner"] for c in group["cases"]} == {1, 2}
                    and all(c["matched"] and c["scene"]["id"] == key and c["trace_sha256"]
                            and c["pc_sha256"] and c["count"] == c["steps"] > 0
                            and len(c["observed"]["names"]) == len(c["observed"]["ids"])
                            for c in group["cases"]), "候选列表、步数或阵营未复核")
            verification.compare(group["cases"])
        rows[key]["choice_sources"] = group
    report["choice_sources"] = {k: v for k, v in result.items() if k not in ("groups", "tag_fields")}
