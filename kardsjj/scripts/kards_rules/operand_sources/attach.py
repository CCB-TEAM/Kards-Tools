"""Attach ambiguous expression trials without binding a winner or changing the whole card."""
import json

from . import _candidate, checks, inspect_operands, probe
from ..bytecode import require
from .. import revision


def run(payload, inv, manifest, home, seed):
    out = inspect_operands(manifest, home, inventory_result=inv, seed=seed)
    src = out["source"]
    require(payload["build"] == inv["source"]["steam_build"] == src["steam_build"] == revision.BASE
            and src["manifest_sha256"] == inv["source"]["manifest_sha256"]
            and src["helper_sha256"] == payload["helper"] and out["seed"] == seed
            and src["kernel"] == probe.info(home), "事件参数试验的版本或来源不一致")
    return json.loads(json.dumps(out, allow_nan=False))


def _check(variant, held):
    require(variant["grade"] == "yellow" and "program" not in variant
            and variant["whole_card"] is variant["execution_verified"] is variant["automation_enabled"]
            is variant["normal_play_verified"] is False, "事件参数试验不能用于整张卡")
    _candidate(variant, held)
    trial = variant["trial"]
    if trial["status"] != "observed":
        require(not trial.get("cases"), "未匹配样本混入参数结果")
        return
    cases = trial["cases"]
    seen = {(step["pc"], step["value"]) for c in cases for step in c["conditions"]}
    missed = [[p, b] for p in variant["branches"] for b in (False, True) if (p, b) not in seen]
    require(cases and trial["direct_event_only"] and trial["repeatable"]
            and trial["receiver_semantics_verified"] is trial["complete"] is False
            and {c["mirror"] for c in cases} == {True, False}
            and all(c["trace_sha256"] and c["steps"] > 0 for c in cases)
            and trial["receiver_pairs"] == checks.compare_receiver(cases)
            and trial["alternate_cases"] == sum(c["alternate"] for c in cases)
            and trial["original_cases"] == len(cases) - trial["alternate_cases"]
            and trial["tested_edges"] == len(seen) and trial["missing_edges"] == missed
            and trial["unfilled_damage_outputs"] == sum(len(c["unfilled_damage_outputs"]) for c in cases),
            "事件输入、未命中分支或接收对象对照不一致")


def attach(report, out):
    if not out:
        return
    rows = {c["id"]: c for c in report["cards"] if c.get("status") == "matched"}
    require(out["active_cards"] == 0 and out["direct_event_only"] and out["grade"] == "yellow"
            and out["execution_verified"] is out["bindings_reusable"] is out["normal_play_verified"] is False
            and not out["cards"].keys() & out["changed_cards"].keys(), "局部入口不能作为有效卡牌登记")
    for prefix in ("", "changed_"):
        total = out[prefix+"summary"]
        cards = out[prefix+"cards"]
        for name, group in cards.items():
            row = rows[name]
            require(row["sha256"] == group["sha256"] and group["official"] == bool(row.get("official_id"))
                    and group["whole_card"] is False, "事件样本身份不一致")
            for label, entry in group["entries"].items():
                variants = entry["variants"]
                require(entry["winner"] is None and entry["execution_verified"] is False
                        and len(variants) == (2 if entry["paired"] else 1)
                        and all(v["name"] == label for v in variants), "候选中出现未经确认的单一结论")
                for v in variants:
                    _check(v, out["validation"])
                if entry["paired"]:
                    require(entry["operator_comparison"] == checks.compare_operators(variants),
                            "运算符对照不一致")
        entries = [e for c in cards.values() for e in c["entries"].values()]
        variants = [v for e in entries for v in e["variants"]]
        tests = [v["trial"] for v in variants]
        require(total["cards"] == len(cards) and total["entries"] == len(entries)
                and total["variants"] == len(variants)
                and total["cases"] == sum(len(t.get("cases", [])) for t in tests)
                and total["tested_edges"] == sum(t.get("tested_edges", 0) for t in tests)
                and total["total_edges"] == sum(2*len(v["branches"]) for v in variants)
                and total["different_receiver_effects"] == sum(t.get("receiver_pairs", {}).get("changed_effect", 0)
                                                              for t in tests)
                and total["different_operator_effects"] == sum(e["operator_comparison"].get(
                    "totals", {}).get("changed_effect", 0) for e in entries), "事件对照总数不一致")
    for k in ("cards", "changed_cards"):
        for name, group in out[k].items():
            rows[name]["operand_sources"] = group
    report["operand_sources"] = {k: v for k, v in out.items() if k not in ("cards", "changed_cards")}
