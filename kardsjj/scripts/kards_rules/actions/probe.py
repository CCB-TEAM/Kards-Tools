"""Exercise additional event classes through KLink's own dispatch and output consumers."""
import atexit
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..bytecode import require
from ..experimental import events, probe

SOURCE = Path(__file__).with_name("Actions.cs")
NUMERIC = {
    "OnCardDealDamage_ModifyDamageDealt": "own_modifier",
    "OnOtherCardDealDamageAddDamage": "add_modifier",
    "OnOtherCardDealDamageAddDamageAfterCalc": "after_modifier",
}
OPERATIONS = {
    **NUMERIC,
    "OnCardDealDamage": "deal", "OnOtherCardDealDamage": "observe_damage",
    "OnReceiveDamage": "receive_damage", "OnOtherCardReceiveDamage": "observe_damage",
    "OnAfterAttack": "attack", "OnBeforeAttack": "attack", "OnSurvivedCombat": "attack",
    "OnAfterOtherCardAttacks": "observe_attack", "OnOtherCardAttacks": "observe_attack",
    "OnBeforeOtherCardAttacks": "observe_attack", "OnOtherCardSurvivedCombat": "observe_attack",
    "OnMoveToFrontline": "move", "OnOtherCardMoveToFrontline": "observe_move",
    "OnCardDrawnFromDeck": "draw", "OnOtherCardDrawnFromDeck": "draw_other",
    "OnOtherCardSpawnedInHand": "spawn_other", "OnAfterExtraKreditSlotGain": "slot",
    "OnAfterGainDefense": "defense", "OnAfterOtherCardGainDefense": "defense_other",
    "OnAfterOtherCardChangeAttack": "attack_other", "OnOtherCardKreditCostChanged": "cost_other",
    "OnFullyRepaired": "heal", "OnOtherCardFullyRepaired": "heal_other",
    "OnPincerEffectApplied": "pin_pair", "OnPincerEffectReceived": "pin_pair",
    "OnPincerEffectRemoved": "unpair", "OnGainMobilize": "mobilize",
    "OnOtherCardDiscarded": "discard_other", "OnBecomingVeteran": "veteran",
}
VARIANTS = ("normal", "low", "high", "effect", "fight", "opponent", "opponent_hq", "hq",
            "turn_draw", "receiver", "hand", "support", "tank", "air", "armored")


def action_info(home=None):
    info = events.event_info(home)
    code = info["event_sha256"] + bridge._sha(SOURCE) + bridge._sha(Path(__file__))
    return {**info, "actions_sha256": hashlib.sha256(code.encode()).hexdigest()}


def _assemble(root, src):
    # No edits to installed sources. Staging requires the entire source fingerprint
    # and a unique match at each instrumentation point, including every VM call.
    project = root / "ActionProbe.csproj"
    probe._stage(probe.ROOT / "Experimental.csproj", project, {
        "ProbeExtensions.cs": "EventProbe.cs;Actions.cs;ProbeExtensions.cs"})
    for file in (SOURCE, probe.ROOT / "ProbeExtensions.cs"):
        probe._stage(file, root / file.name, {})
    probe._stage(src / "Effects/CardApi.cs", root / "CardApi.cs", {
        "if (localsSeed is null)": "using var probeWindow = ObserveWindow?.Invoke(ctx, programName);\n"
                                    "            if (localsSeed is null)",
        "Vm.RunLocalProgramMulti(program, ctx, perCardSeed, outParamNames)":
            "ObserveLocalResult(programName, program, ctx, perCardSeed, outParamNames)",
        "Vm.RunLocalProgramMulti(program, ctx, seed, outParamNames)":
            "ObserveLocalResult(functionName, program, ctx, seed, outParamNames)",
        "Vm.RunLocalProgramMulti(program, ctx, seed, outNames)":
            "ObserveLocalResult(functionName, program, ctx, seed, outNames)",
    })
    probe._stage(probe.DRIVER, root / "LegacyProbe.cs", {
        "static class LegacyProbe": "static partial class LegacyProbe",
        "sealed class Observation(": "sealed partial class Observation(",
        "string directory = args[0];": 'string directory = args[0];\n        LoadEvent(directory);',
        "Inspect(db, library, result);": "InspectEvent(db, library, result);",
        "row.CanPlay != true || !row.Played || row.ChoicePending":
            "!row.StimulusAccepted || row.DispatchCount != 1 || row.ChoicePending",
    })
    text = events.SOURCE.read_text("utf-8-sig")
    block = text[text.index("            switch (Operation)"):text.index("\n        }\n        finally")]
    board = text[text.index("        state.Turn = 7;"):text.index("        var api = engine.Api;")]
    probe._stage(events.SOURCE, root / "EventProbe.cs", {
        "parts.Length != 2": "parts.Length != 4",
        "(EventName, Operation) = (parts[0], parts[1]);":
            '(EventName, Operation, Variant, FixtureName) = (parts[0], parts[1], parts[2], parts[3]=="-"?"":parts[3]);',
        'if (!ir.Entrypoints.TryGetValue(EventName, out int entry)) { row.Stop("missing_event"); return; }':
            '''if (!ir.Entrypoints.TryGetValue(EventName, out int entry))
        {
            if (!ir.Locals.TryGetValue(EventName, out var body) || !body.Any())
            { row.Stop("missing_event"); return; }
            entry = body.First().Index;
            row.LocalEntry = true;
        }''',
        board: "        var card = CreateSource(state, name, definition.IsOrder);\n",
        block: "            TakeAction(engine, card, row);",
        "api.ObserveWindow = (context, trigger) =>":
            '''api.RecordOut = (ctx, function, inputs, outputs) =>
        {
            if (ctx.Self != card || function != EventName) return;
            row.CallbackInputs = inputs?.ToDictionary(x => x.Key, x => Argument(x.Value));
            row.CallbackOutputs = outputs.ToDictionary(x => x.Key, x => Argument(x.Value));
        };
        api.ObserveWindow = (context, trigger) =>''',
        'row.NestedDispatch = triggers.Count > firstTrigger;':
            '''row.CallbackChange = row.ExtraChange;
                row.OutputAssignments = steps.Skip(start).Select(x => x.Trim())
                    .Where(x => x.StartsWith("set ") && row.CallbackOutputs != null &&
                        row.CallbackOutputs.Keys.Any(k => x.StartsWith($"set {k} = ", StringComparison.Ordinal)))
                    .Take(TraceLimit).ToArray();
                row.NestedDispatch = triggers.Count > firstTrigger;''',
        'triggers.Any(t => t.StartsWith($"{trigger} → {name}#{Source}（", StringComparison.Ordinal));':
            'triggers.Any(t => TraceFor(t, card, trigger));',
        "row.ChoicePending |= state.StopFurtherActions;":
            "row.ChoicePending |= state.StopFurtherActions || engine.ChoiceOpen;",
        'else if (!row.Calls.Any(fn =>': 'else if (!row.IsCalculation && !row.Calls.Any(fn =>',
    })
    return project


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, signature):
    work = TemporaryDirectory(prefix="KardsJJ-ActionProbe-")
    try:
        root = Path(work.name)
        src = home / "KLink.Bot"
        project = _assemble(root, src)
        result = bridge.quiet_process(
            ["dotnet", "build", str(project), "-c", "Release", "--nologo", "-v:q",
             "--artifacts-path", str(root), "-p:SourceRoot=" + str(src), "-p:Scratch=" + str(root)],
            cwd=root, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if result.returncode:
            raise RuntimeError((result.stdout + result.stderr).decode("utf8", "replace")[-2500:])
        require(action_info(home)["actions_sha256"] == signature, "构建期间动作探针的来源发生变化")
        atexit.register(work.cleanup)
        return root / "bin/ActionProbe/release/ActionProbe.dll"
    except BaseException:
        work.cleanup()
        raise


def probe_action(names, programs, home=None, seed=1, *, event, variant="normal", mode="baseline",
                 fixture=None, upgrades=()):
    require(event in OPERATIONS and variant in VARIANTS, "未识别的场景动作")
    require(mode in ("baseline", "damage", "bool0", "bool1", "display0", "display1"), "未识别的返回值实验")
    names = bridge._explicit_names(names, seed)
    if not names:
        return []
    home = bridge._home(home)
    info = action_info(home)
    driver = _build(home, info["actions_sha256"])
    definitions = json.loads((home / "BotData/cards.live.json").read_bytes())
    static = set(bridge._explicit_names(upgrades, seed))
    if static:
        require(event == "OnBecomingVeteran" and static == {name + "_vet" for name in names}
                and all(definitions.get(v, {}).get("name") == v for v in static), "老兵形态未逐一核实")
    if fixture is not None:
        require(fixture not in names and definitions.get(fixture, {}).get("name") == fixture
                and fixture.startswith("card_unit_") and len(fixture.splitlines()) == 1, "静态测试单位不符")
        static.add(fixture)
    rows = probe._observe(names, programs, seed, mode, True, driver, definitions, [], static,
                          event=(event, OPERATIONS[event], variant, fixture or "-"))
    require(action_info(home) == info, "动作试验来源变化")
    for row in rows:
        row.update(event=event, scene=variant, fixture=fixture, eligible=False, experimental=True)
        if upgrades:
            row["upgrade"] = row["name"] + "_vet"
    return rows
