"""Compile an instrumented, isolated copy of the existing reaction probe."""
import atexit
from functools import lru_cache
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..experimental import probe
from ..reactions import probe as base
from ..storage import digest


ROOT = Path(__file__).parent


def context_info(home=None):
    home = bridge._home(home)
    files = {p.name: bridge._sha(p) for p in ROOT.iterdir() if p.suffix in (".py", ".cs")}
    prior = base.reaction_info(home)
    return {**prior, "context_sha256": digest([prior, files])}


def _stage(home, root):
    src = home / "KLink.Bot" / "Effects"
    project = root / "ReactionContexts.csproj"
    probe._stage(probe.ROOT / "Experimental.csproj", project, {
        "$(SourceRoot)/Effects/CardApi.cs":
            "$(SourceRoot)/Effects/CardApi.cs;$(SourceRoot)/Effects/Blueprint/KismetVm.cs;$(SourceRoot)/Engine/MatchEngine.cs",
        "ProbeExtensions.cs": "Reactions.cs;KismetVm.cs;ProbeExtensions.cs;Contexts.cs;MatchEngine.cs",
    })
    probe._stage(src / "Blueprint/KismetVm.cs", root / "KismetVm.cs", {
        "public sealed class KismetVm": "public sealed partial class KismetVm",
        "ProgramsExecuted++;": "ProgramsExecuted++;\n        using var reaction = ObserveReaction?.Invoke(program, ctx);",
        "frame.Set(slotExpr, result);": """
                frame.Set(slotExpr, result);
                if (fn is "GetAllCardsOnBoard" or "GetRandomCard" or "DiscardRandomCardFromHand"
                    or "SpawnCardOnBattlefield" or "GetCardFromID" or "ConvertCard" or "DrawCardsFromDeckBySide")
                    OnReadback?.Invoke(new { fn, source=ctx.Self?.CardId, step.Index, slot,
                        value=Packed(frame.Get(slot, slotExpr.Scope)) });""",
    })
    anchor = 'Api.FireTrigger("OnOtherCardPlayedFromHand", gotcha, gotcha.Owner,'
    probe._stage(src.parent / "Engine/MatchEngine.cs", root / "MatchEngine.cs", {
        anchor: 'DirectCounterDispatch?.Invoke(new { id, subject=card.CardId, active=gotcha.GotchaActivated });\n'
                + anchor,
    })
    probe._stage(src / "CardApi.cs", root / "CardApi.cs", {
        "if (newGiveBlitz)": "ObserveTrialEntry(card);\n        if (newGiveBlitz)",
        "CardInstance picked = selectionPool[index];": """
        CardInstance picked = selectionPool[index];
        OnContextRoll?.Invoke(new {
            skipCustomAlways, index, picked=picked.CardId, seedBefore, cursorBefore,
            seedAfter=State.Random.Seed, cursorAfter=State.Random.ConsumedCount,
            inputs=pool.Select(c=>c.CardId).ToArray(), selected=selectionPool.Select(c=>c.CardId).ToArray(),
            all=State.AllCardsInBattleOrder.Select(c=>new { id=c.CardId, owner=(int)c.Owner,
                location=(int)c.Location, c.IsHq, c.Defense, covert=IsUnrevealedCovertCard(c) }).ToArray()
        });""",
    })
    probe._stage(probe.ROOT / "ProbeExtensions.cs", root / "ProbeExtensions.cs", {})
    probe._stage(ROOT / "Contexts.cs", root / "Contexts.cs", {})
    probe._stage(probe.DRIVER, root / "LegacyProbe.cs", {
        "static class LegacyProbe": "static partial class LegacyProbe",
        "sealed class Observation(": "sealed partial class Observation(",
        "string directory = args[0];": "string directory = args[0];\n        LoadPlans(directory, json);",
        "Inspect(db, library, result);": "InspectReactions(db, library, result);",
    })
    probe._stage(base.SOURCE, root / base.SOURCE.name, {
        "state.CardCreated += c => generated.Add(c.Name);":
            "state.CardCreated += c => { generated.Add(c.Name); row.Created.Add(ReadCreated(c)); };",
        "var generated = new HashSet": "AddContext(state, ir, scene);\n        var generated = new HashSet",
        "api.InstallTrial(mode,": "api.ObserveContext(row.NativeCalls.Add);\n        api.InstallTrial(mode,",
        "row.Setup = new {": """
        var preload = new Observation(row.Name, row.Seed) { Unimplemented=setupMissing };
        ReadOutputTrace(preload, ir, steps, vm);
        row.SetupLocals.AddRange(preload.Outputs.Where(o => o.IsLocal).Cast<object>());
        row.Setup = new {""",
        "int start = steps.Count;": """
            int start = steps.Count, callStart = calls.Count, frame = row.Windows.Count;
            string prior = Others(state);""",
        "window.After = Mark(engine, source);": """
                window.After = Mark(engine, source);
                if (row.InitialContext != null)
                    row.Frames.Add(new { frame, before=prior, after=Others(state), start=callStart,
                        end=calls.Count, name=body.Name, first=start, last=steps.Count });
            """,
        "row.Before = Snapshot(state, source);": """
        BeginContext(row, state, api);
        engine.DirectCounterDispatch = row.DirectDispatch.Add;
        row.Before = Snapshot(state, source);""",
        "row.After = Snapshot(state, source);": """
            api.ProbePlaying = false;
            row.SeedAfterAction = state.Random.Seed;
            row.CursorAfterAction = state.Random.ConsumedCount;
            row.FinalContext = ReadContext(state);
            row.After = Snapshot(state, source);""",
    })
    return project


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, signature):
    scratch = TemporaryDirectory(prefix="KardsJJ-ReactionContext-")
    try:
        root = Path(scratch.name)
        project = _stage(home, root)
        proc = bridge.quiet_process(
            ["dotnet", "build", str(project), "-c", "Release", "--nologo", "-v:q",
             "--artifacts-path", str(root), "-p:SourceRoot=" + str(home / "KLink.Bot"), "-p:Scratch=" + str(root)],
            cwd=root, capture_output=True, timeout=150, env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if proc.returncode:
            raise RuntimeError((proc.stdout + proc.stderr).decode("utf8", "replace")[-2700:])
        if context_info(home)["context_sha256"] != signature:
            raise ValueError("反制补充试验在构建期间变化")
        atexit.register(scratch.cleanup)
        return root / "bin/ReactionContexts/release/ReactionContexts.dll"
    except BaseException:
        scratch.cleanup()
        raise


def _stimuli():
    fixtures = base._stimuli()
    # Give the opponent's anonymous play a visible legal effect. Skipping
    # deployment or cancelling an order now has a measurable consequence.
    for item in fixtures.values():
        item["steps"].insert(1, dict(
            i=10005, op="call", fn="DrawCardsFromDeckBySide",
            recv=dict(var="cardFunction", scope="instance"),
            args=[dict(var="cardID", scope="instance"), dict(var="side", scope="instance"), {"int": 1},
                  {"bool": False}, {"bool": False}, dict(var="drawn", scope="local", element_type="Int"),
                  {"float": 0.4}], outs=[{"param": 5, "slot": "drawn"}]))
    return fixtures


def run(names, programs, definitions, static, dynamic, plans, home, seed, signature, mode):
    driver = _build(home, signature)
    fixtures = _stimuli()
    if set(fixtures).intersection([*programs, *definitions]):
        raise ValueError("匿名局面与真实卡名冲突")
    # The real spawn result and method selector are observed in every arm.
    variant = {"baseline": "spawn", "bool0": "spawn0", "bool1": "spawn1"}[mode]
    groups = probe._observe(names, {**programs, **fixtures}, seed, variant, True, driver, definitions,
                            sorted(set(dynamic) | fixtures.keys()), static, scene=plans)
    for group in groups:
        group["mode"] = mode
        group["samples"] = group.get("samples") or []
        for row in group["samples"]:
            base._pair(row, dynamic, static, mode)
    return groups
