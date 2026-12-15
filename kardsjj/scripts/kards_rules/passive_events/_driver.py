"""Compile the read-only query observation hooks in a disposable tree."""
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
PROBE = ROOT / "PassiveProbe.cs"
HOOKS = {
    "Effects/CardApi.cs": {
        "return Vm.RunLocalProgramMulti(program, ctx, seed, outNames);":
            "var outputs = Vm.RunLocalProgramMulti(program, ctx, seed, outNames);\n"
            "            PassiveProbe.Result(functionName, outputs);\n"
            "            return outputs;"
    },
    "Effects/CardApiDispatch.cs": {
        'return Blueprint.KismetVm.ToInt(Vm.RunLocalProgram(program, c, seed, "damage"));':
            'var value = Vm.RunLocalProgram(program, c, seed, "damage");\n'
            '        PassiveProbe.Result("GetPlayFromHandDamage", new Dictionary<string,object?> { ["damage"] = value });\n'
            '        return Blueprint.KismetVm.ToInt(value);'
    },
    "Effects/Blueprint/KismetVm.cs": {
        "var step = program.Steps[pc];":
            "var step = program.Steps[pc];\n                PassiveProbe.At(step.Index);",
        "frame.Set(slotExpr, result);":
            "frame.Set(slotExpr, result);\n"
            "                PassiveProbe.Write(step.Index, fn, receiver, slot, frame.Get(slot));",
        "frame.Set(step.Args[step.OutParams[i]], i < multi.Length ? multi[i] : null);":
            "frame.Set(step.Args[step.OutParams[i]], i < multi.Length ? multi[i] : null);\n"
            "                PassiveProbe.Write(step.Index, fn, receiver, slot, frame.Get(slot));",
    },
}


def signature(home):
    paths = (PROJECT, PROBE, Path(__file__), ROOT / "__init__.py", ROOT / "predict.py", ROOT / "scenes.py")
    return digest([_source_sha(home), *(bridge._sha(p) for p in paths)])


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, identity):
    work = TemporaryDirectory(prefix="KardsJJ-passive-")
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
        _stage(PROJECT, tmp / "PassiveProbe.csproj", {
            "<StartupObject>PoolProbe</StartupObject>": "<StartupObject>PassiveProbe</StartupObject>",
            ";PoolProbe.cs": ";PassiveProbe.cs",
        })
        _stage(PROBE, tmp / PROBE.name, {})
        proc = bridge.quiet_process(
            ["dotnet", "build", str(tmp / "PassiveProbe.csproj"), "--artifacts-path", str(tmp),
             "-p:Scratch=" + str(tmp), "-c", "Release", "--nologo", "-v:q"],
            cwd=tmp, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if proc.returncode:
            raise RuntimeError((proc.stdout + proc.stderr).decode("utf8", "replace")[-2000:])
        if signature(home) != identity:
            raise ValueError("passive_probe_source_changed")
        atexit.register(work.cleanup)
        return tmp / "bin/PassiveProbe/release/PassiveProbe.dll"
    except BaseException:
        work.cleanup()
        raise


def invoke(home, seed, programs, profiles, scenes):
    bridge._explicit_names(programs, seed)
    identity = signature(home)
    probe = _build(home, identity)
    runs = []
    with TemporaryDirectory(prefix="KardsJJ-passive-data-") as tmp:
        (Path(tmp) / "card-ir.json").write_bytes(canonical(programs))
        payload = canonical(dict(seed=seed, profiles=profiles, scenes=scenes))
        for _ in range(2):
            process = bridge.quiet_process(
                ["dotnet", str(probe)], cwd=tmp, capture_output=True, timeout=100, input=payload,
                env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")})
            if process.returncode:
                raise RuntimeError(process.stderr.decode("utf8", "replace")[:650])
            runs.append(json.loads(process.stdout))
    if signature(home) != identity:
        raise ValueError("passive_probe_source_changed")
    return runs, identity
