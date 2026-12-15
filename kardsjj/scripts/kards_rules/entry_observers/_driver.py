"""Build a temporary copy of the physical-source driver to observe entry methods and prior receipts."""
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
    probe=tmp/"VeteranProbe.cs"
    _stage(probe,probe,{
        "DeckEntity[] Entities);":"DeckEntity[] Entities, int Cap, int Discount);",
        "c.Attack, c.Defense, c.MaxDefense, cost = c.TotalKreditCost":
            "c.IsSuppressed, c.Attack, c.Defense, c.MaxDefense, cost = c.TotalKreditCost",
    })
    vm=tmp/"KLink.Bot/Effects/Blueprint/KismetVm.cs"
    _stage(vm,vm,{'step.Function is "EnumCompareCardLocation" or "EnumCompareFaction"':
                   'step.Function is "EnumCompareSide" or "EnumCompareCardLocation" or "EnumCompareFaction"'})
    turns=tmp/"Turns.cs"
    _stage(turns,turns,{
        "name != current.Event || sample == null":
            '(name != current.Event && !(current.Mode is "joint" or "split" && name=="OnPlayedFromHand")) '
            '|| sample == null',
        "skip=!current.Enabled;":
            'skip=current.Mode=="split" && name=="OnPlayedFromHand" ? current.Enabled : !current.Enabled;',
        "windows.Add(new { start, end=Position, before, after=sample() })":
            "windows.Add(new { name, start, end=Position, before, after=sample() })"
    })
    flow=tmp/"Deck.cs"
    _stage(flow,flow,{
        '"hand"=>side.HandOf()':'"discard"=>CardLocation.Discard, "hand"=>side.HandOf()',
        "state.SetMaxKredits(side,12);":"state.SetMaxKredits(side,side==owner?scene.Cap:12);",
        "var source=state.ById(31)!;":
            "var source=state.ById(31)!;\n        var actor=state.ById(scene.Dealer)!;",
        "api.WatchTurn(receipts);":
            "var dispatch=new List<object>();\n        api.ObserveUpgrade(dispatch.Add);\n"
            "        api.WatchTurn(receipts);",
        "object Snapshot()=>new {":
            "object Snapshot()=>new {\n"
            "            played=state.CardsPlayedThisTurn.Select(v=>v.CardId).ToArray(),",
        'var initial=Snapshot();':'var initial=Snapshot();\n        bool? attached=null;',
        'if (scene.Event=="OnPlayedFromHand")':
            'if(scene.Adjacent>0 && scene.Tag!=null) '
            'attached=api.CustomAbilityAdd(state.ById(source.Owner==owner ? 1:41)!,scene.Tag,scene.Adjacent);\n            '
            'if (scene.Discount!=0) api.ChangeKreditCost(actor,-scene.Discount);\n'
            '            if (scene.Event is "OnEnterPlay" or "OnOtherCardEnterPlay" or "OnOtherCardPlayedFromHand")',
        'legal=engine.CanPlay(source,out reason,target);':
            'legal=engine.CanPlay(actor,out reason,target);',
        'case "OnPlayedFromHand":':
            'case "OnEnterPlay": case "OnOtherCardEnterPlay": case "OnOtherCardPlayedFromHand":',
        'acted=engine.PlayCard(source,target);':'acted=engine.PlayCard(actor,target);',
        'requested,reveals,variables,':'requested,dispatch,attached,reveals,variables,',
        'or "ZActionDiscardCardFromDeck"':
            'or "ZActionDiscardCardFromDeck" or "ZActionSetKreditCost" or "ZActionMakeVeteran" '
            'or "ZActionSuppressUnit" or "ZActionSuppressMultipleUnits" or "ZActionCustomAbilityAdd"'
    })
    return project


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, identity):
    scratch = TemporaryDirectory(prefix="KardsJJ-EntryObservers-")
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
            raise ValueError("entry_driver_changed")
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
    with TemporaryDirectory(prefix="KardsJJ-EntryObserversCases-") as tmp:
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
        raise ValueError("entry_driver_changed")
    return runs, identity
