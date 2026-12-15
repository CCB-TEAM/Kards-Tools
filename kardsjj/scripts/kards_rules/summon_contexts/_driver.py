"""Observe native play, target checks and entity creation in a disposable KLink build."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..deck_contexts import _driver as source
from ..experimental.probe import _stage
from ..storage import canonical, digest


ROOT = Path(__file__).resolve().parent


def signature(home):
    return digest([source.signature(home), bridge._sha(ROOT.parent/"draw_contexts/Draw.cs"),
                   bridge._sha(ROOT.parent/"draw_contexts/declarations.py"), bridge._sha(ROOT.parent/"exile_fields.py"),
                   {p.name: bridge._sha(p) for p in ROOT.iterdir() if p.suffix in (".cs", ".py")}])


def _prepare(home, tmp):
    project = source._prepare(home, tmp)
    shared = (ROOT.parent/"draw_contexts/Draw.cs").read_text("utf8")
    helper = shared[shared.index("        internal void ProbeExile"):shared.index("        internal void ProbeDetails")]
    _stage(project, project, {";Deck.cs;": ";Deck.cs;SpawnChecks.cs;"})
    _stage(ROOT/"SpawnChecks.cs", tmp/"SpawnChecks.cs", {"        // EXILE_METHOD": helper})
    profile = tmp/"VeteranProbe.cs"
    _stage(profile, profile, {
        "string? LabelTwo);": "string? LabelTwo, int? ExileCode, string? ExileFaction);"
    })
    probe = tmp/"Deck.cs"
    _stage(probe, probe, {
        '"deck"=>side.DeckOf()': '"front"=>CardLocation.BoardFrontline, "deck"=>side.DeckOf()',
        'if(c.Zone=="support") obj.EnteredPlayOnTurn=5;':
            'if(c.Zone is "support" or "front") obj.EnteredPlayOnTurn=5;\n'
            '            if(c.Zone=="front") state.FrontlineOwner=side;\n'
            '            if(c.Id==scene.Receiver) obj.Defense-=scene.Amount;',
        'bool acted=false,legal=false;':
            'bool acted=false,legal=false;\n'
            '        CardInstance? target=scene.Receiver==0?null:state.ById(scene.Receiver);\n'
            '        bool? allowed=null;\n        string? rejected=null;',
        'api.WatchTurn(receipts);':
            'var checks=new List<object>(); var exiles=new List<object>();\n'
            '        var definitions=input.Profiles.ToDictionary(x=>x.Id);\n'
            '        if(scene.Tag=="exile") api.ProbeExile(input.Variant!="native",definitions,exiles);\n'
            '        api.WatchTurn(receipts);',
        'api.InstallTrial(input.Variant,evidence,requested);':
            'api.InstallTrial(input.Variant,evidence,requested);\n'
            '        if(input.Variant is "spawn0" or "spawn1") api.ProbeResults();\n'
            '        api.ObserveCreations(checks);',
        'if (scene.Choice>=0)':
            'if (scene.Warmup>0) engine.Destroy(state.ById(scene.Warmup)!,state.ById(42)!);\n'
            '            if (scene.Choice>=0)',
        'legal=engine.CanPlay(source,out reason);':
            '{\n                if(target!=null) {\n'
            '                    var check=api.CanTarget(source,target);\n'
            '                    allowed=check.Can; rejected=check.Reason;\n                }\n'
            '                legal=engine.CanPlay(source,out reason,target);\n            }',
        'current=scene; sample=Snapshot;':
            'current=scene; sample=Snapshot; api.ProbePlaying=true;',
        'acted=engine.PlayCard(source);':
            'if(allowed!=false || !legal) acted=engine.PlayCard(source,target);',
        'finally { current=null; sample=null; }':
            'finally { current=null; sample=null; api.ProbePlaying=false; }',
        'requested,reveals,variables,targetQueries,drawChecks':
            'requested,reveals,variables,targetQueries,allowed,rejected,checks,exiles,drawChecks',
        'or "ZActionPlayOrderCardFromHand"':
            'or "ZActionPlayOrderCardFromHand" or "ZActionSpawnUnit" or "ZActionDiscardCard" '
            'or "ZActionSpawnCard" or "ZActionSpawnCardOnBattlefield" or "ZActionDiscardCardFromDeck"',
    })
    contexts = tmp/"Contexts.cs"
    _stage(contexts, contexts, {
        'slot=step.Args[param].Var, result=Value(result), value=Value(stored)':
            'slot=step.Args[param].Var, result=Value(result), value=Value(stored), '
            'isInteger=stored is int, isObject=stored is CardInstance',
    })
    vm = tmp/"KLink.Bot/Effects/Blueprint/KismetVm.cs"
    implicit = "frame.Set(step.Args[^1], spawned.CardId);"
    _stage(vm, vm, {implicit: implicit + "\n            VeteranProbe.Implicit(ctx, step, spawned, "
                    "frame.Get(implicitOut,step.Args[^1].Scope));",
        'frame.SetOutSlot(step, EvalMath(step.Function, step.Args, frame, ctx));':
            'var summonMath=EvalMath(step.Function, step.Args, frame, ctx);\n'
            '                        frame.SetOutSlot(step,summonMath);\n'
            '                        if(step.Function is "EnumCompareCardLocation" or "EnumCompareFaction" && '
            'summonMath is int answer && step.Args[2].Var is string named)\n'
            '                            VeteranProbe.Echo(ctx,step,answer,frame.Get(named,step.Args[2].Scope));'})
    return project


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, identity):
    scratch = TemporaryDirectory(prefix="KardsJJ-Summon-")
    try:
        tmp = Path(scratch.name)
        project = _prepare(home, tmp)
        p = bridge.quiet_process(["dotnet", "build", str(project), "--artifacts-path", str(tmp),
                                 "-p:Scratch="+str(tmp), "-c", "Release", "--nologo", "-v:q"],
                                 cwd=tmp, capture_output=True, timeout=150,
                                 env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if p.returncode:
            raise RuntimeError((p.stdout+p.stderr).decode("utf8", "replace")[-1700:])
        if signature(home) != identity:
            raise ValueError("summon_driver_changed")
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
    with TemporaryDirectory(prefix="KardsJJ-SummonCases-") as tmp:
        (Path(tmp)/"programs.json").write_bytes(canonical(programs))
        for mode in modes:
            payload = canonical(dict(seed=seed, profiles=profiles, programs=sorted(programs), cases=scenes, variant=mode))
            p = bridge.quiet_process(["dotnet", str(driver)], cwd=tmp, input=payload, capture_output=True,
                timeout=100, env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                              | {"KLINK_GCS_NOCACHE": "1"})
            if p.returncode:
                raise RuntimeError(p.stderr.decode("utf8", "replace")[:620])
            runs.append(json.loads(p.stdout))
    if signature(home) != identity:
        raise ValueError("summon_driver_changed")
    return runs, identity
