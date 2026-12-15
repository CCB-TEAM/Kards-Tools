"""Repeat host read-only queries on still-unconfirmed cards after the effect pass."""
from . import passive_events as queries, revision
from .analysis import _profile, read_record, recompile
from .bytecode import require
from .storage import digest


def plan(cards, index, helpers, build):
    if build != revision.BASE or not helpers.get("source"):
        return {}
    candidates = {row["id"]: row for row in cards if row.get("official_id") and row["grade"] == "red"}
    selected = queries.plan(candidates, index)
    if not selected:
        return {}
    subjects = {}
    for name, methods in selected.items():
        row = candidates[name]
        subjects[name] = dict(program_sha256=row["program_sha256"], static_sha256=digest(row["static"]),
                              inferred_defaults=row.get("inferred_defaults"), methods=methods)
    return {"queries/local": dict(build=build, subjects=subjects)}


def run(payload, items, manifest, index, home, seed, helpers, reference):
    rows, programs, failures = {}, {}, {}
    for name, desc in payload["subjects"].items():
        try:
            item = items[name]
            static = _profile(item, read_record(item, manifest), reference)
            require(item["steam_build"] == payload["build"] == revision.BASE and digest(static) == desc["static_sha256"],
                    "局部查询的本地声明变化")
            program = recompile(item, manifest, index, desc["program_sha256"], helpers=helpers)
            row = dict(item, compiled=True, grade="red", program_sha256=desc["program_sha256"],
                       static=static, inferred_defaults=desc["inferred_defaults"])
            require(queries.plan([row], {name: program}).get(name) == desc["methods"], "查询入口变化")
            rows[name], programs[name] = row, program
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            failures[name] = str(exc)
    result = queries.run(programs, rows, seed=seed, home=home)
    require(result["build"] == payload["build"] and result["results"].keys() == programs.keys() and
            result["seed"] == seed and not result["summary"]["whole_cards_verified"], "局部查询来源或范围不同")
    result["failures"] = failures
    return result


def attach(report, batch):
    if not batch:
        return
    items = {row["id"]: row for row in report["cards"] if row.get("official_id")}
    for name, records in batch["results"].items():
        item = items[name]
        require(item["grade"] == "red" and not item["executable"], "原始效果分级有变化，应重新排入查询")
        for label, record in records.items():
            require(record["scope"] == "synthetic_local_query" and record["depends_on_symbols"] is True
                    and record["effect_verified"] is record["live_verified"] is False
                    and record["static_sha256"] == item["sha256"]
                    and record["program_sha256"] == item["program_sha256"], "局部查询证据与目标不同")
            if record.get("query_verified"):
                require(record["replay_equal"] is True and record["samples"] > 0 and not record["missing_pc"]
                        and ((record["status"] == "conditional" and len(record["outputs"]) >= 2)
                             or (record["status"] == "explicit_constant" and label == "GetPlayFromHandDamage"
                                 and len(record["outputs"]) == 1 and type(record["outputs"][0]) is int
                                 and record["outputs"][0] > 0)), "局部查询没有形成有效的正反对照或明确的伤害预览")
        item["query_checks"] = records
    report["queries"] = {k: v for k, v in batch.items() if k != "results"}
