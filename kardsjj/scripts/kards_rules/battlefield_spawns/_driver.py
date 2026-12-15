"""Build a temporary copy of the physical-source driver with field creation receipts and real intervening turns."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..summon_contexts import _driver as source
from ..experimental.probe import _stage
from ..storage import canonical, digest


ROOT = Path(__file__).resolve().parent


def signature(home):
    return digest([source.signature(home),
                   {p.name: bridge._sha(p) for p in ROOT.iterdir() if p.suffix in (".cs",".py")}])



def _prepare(home,tmp):
    project=source._prepare(home,tmp)
    vm=tmp/"KLink.Bot/Effects/Blueprint/KismetVm.cs"
    _stage(vm,vm,{'step.Function is "EnumCompareCardLocation" or "EnumCompareFaction"':
                  'step.Function is "EnumCompareSide" or "EnumCompareCardLocation" or "EnumCompareFaction"'})
    trial=tmp/"ProbeExtensions.cs"
    _stage(trial,trial,{
        '("GiveShock", 3, true)': '("SetCardsSeenByCipher", 4, true), ("GiveShock", 3, true)',
        'if (spawnTrial) mode = "both";': '''
        if (spawnTrial) {
            mode = "both";
            var oldCountdown = _dispatch["SetCountdown"];
            _dispatch["SetCountdown"] = (ctx,recv,args) => {
                var prior=oldCountdown(ctx,recv,args);
                if (!ProbePlaying || prior is not true || args.Length!=3 || args[0] is not int id ||
                    args[1] is not int turns || args[2]!=null || ctx.State.ById(id) is not {} target ||
                    !target.CustomJson.HasType("countdown_timer",CardJsonType.Number) ||
                    JsonGetInt(target,"countdown_timer")!=turns) {
                    NotifyUnimplemented("SetCountdown<unconfirmed>");
                    return prior;
                }
                _trial.Add(new { fn="SetCountdown", source=ctx.Self?.CardId, id, turns, prior,
                                 readback=JsonGetInt(target,"countdown_timer"), value=positive });
                return positive;
            };
        }'''})
    flow=tmp/"Deck.cs"
    _stage(flow,flow,{
        'if (scene.Event=="OnPlayedFromHand")':
            'if (scene.Event=="OnPlayedFromHand" || scene.Mode=="delayed")',
        'var initial=Snapshot();':
            'var initial=Snapshot(); var checkpoints=new List<object>();',
        'switch(scene.Event)':
            'switch(scene.Mode=="delayed" ? "OnPlayedFromHand" : scene.Event)',
        'if(allowed!=false || !legal) acted=engine.PlayCard(source,target);':
            'if(allowed!=false || !legal) acted=engine.PlayCard(source,target);\n'
            '                    if(acted && scene.Mode=="delayed") {\n'
            '                        checkpoints.Add(Snapshot());\n'
            '                        engine.EndTurn(owner);\n'
            '                        checkpoints.Add(Snapshot());\n'
            '                        engine.EndTurn(other);\n'
            '                    }',
        'case "OnDestroyed":':
            'case "OnFullyRepaired": api.HealCard(source,scene.Dealer); acted=true; break;\n'
            '                case "OnAfterLeaveBoard":\n'
            '                    if(scene.Mode=="destroy") { engine.Destroy(source,state.ById(42)!); acted=true; break; }\n'
            '                    api.InvokeByName("MoveUnitFromBoardToOwnersHand",null,[source,42],\n'
            '                        new EffectContext{Engine=engine,State=state,Self=state.ById(42)!,Controller=other},out bool movedHand);\n'
            '                    acted=movedHand; break;\n'
            '                case "OnOtherCardConverted":\n'
            '                    var converted=api.InvokeByName("ConvertCard",null,[new[] {22},42,scene.Witness!,0,false,null],\n'
            '                        new EffectContext{Engine=engine,State=state,Self=state.ById(42)!,Controller=state.ById(42)!.Owner}, out bool handled);\n'
            '                    acted=handled && converted!=null; break;\n'
            '                case "OnDestroyed":',
        'scene,initial,before,after=Snapshot(),':
            'scene,initial,checkpoints,before,after=Snapshot(),',
        'or "ZActionPlayOrderCardFromHand"':
            'or "ZActionPlayOrderCardFromHand" or "ZActionRemoveCardFromBoard" or "ZActionConvertCard"'
    })
    return project


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, identity):
    scratch = TemporaryDirectory(prefix="KardsJJ-Battlefield-")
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
            raise ValueError("battlefield_driver_changed")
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
    with TemporaryDirectory(prefix="KardsJJ-BattlefieldCases-") as tmp:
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
        raise ValueError("battlefield_driver_changed")
    return runs, identity
