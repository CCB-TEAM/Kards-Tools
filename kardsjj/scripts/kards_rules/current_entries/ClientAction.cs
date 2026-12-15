using KLink.Bot.Engine;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        // Observe actual resolved values after temporary-variable and receiver lookup.
        internal void ObserveCurrentCalls(List<object> ledger, bool useInstanceId)
        {
            foreach (string fn in new[] { "SpawnCardOnBattlefield", "SpawnCardInHandBySide", "DamageCard",
                "DrawCardsFromDeckBySide", "MoveUnitFromBoardToOwnersHand", "selectCardToDraw",
                "GetOppositeSide", "GetLocationCardBySide", "WhichChooseOne" })
            {
                if (!_dispatch.TryGetValue(fn,out var native)) continue;
                _dispatch[fn]=(ctx,receiver,args)=>{
                    int start=VeteranProbe.Position;
                    var values=args.Select(VeteranProbe.Value).ToArray();
                    var types=args.Select(a=>a?.GetType().Name).ToArray();
                    var result=native(ctx,receiver,args);
                    ledger.Add(new {start,end=VeteranProbe.Position,fn,values,types,
                        source=ctx.Self?.CardId,result=VeteranProbe.Value(result)});
                    if(useInstanceId && fn=="SpawnCardInHandBySide" && result is CardInstance target
                        && ReferenceEquals(ctx.State.ById(target.CardId),target)) return target.CardId;
                    return result;
                };
            }
        }
    }
}

static partial class VeteranProbe
{
    static object RunClientAction(Input input, Scene scene)
    {
        trace=[];frames.Clear();writes.Clear();misses.Clear();privateCalls.Clear();
        phases.Clear();applied.Clear();assigned.Clear();skipped=null;skips=0;
        var db=CardDatabase.Current(input.Profiles,scene);
        var engine=new MatchEngine(db,[],[],input.Seed);
        var api=engine.Api;
        var vm=api.Vm;
        var state=engine.State;
        var owner=(Side)scene.Owner;
        var other=owner.Opposite();
        bool move=scene.Event=="OnMoveToFrontline";
        state.Turn=7;
        state.ActiveSide=owner;
        foreach (var (side,id,count) in new[] { (owner,1,scene.Slots),(other,41,scene.Opposing) })
        {
            state.SetMaxKredits(side,12);
            state.SetKredits(side,side==owner ? scene.Balance : 10);
            int hq=Math.Min(scene.HqIndex,count);
            for (int i=0;i<=count;i++)
                state.CreateWithId(i==hq ? "fixture_hq" : "fixture_infantry",
                    side,i==hq ? id : id+1+i,side.HqOf(),i);
            state.SetHqDefense(side,20);
            for (int i=0;i<4;i++)
                state.CreateWithId(i%2==0 ? "fixture_fighter" : "fixture_tank",side,id+10+i,side.DeckOf(),i);
        }
        for(int i=0;i<scene.Hand;i++) state.CreateWithId("fixture_order",owner,60+i,owner.HandOf(),i);
        for(int i=0;i<scene.Front;i++)
        {
            state.CreateWithId("fixture_infantry",owner,70+i,CardLocation.BoardFrontline,i);
            state.FrontlineOwner=owner;
        }
        var source=state.CreateWithId(scene.Name,owner,31,move ? owner.HqOf() : owner.HandOf(),
            move ? 1+scene.Slots : scene.Hand);
        if(move) source.EnteredPlayOnTurn=5;
        if(source.Definition.ChooseOneOptionCount>0) source.ChooseOne=scene.Choice;
        // The action below is the only interval during which effects are counted.
        var ledger=new List<object>();
        var choices=new List<object>();
        var created=new List<object>();
        var moved=new List<object>();
        var evidence=new List<object>();
        var requests=new List<string>();
        if(input.Variant!="native") api.InstallTrial(input.Variant,evidence,requests);
        api.ObserveCurrentCalls(ledger,input.Variant=="both");
        var calls=vm.Trace=[];
        var steps=vm.StepTrace=[];
        state.CardCreated+=c=>created.Add(new {pos=Position,unit=Unit(api,c)});
        state.CardMoved+=(c,old,next,changed,reason)=>moved.Add(new {pos=Position,id=c.CardId,
            from=(int)old,to=(int)next,changed,slot=c.LocationNumber,reason=reason.ToString()});
        engine.ChooseSpawnCard=(card,options)=>{
            var picked=options.ElementAtOrDefault(scene.Pick);
            choices.Add(new {id=card.CardId,items=options.Select(c=>new {c.Name,c.CardId,c.TotalKreditCost}).ToArray(),
                picked=picked?.Name, index=scene.Pick});
            return picked;
        };
        object Snapshot()=>new {
            active=(int)state.ActiveSide,turn=state.Turn,front=(int)state.FrontlineOwner,
            credits=state.Kredits(owner),opposing=state.Kredits(other),
            hq=new[] {state.HqDefense(owner),state.HqDefense(other)},
            cards=state.AllCards.OrderBy(c=>c.CardId).Select(c=>Unit(api,c)).ToArray()
        };
        var before=Snapshot();
        bool? legal=null;
        bool acted=false;
        string reason="";
        string? error=null;
        try
        {
            api.ProbePlaying=true;
            if(!scene.Enabled) skipped=scene;
            if(move) acted=engine.MoveUnit(source,scene.Front,out reason);
            else {
                legal=engine.CanPlay(source,out reason);
                acted=engine.PlayCard(source);
            }
        }
        catch(Exception ex){error=ex.GetType().Name;}
        finally{skipped=null;api.ProbePlaying=false;}
        return new {
            scene,before,after=Snapshot(),acted,legal,reason,error,skips,created,moved,choices,evidence,requests,ledger,
            outputFrames=frames.ToArray(),outputs=writes.ToArray(),missing=misses.ToArray(),applied=applied.ToArray(),
            trace=trace.Take(2048).ToArray(),calls=calls.Take(2048).ToArray(),
            truncated=trace.Count>2048||calls.Count>2048||steps.Count>4096,
            diagnostics=steps.Where(s=>s.Contains("[!]")||s.Contains("[!!]")).Select(s=>s.Trim()).Take(128).ToArray(),
            db.VariantFallbacks,engine.Waiting,state.StopFurtherActions,
            faults=vm.FaultedPrograms+vm.UnresolvedJumps+vm.StepLimitHits+vm.UnsupportedInstructions,
            vm.UnimplementedCalls,vm.UnsupportedOps,vm.ProgramsExecuted,state_issues=state.UnimplementedCalls,
            actions=state.ActionLog.Select(a=>new {name=a.ActionType,actor=(int)a.Player,turn=a.TurnNumber,
                parts=a.SubActions.Select(s=>s.Name).ToArray()}).ToArray()
        };
    }
}
