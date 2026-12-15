"""Exhaustive binary and single-prompt trials using KLink's own choice filters."""
import atexit
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..experimental import probe


SOURCE = Path(__file__).with_name("ChoiceProbe.cs")


def choice_info(home=None):
    home = bridge._home(home)
    inputs = (SOURCE, Path(__file__), probe.DRIVER, probe.ROOT / "Experimental.csproj",
              probe.ROOT / "ProbeExtensions.cs", Path(probe.__file__), Path(bridge.__file__))
    digest = hashlib.sha256("".join(bridge._sha(p) for p in inputs).encode()).hexdigest()
    return {"kernel_source": probe._source_sha(home), "choice_sha256": digest,
            "cards_sha256": bridge.kernel_info(home)["cards_sha256"]}


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, signature):
    work = TemporaryDirectory(prefix="KardsJJ-Choices-")
    try:
        root = Path(work.name)
        src = home / "KLink.Bot"
        project = root / "ChoiceProbe.csproj"
        probe._stage(probe.ROOT / "Experimental.csproj", project,
                     {"ProbeExtensions.cs": SOURCE.name + ";ProbeExtensions.cs"})
        probe._stage(SOURCE, root / SOURCE.name, {})
        probe._stage(probe.ROOT / "ProbeExtensions.cs", root / "ProbeExtensions.cs", {})
        probe._stage(src / "Effects/CardApi.cs", root / "CardApi.cs", {
            "if (newGiveBlitz)": "ObserveTrialEntry(card);\n        if (newGiveBlitz)",
            "if (localsSeed is null)":
                "using var response = ObserveAnswer?.Invoke(ctx, programName);\n"
                "            if (localsSeed is null)",
        })
        probe._stage(probe.DRIVER, root / "LegacyProbe.cs", {
            "static class LegacyProbe": "static partial class LegacyProbe",
            "sealed class Observation(": "sealed partial class Observation(",
            "string directory = args[0];":
                'string directory = args[0];\n        TrialMode = File.ReadAllText(Path.Combine(directory, "mode.txt"));',
            "Inspect(db, library, result);": "InspectChoices(db, library, result);",
            "var card = state.CreateWithId(name, Side.Left, Source, CardLocation.HandLeft, 1);":
                "if (row.WaitForHandTarget) state.CreateWithId(UnitName, Side.Left, 8, CardLocation.HandLeft, 1);"
                "\n        var card = state.CreateWithId(name, Side.Left, Source, CardLocation.HandLeft,"
                " state.Hand(Side.Left).Count);\n        SetUpChoice(engine, ir, card, row);",
            "if (definition.ChooseOneOptionCount > 0 || definition.WaitForHandTarget)":
                "if (definition.ChooseOneOptionCount > 0 && row.ChoiceIndex == null)",
            "if (engine.Api.CanTarget(card, unit).Can)":
                "var check = engine.Api.CanTarget(card, unit);\n"
                "                    row.TargetAttempts.Add(new { id, check.Can, check.Reason });\n"
                "                    if (check.Can)",
            "row.Played = engine.PlayCard(card, target);":
                "engine.Api.ProbePlaying = true;\n            try { row.Played = engine.PlayCard(card, target); }"
                "\n            finally { engine.Api.ProbePlaying = false; }",
            "row.ChoicePending = state.StopFurtherActions;": "FinishChoice(engine, card, row);",
            'if (state.StopFurtherActions) row.Stop("choice_pending");':
                'if (row.ChoicePending) row.Stop("choice_pending");',
        })
        build = bridge.quiet_process(
            ["dotnet", "build", str(project), "-c", "Release", "--nologo", "-v:q",
             "--artifacts-path", str(root), "-p:SourceRoot=" + str(src), "-p:Scratch=" + str(root)],
            cwd=root, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if build.returncode:
            raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-2500:])
        if choice_info(home)["choice_sha256"] != signature:
            raise ValueError("构建期间选择试验来源有变化")
        atexit.register(work.cleanup)
        return root / "bin/ChoiceProbe/release/ChoiceProbe.dll"
    except BaseException:
        work.cleanup()
        raise


def _bind_choice_targets(name, programs, definitions):
    """Use the actual first option only as the initial flag. Each branch resets it."""
    if name not in programs:
        return
    obj = programs[name]
    if not isinstance(obj, dict) or not isinstance(obj.get("definition", {}), dict):
        return
    overlay = obj.get("definition", {})
    d = {**definitions.get(name, {}), **overlay}
    flags = d.get("chooseOneSelectTargets")
    if (d.get("chooseOneOptionCount") == 2 and isinstance(flags, list) and len(flags) == 2
            and all(type(flag) is bool for flag in flags) and "selectTargetOnPlayedFromHand" not in overlay):
        programs[name] = {**obj, "definition": {**overlay, "selectTargetOnPlayedFromHand": flags[0]}}


def _choice_issue(row):
    if not row["played"] or not row["entryReached"]:
        return "play_not_observed"
    if row["choicePending"]:
        return "selection_pending"
    branch = row["choiceIndex"]
    if branch is not None:
        if row["finalChoiceIndex"] != branch:
            return "choice_changed"
        writes = [o for o in row["outputs"] if o["fn"] == "WhichChooseOne"]
        if not writes or any(not o["write"] or not o["write"].endswith(f" = {branch}") for o in writes):
            return "choice_read_unverified"
    if not row["waitForHandTarget"] and not row["replies"] and not row["selectionEvents"]:
        return None
    if len(row["replies"]) != 1:
        return "no_offer" if not row["replies"] else "additional_prompts"
    answer = row["replies"][0]
    selected = answer["selected"]
    if not selected or not answer["offers"]:
        return "empty_or_invalid_offer"
    if answer["sourceId"] != 31 or selected not in answer["offers"]:
        return "selection_not_offered"
    if not row["selectionEvents"] and not row["callbackExpected"] and answer["kind"] == "deck":
        # The built-in scry path can end at the draw itself. Do not grant
        # credit for a different instance of an identical card or for a burn.
        card_id = selected["id"]
        if (f"selectCardToDraw({row['name']}#31)" in row["calls"]
                and card_id in row["before"]["decks"][0] and card_id not in row["before"]["hands"][0]
                and card_id not in row["after"]["decks"][0] and card_id in row["after"]["hands"][0]):
            row["selectionKind"] = "direct_draw"
            return None
        return "draw_not_observed"
    if len(row["selectionEvents"]) != 1:
        return "missing_or_multiple_callbacks"
    event = row["selectionEvents"][0]
    if not event["entryReached"] or event["instigator"] != 31 or event["name"] != selected["name"]:
        return "callback_mismatch"
    if not event["chosenId"] or event["subjectId"] != event["chosenId"]:
        return "callback_target_mismatch"
    if answer["kind"] != "pool" and selected["id"] != event["chosenId"]:
        return "callback_target_mismatch"
    if answer["kind"] == "hand" and row["lastHandTarget"] != selected["id"]:
        return "hand_target_mismatch"
    return None


def _audit(group, dependencies, static):
    paths = group.get("paths") or []
    group["paths"] = paths
    unstable = set()
    for branch in {p["choiceIndex"] for p in paths}:
        candidates = [p for p in paths if p["choiceIndex"] == branch]
        offers = [(p["replies"] or [{}])[0].get("offers", []) for p in candidates]
        if (any(items != offers[0] for items in offers[1:]) or len(candidates) != max(1, len(offers[0]))
                or any(p["answerIndex"] != i for i, p in enumerate(candidates))):
            unstable.add(branch)
    for row in paths:
        row.pop("paths", None)
        row.update(experimental=True, eligible=False, mode=group["mode"],
                   repairDispatch=group["repairDispatch"], definitionSource=group["definitionSource"],
                   definitionOverrides=group["definitionOverrides"])
        reply = (row["replies"] or [{}])[0]
        row["offers"] = reply.get("offers", [])
        row["selected"] = reply.get("selected")
        row["selectionKind"] = reply.get("kind", "binary" if row["choiceIndex"] is not None else None)
        issue = _choice_issue(row)
        if not issue and row["choiceIndex"] in unstable:
            issue = "unstable_offers"
        generated = set(row["dependencies"])
        requested = set(row["requestedSpawns"])
        missing = (generated - set(bridge.INERT) | requested) - dependencies - static - {row["name"]}
        row["staticDependencies"] = sorted(static.intersection(generated | requested))
        if missing:
            row["missingDependencies"] = sorted(missing)
            issue = "missing_dependency"
        row["choiceIssue"] = issue
        row["choiceVerified"] = issue is None
        if issue:
            if row["ok"]:
                row.update(ok=False, status=issue)
            row["observedWithoutDiagnostic"] = False
    group["verifiedChoices"] = sum(p["choiceVerified"] for p in paths)
    group["observedChoices"] = sum(p["ok"] for p in paths)
    if paths:
        group["status"] = ("observed_choices" if group["observedChoices"] == len(paths) else
                           "partial_choices" if group["observedChoices"] else "choices_probed")


def probe_choices(names, programs, home=None, seed=1, *, mode="baseline", repair_dispatch=True,
                  dependencies=(), static_dependencies=()):
    """Return a group per submitted card. Only child paths are observations.

    Binary options are each started on a fresh board. A hand/deck/pool prompt
    replays once per offer from the same seed. A wait without an actual reply,
    an unknown signature, a second prompt or a missing callback is not a pass.
    """
    names = bridge._explicit_names(names, seed)
    dependencies = set(bridge._explicit_names(dependencies, seed))
    static = set(bridge._explicit_names(static_dependencies, seed))
    if static.intersection([*names, *dependencies]):
        raise ValueError("静态依赖与源卡或可执行依赖重叠")
    if mode not in ("baseline", "selection", "damage", "bool0", "bool1", "spawn", "both"):
        raise ValueError("不支持此选择试验模式")
    if not names:
        return []
    home = bridge._home(home)
    info = choice_info(home)
    definitions = json.loads((home / "BotData/cards.live.json").read_bytes())
    if any(definitions.get(n, {}).get("name") != n for n in static):
        raise ValueError("缺少同名 KLink 静态依赖")
    supplied = dict(programs)
    for name in names:
        _bind_choice_targets(name, supplied, definitions)
    driver = _build(home, info["choice_sha256"])
    rows = probe._observe(names, supplied, seed, mode, repair_dispatch, driver, definitions,
                          sorted(dependencies), static)
    if choice_info(home) != info:
        raise ValueError("选择试验期间来源发生变化")
    for row in rows:
        _audit(row, dependencies, static)
    return rows
