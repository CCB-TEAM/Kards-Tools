"""Build a private, multi-case instrumented copy of the existing experiment."""
import atexit
from functools import lru_cache
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..experimental import probe
from ..bytecode import require
from ..storage import digest


ROOT = Path(__file__).resolve().parent


def info(home):
    inputs = {p.name: bridge._sha(p) for p in ROOT.iterdir() if p.suffix in (".py", ".cs")}
    source = probe.experimental_info(home)
    return dict(source, driver_sha256=digest([source, inputs]))


@lru_cache(maxsize=2)
def build(home, signature):
    # The base driver's sources have already been pinned and staged. Reuse
    # those copies in a different directory, including the return-slot hooks.
    staged = probe._build(home, signature).parents[3]
    key = info(home)
    work = TemporaryDirectory(prefix="KardsJJ-Conditions-")
    tmp = Path(work.name)
    try:
        for name in ("Experimental.csproj", "ProbeExtensions.cs", "KismetVm.cs"):
            probe._stage(staged / name, tmp / name, {})
        probe._stage(staged / "CardApi.cs", tmp / "CardApi.cs", {
            "private void RunCardEffectCore(CardInstance card, CardInstance? target)\n    {":
                "internal Func<bool>? InspectPredicate;\n"
                "    private void RunCardEffectCore(CardInstance card, CardInstance? target)\n    {\n"
                "        if (card.CardId == 31 && InspectPredicate?.Invoke() == true) return;",
        })
        probe._stage(staged / "LegacyProbe.cs", tmp / "LegacyProbe.cs", {
            "sealed class Observation(string name, ulong seed)": "sealed partial class Observation(string name, ulong seed)",
            "ReadFixture(directory, json);":
                'plans = JsonSerializer.Deserialize<Dictionary<string,Variant[]>>('
                'File.ReadAllBytes(Path.Combine(directory, "fixture.json")),json)!;',
            "Inspect(db, library, result);": "Exercise(db, library, result);",
            "var engine = WithFixture(db, row.Seed);": "var engine = WithFixture(db, row.Seed);\n        Configure(engine, row);",
            "row.Before = Snapshot(state, card);":
                "row.InitialNames = Names(card); row.AtStart = CardsInOrder(state);\n        row.Before = Snapshot(state, card);",
            "row.After = Snapshot(state, card);":
                "row.FinalNames = Names(card); row.AtEnd = CardsInOrder(state);\n            row.After = Snapshot(state, card);",
        })
        with (tmp / "LegacyProbe.cs").open("a", encoding="utf8") as stream:
            stream.write("\n" + (ROOT / "Contexts.cs").read_text("utf8"))
            stream.write("\n" + (ROOT / "NameFields.cs").read_text("utf8"))
        result = bridge.quiet_process(["dotnet", "build", str(tmp / "Experimental.csproj"), "-c", "Release",
            "--artifacts-path", str(tmp), "-p:SourceRoot=" + str(home / "KLink.Bot"), "-p:Scratch=" + str(tmp),
            "--nologo", "-v:q"], cwd=tmp, timeout=150, capture_output=True,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if result.returncode:
            raise RuntimeError((result.stdout + result.stderr).decode("utf8", "replace")[-2500:])
        require(info(home) == key and key["experiment_sha256"] == signature, "试验期间局面核对程序发生变化")
        atexit.register(work.cleanup)
        return tmp / "bin/Experimental/release/Experimental.dll"
    except BaseException:
        work.cleanup()
        raise
