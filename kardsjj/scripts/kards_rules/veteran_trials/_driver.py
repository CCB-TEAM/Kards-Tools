"""Temporary, read-only instrumented copy of the independent KLink engine."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..experimental.probe import DRIVER, _source_sha, _stage
from ..storage import canonical, digest


ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent / "pool_trials/PoolProbe.csproj"
PROBE = ROOT / "VeteranProbe.cs"
STEP = "var step = program.Steps[pc];"
WRITE = "frame.Set(slotExpr, result);"
EMPTY = "else if (step.OutParams.Count > 0)\n        {"
ADVANCE = '_engine.FireSubAction("ZActionMakeVeteran",'
TRIGGER = "if (localsSeed is null)"
HOOKS = {
    "Effects/Blueprint/KismetVm.cs": {
        STEP: STEP + "\n                VeteranProbe.Step(ctx, step);",
        WRITE: WRITE + "\n                VeteranProbe.Written(ctx, step, receiver, result, "
                       "frame.Get(slot, slotExpr.Scope));",
        EMPTY: EMPTY + "\n            VeteranProbe.Unwritten(ctx, step);",
    },
    "Effects/CardApi.cs": {
        ADVANCE: "VeteranProbe.Advanced(this, target, veteran);\n        " + ADVANCE,
        TRIGGER: "VeteranProbe.Trigger(ctx, programName);\n            " + TRIGGER,
    },
}


def signature(home):
    return digest([_source_sha(home), *(bridge._sha(p) for p in (PROJECT, PROBE, DRIVER, Path(__file__)))])


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, identity):
    work = TemporaryDirectory(prefix="KardsJJ-veteran-")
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
        _stage(PROJECT, tmp / "VeteranProbe.csproj", {
            "<StartupObject>PoolProbe</StartupObject>": "<StartupObject>VeteranProbe</StartupObject>",
            ";PoolProbe.cs": ";VeteranProbe.cs;LegacyProbe.cs",
        })
        _stage(DRIVER, tmp / DRIVER.name, {
            "static Dictionary<string, int> RestoreDispatchReturns":
                "internal static Dictionary<string, int> RestoreDispatchReturns",
        })
        _stage(PROBE, tmp / PROBE.name, {})
        result = bridge.quiet_process(
            ["dotnet", "build", str(tmp / "VeteranProbe.csproj"), "--artifacts-path", str(tmp),
             "-p:Scratch=" + str(tmp), "-c", "Release", "--nologo", "-v:q"],
            cwd=tmp, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if result.returncode:
            raise RuntimeError((result.stdout + result.stderr).decode("utf8", "replace")[-2000:])
        if signature(home) != identity:
            raise ValueError("veteran_driver_changed")
        atexit.register(work.cleanup)
        return tmp / "bin/VeteranProbe/release/VeteranProbe.dll"
    except BaseException:
        work.cleanup()
        raise


def invoke(home, seed, profiles, suites, programs):
    bridge._explicit_names(programs, seed)
    identity = signature(home)
    driver = _build(home, identity)
    runs = {}
    with TemporaryDirectory(prefix="KardsJJ-veteran-input-") as folder:
        for mode, cases in suites.items():
            selected = programs if mode == "events" else {}
            (Path(folder) / "programs.json").write_bytes(canonical(selected))
            payload = canonical(dict(seed=seed, profiles=profiles, programs=sorted(selected), cases=cases))
            runs[mode] = []
            for _ in range(2):
                process = bridge.quiet_process(
                    ["dotnet", str(driver)], cwd=folder, input=payload, timeout=90, capture_output=True,
                    env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                        | {"KLINK_GCS_NOCACHE": "1"})
                if process.returncode:
                    raise RuntimeError(process.stderr.decode("utf8", "replace")[:600])
                runs[mode].append(json.loads(process.stdout))
    if signature(home) != identity:
        raise ValueError("veteran_driver_changed")
    return runs, identity
