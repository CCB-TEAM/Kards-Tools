"""Scope-checked, static dependencies for a *single creation window*.

A returned ID may participate in the named creation paths. It is not a
general-purpose fixture, a hand action, a combat rule, or a verified parent.
Opaque metadata remains excluded by default. If explicitly requested, a
restricted entry is only usable before any later script, tag or custom-name read.

最小接入示例。只对同一批次的原始 inspect_card 行和已核对的目录生效。

    audit_result = observe(rows, catalog, manifest=manifest, home=home, seed=seed)
    normal = accepted(audit_result)
    board = accepted(audit_result, restricted=True, methods=["SpawnCardOnBattlefield"])

derived.plan 的每个父项只使用该项实际涉及的生成方法。如果只在己方后排
追加单位，可以对照 board。其他父项及 triggers.plan.child_static 只取 normal。
始终要求映射中记录的 sha256 与当前待测记录一致。原有受限卡池外的旧项
另行判断。可核对编号进入原有 payload["static"]，不要改全局 eligible_for_probe。

    results = derived.run(payload, items, manifest, index, home, seed, helpers)
    for key, desc in payload["subjects"].items():
        if set(desc["refs"]) & (board.keys() - normal.keys()):
            program = analysis.recompile(items[key], manifest, index, desc["sha256"], helpers=helpers)
            if not receipt(audit_result, results[key], program):
                results[key].update(ok=False, eligible=False, status="restricted_child_unverified")

receipt 在压缩结果前使用。它只认可已查明的后排生成、可选闪击和数量判断。
现有 probe 从同名旧表加载，已与当前字段投影独立比较，无需另写定义。
definitions 仅在另建临时 cards.json 时使用，不含未知自定义名。此处证据
不覆盖生成之后的操作、战斗、其他单位上的新触发、老练升级或真实对局。
"""
from collections import Counter
import re

from .. import alignment, helper_evidence, inventory, pool, rarity, static_evidence
from ..bytecode import decode, require
from ..storage import digest
from . import profiles, evidence, _driver
from .profiles import audit
from .receipts import receipt


def _seal(doc):
    return digest({k: v for k, v in doc.items() if k != "report_sha256"})


def observe(cards, catalog, *, manifest=inventory.STEAM, home=alignment.HOME, seed=1):
    """Real .NET creation and callbacks against current and original definitions, twice."""
    home, manifest = pool._local(home), pool._local(manifest)
    cards = list(cards)
    info, ref = profiles._inspect(cards, catalog, manifest, home)
    body, source = helper_evidence.reviewed_export(manifest)
    model = helper_evidence._spawn(decode(body))
    require(source["steam_build"] == info["build"] and model["methods"] == {"false": 3, "true": 6}
            and model["wrappers"].keys() == set(evidence.ENTRIES), "当前入场参数或方法尚未核实")
    candidates = {n: c for n, c in info["candidates"].items() if c["scope"] in profiles.SUPPORTED}
    legacy = {n: {k: v for k, v in ref["live"][n].items() if k in profiles.LEGACY_FIELDS} for n in candidates}
    current = [r["static_fields"] for r in candidates.values()]
    require(candidates and all(digest(legacy[n]) == c["old_sha256"] for n, c in candidates.items()),
            "静态子项参照不符")
    cases = [case for n in candidates for case in evidence.scenarios(n)]
    runs, driver = _driver.invoke(home, seed, current, legacy, cases)
    results = evidence.assess(candidates, cases, runs, seed, model["methods"])
    require(inventory._build(manifest) == info["build"] and static_evidence.load_reference(home)["pinned"],
            "试验期间构建或定义有变化")
    restricted = {n for n, v in candidates.items() if v["scope"] == "restricted"}
    callers = {row["id"]: dict(sha256=row["program_sha256"], cost=row["cost"], kind=row["kind"])
               for row in cards if row.get("has_hand_entry") and row.get("compiled")
               and row.get("official_id") and restricted.intersection(row.get("literal_cards", []))}
    result = dict(info, seed=seed, results=results, driver_sha256=driver, source=source, flags=model["methods"],
                  restricted_callers=callers,
                  methods=list(evidence.METHODS), window="creation_only", callbacks_inferred=True,
                  live_verified=False, tested=len(cases))
    result["report_sha256"] = _seal(result)
    return result


def _requested(methods):
    if methods is None:
        return set(evidence.METHODS)
    if isinstance(methods, str):
        methods = (methods,)
    names = set(methods)
    require(names and names <= set(evidence.METHODS), "不支持的生成方法或空范围")
    return names


def _valid(report):
    return (report.get("window") == "creation_only" and report.get("build") == static_evidence.BUILD
            and report.get("catalog_sha256") == rarity.SNAPSHOT and report.get("tags_sha256") == profiles.TAGS
            and report.get("legacy") == {"live": static_evidence.LIVE_HASH, "keywords": static_evidence.TABLE_HASH}
            and report.get("source", {}).get("sha256") == helper_evidence.DIGEST
            and report.get("source", {}).get("steam_build") == report.get("build")
            and report.get("eligible") is report.get("effect_verified") is report.get("live_verified") is False
            and report.get("flags") == {"false": 3, "true": 6}
            and report.get("methods") == list(evidence.METHODS)
            and report.get("input_sha256") == digest(report.get("candidates"))
            and report.get("report_sha256") == _seal(report))


def _usable(candidate, row, methods, restricted):
    scope, name = candidate["scope"], candidate["id"]
    if (scope not in profiles.SUPPORTED or (scope == "restricted" and not restricted)
            or bool(candidate["opaque"]) != (scope == "restricted") or candidate["blocked_by"]
            or candidate["direct"] is not True or candidate["data_only"] is not True
            or candidate["matches_legacy"] is not True or candidate["eligible"] is not False
            or candidate["effect_verified"] is not False or name.endswith(("_vet", "_alt", "_gold", "_bal"))
            or candidate["static_fields"]["id"] != name or row["status"] != "compared"
            or not re.fullmatch("[a-f0-9]{64}", candidate["sha256"]) or row["sha256"] != candidate["sha256"]
            or set(row["methods"]) != set(evidence.METHODS)):
        return False
    for method in methods:
        proof = row["methods"][method]
        if (not proof or proof["available"] is not True or proof["repeatable"] is not True
                or proof["tested"] != evidence.per_method(method)
                or proof["unresolved"] or not re.fullmatch("[a-f0-9]{64}", proof["proof_sha256"])
                or (method == evidence.HAND and "tag" in candidate["opaque"])):
            return False
    return True


def accepted(report, *, restricted=False, methods=None):
    """Return {id: record_sha256} for the requested methods, not a general card-pool extension.

    No methods means all six. A static child whose tag could affect autoplay
    is never admitted for hand generation, even with restricted=True.
    """
    require(type(restricted) is bool, "需明确指定是否接受限定范围")
    selected = _requested(methods)
    if not _valid(report):
        return {}
    result = {}
    for name, candidate in report["candidates"].items():
        try:
            if name == candidate["id"] and _usable(candidate, report["results"][name], selected, restricted):
                result[name] = candidate["sha256"]
        except (TypeError, KeyError):
            continue
    return result


def definitions(report, names, *, restricted=False, methods=None):
    """Fresh FModel-shaped copies. No titles, scripts, unbound custom names or stale flags.

    FModel means the JSON shape consumed by CardDatabase.Load. That loader
    reads Keywords from its own checked CardInnateTable, not the JSON field.
    """
    allowed = accepted(report, restricted=restricted, methods=methods)
    require(not isinstance(names, (str, bytes)), "请明确列出要构造的子项")
    requested = list(names)
    require(bool(requested) and len(requested) == len(set(requested)) and set(requested) <= allowed.keys(),
            "缺少该路径可用的独立静态声明")
    result = {}
    for name in requested:
        p = report["candidates"][name]["static_fields"]
        stats = p["stats"]
        result[name] = dict(
            name=name, type=stats["kind"], faction=stats["faction"], rarity=stats["rarity"], cardSet=stats["card_set"],
            kredits=stats["cost"], attack=stats["attack"], defense=stats["defense"], range=stats["range"],
            operationcost=stats["operation_cost"], keywords=list(p["keywords"]), heavyArmor=p["heavy_armor"],
            hasGuard="Guard" in p["keywords"], cipher=p["cipher"], targetTax=p["target_tax"],
            effectType=("UASSETAPI_INVALID_ENUM_IDX_" + str(p["effect_type"]) if p["effect_type"] else "NotAvailable"),
            innateAbilities={k: list(v) for k, v in p["innate_abilities"].items()},
            chooseOneOptionCount=0, chooseOneSelectTargets=[], waitForHandTarget=False, selectTargetOnPlayedFromHand=False,
            usedTriggers=[], suppressionExceptionTriggers=[])
    return result


def summary(report):
    base = profiles.summary(report)
    if "results" not in report:
        return base
    require(_valid(report), "静态生成报告指纹不符")
    checked = report["results"].values()
    paths = [m for user in checked for m in user["methods"].values()]
    return dict(base, tested=report["tested"], repeatable=sum(p["tested"] for p in paths if p.get("repeatable")),
                observed=sum(p["tested"] for p in paths if p.get("available")),
                ordinary_or_passive=len(accepted(report)), all_methods=len(accepted(report, restricted=True)),
                with_restrictions={k: len(accepted(report, restricted=True, methods=[k])) for k in evidence.METHODS},
                later_differences=dict(Counter(k for c in checked for k in c["later"])),
                issues=dict(Counter(k for p in paths for k in p.get("unresolved", []))))
