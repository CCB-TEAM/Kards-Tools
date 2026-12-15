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
from ..counter_contexts import _driver as shared


ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent / "pool_trials/PoolProbe.csproj"
PROBE = ROOT / "Draw.cs"
LEGACY = ROOT.parent / "kernel/LegacyProbe.cs"
EXTENSIONS = ROOT.parent / "experimental/ProbeExtensions.cs"
HOOKS = {file: {old: new.replace("Counter.", "Draw.") for old, new in hooks.items()}
         for file, hooks in shared.HOOKS.items()}
# Own discard prevention is a local method. Capture its actual returned flag.
HOOKS["Effects/CardApi.cs"]["return Vm.RunLocalProgramMulti(program, ctx, seed, outNames);"] = (
    "using var probe = Draw.Window(ctx, functionName, seed, outNames);\n"
    "            if (probe.Muted) return null;\n"
    "            var receipt = Vm.RunLocalProgramMulti(program, ctx, seed, outNames);\n"
    "            probe.Capture(receipt);\n            return receipt;")
HOOKS["Engine/CardCustomNames.cs"] = {
    'string value = card.CustomJson.GetValueOrDefault(key, "");':
        'Draw.NameRead(card, key);\n        string value = card.CustomJson.GetValueOrDefault(key, "");',
}

def signature(home):
    paths = (Path(shared.__file__), Path(shared.shared.__file__), PROJECT, PROBE, LEGACY, EXTENSIONS, *sorted(ROOT.glob("*.py")))
    return digest([_source_sha(home), *(bridge._sha(p) for p in paths)])


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, identity):
    work = TemporaryDirectory(prefix="KardsJJ-draw-")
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
        _stage(PROJECT, tmp / "Draw.csproj", {
            "<StartupObject>PoolProbe</StartupObject>": "<StartupObject>Draw</StartupObject>",
            ";PoolProbe.cs": ";Draw.cs;LegacyProbe.cs;ProbeExtensions.cs",
        })
        _stage(PROBE, tmp / PROBE.name, {})
        _stage(LEGACY, tmp / LEGACY.name, {
            "static Dictionary<string, int> RestoreDispatchReturns(":
                "public static Dictionary<string, int> RestoreDispatchReturns("})
        _stage(EXTENSIONS, tmp / EXTENSIONS.name, {})
        proc = bridge.quiet_process(
            ["dotnet", "build", str(tmp / "Draw.csproj"), "--artifacts-path", str(tmp),
             "-p:Scratch=" + str(tmp), "-c", "Release", "--nologo", "-v:q"],
            cwd=tmp, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if proc.returncode:
            raise RuntimeError((proc.stdout + proc.stderr).decode("utf8", "replace")[-2000:])
        if signature(home) != identity:
            raise ValueError("draw_probe_source_changed")
        atexit.register(work.cleanup)
        return tmp / "bin/Draw/release/Draw.dll"
    except BaseException:
        work.cleanup()
        raise


def invoke(home, seed, programs, profiles, scenes, *, mode="native"):
    bridge._explicit_names(programs, seed)
    identity = signature(home)
    probe = _build(home, identity)
    with TemporaryDirectory(prefix="KardsJJ-draw-cases-") as tmp:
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
        raise ValueError("draw_probe_source_changed")
    return result, identity
