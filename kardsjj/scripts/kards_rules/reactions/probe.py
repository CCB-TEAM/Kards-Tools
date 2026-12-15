"""Pair an armed KLink countermeasure against a matched unarmed control."""
import atexit
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..experimental import events, probe


SOURCE = Path(__file__).with_name("Reactions.cs")
# Only choose an external action. No event is delivered by this table.
_ATTACK = ("attack_hq", "attack_unit", "survive", "lethal_hq")
_ACTIONS = {
    "OnOtherCardPlayedFromHand": ("unit", "order", "expensive_order", "second_order", "third_order"),
    "OnOtherCovertCardPlayedFromHand": ("covert",),
    "OnBeforeOtherCardDeploymentTrigger": ("deployment",),
    "OnOtherCardMoveToFrontline": ("move",),
    "OnFrontlineOwnershipChange": ("move",),
    "OnOtherCardAttacks": _ATTACK,
    "OnOtherCardAttackSwitchTarget": _ATTACK,
    "OnAfterOtherCardAttacks": _ATTACK,
    "OnOtherCardSurvivedCombat": ("survive",),
    "OnOtherCardDealDamage": (*_ATTACK, "damage"),
    "OnOtherCardReceiveDamage": (*_ATTACK, "damage"),
    "OnOtherCardDealDamageAddDamageAfterCalc": (*_ATTACK, "damage"),
    "OnOtherCardDestroyed": ("attack_unit", "destroy_ally", "destroy_enemy", "destroy_with_allies"),
    "OnOtherCardDrawnFromDeck": ("draw",),
    "OnEndOfTurn": ("end",),
    "OnStartOfTurn": ("start",),
}
SCENES = tuple(dict.fromkeys(s for group in _ACTIONS.values() for s in group))


def _triggers(program):
    if not isinstance(program, dict):
        return ()
    return tuple(dict.fromkeys(name for key in ("entrypoints", "locals")
                               for name in (program.get(key) or {}) if name.startswith("On")))


def scenes_for(program):
    """Suggest action fixtures by declared entry and local function names."""
    triggers = _triggers(program)
    def reads_history():
        bodies = [program.get("steps", ()), *(program.get("locals") or {}).values()]
        return any(step.get("fn") == "GetCardsPlayedThisTurn" for body in bodies for step in body)
    return tuple(s for s in SCENES if any(s in _ACTIONS.get(e, ()) for e in triggers)
                 and (s != "third_order" or reads_history()))


def reaction_info(home=None):
    home = bridge._home(home)
    files = (SOURCE, Path(__file__), probe.DRIVER, probe.ROOT / "Experimental.csproj",
             probe.ROOT / "ProbeExtensions.cs", Path(probe.__file__), Path(events.__file__),
             Path(bridge.__file__))
    signature = hashlib.sha256("".join(bridge._sha(p) for p in files).encode()).hexdigest()
    return {"kernel_source": probe._source_sha(home), "reaction_sha256": signature,
            "cards_sha256": bridge.kernel_info(home)["cards_sha256"]}


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, signature):
    work = TemporaryDirectory(prefix="KardsJJ-Reactions-")
    try:
        root = Path(work.name)
        src = home / "KLink.Bot"
        project = root / "Reactions.csproj"
        probe._stage(probe.ROOT / "Experimental.csproj", project, {
            "$(SourceRoot)/Effects/CardApi.cs":
                "$(SourceRoot)/Effects/CardApi.cs;$(SourceRoot)/Effects/Blueprint/KismetVm.cs",
            "ProbeExtensions.cs": "Reactions.cs;KismetVm.cs;ProbeExtensions.cs",
        })
        # Passive hook on the VM's actual execution path, common to normal
        # entrypoints and local callbacks with output parameters.
        probe._stage(src / "Effects/Blueprint/KismetVm.cs", root / "KismetVm.cs", {
            "public sealed class KismetVm": "public sealed partial class KismetVm",
            "ProgramsExecuted++;":
                "ProgramsExecuted++;\n        using var reaction = ObserveReaction?.Invoke(program, ctx);",
        })
        probe._stage(src / "Effects/CardApi.cs", root / "CardApi.cs", {
            "if (newGiveBlitz)": "ObserveTrialEntry(card);\n        if (newGiveBlitz)",
        })
        probe._stage(SOURCE, root / SOURCE.name, {})
        probe._stage(probe.ROOT / "ProbeExtensions.cs", root / "ProbeExtensions.cs", {})
        probe._stage(probe.DRIVER, root / "LegacyProbe.cs", {
            "static class LegacyProbe": "static partial class LegacyProbe",
            "sealed class Observation(": "sealed partial class Observation(",
            "string directory = args[0];": "string directory = args[0];\n        LoadPlans(directory, json);",
            "Inspect(db, library, result);": "InspectReactions(db, library, result);",
        })
        build = bridge.quiet_process(
            ["dotnet", "build", str(project), "-c", "Release", "--nologo", "-v:q",
             "--artifacts-path", str(root), "-p:SourceRoot=" + str(src), "-p:Scratch=" + str(root)],
            cwd=root, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if build.returncode:
            raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-2700:])
        if reaction_info(home)["reaction_sha256"] != signature:
            raise ValueError("构建期间反制试验来源有变化")
        atexit.register(work.cleanup)
        return root / "bin/Reactions/release/Reactions.dll"
    except BaseException:
        work.cleanup()
        raise


def _stimuli():
    # Anonymous, read-only effects for the opponent. Never attach these to
    # real cards, even if they have no bound IR.
    out = {}
    for kind, cost in (("infantry", 2), ("order", 1), ("order", 6)):
        item = events._stimulus()
        item["definition"].update(type=kind, kredits=cost)
        out[f"card_{kind}_kardsjj_reaction_{cost}"] = item
    return out


def _audit(row, allowed, static, mode):
    row.pop("samples", None)
    row.pop("toggle", None)
    row.update(eligible=False, experimental=True, mode=mode, ok=False)
    generated = set(row.get("dependencies", ())) - set(bridge.INERT)
    requested = generated | set(row.get("requestedSpawns", ()))
    row["missingDependencies"] = sorted(requested - allowed - static - {row["name"]})
    row["staticDependencies"] = sorted(requested & static)
    windows = row.get("windows", ())
    expected = {e for e in _ACTIONS if row["scene"] in _ACTIONS[e]}
    confirmed = [w for w in windows if w["event"] in expected and w["resolved"]]
    row["triggerObserved"] = bool(len(confirmed) == 1 and row["stimulusAccepted"]
                                  and row["activationVerified"] and row["setupReady"]
                                  and row["armed"] and row["triggerCount"] == 1 and row["spent"])
    row["triggerEvents"] = [w["event"] for w in confirmed]
    row["externalQueries"] = sorted({s.partition("(")[0] for s in row.get("calls", ())}
                                    & {"GetAllActiveStaticCards", "GetAllStaticCards",
                                       "GetAllForecastCards", "GetChooseSpawnCards", "Forecast"})
    row["stopRequested"] = any(c["stopRequested"] for w in windows for c in w["log"])
    row["stopObserved"] = any(c["after"]["stop"] for w in windows for c in w["log"])
    row["statusFlags"] = [key for key in (
        "error", "setupIssues", "faults", "warnings", "unimplemented", "unsupportedOps",
        "missingDependencies", "choicePending", "truncated", "externalQueries") if row.get(key)]
    # A forced result can never fill a missing output for acceptance.
    row["triggerOutputVerified"] = False
    if row["triggerObserved"]:
        row["statusFlags"].append("triggerOutputUnverified")
    if not row.get("error") and row["missingDependencies"]:
        row["status"] = "missing_dependency"


def _pair(row, allowed, static, mode):
    control = row["control"]
    control.pop("control", None)
    for part in (row, control):
        _audit(part, allowed, static, mode)
    row["matchedControl"] = bool(control["activationVerified"] and control["setupReady"]
                                 and control["stimulusAccepted"] and not control["triggerCount"]
                                 and not control["spent"] and not control["statusFlags"]
                                 and control["beforeDigest"] and control["seedAtAction"] == row["seedAtAction"]
                                 and control["cursorAtAction"] == row["cursorAtAction"]
                                 and control["beforeDigest"] == row["beforeDigest"])
    row["pairedTrigger"] = row["triggerObserved"] and row["matchedControl"] and not row["error"]
    row["otherStateDiffers"] = bool(row["pairedTrigger"] and row["afterDigest"] and control["afterDigest"]
                                    and row["afterDigest"] != control["afterDigest"])
    row["onlyMissingTriggerOutput"] = bool(
        row["pairedTrigger"] and mode == "baseline"
        and set(row["statusFlags"]) == {"warnings", "triggerOutputUnverified"}
        and row["warnings"] == ["[!] GotchaTriggered 返回 null，输出槽未写入"]
        and any(o["fn"] == "GotchaTriggered" and len(o["expectedSlots"]) == 1
                and o["expectedSlots"][0] and o["warning"] == row["warnings"][0]
                and o["write"] is None for o in row["outputs"]))


def probe_reactions(names, programs, home=None, seed=1, *, mode="baseline", repair_dispatch=True,
                    dependencies=(), static_dependencies=(), scenes=None):
    """Return paired activation/action diagnostics per source. Never grade a rule here."""
    names = bridge._explicit_names(names, seed)
    dependencies = set(bridge._explicit_names(dependencies, seed))
    static = set(bridge._explicit_names(static_dependencies, seed))
    if static.intersection([*names, *dependencies]):
        raise ValueError("静态依赖与源卡或可执行依赖重叠")
    if mode not in ("baseline", "damage", "bool0", "bool1", "counters", "spawn", "both"):
        raise ValueError("未支持此反制试验模式")
    if scenes is not None:
        scenes = tuple(bridge._explicit_names(scenes, seed))
        if not scenes or set(scenes) - set(SCENES) or len(set(scenes)) != len(scenes):
            raise ValueError("需使用明确且不重复的反制局面")
    if not names:
        return []
    home = bridge._home(home)
    info = reaction_info(home)
    definitions = json.loads((home / "BotData/cards.live.json").read_bytes())
    if any(definitions.get(n, {}).get("name") != n for n in static):
        raise ValueError("缺少 KLink 同名静态定义")
    fixtures = _stimuli()
    if set(fixtures).intersection([*names, *programs, *definitions, *dependencies]):
        raise ValueError("匿名反制局面与真实卡名冲突")
    plans = {n: scenes if scenes is not None else scenes_for(programs.get(n)) for n in names}
    driver = _build(home, info["reaction_sha256"])
    groups = probe._observe(names, {**programs, **fixtures}, seed, mode, repair_dispatch, driver, definitions,
                            sorted(dependencies | set(fixtures)), static, scene=plans)
    for group in groups:
        name = group["name"]
        group["samples"] = group.get("samples") or []
        group["toggle"] = group.get("toggle")
        group["unsupportedTriggers"] = sorted(set(_triggers(programs.get(name))) - set(_ACTIONS))
        if group["status"] == "sampled" and [s["scene"] for s in group["samples"]] != list(plans[name]):
            raise ValueError("反制试验局面数量或顺序不符")
        for sample in group["samples"]:
            _pair(sample, dependencies, static, mode)
    if reaction_info(home) != info:
        raise ValueError("反制试验期间来源发生变化")
    return groups
