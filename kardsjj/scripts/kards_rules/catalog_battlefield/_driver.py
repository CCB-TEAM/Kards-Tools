"""Stage actual static pool, event windows and current numeric creation observations in a temporary copy."""
from pathlib import Path
import sys

from .. import kernel_bridge as bridge
from ..catalog_contexts import _driver as base
from ..experimental.probe import _stage
from ..pool_spawns import _driver as generation
from ..storage import digest


ROOT=Path(__file__).resolve().parent
PATCH=ROOT.parent/"experimental/ProbeExtensions.cs"


def signature(home):
    return digest([generation.signature(home),bridge._sha(PATCH),
                   {p.name:bridge._sha(p) for p in ROOT.iterdir() if p.suffix in (".cs",".py")}])


def _extend(tmp,project):
    generation._extend(tmp,project)
    _stage(PATCH,tmp/PATCH.name,{})
    _stage(ROOT/"Receipts.cs",tmp/"Receipts.cs",{})
    _stage(project,project,{";Generation.cs":";Generation.cs;Receipts.cs;ProbeExtensions.cs"})
    script=tmp/"Generation.cs"
    _stage(script,script,{
        "bool Short, bool Enabled);":
            "bool Short, bool Enabled, string Event, bool Opposite, int Cap, string Mode);",
        "events = 0;":
            "events = 0; opening=null;closing=null;signals=[];tableRows=[];gaps=[];tagWrites=[];checks=[];",
        "state.ActiveSide = owner;":
            "var paid=trial.Event==\"OnPlayedFromHand\";\n"
            "        state.ActiveSide = trial.Opposite ? owner.Opposite() : owner;",
        "var source = state.CreateWithId(sub, owner, 31, owner.HandOf(), 0);":
            "state.SetMaxKredits(owner,trial.Cap);\n"
            "        var source = state.CreateWithId(sub, owner, 31,paid ? owner.HandOf() : owner.HqOf(),paid ? 0 : 1);\n"
            "        if(!paid) source.EnteredPlayOnTurn=0;",
        "trial.Front ? CardLocation.BoardFrontline : friend.HqOf(), trial.Front ? 0 : 1);":
            "trial.Event==\"OnEndOfTurn\" ? friend.DeckOf() : trial.Front ? CardLocation.BoardFrontline : friend.HqOf(),\n"
            "                trial.Event==\"OnEndOfTurn\" || trial.Front ? 0 : 1);",
        "target.EnteredPlayOnTurn = 0;":
            "if(trial.Event!=\"OnEndOfTurn\") target.EnteredPlayOnTurn = 0;",
        "state.SetKredits(owner, source.TotalKreditCost - (trial.Short ? 1 : 0));":
            "if(paid) state.SetKredits(owner, source.TotalKreditCost - (trial.Short ? 1 : 0));\n"
            "        var observed=new List<object>(); var requested=new List<string>();\n"
            "        if(trial.Mode!=\"native\") engine.Api.InstallTrial(\"spawn\",observed,requested);\n"
            "        if(trial.Mode==\"contrast\") engine.Api.ContrastTag();\n"
            "        engine.Api.ProbePlaying=true;",
        "legal = engine.CanPlay(source, out reason, target);":
            "if(paid) legal = engine.CanPlay(source, out reason, target);",
        "if (legal == true && allowed != false) played = engine.PlayCard(source, target);":
            "if (legal == true && allowed != false) played = engine.PlayCard(source, target);\n"
            "            if(trial.Event==\"OnDestroyed\") engine.Destroy(source,target!);\n"
            "            if(trial.Event==\"OnEndOfTurn\") engine.EndTurn(state.ActiveSide);",
        "trial, legal, allowed, played, error, reason, events, db.Count, engine.Waiting, engine.LastPick,":
            "trial, legal, allowed, played, error, reason, events, db.Count, engine.Waiting, engine.LastPick,\n"
            "            signals,tableRows,gaps,tagWrites,checks,observed,requested,opening,closing,\n"
            "            state.StopFurtherActions,active=(int)state.ActiveSide,state.Turn,\n"
            "            state.FrontlineOwner,source.Definition.UsedTriggers,\n"
            "            history=state.ActionLog.Select(a=>new { name=a.ActionType, actor=(int)a.Player,turn=a.TurnNumber,\n"
            "                parts=a.SubActions.Select(s=>s.Name).ToArray() }).ToArray(),",
        "if (!inFrame || step.Function is not":
            "Tag(ctx,step,args,result); Confirm(ctx,step,result);\n"
            "        if (!inFrame || step.Function is not",
        'if (inFrame && step.Function == "SpawnCardOnBattlefield")':
            'if (inFrame && step.Function is "SpawnCardOnBattlefield" or "CustomAbilityAdd")',
        "actual = stored is CardInstance c ? c.CardId : stored as int?":
            "actual = stored is CardInstance c ? (object)c.CardId : stored is bool or int ? stored : null",
    })
    pool=tmp/"PoolProbe.cs"
    _stage(pool,pool,{
        "string ImportId, Profile? Profile);":
            "string ImportId, Profile? Profile, string[]? Observers, string? LabelOne, string? LabelTwo);",
        "Range = e.Profile?.Range":
            "UsedTriggers=e.Observers??[],CustomName1=e.LabelOne??\"None\",CustomName2=e.LabelTwo??\"None\",\n"
            "                Range = e.Profile?.Range",
    })
    api=tmp/"KLink.Bot/Effects/CardApi.cs"
    _stage(api,api,{
        "if (newGiveBlitz)":"ObserveTrialEntry(card);\n        if (newGiveBlitz)",
        "if (!CatalogRun.StartEffect(ctx, program)) return;":
            'if (!CatalogRun.Open(ctx, program,"OnPlayedFromHand")) return;',
        'CatalogRun.Invocation(ctx, "OnPlayedFromHand");\n            Vm.Run(program, ctx);':
            'CatalogRun.Invocation(ctx, "OnPlayedFromHand");\n            Vm.Run(program, ctx);\n'
            '            CatalogRun.Close(ctx,"OnPlayedFromHand");',
        'CatalogRun.Invocation(ctx, programName);':
            'if (!CatalogRun.Open(ctx,program,programName)) return;\n            CatalogRun.Invocation(ctx, programName);',
        "if (localsSeed is null)\n            {\n                Vm.Run(program, ctx);":
            "if (localsSeed is null)\n            {\n                Vm.Run(program, ctx);\n"
            "                CatalogRun.Close(ctx,programName);"
    })
    vm=tmp/"KLink.Bot/Effects/Blueprint/KismetVm.cs"
    _stage(vm,vm,{
        "ChoiceRun.Missing(fn, step.Index);":"ChoiceRun.Missing(fn, step.Index); CatalogRun.Gap(ctx,step);",
        "frame.Set(expr.Args[2], row);":
            "{ frame.Set(expr.Args[2], row); CatalogRun.Row(ctx,rowSlot,row,frame.Get(rowSlot,expr.Args[2].Scope)); }",
    })


def invoke(home,entries,trials,programs):
    return base.invoke(home,entries,trials,programs,extension=sys.modules[__name__])
