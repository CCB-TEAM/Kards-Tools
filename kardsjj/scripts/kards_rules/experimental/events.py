"""Read-only windows around genuine KLink event dispatches, separate from hand probes."""
import atexit
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from . import probe


STIMULI = {
    "OnEndOfTurn": "end",
    "OnOtherCardPlayedFromHand": "play",
    "OnStartOfTurn": "start",
    "OnEnterPlay": "enter",
    "OnOtherCardEnterPlay": "play",
    "OnBeforeOtherCardPlayedFromHand": "play",
    "OnDestroyed": "destroy",
    "OnLeaveBoardOrOwner": "destroy",
    "OnAfterLeaveBoard": "destroy",
    "OnCardLocationMoved": "destroy",
    "OnOtherCardDestroyed": "destroyOther",
    "OnOtherCardLeaveBoardOrOwner": "destroyOther",
    "OnAfterOtherCardLeaveBoardOrOwner": "destroyOther",
    "OnBeforeOtherCardDestroyed": "destroyOther",
    "OnOtherCardLocationMoved": "destroyOther",
    "OnCardReset": "reset",
    "OnOtherCardReset": "resetOther",
    "OnSuppressed": "suppress",
    "OnOtherCardSuppressed": "suppressOther",
}
EVENTS = tuple(STIMULI)
SOURCE = Path(__file__).with_name("EventProbe.cs")
STIMULUS = "card_unit_kardsjj_observer_stimulus"


def _stimulus():
    # This anonymous unit is the action that triggers an observer, never a
    # replacement for an unknown card's program. Its sole call reads a flag.
    return {"definition": dict(type="infantry", attack=1, defense=2, kredits=2,
                               faction="USA", usedTriggers=["OnPlayedFromHand"]),
            "entrypoints": {"OnPlayedFromHand": 10000},
            "steps": [dict(i=10000, op="call", fn="GetStopFurtherActions",
                           args=[dict(var="paused", scope="local")], outs=[dict(param=0, slot="paused")]),
                      dict(i=10010, op="return")]}


def event_info(home=None):
    home = bridge._home(home)
    inputs = (SOURCE, Path(__file__), probe.DRIVER, probe.ROOT / "Experimental.csproj",
              probe.ROOT / "ProbeExtensions.cs",
              Path(probe.__file__), Path(bridge.__file__))
    digest = hashlib.sha256("".join(bridge._sha(p) for p in inputs).encode()).hexdigest()
    return {"kernel_source": probe._source_sha(home), "event_sha256": digest,
            "cards_sha256": bridge.kernel_info(home)["cards_sha256"]}


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, signature):
    work = TemporaryDirectory(prefix="KardsJJ-EventProbe-")
    try:
        root = Path(work.name)
        src = home / "KLink.Bot"
        project = root / "EventProbe.csproj"
        probe._stage(probe.ROOT / "Experimental.csproj", project,
                     {"ProbeExtensions.cs": SOURCE.name + ";ProbeExtensions.cs"})
        probe._stage(SOURCE, root / SOURCE.name, {
            **probe.CREATION_HOOK,
            "row.Before = Snapshot(state, card);":
                'row.Before = Snapshot(state, card);\n            api.ProbePlaying = TrialMode == "both";',
            "row.After = Snapshot(state, card);":
                "api.ProbePlaying = false;\n                row.After = Snapshot(state, card);",
        })
        probe._stage(probe.ROOT / "ProbeExtensions.cs", root / "ProbeExtensions.cs", {})
        # Observe only the actual RunTriggerProgram call, after the depth guard.
        # The resulting before/after frames exclude payment, placement and
        # other automatic turn housekeeping outside the target event.
        probe._stage(src / "Effects/CardApi.cs", root / "CardApi.cs", {
            "if (newGiveBlitz)": "ObserveTrialEntry(card);\n        if (newGiveBlitz)",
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
        if event_info(home)["event_sha256"] != signature:
            raise ValueError("构建期间事件试验来源有变化")
        atexit.register(work.cleanup)
        return root / "bin/EventProbe/release/EventProbe.dll"
    except BaseException:
        work.cleanup()
        raise


def probe_events(names, programs, home=None, seed=1, *, event="OnEnterPlay", repair_dispatch=True,
                 mode="baseline", dependencies=(), static_dependencies=()):
    """One controlled event and seed per batch. Never fall back to a legacy program.

    A non-play stimulus such as an end-of-turn queue leaves played=False. Use
    dispatchCount, entryReached and extraChange for event observations.
    """
    if event not in EVENTS:
        raise ValueError(f"没有经过核对的事件局面 {event}")
    if mode not in ("baseline", "damage", "bool0", "bool1", "both", "display0", "display1"):
        raise ValueError("不支持此事件试验模式")
    stimulus = STIMULI[event]
    names = bridge._explicit_names(names, seed)
    if not names:
        return []
    home = bridge._home(home)
    info = event_info(home)
    driver = _build(home, info["event_sha256"])
    definitions = json.loads((home / "BotData/cards.live.json").read_bytes())
    dependencies = list(bridge._explicit_names(dependencies, seed))
    static = set(bridge._explicit_names(static_dependencies, seed))
    if static.intersection([*names, *dependencies]) or STIMULUS in static | set(dependencies):
        raise ValueError("事件试验依赖冲突")
    if any(definitions.get(name, {}).get("name") != name for name in static):
        raise ValueError("静态依赖无法绑定")
    if stimulus == "play":
        if STIMULUS in names or STIMULUS in definitions or STIMULUS in programs:
            raise ValueError("试验用匿名单位标识与实际卡牌冲突")
        dependencies.append(STIMULUS)
        programs = {**programs, STIMULUS: _stimulus()}
    rows = probe._observe(names, programs, seed, mode, repair_dispatch, driver, definitions, dependencies, static,
                          event=(event, stimulus))
    if event_info(home) != info:
        raise ValueError("事件试验期间来源发生变化")
    for row in rows:
        row["event"] = event
        row.setdefault("dispatchCount", 0)
        row.setdefault("stimulusAccepted", False)
        row.setdefault("stimulus", None)
        row.setdefault("registered", False)
        row.setdefault("sceneBefore", None)
        row.setdefault("sceneAfter", None)
        row.setdefault("eventSubject", None)
        row.setdefault("eventArguments", [])
        row.setdefault("nestedDispatch", False)
        row.setdefault("triggerTrace", [])
        row.setdefault("changedCards", [])
    return rows
