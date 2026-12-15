"""Purely offline operation checks using the pinned, unmodified KLink assembly."""
import atexit
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge, static_evidence as static
from ..bytecode import require
from ..storage import digest
from .assertions import check, check_pairs, VARIANTS


ROOT = Path(__file__).resolve().parent
PROJECT = ROOT / "KeywordProbe.csproj"


def keyword_info(home=None):
    home = bridge._home(home)
    info = bridge.kernel_info(home)
    inputs = (PROJECT, ROOT / "KeywordProbe.cs", Path(__file__), ROOT / "assertions.py",
              Path(bridge.__file__), Path(static.__file__))
    sources = hashlib.sha256("".join(bridge._sha(p) for p in inputs).encode()).hexdigest()
    return dict(keyword_sha256=sources, dll_sha256=info["dll_sha256"], cards_sha256=info["cards_sha256"],
                table_sha256=bridge._sha(home / "KLink.Bot/Cards/CardInnateTable.cs"))


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, dll_hash, driver_hash):
    work = TemporaryDirectory(prefix="KardsJJ-Keywords-")
    try:
        root = Path(work.name)
        dll = root / "KLink.Bot.dll"
        dll.write_bytes(bridge._library(home).read_bytes())
        require(bridge._sha(dll) == dll_hash, "关键词试验内核来源变化")
        build = bridge.quiet_process(
            ["dotnet", "build", str(PROJECT), "-c", "Release", "--nologo", "-v:q",
             "--artifacts-path", str(root), f"-p:KernelDir={root}"],
            cwd=root, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if build.returncode:
            raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-2200:])
        require(keyword_info(home)["keyword_sha256"] == driver_hash, "构建期间关键词试验来源变化")
        atexit.register(work.cleanup)
        return root / "bin/KeywordProbe/release/KeywordProbe.dll"
    except BaseException:
        work.cleanup()
        raise


def _definitions(profiles, home):
    from ..revision import same_static
    ref = static.load_reference(home)
    require(ref["pinned"], "关键词或静态定义版本尚未核对")
    for name, p in profiles.items():
        require(p["id"] == name and same_static(p) and p["eligible_for_probe"] is True
                and p["reference_match"] is True and p["reference_pinned"] is True
                and p["base_match"] is True and p["keyword_match"] is True and p["status"] == "matched"
                and p["has_local_functions"] is False and not p["unknowns"] and not p["differing_fields"]
                and not p["trigger_count"] and not p["suppression_trigger_count"]
                and not p["has_deployment"] and not p["has_destruction"] and not p["choice_targets"]
                and not p["innate_abilities"] and re.fullmatch("[0-9a-f]{64}", p["sha256"])
                and p["stats"]["kind"] in ("infantry", "tank", "fighter", "bomber", "artillery"),
                "需要已核对、没有程序及额外未知条件的静态单位")
        old = ref["live"].get(name)
        require(old is not None and old["name"] == name, "静态单位缺少同名定义")
        matches, _, _ = static._legacy_fields(p, old, *ref["innate"].get(name, ([], 0)))
        require(all(matches.values()), "试验输入与已核对定义不一致")
    return {name: ref["live"][name] for name in sorted(set(bridge.INERT) | set(profiles))}


def _cases(profiles, seed):
    for name, profile in sorted(profiles.items()):
        skills = ["Deployment", "Readiness", *profile["keywords"]]
        if profile["heavy_armor"]:
            skills.append("HeavyArmor")
        for skill in skills:
            for owner in (1, 2):
                for variant in VARIANTS.get(skill, ()):
                    if variant == "short" and not profile["stats"]["operation_cost"]:
                        continue
                    for enabled in ((True,) if skill in ("Deployment", "Readiness") else (True, False)):
                        yield dict(name=name, owner=owner, skill=skill, variant=variant, enabled=enabled, seed=seed)


def _run(driver, definitions, cases):
    with TemporaryDirectory(prefix="KardsJJ-KeywordCases-") as folder:
        root = Path(folder)
        (root / "cards.json").write_text(json.dumps(definitions, allow_nan=False), encoding="utf8")
        for key in ("programs", "card-effects", "deck_code_ids"):
            (root / f"{key}.json").write_text("{}", encoding="utf8")
        result = bridge.quiet_process(["dotnet", str(driver), folder], cwd=folder, capture_output=True,
                                      input=json.dumps(cases, allow_nan=False).encode(), timeout=90)
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf8", "replace")[-900:])
        rows = json.loads(result.stdout)
    require([r.get("scene") for r in rows] == cases, "关键词试验局面或顺序变化")
    return rows


def probe_keywords(profiles, home=None, seed=1):
    """Return per-mechanism evidence. No result establishes a complete card rule."""
    bridge._explicit_names(profiles, seed)
    if not profiles:
        return {}
    home = bridge._home(home)
    info = keyword_info(home)
    definitions = _definitions(profiles, home)
    cases = list(_cases(profiles, seed))
    driver = _build(home, info["dll_sha256"], info["keyword_sha256"])
    first = _run(driver, definitions, cases)
    replay = _run(driver, definitions, cases)
    require(keyword_info(home) == info, "关键词试验期间来源变化")
    output = {name: dict(name=name, profile_sha256=profile["sha256"], scope="constructed_unit_actions",
                         eligible=False, executable=False, effect_verified=False, ok=False,
                         checks={}, unresolved={}, repeated=True) for name, profile in profiles.items()}
    for scene, row, repeated in zip(cases, first, replay, strict=True):
        key, skill = scene["name"], scene["skill"]
        card = output[key]
        result = card["checks"].setdefault(skill, dict(verified=False, issues=[], samples=[]))
        same = row == repeated
        card["repeated"] &= same
        if skill == "Deployment":
            card["unresolved"][str(scene["owner"])] = row.get("unresolved", {})
        try:
            require(same, "同种子完整重放不一致")
            check(scene, profiles[key], row)
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            result["issues"].append(dict(scene=scene, reason=str(exc)))
        result["samples"].append(row)
    for key, card in output.items():
        for skill, result in card["checks"].items():
            result["scope"] = ("placement_only" if skill == "Deployment" else
                               "helper_only" if skill in ("Alpine", "Salvage") else
                               "turn_start_only" if skill == "Mobilize" else "constructed_action")
            try:
                check_pairs(skill, profiles[key], result["samples"])
            except (ValueError, TypeError, KeyError, IndexError) as exc:
                result["issues"].append(dict(reason=str(exc)))
            result["sha256"] = digest(result["samples"])
            result["verified"] = not result["issues"]
        checks = card["checks"]
        card["unsupported"] = sorted(set(profiles[key]["keywords"]) - set(checks))
        card["basic_verified"] = card["repeated"] and all(checks[k]["verified"] for k in ("Deployment", "Readiness"))
        card["verified_keywords"] = sorted(k for k, v in checks.items()
            if k not in ("Deployment", "Readiness") and v["verified"] and card["basic_verified"])
        card["grade"] = "yellow" if card["basic_verified"] else "red"
    return output
