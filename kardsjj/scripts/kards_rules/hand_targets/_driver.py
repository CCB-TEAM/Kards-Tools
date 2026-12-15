"""Build a temporary copy of the physical-source driver with the real deferred reply queue."""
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
    project = source._prepare(home,tmp)
    _stage(project,project,{";Deck.cs;":";Deck.cs;Replies.cs;"})
    _stage(ROOT/"Replies.cs",tmp/"Replies.cs",{})
    probe = tmp/"VeteranProbe.cs"
    _stage(probe,probe,{"DeckEntity[] Entities);":
                       "DeckEntity[] Entities, int[] Picks, bool SelfGate, string Selector);"})
    flow = tmp/"Deck.cs"
    _stage(flow,flow,{
        "api.ObserveCreations(checks);":
            'api.ObserveCreations(checks);\n'
            '        var replies=SetResponses(engine,source,scene,Snapshot);\n'
            '        if (input.Variant is "spawn0" or "spawn1")\n'
            '            api.InstallSelectionOutput(KismetLibrary.Default!.Find(source.Name)!,source,evidence);',
        'if (scene.Event=="OnPlayedFromHand")':
            'if (scene.Event is "OnHandTargetSelected" or "OnPlayedFromHand")',
        'if(target!=null) {':
            'if(target==null && scene.SelfGate) {\n'
            '                    var gate=api.CanPlayFromHandOn(source,null);\n'
            '                    allowed=gate.Can; rejected=gate.Reason;\n'
            '                } else if(target!=null) {',
        'case "OnPlayedFromHand":':
            'case "OnHandTargetSelected":\n                case "OnPlayedFromHand":',
        'exiles,drawChecks,legal,acted':
            'exiles,drawChecks,replies,options,filters,offers,responses,engine.LastHandTarget,\n'
            '            awaiting=engine.ContinuationPending(31),pending=engine.PendingReplies,legal,acted',
        'object Snapshot()=>new {':
            'object Snapshot()=>new {\n            queued=state.TriggerQueue.Select(c=>c.CardId).ToArray(),',
    })
    dispatch = tmp/"KLink.Bot/Effects/CardApiDispatch.cs"
    query = 'var outs = Vm.RunLocalProgramMulti(program, c, null, "cards", "markAsSeen", "keepOrder");'
    test = 'new Dictionary<string, object?> { ["targetedCard"] = candidate }, "isIt", "reason");'
    _stage(dispatch,dispatch,{
        query: query + "\n        VeteranProbe.QueryPool(c,outs);",
        test: test + "\n        VeteranProbe.Filter(selecting,candidate,outputs);",
        'candidates = candidates.Take(3).ToList();':
            'VeteranProbe.Shuffled(selecting,candidates,State,markAsSeen,keepOrder);\n'
            '        candidates = candidates.Take(3).ToList();'
    })
    match = tmp/"KLink.Bot/Engine/MatchEngine.cs"
    _stage(match,match,{
        'if (!resolve()) return;':
            'VeteranProbe.Respond(this,selecting,"begin");\n'
            '            if (!resolve()) { VeteranProbe.Respond(this,selecting,"declined"); return; }',
        'if (consumeAutoPlay) ApplyPendingGotchaPlayReceipts();':
            'if (consumeAutoPlay) ApplyPendingGotchaPlayReceipts();\n'
            '            VeteranProbe.Respond(this,selecting,"end");',
    })
    return project


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, identity):
    scratch = TemporaryDirectory(prefix="KardsJJ-HandTargets-")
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
            raise ValueError("hand_target_driver_changed")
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
    with TemporaryDirectory(prefix="KardsJJ-HandTargetsCases-") as tmp:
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
        raise ValueError("hand_target_driver_changed")
    return runs, identity
