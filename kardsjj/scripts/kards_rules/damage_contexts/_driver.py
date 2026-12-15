"""In-process callback controls in a disposable build of the pinned KLink source."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..actions import probe as actions
from ..experimental.probe import _stage
from ..storage import canonical, digest
from ..veteran_contexts import _driver as shared


ROOT = Path(__file__).resolve().parent


def signature(home):
    files = ("display_evidence.py", "veteran_profiles.py", "veteran_trials/evidence.py",
             "conversion_contexts/settlement.py", "catalog_contexts/filters.py", "pool_choices/__init__.py")
    return digest([shared.signature(home), actions.action_info(home)["actions_sha256"],
                   {name: bridge._sha(ROOT.parent / name) for name in files},
                   {p.name: bridge._sha(p) for p in ROOT.iterdir() if p.suffix in (".py", ".cs")}])


def _prepare(home, tmp):
    project = shared._stage(home, tmp)
    _stage(project, project, {";Contexts.cs": ";Contexts.cs;Damage.cs;Observation.cs"})
    _stage(ROOT / "Damage.cs", tmp / "Damage.cs", {})
    observe = actions.SOURCE.read_text("utf-8-sig").split("static partial class LegacyProbe", 1)[0]
    (tmp / "Observation.cs").write_text(observe, encoding="utf8")
    veteran = tmp / "VeteranProbe.cs"
    _stage(veteran, veteran, {
        'cases.Add(RunAction(input, scene))': 'cases.Add(RunDamage(input, scene))',
        'scene.Enabled || p.Id != (scene.Witness ?? scene.Name) + "_vet"': 'true',
        'string[] Observers);': 'string[] Observers, string? LabelOne, string? LabelTwo);',
        'UsedTriggers = p.Observers': 'UsedTriggers=p.Observers, CustomName1=p.LabelOne ?? "None", '
            'CustomName2=p.LabelTwo ?? "None"',
        'string? Witness, bool Enabled);':
            'string? Witness, bool Enabled, string Event, int Amount, int Dealer, int Receiver, '
            'string Dealing, string Receiving, int Slots, int Adjacent, int Choice);',
        'id = c.CardId, c.Name, owner':
            'id = c.CardId, c.Name, c.CardSeen, c.IsSalvaged, c.ChooseOne, '
            'fields=c.CustomJson.ToDictionary(x=>x.Key,x=>x.Value), owner',
        'target = ctx.Trigger?.CardId, name });':
            'target = ctx.Trigger?.CardId, name, args=ctx.EventArgs.Select(Value).ToArray() });',
    })
    callbacks = tmp / "Contexts.cs"
    _stage(callbacks, callbacks, {
        'o is bool or int ? o : (o as CardInstance)?.CardId;': 'VeteranProbe.Value(o);',
        'string? body = events.Concat(locals).SingleOrDefault();':
            'string? body;\n        readingMetadata=true;\n'
            '        try { body=events.Concat(locals).SingleOrDefault(); }\n        finally { readingMetadata=false; }',
    })
    src = tmp / "KLink.Bot/Effects"
    api = src / "CardApi.cs"
    _stage(api, api, {
        "Vm.RunLocalProgramMulti(program, ctx, perCardSeed, outParamNames)":
            "ObserveLocalResult(programName, program, ctx, perCardSeed, outParamNames)",
        "Vm.RunLocalProgramMulti(program, ctx, seed, outParamNames)":
            "ObserveLocalResult(functionName, program, ctx, seed, outParamNames)",
        "Vm.RunLocalProgramMulti(program, ctx, seed, outNames)":
            "ObserveLocalResult(functionName, program, ctx, seed, outNames)",
        "int calculated = damage;": "int damageStart = VeteranProbe.Position;\n        int calculated = damage;",
        "return calculated;": 'VeteranProbe.Phase("modify", dealer, receiver, damage, calculated, '
                              'fromAttack,fromFight,isDefenderDamage,damageStart);\n        return calculated;',
        "int finalDamage = damage;": "int damageStart = VeteranProbe.Position;\n        int finalDamage = damage;",
        "return finalDamage;": 'VeteranProbe.Phase("after", dealer, receiver, damage, finalDamage, '
                               'isCombatDamage,isAttackingDamage,isRedirected,damageStart);\n        return finalDamage;',
        'bool destroyed = amount > 0 && target.Defense <= 0;':
            'bool destroyed = amount > 0 && target.Defense <= 0;\n'
            '        VeteranProbe.Applied(source,target,amount,applied,initialDefense,'
            'isCombatDamage,counterDamage,isRedirected,destroyed);',
    })
    vm = src / "Blueprint/KismetVm.cs"
    assignment = "frame.Set(step.DestinationVar, value, step.DestinationScope);"
    multi = "frame.Set(step.Args[step.OutParams[i]], i < multi.Length ? multi[i] : null);"
    local = '_api.NotifyUnimplemented($"<local-ran:{fn}>");'
    _stage(vm, vm, {
        assignment: assignment + "\n                            "
            "VeteranProbe.Assign(ctx,step,value,frame.Get(step.DestinationVar,step.DestinationScope));",
        multi: multi + "\n                "
            "VeteranProbe.CaptureMulti(ctx,step,i,multi,frame.Get(slot,step.Args[step.OutParams[i]].Scope));",
        local: "VeteranProbe.LocalReceipt(ctx,step,local,localSeed,bag);\n            " + local,
    })
    library = src / "Blueprint/KismetIr.cs"
    lookups = {}
    for method, argument in (("FindLocalProgram", "functionName"), ("FindProgram", "programName")):
        line = f"public KismetProgram? {method}(string cardName, string {argument})\n    {{"
        lookups[line] = line + f"\n        if (VeteranProbe.Skip(cardName,{argument})) return null;"
    _stage(library, library, lookups)
    return project


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, identity):
    scratch = TemporaryDirectory(prefix="KardsJJ-Damage-")
    try:
        tmp = Path(scratch.name)
        project = _prepare(home, tmp)
        result = bridge.quiet_process(
            ["dotnet", "build", str(project), "--artifacts-path", str(tmp), "-p:Scratch=" + str(tmp),
             "-c", "Release", "--nologo", "-v:q"], cwd=tmp, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if result.returncode:
            raise RuntimeError((result.stdout + result.stderr).decode("utf8", "replace")[-2200:])
        if signature(home) != identity:
            raise ValueError("damage_driver_changed")
        atexit.register(scratch.cleanup)
        return tmp / "bin/VeteranContexts/release/VeteranContexts.dll"
    except BaseException:
        scratch.cleanup()
        raise


def invoke(home, seed, profiles, cases, programs, *, modes=("native", "native")):
    bridge._explicit_names(programs, seed)
    identity = signature(home)
    driver = _build(home, identity)
    runs = []
    with TemporaryDirectory(prefix="KardsJJ-DamageCases-") as tmp:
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
        raise ValueError("damage_driver_changed")
    return runs, identity
