"""Attach traceable query fragments without turning alternatives into bindings."""
import json

from . import inspect_sources, probe
from ..bytecode import require
from .. import revision


def run(payload, inv, manifest, home, seed):
    out = inspect_sources(manifest, home, inventory_result=inv, seed=seed)
    src = out["source"]
    require(payload["build"] == inv["source"]["steam_build"] == src["steam_build"] == revision.BASE
            and src["manifest_sha256"] == inv["source"]["manifest_sha256"]
            and src["helper_sha256"] == payload["helper"] and out["seed"] == seed
            and src["kernel"] == probe.info(home), "数组来源或试验版本不一致")
    return json.loads(json.dumps(out, allow_nan=False))


def _observations(segment, query=False):
    require(segment["execution_verified"] is segment["trigger_verified"] is segment["whole_card"] is False
            and "diagnostic_program" not in segment and "candidate_event" not in segment,
            "局部查询不能作为整卡程序使用")
    trial = segment["counterfactual" if query else "trial"]
    cases = trial.get("cases", [])
    if trial["status"] == "observed":
        require(trial["repeatable"] and cases and {t["mirror"] for t in cases} == {True, False}
                and all(t["query_only"] is query and t["trace_sha256"] and t["before_sha256"]
                        and t["after_sha256"] and (t["visited"] == ([] if query else t["source"]))
                        for t in cases), "数组读取顺序或镜像局面不符")
    else:
        require(not cases, "未核对片段仍有观察结果")
    return len(cases)


def attach(report, out):
    if not out:
        return
    rows = {c["id"]: c for c in report["cards"] if c["status"] == "matched"}
    held = out["validation"]
    require(out["grade"] == "yellow" and out["active_cards"] == 0 and not held["errors"]
            and out["normal_play_verified"] is out["execution_verified"] is out["bindings_reusable"] is False
            and not out["cards"].keys() & out["changed_cards"].keys(), "数组来源混入未核实的绑定")
    for field, stat in (("cards", "summary"), ("changed_cards", "changed_summary")):
        totals = out[stat]
        count = observed = pairs = queries = 0
        for key, info in out[field].items():
            row = rows[key]
            require(row["sha256"] == info["sha256"] and bool(row.get("official_id")) == info["official"]
                    and info["whole_card"] is info["execution_verified"] is False, "数组来源卡身份变化")
            for d in info["sources"]:
                count += 1
                require(d["execution_verified"] is False and d["grade"] == "yellow", "来源已误启用")
                if segment := d.get("segment"):
                    require(d["status"] == "inferred" and segment["name"] == d["name"]
                            and held["source_names"][d["name"]]["matched"] >= 2, "片段缺少留出对照")
                    observed += _observations(segment)
                if alternatives := d.get("alternatives"):
                    check = d["comparison"]
                    require(not d.get("name") and d["status"] == "ambiguous" and check["winner"] is None
                            and check == probe.compare(alternatives), "先后顺序与目标尚未唯一，拒绝选定一种解释")
                    for alternative in alternatives:
                        pairs += _observations(alternative)
                        queries += _observations(alternative, True)
            row["collection_sources"] = info
        require((len(out[field]), count, observed, pairs, queries) == tuple(totals[k] for k in
                ("cards", "sources", "cases", "paired_cases", "counterfactual_queries")), "数组来源统计不一致")
    report["collection_sources"] = {k: v for k, v in out.items() if k not in ("cards", "changed_cards")}
