"""Compile event observation and the single-entry control in a disposable tree."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..experimental.probe import _source_sha, _stage
from ..storage import canonical, digest


ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent / "pool_trials/PoolProbe.csproj"
PROBE = ROOT / "Reveal.cs"
LEGACY = ROOT.parent / "kernel/LegacyProbe.cs"
EXTENSIONS = ROOT.parent / "experimental/ProbeExtensions.cs"
HOOKS = {
    "Effects/Blueprint/KismetVm.cs": {
        'case "MakeLiteralInt": return ToInt(a);':
            'case "MakeLiteralText" when Reveal.EmptyLiteral && argExprs.Count == 1 && a is "": return a;\n'
            '            case "MakeLiteralInt": return ToInt(a);',
        "ProgramsExecuted++;":
            "ProgramsExecuted++;\n        using var segment = Reveal.Segment(ctx,program);",
        "var step = program.Steps[pc];":
            "var step = program.Steps[pc];\n                Reveal.At(ctx, step);",
        "if (step.OutParams.Count == 0\n            && (fn is \"SpawnCardOnBattlefield\"":
            "Reveal.Call(ctx, step, fn, receiver, args, handled, result);\n"
            "        if (step.OutParams.Count == 0\n            && (fn is \"SpawnCardOnBattlefield\"",
        "frame.Set(slotExpr, result);":
            "frame.Set(slotExpr, result);\n                Reveal.Store(step, slot, frame.Get(slot));",
        "frame.Set(step.Args[step.OutParams[i]], i < multi.Length ? multi[i] : null);":
            "frame.Set(step.Args[step.OutParams[i]], i < multi.Length ? multi[i] : null);\n"
            "                Reveal.Store(step, slot, frame.Get(slot));",
        "frame.SetOutSlot(step, EvalMath(step.Function, step.Args, frame, ctx));":
            "frame.SetOutSlot(step, EvalMath(step.Function, step.Args, frame, ctx));\n"
            "                    foreach (var index in step.OutParams)\n"
            "                        if (step.Args[index].Var is { } dst)\n"
            "                            Reveal.Store(step, dst, frame.Get(dst));",
    },
    "Effects/CardApi.cs": {
        "if (localsSeed is null)":
            "using var window = Reveal.Window(ctx, programName);\n"
            "            if (window.Muted) return;\n            if (localsSeed is null)",
        "if (newGiveBlitz)": "ObserveTrialEntry(card);\n        if (newGiveBlitz)",
    },
}


def signature(home):
    paths = (PROJECT, PROBE, LEGACY, EXTENSIONS, *sorted(ROOT.glob("*.py")))
    return digest([_source_sha(home), *(bridge._sha(p) for p in paths)])


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, identity):
    work = TemporaryDirectory(prefix="KardsJJ-reveal-")
    try:
        tmp = Path(work.name)
        src, dst = home / "KLink.Bot", tmp / "KLink.Bot"
        for item in src.rglob("*.cs"):
            path = item.relative_to(src)
            if path.parts[0] in ("obj", "bin"):
                continue
            if not item.resolve().is_relative_to(home):
                raise ValueError("unexpected_engine_source")
            (dst / path).parent.mkdir(parents=True, exist_ok=True)
            (dst / path).write_bytes(item.read_bytes())
        _source_sha(tmp)
        for file, bindings in HOOKS.items():
            _stage(dst / file, dst / file, bindings)
        _stage(PROJECT, tmp / "Reveal.csproj", {
            "<StartupObject>PoolProbe</StartupObject>": "<StartupObject>Reveal</StartupObject>",
            ";PoolProbe.cs": ";Reveal.cs;LegacyProbe.cs;ProbeExtensions.cs",
        })
        _stage(PROBE, tmp / PROBE.name, {})
        _stage(LEGACY, tmp / LEGACY.name, {
            "static Dictionary<string, int> RestoreDispatchReturns(":
                "public static Dictionary<string, int> RestoreDispatchReturns("})
        _stage(EXTENSIONS, tmp / EXTENSIONS.name, {})
        proc = bridge.quiet_process(
            ["dotnet", "build", str(tmp / "Reveal.csproj"), "--artifacts-path", str(tmp),
             "-p:Scratch=" + str(tmp), "-c", "Release", "--nologo", "-v:q"],
            cwd=tmp, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if proc.returncode:
            raise RuntimeError((proc.stdout + proc.stderr).decode("utf8", "replace")[-2000:])
        if signature(home) != identity:
            raise ValueError("reveal_probe_source_changed")
        atexit.register(work.cleanup)
        return tmp / "bin/Reveal/release/Reveal.dll"
    except BaseException:
        work.cleanup()
        raise


def invoke(home, seed, programs, profiles, scenes, *, mode="native"):
    bridge._explicit_names(programs, seed)
    identity = signature(home)
    probe = _build(home, identity)
    with TemporaryDirectory(prefix="KardsJJ-reveal-cases-") as tmp:
        (Path(tmp) / "card-ir.json").write_bytes(canonical(programs))
        request = canonical(dict(seed=seed, profiles=profiles, scenes=scenes, mode=mode))
        process = bridge.quiet_process(
            ["dotnet", str(probe)], cwd=tmp, capture_output=True, timeout=120, input=request,
            env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                | {"KLINK_GCS_NOCACHE": "1"})
        if process.returncode:
            raise RuntimeError(process.stderr.decode("utf8", "replace")[:650])
        result = json.loads(process.stdout)
    if signature(home) != identity:
        raise ValueError("reveal_probe_source_changed")
    return result, identity
