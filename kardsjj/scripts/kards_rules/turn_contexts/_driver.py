"""Stage a disposable scheduler probe on the same pinned source as the damage tests."""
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
from . import bindings


ROOT = Path(__file__).resolve().parent
CHOICE = ROOT.parent/"choices/ChoiceProbe.cs"


def signature(home):
    return digest([base.signature(home), bridge._sha(CHOICE),
                   {p.name: bridge._sha(p) for p in ROOT.iterdir() if p.suffix in (".cs", ".py")}])


def _prepare(home, tmp):
    project = base._prepare(home, tmp)
    _stage(project, project, {";Damage.cs;": ";Damage.cs;Turns.cs;LookupReceipts.cs;QueueEvidence.cs;"})
    source = CHOICE.read_text("utf-8-sig").split("static partial class LegacyProbe", 1)[0]
    (tmp/"QueueEvidence.cs").write_text(source, encoding="utf8")
    _stage(ROOT/"Turns.cs", tmp/"Turns.cs", {})
    probe = tmp/"VeteranProbe.cs"
    _stage(probe, probe, {
        "cases.Add(RunDamage(input, scene))": "cases.Add(RunTurn(input, scene))",
        "int Slots, int Adjacent, int Choice);": "int Slots, int Adjacent, int Choice, int Ending, "
            "string Pack, string Stimulus, int Warmup, int Opposing, string? Tag);",
        "c.CardSeen, c.IsSalvaged, c.ChooseOne,": "c.CardSeen, c.IsSalvaged, c.ChooseOne, c.IsRevealed, c.PinnedTurns, "
            "variables=c.BlueprintVariables.ToDictionary(x=>x.Key,x=>Value(x.Value)),",
    })
    api = tmp/"KLink.Bot/Effects/CardApi.cs"
    trigger = "VeteranProbe.Trigger(ctx, programName);"
    _stage(api, api, {trigger: trigger + "\n            using var turn = VeteranProbe.Window(ctx, programName, out bool skip);\n"
                     "            if (skip) return;"})
    bindings.stage_revealed(tmp)
    dispatch = tmp/"KLink.Bot/Effects/CardApiDispatch.cs"
    reads = {}
    for name, out, direct in (("queried", "outputs", "false"), ("target", "outs", "true")):
        marker = ('{ ["toCard"] = '+name+' },\n                "canIt", "reason", "reasonParam1", '
                  '"reasonParam2", "targetedCard");')
        reads[marker] = marker+f"\n            VeteranProbe.TargetQuery(card,{name},{out},{direct});"
    _stage(dispatch, dispatch, reads)
    vm = tmp/"KLink.Bot/Effects/Blueprint/KismetVm.cs"
    assigned = "frame.Set(step.DestinationVar, value, step.DestinationScope);"
    _stage(vm, vm, {assigned: assigned + "\n                            "
                "VeteranProbe.InstanceReceipt(ctx,step,value,frame.Get(step.DestinationVar,step.DestinationScope));"})
    return project


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, identity):
    scratch = TemporaryDirectory(prefix="KardsJJ-Turn-")
    try:
        tmp = Path(scratch.name)
        project = _prepare(home, tmp)
        p = bridge.quiet_process(["dotnet", "build", str(project), "--artifacts-path", str(tmp),
                                 "-p:Scratch="+str(tmp), "-c", "Release", "--nologo", "-v:q"],
                                 cwd=tmp, capture_output=True, timeout=150,
                                 env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if p.returncode:
            raise RuntimeError((p.stdout+p.stderr).decode("utf8", "replace")[-1900:])
        if signature(home) != identity:
            raise ValueError("turn_probe_changed")
        atexit.register(scratch.cleanup)
        return tmp/"bin/VeteranContexts/release/VeteranContexts.dll"
    except BaseException:
        scratch.cleanup()
        raise


def invoke(home, seed, profiles, scenes, programs, *, modes=("native", "native")):
    bridge._explicit_names(programs, seed)
    identity = signature(home)
    driver = _build(home, identity)
    runs = []
    with TemporaryDirectory(prefix="KardsJJ-TurnCases-") as tmp:
        (Path(tmp)/"programs.json").write_bytes(canonical(programs))
        for mode in modes:
            payload = canonical(dict(seed=seed, profiles=profiles, programs=sorted(programs), cases=scenes, variant=mode))
            process = bridge.quiet_process(
                ["dotnet", str(driver)], cwd=tmp, input=payload, capture_output=True, timeout=100,
                env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                    | {"KLINK_GCS_NOCACHE": "1"})
            if process.returncode:
                raise RuntimeError(process.stderr.decode("utf8", "replace")[:620])
            runs.append(json.loads(process.stdout))
    if signature(home) != identity:
        raise ValueError("turn_probe_changed")
    return runs, identity
