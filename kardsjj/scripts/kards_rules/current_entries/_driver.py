"""Isolated action runner built in a disposable directory from the pinned offline kernel."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..damage_contexts import _driver as base
from ..experimental.probe import _stage
from ..storage import canonical, digest

ROOT = Path(__file__).resolve().parent


def signature(home):
    return digest([base.signature(home), {p.name: bridge._sha(p) for p in ROOT.iterdir()
                                         if p.suffix in (".py", ".cs")}])


def _prepare(home, tmp):
    project = base._prepare(home, tmp)
    _stage(project, project, {";Damage.cs;": ";Damage.cs;ClientAction.cs;"})
    _stage(ROOT / "ClientAction.cs", tmp / "ClientAction.cs", {})
    veteran = tmp / "VeteranProbe.cs"
    _stage(veteran, veteran, {
        "cases.Add(RunDamage(input, scene))": "cases.Add(RunClientAction(input, scene))",
        "int Slots, int Adjacent, int Choice);": "int Slots, int Adjacent, int Choice, "
            "int Opposing, int HqIndex, int Balance, int Hand, int Front, int Pick);",
    })
    common = tmp / "Contexts.cs"
    _stage(common, common, {
        "result=Value(result), value=Value(stored)": "result=Value(result), value=Value(stored), "
            "rawType=result.GetType().Name, storedType=stored?.GetType().Name",
    })
    hooks = tmp / "Damage.cs"
    _stage(hooks, hooks, {
        "int or byte or bool or string => value,": "int or byte or bool or string or double or float => value,",
        "value=Value(stored), count=values.Length": "value=Value(stored), "
            "rawType=index<values.Length ? values[index]?.GetType().Name : null, "
            "storedType=stored?.GetType().Name, count=values.Length"
    })
    return project


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, stamp):
    scratch = TemporaryDirectory(prefix="KardsJJ-NewGraph-")
    try:
        tmp = Path(scratch.name)
        project = _prepare(home, tmp)
        result = bridge.quiet_process(
            ["dotnet", "build", str(project), "--artifacts-path", str(tmp), "-p:Scratch="+str(tmp),
             "-c", "Release", "--nologo", "-v:q"], cwd=tmp, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if result.returncode:
            raise RuntimeError((result.stdout+result.stderr).decode("utf8", "replace")[-1600:])
        if signature(home) != stamp:
            raise ValueError("client_action_driver_changed")
        atexit.register(scratch.cleanup)
        return tmp / "bin/VeteranContexts/release/VeteranContexts.dll"
    except BaseException:
        scratch.cleanup()
        raise


def invoke(home, seed, profiles, cases, programs, *, modes):
    bridge._explicit_names(programs, seed)
    stamp = signature(home)
    driver = _build(home, stamp)
    runs = []
    with TemporaryDirectory(prefix="KardsJJ-NewCases-") as tmp:
        (Path(tmp) / "programs.json").write_bytes(canonical(programs))
        for mode in modes:
            payload = canonical(dict(seed=seed, profiles=profiles, programs=sorted(programs), cases=cases, variant=mode))
            process = bridge.quiet_process(
                ["dotnet", str(driver)], cwd=tmp, input=payload, capture_output=True, timeout=120,
                env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                    | {"KLINK_GCS_NOCACHE": "1"})
            if process.returncode:
                raise RuntimeError(process.stderr.decode("utf8", "replace")[:700])
            runs.append(json.loads(process.stdout))
    if signature(home) != stamp:
        raise ValueError("client_action_driver_changed")
    return runs, stamp
