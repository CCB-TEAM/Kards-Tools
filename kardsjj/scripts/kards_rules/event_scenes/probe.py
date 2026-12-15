"""Additional controlled histories for the same event-local observation window."""
import atexit
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..experimental import events, probe


SOURCE = Path(__file__).with_name("EventScene.cs")
SCENES = ("reference", "after_entry", "after_play", "from_hand", "in_hand", "opponent",
          "order", "opponent_order", "fighter", "previous_turn", "frontline", "injured")


def scenes_for(event, program):
    """Compatible alternatives offered in priority order. No card name lookup."""
    operation = events.STIMULI[event]
    entries = program.get("entrypoints", {})
    data = program.get("definition", {})
    kind = data.get("type")
    unit = kind in ("infantry", "tank", "fighter", "bomber", "artillery", "antiair")
    out = []
    if not data.get("waitForHandTarget") and not data.get("chooseOneOptionCount"):
        if operation == "enter" and unit:
            out.append("from_hand")
        if operation not in ("start", "enter") and ("OnPlayedFromHand" in entries or "OnEnterPlay" in entries):
            out.append("after_play")
    if operation not in ("start", "enter") and unit and "OnEnterPlay" in entries:
        out.append("after_entry")
    if operation in ("end", "start", "play", "reset", "resetOther", "destroyOther", "suppressOther"):
        out.append("in_hand")
    if operation in ("end", "start", "play", "resetOther", "destroyOther", "suppressOther"):
        out.append("opponent")
    if operation == "play":
        out.extend(("order", "opponent_order", "fighter"))
    if unit and operation != "enter":
        out.append("previous_turn")
    if kind in ("infantry", "tank"):
        out.append("frontline")
    out.append("injured")
    return tuple(out)


def scene_info(home=None):
    source = events.event_info(home)
    digest = hashlib.sha256((source["event_sha256"] + bridge._sha(SOURCE)
                             + bridge._sha(Path(__file__))).encode()).hexdigest()
    return {**source, "scene_sha256": digest}


def _stage_events(root):
    # Apply hooks only to our own disposable event runner. Require a unique
    # source match for every change, including each distinct stimulus.
    board = """state.Turn = 7;
        var card = state.CreateWithId(name, Side.Left, Source,
            definition.IsOrder ? CardLocation.Discard : CardLocation.BoardHqLeft, definition.IsOrder ? 0 : 2);
        card.EnteredPlayOnTurn = state.Turn;"""
    replacements = {
        **probe.CREATION_HOOK,
        "parts.Length != 2": "parts.Length != 3",
        "(EventName, Operation) = (parts[0], parts[1]);":
            "(EventName, Operation, SceneName) = (parts[0], parts[1], parts[2]);",
        board: "var card = SetUpBoard(state, name, definition.IsOrder);",
        'Side.Left, 32, CardLocation.HandLeft, 1);':
            'state.ActiveSide, 32, state.ActiveSide.HandOf(), state.Hand(state.ActiveSide).Count);',
        "if (context.Self != card || trigger != EventName)":
            "if (!row.SetupAccepted || context.Self != card || trigger != EventName)",
        "var before = state.AllCards.ToDictionary(c => c.CardId, Read);":
            "var countersBefore = CaptureCounters(state);\n"
            "            var before = state.AllCards.ToDictionary(c => c.CardId, Read);",
        "row.After = Snapshot(state, card);":
            "row.After = Snapshot(state, card);\n                row.ChangedCounters = Differences(countersBefore, state);",
        "switch (Operation)":
            'if (!Prime(engine, library, ir, card, row, generated)) { row.Stop("setup_" + row.SetupIssue, row.Error); return; }\n'
            "            switch (Operation)",
        'row.Stimulus = "MatchEngine.StartTurn(left, draw=false)";':
            'row.Stimulus = Opposing ? "MatchEngine.StartTurn(right, draw=false)" : "MatchEngine.StartTurn(left, draw=false)";',
        "engine.StartTurn(Side.Left, draw: false);": "engine.StartTurn(state.ActiveSide, draw: false);",
        'case "enter":': '''case "enter":
                    if (SceneName == "from_hand")
                    {
                        row.Stimulus = "MatchEngine.PlayCard(31)";
                        row.StimulusAccepted = row.Played = PlaySource(engine, library, card, row);
                        break;
                    }''',
        'Operation == "destroy" ? card : state.RequireById(2);':
            'Operation == "destroy" ? card : state.RequireById(Opposing ? 42 : 2);',
        'row.Stimulus = $"MatchEngine.Destroy({removed.CardId}, 42)";':
            'row.Stimulus = $"MatchEngine.Destroy({removed.CardId}, {(Opposing ? 2 : 42)})";',
        "engine.Destroy(removed, state.RequireById(42));":
            "engine.Destroy(removed, state.RequireById(Opposing ? 2 : 42));",
        'Operation == "reset" ? card : state.RequireById(2);':
            'Operation == "reset" ? card : state.RequireById(Opposing ? 42 : 2);',
        'Operation == "suppress" ? card : state.RequireById(2);':
            'Operation == "suppress" ? card : state.RequireById(Opposing ? 42 : 2);',
        "row.ChoicePending |= state.StopFurtherActions;":
            "row.ChoicePending |= state.StopFurtherActions || engine.HasPendingChoice;",
    }
    probe._stage(events.SOURCE, root / events.SOURCE.name, replacements)


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, signature):
    work = TemporaryDirectory(prefix="KardsJJ-EventScenes-")
    try:
        root = Path(work.name)
        src = home / "KLink.Bot"
        project = root / "EventScene.csproj"
        probe._stage(probe.ROOT / "Experimental.csproj", project, {
            "ProbeExtensions.cs": "EventProbe.cs;EventScene.cs;ProbeExtensions.cs"})
        _stage_events(root)
        probe._stage(SOURCE, root / SOURCE.name, {})
        probe._stage(probe.ROOT / "ProbeExtensions.cs", root / "ProbeExtensions.cs", {})
        probe._stage(src / "Effects/CardApi.cs", root / "CardApi.cs", {
            "var program = library?.FindProgram(card.Definition.Name, \"OnPlayedFromHand\");\n"
            "        if (program is not null)\n        {\n            Vm.Run(program, ctx);":
                "var program = library?.FindProgram(card.Definition.Name, \"OnPlayedFromHand\");\n"
                "        if (program is not null)\n        {\n            ObserveHistoryPlay?.Invoke(card);\n"
                "            Vm.Run(program, ctx);",
            "if (localsSeed is null)":
                "using var window = ObserveWindow?.Invoke(ctx, programName);\n"
                "            if (localsSeed is null)",
        })
        probe._stage(probe.DRIVER, root / "LegacyProbe.cs", {
            "static class LegacyProbe": "static partial class LegacyProbe",
            "sealed class Observation(": "sealed partial class Observation(",
            "public string Name => name;": "public string Name => name;\n        " + probe.CREATION_LIST,
            "string directory = args[0];": 'string directory = args[0];\n        LoadEvent(directory);',
            "Inspect(db, library, result);": "InspectEvent(db, library, result);",
            "row.CanPlay != true || !row.Played || row.ChoicePending":
                "!row.StimulusAccepted || row.DispatchCount != 1 || row.ChoicePending",
        })
        build = bridge.quiet_process(
            ["dotnet", "build", str(project), "-c", "Release", "--nologo", "-v:q",
             "--artifacts-path", str(root), "-p:SourceRoot=" + str(src), "-p:Scratch=" + str(root)],
            cwd=root, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if build.returncode:
            raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-2500:])
        if scene_info(home)["scene_sha256"] != signature:
            raise ValueError("构建期间事件对照来源有变化")
        atexit.register(work.cleanup)
        return root / "bin/EventScene/release/EventScene.dll"
    except BaseException:
        work.cleanup()
        raise


def probe_event_scene(names, programs, home=None, seed=1, *, event="OnEndOfTurn", scene="after_entry",
                      mode="baseline", repair_dispatch=True, dependencies=(), static_dependencies=()):
    """Replay one named scene against a list of explicit candidates.

    setupBefore -> sceneBefore brackets any preparation. before -> after
    brackets only the requested callback. Raw counter deltas are diagnostic.
    """
    if event not in events.EVENTS or scene not in SCENES:
        raise ValueError("未核对的事件或测试局面")
    if mode not in ("baseline", "damage", "bool0", "bool1", "counters", "display0", "display1"):
        raise ValueError("不支持的事件试验模式")
    names = bridge._explicit_names(names, seed)
    dependencies = set(bridge._explicit_names(dependencies, seed))
    static = set(bridge._explicit_names(static_dependencies, seed))
    if static.intersection([*names, *dependencies]):
        raise ValueError("静态依赖与源卡或可执行依赖重叠")
    if not names:
        return []
    home = bridge._home(home)
    info = scene_info(home)
    definitions = json.loads((home / "BotData/cards.live.json").read_bytes())
    if any(definitions.get(n, {}).get("name") != n for n in static):
        raise ValueError("缺少 KLink 的同名静态定义")
    driver = _build(home, info["scene_sha256"])
    operation = events.STIMULI[event]
    ready = []
    result = {}
    for name in names:
        candidate = programs.get(name)
        if isinstance(candidate, dict) and scene != "reference" and scene not in scenes_for(event, candidate):
            result[name] = bridge._single_failure(name, seed, "setup_incompatible")
        else:
            ready.append(name)
    if operation == "play":
        if events.STIMULUS in set(names) | programs.keys() | definitions.keys():
            raise ValueError("试验用匿名卡标识冲突")
        other = events._stimulus()
        if scene in ("order", "opponent_order"):
            other["definition"].update(type="order", attack=0, defense=0)
        elif scene == "fighter":
            other["definition"].update(type="fighter")
        programs = {**programs, events.STIMULUS: other}
        dependencies.add(events.STIMULUS)
    if ready:
        for row in probe._observe(ready, programs, seed, mode, repair_dispatch, driver, definitions,
                                  sorted(dependencies), static, event=(event, operation, scene)):
            result[row["name"]] = row
    if scene_info(home) != info:
        raise ValueError("事件局面对照期间来源发生变化")
    for row in result.values():
        row.update(scene=scene, event=event, mode=mode, experimental=True, eligible=False,
                   repairDispatch=repair_dispatch)
        for field in ("setupAccepted", "setupHandProgram", "stimulusAccepted", "registered", "nestedDispatch"):
            row.setdefault(field, False)
        for field in ("setupBefore", "setupAction", "setupEntry", "setupTarget", "setupIssue",
                      "sceneBefore", "sceneAfter", "eventSubject", "stimulus"):
            row.setdefault(field, None)
        for field in ("setupSteps", "setupCalls", "setupTriggers", "setupCounters", "changedCounters",
                      "setupWarnings", "setupDependencies", "setupRequested",
                      "unverifiedDependencies", "setupUnverifiedDependencies",
                      "triggerTrace", "changedCards", "eventArguments", "evidence"):
            row.setdefault(field, [])
        row.setdefault("setupUnimplemented", {})
        row.setdefault("setupUnsupportedOps", {})
        row.setdefault("setupFaults", 0)
        row["setupMissingDependencies"] = sorted(
            ((set(row["setupDependencies"]) - set(bridge.INERT)) | set(row["setupRequested"]))
            - dependencies - static - {row["name"]})
        if row["unverifiedDependencies"] or row["setupMissingDependencies"]:
            row["observedWithoutDiagnostic"] = False
            if row["ok"]:
                row.update(ok=False, status="unverified_dependency")
        row.setdefault("dispatchCount", 0)
    return [result[name] for name in names]
