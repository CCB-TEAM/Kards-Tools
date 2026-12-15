"""Use only staged source copies. The disabled callback is the sole control intervention."""
import atexit
from functools import lru_cache
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..bytecode import require
from ..choices import probe as choice
from ..experimental import probe
from ..storage import digest


ROOT = Path(__file__).resolve().parent
NAMES = ROOT.parent / "predicate_trials" / "NameFields.cs"


def info(home):
    sources = {p.name: bridge._sha(p) for p in ROOT.iterdir() if p.suffix in (".py", ".cs")}
    base = choice.choice_info(home)
    return dict(base, driver_sha256=digest([sources, base, bridge._sha(probe.ROOT / "Scenarios.cs"), bridge._sha(NAMES)]))


@lru_cache(maxsize=2)
def build(home, signature):
    original = choice._build(home, signature).parents[3]
    before = info(home)
    work = TemporaryDirectory(prefix="KardsJJ-HandReplies-")
    tmp = Path(work.name)
    try:
        for file in ("ChoiceProbe.csproj", "ChoiceProbe.cs", "ProbeExtensions.cs"):
            probe._stage(original / file, tmp / file, {})
        probe._stage(original / "CardApi.cs", tmp / "CardApi.cs", {
            "private void RunTriggerProgram(Blueprint.KismetLibrary library, CardInstance card, string cardName,":
                "internal Func<bool>? OmitHandReply;\n"
                "    private void RunTriggerProgram(Blueprint.KismetLibrary library, CardInstance card, string cardName,",
            "using var response = ObserveAnswer?.Invoke(ctx, programName);":
                "using var response = ObserveAnswer?.Invoke(ctx, programName);\n"
                '            if (programName == "OnHandTargetSelected" && card.CardId == 31 && OmitHandReply?.Invoke() == true) return;',
        })
        probe._stage(original / "LegacyProbe.cs", tmp / "LegacyProbe.cs", {
            'string directory = args[0];':
                'string directory = args[0];\n'
                '        handCases = JsonSerializer.Deserialize<Dictionary<string,Scenario[]>>('
                'File.ReadAllBytes(Path.Combine(directory, "fixture.json")),json)!;',
            "InspectChoices(db, library, result);": "TrialSeries(db, library, result);",
            "var engine = Scene(db, row.Seed);": "var engine = WithFixture(db, row.Seed);",
            "if (row.WaitForHandTarget) state.CreateWithId(UnitName, Side.Left, 8, CardLocation.HandLeft, 1);": "",
            "SetUpChoice(engine, ir, card, row);":
                "SetUpChoice(engine, ir, card, row);\n        SetControl(engine, row);",
            "row.Before = Snapshot(state, card);":
                "row.InitialNames = Names(card); row.AtStart = Material(state);\n        row.Before = Snapshot(state, card);",
            "row.After = Snapshot(state, card);":
                "row.FinalNames = Names(card); row.AtEnd = Material(state);\n            row.After = Snapshot(state, card);",
            "foreach (int id in new[] { 42, 2, 41, 1 })": "foreach (int id in fixture!.Targets)",
            "row.CanPlay = engine.CanPlay(card, out string reason, target);":
                'if (!row.TargetRequired && library.FindLocalProgram(name, "CanPlayFromHand") != null)\n'
                "            {\n"
                "                row.StandaloneGuard = engine.Api.CanPlayFromHandOn(card, null).Can;\n"
                '                if (row.StandaloneGuard != true) { row.Stop("predicate_rejected"); return; }\n'
                "            }\n"
                "            row.CanPlay = engine.CanPlay(card, out string reason, target);",
        })
        with (tmp / "LegacyProbe.cs").open("a", encoding="utf8") as stream:
            for source in (probe.ROOT / "Scenarios.cs", ROOT / "HandReplies.cs", NAMES):
                stream.write("\n" + source.read_text("utf8"))
        result = bridge.quiet_process(["dotnet", "build", str(tmp / "ChoiceProbe.csproj"), "--artifacts-path",
            str(tmp), "-c", "Release", "-p:SourceRoot=" + str(home / "KLink.Bot"), "-p:Scratch=" + str(tmp),
            "--nologo", "-v:q"], cwd=tmp, timeout=150, capture_output=True,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if result.returncode:
            raise RuntimeError((result.stdout + result.stderr).decode("utf8", "replace")[-1800:])
        require(info(home) == before and before["choice_sha256"] == signature, "手牌选择试验程序变化")
        atexit.register(work.cleanup)
        return tmp / "bin/ChoiceProbe/release/ChoiceProbe.dll"
    except BaseException:
        work.cleanup()
        raise
