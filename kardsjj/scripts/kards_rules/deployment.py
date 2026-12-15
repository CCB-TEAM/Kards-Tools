"""Independent static-unit deployment contract and bounded KLink verification."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import kernel_bridge as bridge
from .bytecode import require
from .storage import digest


SCOPE = "primitive:ordinary-support-deployment"
RULE = dict(action="deploy_support", capacity=4, ordinary_units_only=True, costs_are_final=True,
            contiguous_slots=True, triggering=False, stop_at_first_move=True)


def place(owner, active, occupied, kredits, cost):
    """One ordinary physical move, given final cost. No card/trigger inference."""
    require(all(type(x) is int for x in (owner, active, occupied, kredits, cost))
            and owner in (1, 2) and active in (1, 2) and 0 <= occupied <= RULE["capacity"]
            and 0 <= kredits <= 12 and 0 <= cost <= 12, "普通部署输入超出核对范围")
    valid = owner == active and occupied < RULE["capacity"] and kredits >= cost
    return dict(allowed=valid, balance=kredits-cost if valid else kredits,
                location=4+owner if valid else None, slot=occupied+1 if valid else 0)


def cases(profile, seed):
    cost = profile["stats"]["cost"]
    require(type(cost) is int and 0 <= cost <= 12, "静态单位费用超出测试范围")
    for side in (1, 2):
        variants = [(0, 12, side, "ordinary"), (3, cost, side, "last-slot"),
                    (4, 12, side, "full"), (0, 12, 3-side, "inactive")]
        if cost:
            variants.append((1, cost-1, side, "short"))
        for slots, available, active, label in variants:
            yield dict(name=profile["id"], owner=side, active=active, occupied=slots,
                       kredits=available, seed=seed, test=f"{side}/{label}")


def _probe(scenes, home):
    home = bridge._home(home)
    info = bridge.kernel_info(home)
    source = bridge.PROJECT.with_name("Deployment.cs")
    driver = bridge._compile(home, info["dll_sha256"], info["driver_sha256"] + bridge._sha(source),
                             bridge._sha(bridge.PROJECT))
    raw = (home / "BotData/cards.live.json").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == info["cards_sha256"], "静态来源校验未通过")
    cards = json.loads(raw)
    selected = set(bridge.INERT) | {scene["name"] for scene in scenes}
    definitions = {name: cards[name] for name in sorted(selected)}
    with TemporaryDirectory(prefix="KardsJJ-Deploy-") as folder:
        for name, data in (("cards", definitions), ("programs", {}), ("card-effects", {}), ("deck_code_ids", {})):
            (Path(folder) / (name + ".json")).write_text(json.dumps(data, allow_nan=False), encoding="utf8")
        process = bridge.quiet_process(["dotnet", str(driver), folder, "deployment"], cwd=folder,
                                 input=json.dumps(scenes, allow_nan=False).encode(),
                                 capture_output=True, timeout=90)
        if process.returncode:
            raise RuntimeError(process.stderr.decode("utf-8", "replace")[-600:])
        results = json.loads(process.stdout)
    require(len(results) == len(scenes) and bridge.kernel_info(home) == info, "内核或静态试验数量变化")
    return results


def predict(scene, profile):
    stats = profile["stats"]
    return dict(**place(scene["owner"], scene["active"], scene["occupied"], scene["kredits"], stats["cost"]),
                expected=dict(owner=scene["owner"], attack=stats["attack"], defense=stats["defense"],
                              operation=stats["operation_cost"], cost=stats["cost"], armor=profile["heavy_armor"],
                              keywords=sorted(profile["keywords"] + (["HeavyArmor"] if profile["heavy_armor"] else []))))


def check(scene, profile, result):
    expected = predict(scene, profile)
    require(result.get("name") == scene["name"] and result.get("test") == scene["test"], "静态试验身份不一致")
    require(not result.get("error"), result.get("error") or "未识别的错误")
    require(result["pending"] is False, "存在未完成选择")
    before, after = result["before"], result["after"]
    require(result.get("active") == scene["active"] and result.get("owner") == scene["owner"]
            and before["card"]["id"] == 31 and before["card"]["at"] == 2 + scene["owner"]
            and before["card"]["slot"] == 0 and before["other"] == 12 and before["hq"] == [20, 20],
            "初始出牌方或手牌位置错误")
    require([(unit["owner"], unit["at"], unit["slot"]) for unit in before["pieces"]]
            == [(scene["owner"], 4 + scene["owner"], n+1) for n in range(scene["occupied"])],
            "原有支援单位位置未核对")
    require(before["inHand"] == [31] and len(before["pieces"]) == scene["occupied"]
            and before["kredits"] == scene["kredits"], "初始局面错误")
    require(result["canPlay"] is expected["allowed"] and result["played"] is expected["allowed"], "合法性差异")
    for board in (before, after):
        for k, v in expected["expected"].items():
            require(board["card"][k] == v, f"属性不符 {k}")
    if not expected["allowed"]:
        require(before == after and not result["effects"] and not result["moves"]
                and not result["unresolved"], "拒绝行动却改变局面")
        return
    # Stop the comparison at the physical move. The following effect callback
    # explicitly reports no IR for this unit. It remains a blocker for the
    # complete card and must never be interpreted as proof of no ability.
    require(result["moves"] == 1 and result["atMove"] and result["unresolvedAtMove"] == 0,
            "部署前存在未绑定的调用")
    require(result["unresolved"] == {"<card:" + scene["name"] + ">": 1},
            "部署后遇到预期范围以外的调用")
    require(result["atMove"]["card"] == after["card"] and result["atMove"]["kredits"] == after["kredits"],
            "首次移动和结束状态不同")
    require(all(result["atMove"][key] == after[key] for key in ("inHand", "pieces", "other", "hq")),
            "首次落位时的牌区或其他状态与观察记录不一致")
    unit = after["card"]
    require(not after["inHand"] and unit["id"] == 31 and unit["at"] == expected["location"]
            and unit["slot"] == expected["slot"], "部署位置不符")
    require(after["pieces"] == before["pieces"] + [unit], "部署影响其他单位")
    require(after["kredits"] == expected["balance"] and after["other"] == before["other"]
            and after["hq"] == before["hq"], "费用或总部状态不符")
    require(after["actions"] > before["actions"] and result["effects"], "缺少出牌事件")


def verify(profiles, home, seed):
    require(profiles and all(p["eligible_for_probe"] and not p["has_local_functions"]
                             and p["reference_match"] and not p["unknowns"] for p in profiles.values()),
            "静态证据仍有缺项")
    scenes = [scene for key in sorted(profiles) for scene in cases(profiles[key], seed)]
    results = _probe(scenes, home)
    repeated = _probe(scenes, home)
    by_name = {key: dict(ok=True, scope="deployment_only", effect_verified=False,
                         scenarios=0, legal=0, illegal=0, issues=[], examples={}, checks=[], grade="yellow")
               for key in profiles}
    for scene, result, repeat in zip(scenes, results, repeated, strict=True):
        key = scene["name"]
        row = by_name[key]
        row["scenarios"] += 1
        try:
            require(result == repeat, "同种子重放不同")
            check(scene, profiles[key], result)
        except (ValueError, KeyError, TypeError) as exc:
            row["issues"].append({"test": scene["test"], "error": str(exc)})
            row.update(ok=False, grade="red")
        else:
            category = "legal" if result["played"] else "illegal"
            row[category] += 1
            row["checks"].append(scene["test"])
            row["examples"].setdefault(category, result)
    for key, row in by_name.items():
        selected = [r for r in results if r["name"] == key]
        row["sha256"] = digest(selected)
        require(row["scenarios"] == len(selected), "静态试验数量不一致")
        if row["legal"] != 4 or row["illegal"] < 4:
            row.update(ok=False, grade="red")
    return by_name


def contract(report):
    """Only publish the ordinary move. No effects, cards or other contexts are certified."""
    group = report["deployment"]
    candidates = [c for c in report["cards"] if c.get("static", {}).get("eligible_for_probe")]
    matrix, metadata = [], []
    for card in candidates:
        trial = card.get("deployment", {})
        profile = card["static"]
        labels = [scene["test"] for scene in cases(profile, report["seed"])]
        metadata.append((card["id"], profile["sha256"], profile["stats"]))
        matrix.append((card["id"], trial.get("sha256"), trial.get("checks") == labels,
                       trial.get("ok") is True and trial.get("effect_verified") is False
                       and trial.get("scope") == "deployment_only" and trial.get("scenarios") == len(labels)
                       and trial.get("legal") == 4 and trial.get("illegal") == len(labels) - 4
                       and not trial.get("issues")))
    checks = dict(deploy_inputs=bool(candidates) and len(candidates) == group["attempted"] == group["passed"]
                  and len({c["id"] for c in candidates}) == len(candidates),
                  deploy_boundaries=bool(matrix) and all(ok and complete and sha for _, sha, complete, ok in matrix),
                  deploy_tallies=group["verified_legal"] == 4 * len(candidates)
                  and group["cases"] == sum(len(entry.get("deployment", {}).get("checks", [])) for entry in candidates)
                  and group["cases"] == group["verified_legal"] + group["verified_illegal"],
                  deploy_costs=any(c["static"]["stats"]["cost"] > 0 for c in candidates))
    hashes = {SCOPE: digest(RULE), "deployment-code": report["code"]["deployment"],
              "deployment-driver": report["code"]["kernel/Deployment.cs"],
              "deployment-inputs": digest(metadata), "deployment-trials": digest(matrix)}
    return checks, hashes
