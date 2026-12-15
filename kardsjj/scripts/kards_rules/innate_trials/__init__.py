"""Independent checks for narrowly defined static unit actions.

Results never extend the existing ordinary deployment contract, establish how
a veteran is created, validate hidden attributes, or promote a whole card.
"""
from collections import Counter, defaultdict

from .. import catalog, deployment, innate_profiles, kernel_bridge, pool, static_evidence as static
from ..alignment import HOME
from ..bytecode import require
from ..keyword_trials import probe as keyword
from ..storage import digest
from . import _driver, assertions


def _profiles(audit, home):
    require(audit["build"] == static.BUILD and audit["input_sha256"] == digest(audit["results"]),
            "静态试验版本或输入不一致")
    snapshot = catalog.load_snapshot(audit["build"])
    require(snapshot.get("available") and audit["catalog_sha256"] == snapshot["sha256"], "官网清单变化")
    official = {c["id"]: c for c in snapshot["cards"]}
    ref = static.load_reference(home)
    require(ref["pinned"] and ref["hashes"] == audit["legacy"], "基础行动参照来源变化")
    selected = {}
    for name, row in sorted(audit["results"].items()):
        if row["scope"] == "blocked":
            continue
        p = row["profile"]
        require(row["profile_sha256"] == digest(p) and p["id"] == row["id"] == name
                and name not in kernel_bridge.INERT and row["direct_native"] is True and row["face_match"] is True
                and not row["blocked_by"] and p["has_local_functions"] is False and not p["trigger_count"]
                and not p["suppression_trigger_count"] and not p["has_deployment"] and not p["has_destruction"]
                and not p["custom_name_indices"] and not p["choice_targets"] and not p["select_target"]
                and not p["wait_for_hand_target"], "不能跳过触发或其他未绑定行为")
        slots = set(p["numeric_slots"])
        require(not slots.intersection({0, 30, 31, 37, 38, 39, 51, 119, 120}
                                        | (innate_profiles.ADDITIONAL - {11, 55}))
                and not set(p["innate_abilities"]) - innate_profiles.SUPPORTED,
                "存在不能独立试验的附加属性")
        expected = sorted(p["innate_abilities"]) + [k for k in ("target_tax", "cipher") if p[k]]
        require(expected == row["mechanisms"] and row["unknown_slots"] == sorted(slots & innate_profiles.OPAQUE),
                "试验条件有遗漏")
        face = official[name]
        require(all(face[k] == p["stats"][k] for k in pool.FACE), "官网基础属性不一致")
        if name in ref["live"]:
            flags, _, _ = static._legacy_fields(p, ref["live"][name], *ref["innate"].get(name, ([], 0)))
            expected_scope = "opaque_context" if row["unknown_slots"] else "corroborated"
            require(row["scope"] == expected_scope and row["matches_legacy"] is True
                    and ref["live"][name]["name"] == name and all(flags.values()), "同名字段未通过核对")
        else:
            require(row["scope"] == "face_only" and p["unknowns"] == ["no_reference"]
                    and face["edition"] == "OnlySpawnable", "没有旧表，不可作交叉核对")
        selected[name] = p
    return selected


def _suites(audit, profiles, seed):
    return dict(deploy=[case for p in profiles.values() for case in deployment.cases(p, seed)],
                keywords=list(keyword._cases(profiles, seed)),
                actions=[case for n in profiles for case in assertions.cases(audit["results"][n], seed)])


def _detail(scene, row):
    variant = scene.get("variant", scene.get("test", ""))
    result = dict(owner=scene["owner"], variant=variant, enabled=scene.get("enabled", True),
                  sha256=digest(row), unresolved=row.get("unresolved", {}))
    if scene.get("skill") in assertions.MODES:
        def summary(board):
            return dict(zone=board["source"]["zone"], credits=board["credits"], opponent=board["opponent"],
                        enemy_hq=board["enemyHq"], target_zone=(board["target"] or {}).get("zone"),
                        front=board["front"], seen=board["seen"])
        result.update(acted=row["acted"], before=summary(row["before"]), after=summary(row["after"]))
    return result


def _assess(audit, profiles, seed, observations):
    suites = _suites(audit, profiles, seed)
    checks = {"deploy": deployment.check, "keywords": keyword.check, "actions": assertions.check}
    batches = defaultdict(list)
    for group, scenes in suites.items():
        first, repeat = observations[group]
        for scene, data, second in zip(scenes, first, repeat, strict=True):
            skill = scene.get("skill", "support")
            batches[scene["name"], group, skill].append((scene, data, second))
    results = {}
    for (name, group, skill), samples in batches.items():
        cohort = audit["results"][name]
        current = results.setdefault(name, dict(scope=cohort["scope"], checks={}, cases=0, passed=0,
                                     repeated=True, profile_sha256=cohort["profile_sha256"],
                                     unknown_slots=cohort["unknown_slots"], eligible=False, effect_verified=False))
        record = current["checks"][skill] = dict(cases=len(samples), issues=[], examples=[])
        current["cases"] += len(samples)
        outputs = [s[1] for s in samples]
        for scene, data, second in samples:
            same = digest(data) == digest(second)
            current["repeated"] &= same
            try:
                require(same, "同种子复现不一致")
                checks[group](scene, profiles[name], data)
                # Preserve the post-placement missing-card diagnostic explicitly.
                if (scene["owner"] == 1 and
                        (len(record["examples"]) < 2 or skill in ("lethal", "excess", "target_tax", "cipher"))):
                    record["examples"].append(_detail(scene, data))
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                record["issues"].append(dict(scene=scene, reason=str(exc)))
        if group == "keywords":
            try:
                keyword.check_pairs(skill, profiles[name], outputs)
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                record["issues"].append(dict(reason=str(exc)))
        record.update(matched=not record["issues"], sha256=digest(outputs))
        if record["matched"]:
            current["passed"] += record["cases"]
    for name, result in results.items():
        required = {"support", "Deployment", "Readiness", "move", *profiles[name]["keywords"],
                    *audit["results"][name]["mechanisms"]}
        if profiles[name]["heavy_armor"]:
            required.add("HeavyArmor")
        result["model_matched"] = bool(result["repeated"] and result["cases"] == result["passed"]
                                       and required == set(result["checks"]))
        result["basic_verified"] = result["model_matched"] and result["scope"] == "corroborated"
    return results


def run(audit, *, home=HOME, seed=27198077):
    home = pool._local(home)
    profiles = _profiles(audit, home)
    kernel_bridge._explicit_names(profiles, seed)
    suites = _suites(audit, profiles, seed)
    if profiles:
        raw, signature = _driver.invoke(home, profiles, suites)
        results = _assess(audit, profiles, seed, raw)
    else:
        signature, results = None, {}
    matched = Counter(r["scope"] for r in results.values() if r["model_matched"])
    return dict(build=audit["build"], seed=seed, driver_sha256=signature, input_sha256=audit["input_sha256"],
                scope="constructed_unit_actions", cases=sum(map(len, suites.values())),
                suites={k: len(v) for k, v in suites.items()}, matched_groups=dict(matched),
                attempted=len(profiles), blocked=len(audit["results"]) - len(profiles),
                basic_verified=sum(r["basic_verified"] for r in results.values()),
                results=results, eligible=False, effect_verified=False, inheritance_verified=False)
