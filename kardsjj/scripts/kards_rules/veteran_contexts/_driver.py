"""Stage a read-only copy of the verified veteran driver with real parent-event fixtures."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..experimental import probe
from ..storage import canonical, digest
from ..veteran_trials import _driver as base


ROOT = Path(__file__).resolve().parent
MODES = ("spawn", "spawn", "spawn0", "spawn1", "spawn0")


def signature(home):
    return digest([base.signature(home), bridge._sha(probe.ROOT / "ProbeExtensions.cs"),
                   {p.name: bridge._sha(p) for p in ROOT.iterdir() if p.suffix in (".py", ".cs")}])


def _stage(home, tmp):
    src, dst = home / "KLink.Bot", tmp / "KLink.Bot"
    for source in src.rglob("*.cs"):
        relative = source.relative_to(src)
        if relative.parts[0] in ("obj", "bin"):
            continue
        if not source.resolve().is_relative_to(home):
            raise ValueError("unexpected_engine_source")
        (dst / relative).parent.mkdir(parents=True, exist_ok=True)
        (dst / relative).write_bytes(source.read_bytes())
    probe._source_sha(tmp)
    hooks = {name: dict(values) for name, values in base.HOOKS.items()}
    vm = hooks["Effects/Blueprint/KismetVm.cs"]
    vm["ProgramsExecuted++;"] = "ProgramsExecuted++;\n        using var sampled = VeteranProbe.Enter(ctx,program);"
    vm[base.EMPTY] = base.EMPTY + "\n            VeteranProbe.Miss(ctx, step);"
    vm[base.WRITE] += "\n                VeteranProbe.Echo(ctx, step, result, frame.Get(slot, slotExpr.Scope));"
    hooks["Effects/CardApi.cs"]["if (newGiveBlitz)"] = "ObserveTrialEntry(card);\n        if (newGiveBlitz)"
    for file, replacements in hooks.items():
        probe._stage(dst / file, dst / file, replacements)
    project = tmp / "VeteranContexts.csproj"
    probe._stage(base.PROJECT, project, {
        "<StartupObject>PoolProbe</StartupObject>": "<StartupObject>VeteranProbe</StartupObject>",
        ";PoolProbe.cs": ";VeteranProbe.cs;LegacyProbe.cs;Contexts.cs;ProbeExtensions.cs",
    })
    probe._stage(base.DRIVER, tmp / base.DRIVER.name, {
        "static Dictionary<string, int> RestoreDispatchReturns":
            "internal static Dictionary<string, int> RestoreDispatchReturns",
    })
    probe._stage(base.PROBE, tmp / base.PROBE.name, {
        "static class VeteranProbe": "static partial class VeteranProbe",
        "static object Unit(": "internal static object Unit(",
        "variant = variant.Name, unit = Unit(api, card)":
            "variant = variant.Name, template=Template(variant), unit = Unit(api, card)",
        "Scene[] Cases);": "Scene[] Cases, string Variant);",
        'scene.Mode != "missing" || p.Id != scene.Name + "_vet"':
            'scene.Enabled || p.Id != (scene.Witness ?? scene.Name) + "_vet"',
        "UsedTriggers = scene.Enabled && scene.Witness == p.Id ? p.Observers : []": "UsedTriggers = p.Observers",
        "cases.Add(Observe(input, scene))": "cases.Add(RunAction(input, scene))",
    })
    for source in (ROOT / "Contexts.cs", probe.ROOT / "ProbeExtensions.cs"):
        probe._stage(source, tmp / source.name, {})
    return project


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, identity):
    scratch = TemporaryDirectory(prefix="KardsJJ-VeteranContexts-")
    try:
        tmp = Path(scratch.name)
        project = _stage(home, tmp)
        result = bridge.quiet_process(
            ["dotnet", "build", str(project), "--artifacts-path", str(tmp), "-p:Scratch=" + str(tmp),
             "-c", "Release", "--nologo", "-v:q"], cwd=tmp, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if result.returncode:
            raise RuntimeError((result.stdout + result.stderr).decode("utf8", "replace")[-2300:])
        if signature(home) != identity:
            raise ValueError("veteran_context_driver_changed")
        atexit.register(scratch.cleanup)
        return tmp / "bin/VeteranContexts/release/VeteranContexts.dll"
    except BaseException:
        scratch.cleanup()
        raise


def invoke(home, seed, profiles, cases, programs, *, modes=MODES):
    bridge._explicit_names(programs, seed)
    identity = signature(home)
    driver = _build(home, identity)
    runs = []
    with TemporaryDirectory(prefix="KardsJJ-VeteranContextCases-") as tmp:
        (Path(tmp) / "programs.json").write_bytes(canonical(programs))
        for variant in modes:
            payload = canonical(dict(seed=seed, profiles=profiles, programs=sorted(programs),
                                     cases=cases, variant=variant))
            process = bridge.quiet_process(
                ["dotnet", str(driver)], cwd=tmp, input=payload, capture_output=True, timeout=100,
                env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                    | {"KLINK_GCS_NOCACHE": "1"})
            if process.returncode:
                raise RuntimeError(process.stderr.decode("utf8", "replace")[:600])
            runs.append(json.loads(process.stdout))
    if signature(home) != identity:
        raise ValueError("veteran_context_driver_changed")
    return runs, identity
