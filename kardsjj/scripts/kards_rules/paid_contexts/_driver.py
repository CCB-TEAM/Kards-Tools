"""Isolated read-only tests of other-card events emitted by KLink's actual hand payment."""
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
    return digest([base.signature(home), bridge._sha(ROOT.parent / "exile_fields.py"),
                   {p.name: bridge._sha(p) for p in ROOT.iterdir() if p.suffix in (".py", ".cs")}])


def _prepare(home, tmp):
    project = base._prepare(home, tmp)
    _stage(project, project, {";Damage.cs;": ";Damage.cs;Payments.cs;"})
    _stage(ROOT / "Payments.cs", tmp / "Payments.cs", {})
    veteran = tmp / "VeteranProbe.cs"
    _stage(veteran, veteran, {
        "cases.Add(RunDamage(input, scene))": "cases.Add(RunPayment(input, scene))",
        "int Slots, int Adjacent, int Choice);": "int Slots, int Adjacent, int Choice, int Actor, int ActorId, "
            "int Left, int Right, int Prior, int Budget, string? Tag, string? Ally, string? Opponent, int Target, "
            "bool Captured, bool MarkEdges, string? Alternate);",
        "string? LabelOne, string? LabelTwo);":
            "string? LabelOne, string? LabelTwo, bool ExileBound, string? ExileNation);",
        "c.CardSeen, c.IsSalvaged, c.ChooseOne,": "c.CardSeen, c.IsSalvaged, c.ChooseOne, c.IsRevealed, c.PinnedTurns, "
            "variables=c.BlueprintVariables.ToDictionary(x=>x.Key,x=>Value(x.Value)),",
    })
    api = tmp / "KLink.Bot/Effects/CardApi.cs"
    token = "VeteranProbe.Trigger(ctx, programName);"
    _stage(api, api, {token: token + "\n            using var payment = VeteranProbe.PaymentWindow(ctx, programName, out bool omit);\n"
                     "            if (omit) return;"})
    return project


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, stamp):
    scratch = TemporaryDirectory(prefix="KardsJJ-Observer-")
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
            raise ValueError("payment_driver_changed")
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
    with TemporaryDirectory(prefix="KardsJJ-Payments-") as tmp:
        (Path(tmp) / "programs.json").write_bytes(canonical(programs))
        for mode in modes:
            payload = canonical(dict(seed=seed, profiles=profiles, programs=sorted(programs), cases=cases, variant=mode))
            process = bridge.quiet_process(
                ["dotnet", str(driver)], cwd=tmp, input=payload, capture_output=True, timeout=105,
                env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                    | {"KLINK_GCS_NOCACHE": "1"})
            if process.returncode:
                raise RuntimeError(process.stderr.decode("utf8", "replace")[:700])
            runs.append(json.loads(process.stdout))
    if signature(home) != stamp:
        raise ValueError("payment_driver_changed")
    return runs, stamp
