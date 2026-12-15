"""Additional paired countermeasure trials. Never replace or relabel the earlier reaction sample."""
import json

from .. import kernel_bridge as bridge
from ..bytecode import require
from ..reaction_trials import summarize_group
from ..reactions.probe import scenes_for
from ..storage import digest
from . import evidence as ev
from ._driver import context_info, run
from .audit import ERRORS, MODES, assess


def _baseline(record):
    raw = record.get("reaction") or {}
    return dict(sha256=digest(raw), status=raw.get("status"), accepted=raw.get("accepted"),
                observed=raw.get("observed"), reasons=sorted({s.get("basis", "") for s in raw.get("samples", [])}))


def _failure(record, issue, seed, status="unsupported_context"):
    return dict(name=record.get("id"), seed=seed, status=status, issue=str(issue), baseline=_baseline(record),
                ok=False, eligible=False, accepted=False, accepted_count=0, repeatable=False, toggled=False,
                samples=[], observed=0, mode_order=[])


def _plan(key, rows, programs, definitions, catalog):
    record, program = rows[key], programs[key]
    require(record["id"] == key and record["compiled"] and record["kind"] == "countermeasure"
            and program["definition"]["type"] == "gotcha" and digest(program) == record["program_sha256"],
            "反制程序与当前卡不匹配")
    require(not (record.get("reaction") or {}).get("accepted"), "原路径已核实")
    static = record["static"]
    require(static["id"] == key and static["steam_build"] == catalog["build"]
            and static["sha256"] == record["sha256"] and static["reference_match"] is True
            and static["reference_pinned"] is True and not static["differing_fields"]
            and static["stats"]["cost"] == program["definition"]["kredits"], "反制静态元数据未核实")
    definition, _ = bridge._candidate_input(key, programs, definitions)
    require(len(definition.get("usedTriggers", [])) == static["trigger_count"] == len(static["trigger_indices"])
            and not definition.get("suppressionExceptionTriggers") and not static["suppression_trigger_count"]
            and not static["suppression_trigger_indices"], "反制注册数或压制例外发生变化")
    methods = {s.get("fn") for b in ev.bodies(program) for s in b}
    require(not methods.intersection({"GetAllActiveStaticCards", "GetAllStaticCards", "GetRandomBritishAir",
                                      "GetAllForecastCards", "Forecast"}), "完整静态卡池及递归选取未核实")
    scenes = scenes_for(program)
    require(scenes, "当前入口没有对应可执行场景")
    refs = {name: ev.dependency(name, catalog, rows, programs) for name in ev.literals(program)}
    for name, proof in refs.items():
        require(name in definitions and definitions[name]["name"] == name, "静态依赖没有同名内核定义")
        if not proof["data_only"]:
            bridge._candidate_input(name, programs, definitions)
    return scenes, refs


def _group(key, seed, record, groups, plan, program, sites, helpers):
    scenes, refs = plan
    summary = summarize_group(*groups[:2])
    valid = len(groups) == len(MODES) and all(
        g["name"] == key and g["mode"] == mode and g["status"] == "sampled" and g["seed"] == seed
        and g["toggle"] == groups[0]["toggle"] and [s["scene"] for s in g["samples"]] == list(scenes)
        and all(s["name"] == key and s["seed"] == seed for s in g["samples"])
        for mode, g in zip(MODES, groups, strict=True))
    for i, item in enumerate(summary["samples"]):
        samples = [g["samples"][i] for g in groups] if valid else []
        decision = assess(samples, program, sites, helpers, record["static"], refs,
                          toggled=valid and summary["toggled"] and item["paired"])
        if valid and summary["toggled"] and not item["paired"]:
            decision["basis"] = ("本局面没有触发反制" if item["status"] in ("condition_not_met", "entry_not_reached")
                                 else "本局面未形成有效的激活与未激活对照")
        item.update(decision)
    passed = sum(s["accepted"] for s in summary["samples"])
    summary.update(name=key, seed=seed, baseline=_baseline(record), mode_order=list(MODES),
                   accepted=bool(passed), accepted_count=passed, dependencies=refs,
                   experiment_sha256=digest(groups))
    return summary


def observe(programs, proofs, home, seed, helpers, *, rows, catalog, targets=None):
    """Return additional evidence by card ID for unaccepted, compiled countermeasures.

    rows is the current full id→record map, including prior reaction summaries when
    available. catalog is pool.build_pool's result. programs must contain freshly
    compiled sources plus any compiled literal dependencies. No default IR fallback.
    """
    if targets is None:
        targets = [n for n, r in rows.items() if r.get("compiled") and r.get("kind") == "countermeasure"
                   and not (r.get("reaction") or {}).get("accepted") and n in programs]
    keys = sorted(bridge._explicit_names(targets, seed))
    require(len(keys) == len(set(keys)), "反制试验卡名重复")
    if not keys:
        return {}
    home = bridge._home(home)
    info = context_info(home)
    definitions = json.loads((home / "BotData/cards.live.json").read_bytes())
    bound, output = {}, {}
    for key in keys:
        try:
            bound[key] = _plan(key, rows, programs, definitions, catalog)
        except ERRORS as exc:
            output[key] = _failure(rows.get(key, {"id": key}), exc, seed)

    def batch(names):
        if not names:
            return
        plans = {k: bound[k][0] for k in names}
        refs = {n: r for k in names for n, r in bound[k][1].items()}
        static = {n for n, r in refs.items() if r["data_only"]}
        dynamic = set(refs) - static
        try:
            results = [run(names, programs, definitions, static, dynamic, plans, home, seed,
                           info["context_sha256"], mode) for mode in MODES]
            require(all([g["name"] for g in groups] == names for groups in results), "反制试验返回顺序不符")
        except ERRORS as exc:
            if len(names) > 1:
                split = len(names) // 2
                batch(names[:split])
                batch(names[split:])
            else:
                output[names[0]] = _failure(rows[names[0]], exc, seed, "trial_error")
            return
        for key, *groups in zip(names, *results, strict=True):
            try:
                output[key] = _group(key, seed, rows[key], groups, bound[key], programs[key],
                                     proofs.get(key, []), helpers)
            except ERRORS as exc:
                output[key] = _failure(rows[key], exc, seed, "audit_error")

    batch(list(bound))
    require(context_info(home) == info, "反制补充试验来源已变化")
    return {key: output[key] for key in keys}
