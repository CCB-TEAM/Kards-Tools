"""Temporary, pinned KLink build. Never load historical IR or card definitions."""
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
HOOKS = {
    "Cards/CardPoolTable.cs": {
        "IsSetInPool(string? cardSet, bool includeNotAttainable) =>":
            "IsSetInPool(string? cardSet, bool includeNotAttainable) =>\n"
            '        (PoolProbe.Current && cardSet == "CallToArms") || LegacyGate(cardSet, includeNotAttainable);\n'
            "    static bool LegacyGate(string? cardSet, bool includeNotAttainable) =>",
        "IsReserved(string? cardName)\n    {":
            "IsReserved(string? cardName)\n    {\n"
            "        if (PoolProbe.Current) return cardName != null && PoolProbe.Reserved.Contains(cardName);",
    },
    "Effects/Blueprint/KismetVm.cs": {
        "ExecuteCall(step, frame, ctx);":
            "ExecuteCall(step, frame, ctx);\n                        if (PoolProbe.Stop) return Capture();",
        "frame.Set(slotExpr, result);":
            "frame.Set(slotExpr, result);\n"
            '                if (fn is "GetAllActiveStaticCards" or "IsCardReserved")\n'
            "                    PoolProbe.Assigned(fn, step, ctx, args, slot, result,\n"
            "                                       frame.Get(slot, slotExpr.Scope), handled);",
    },
    "Effects/CardApiDispatch.cs": {
        'var outs = Vm.RunLocalProgramMulti(program, c, null, "cards", "markAsSeen", "keepOrder");':
            'var outs = Vm.RunLocalProgramMulti(program, c, null, "cards", "markAsSeen", "keepOrder");\n'
            '        PoolProbe.CaptureChoice(outs);',
    },
}


def _signature(home):
    return digest(dict(engine=_source_sha(home), driver=bridge._sha(ROOT / "PoolProbe.cs"),
                       project=bridge._sha(ROOT / "PoolProbe.csproj"), hooks=HOOKS))


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, signature):
    work = TemporaryDirectory(prefix="KardsJJ-pool-")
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
        for name, replacements in HOOKS.items():
            _stage(dst / name, dst / name, replacements)
        build = bridge.quiet_process(
            ["dotnet", "build", str(ROOT / "PoolProbe.csproj"), "--artifacts-path", str(tmp),
             "-p:Scratch=" + str(tmp), "-c", "Release", "--nologo", "-v:q"],
            cwd=tmp, timeout=150, capture_output=True,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if build.returncode:
            raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-2000:])
        if _signature(home) != signature:
            raise ValueError("pool_driver_changed")
        atexit.register(work.cleanup)
        return tmp / "bin/PoolProbe/release/PoolProbe.dll"
    except BaseException:
        work.cleanup()
        raise


def invoke(home, seed, entries, trials, programs):
    bridge._explicit_names(programs, seed)
    signature = _signature(home)
    driver = _build(home, signature)
    with TemporaryDirectory(prefix="KardsJJ-pool-ir-") as folder:
        ir_path = Path(folder) / "card-ir.json"
        ir_path.write_bytes(canonical(programs))
        result = bridge.quiet_process(
            ["dotnet", str(driver), str(ir_path)], cwd=folder, capture_output=True, timeout=90,
            env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                | {"KLINK_GCS_NOCACHE": "1"},
            input=canonical(dict(entries=entries, seed=seed, trials=trials)))
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf8", "replace")[:500])
        response = json.loads(result.stdout)
    if _signature(home) != signature:
        raise ValueError("pool_driver_changed")
    return response, signature
