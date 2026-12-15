using KLink.Bot.Cards;
using KLink.Bot.Engine;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal void WatchTurn(List<object> receipts)
        {
            foreach (var (fn, invoke) in _dispatch.ToArray())
            {
                _dispatch[fn] = (ctx, receiver, args) =>
                {
                    int start=VeteranProbe.Position;
                    long cursor=State.Random.ConsumedCount;
                    var inputs=args.Select(VeteranProbe.Value).ToArray();
                    var r=invoke(ctx,receiver,args);
                    receipts.Add(new { fn, start, end=VeteranProbe.Position, source=ctx.Self?.CardId,
                        subject=(receiver as CardInstance)?.CardId, inputs, result=VeteranProbe.Value(r),
                        cursor, consumed=State.Random.ConsumedCount-cursor });
                    return r;
                };
            }
        }
    }
}

static partial class VeteranProbe
{
    static Func<object>? sample;
    static Scene? current;
    static List<object> windows=[];
    static List<object> targetQueries=[];
    static List<object> variables=[];
    internal static void TargetQuery(CardInstance card, CardInstance? target,
                                     IReadOnlyDictionary<string,object?>? outputs, bool direct)
    {
        targetQueries.Add(new { source=card.CardId, target=target?.CardId, pos=Position, direct,
            required=card.SelectTargetOnPlayedFromHand,
            outputs=outputs?.ToDictionary(x=>x.Key,x=>Value(x.Value)) });
    }

    internal static void InstanceReceipt(EffectContext context, KismetStep step, object? value, object? stored)
    {
        if(step.DestinationScope!="instance") return;
        variables.Add(new { source=context.Self?.CardId, pos=Position, pc=step.Index,
            slot=step.DestinationVar, result=Value(value), value=Value(stored) });
    }

    // Capture only after the real trigger lookup, registration and recipient filters.
    internal static IDisposable? Window(EffectContext ctx, string name, out bool skip)
    {
        skip=false;
        if (current == null || ctx.Self?.CardId != 31 || ctx.Self.Name != current.Name ||
            name != current.Event || sample == null) return null;
        skip=!current.Enabled;
        var before=sample();
        int start=Position;
        return new Close(()=>windows.Add(new { start, end=Position, before, after=sample() }));
    }

    static object RunTurn(Input data, Scene scene)
    {
        current=null; sample=null; windows=[]; trace=[];
        targetQueries=[]; variables=[];
        var reveals=LookupReceipts.Begin(data.Variant!="legacy",()=>Position);
        frames.Clear(); writes.Clear(); misses.Clear(); privateCalls.Clear();
        skipped=null; skips=0; phases.Clear(); applied.Clear(); assigned.Clear();
        var db=CardDatabase.Current(data.Profiles,scene);
        var engine=new MatchEngine(db, [], [], data.Seed);
        var state=engine.State;
        var api=engine.Api;
        var vm=api.Vm;
        var owner=(Side)scene.Owner;
        var other=owner.Opposite();
        var ending=scene.Ending==1 ? owner : other;
        state.ActiveSide=scene.Warmup%2==0 ? ending : ending.Opposite();
        state.Turn=7;
        bool hand=scene.Zone=="hand" || scene.Stimulus=="play";
        bool order=db.Find(scene.Name)!.IsOrder;
        foreach (var (side,id,slots) in new[] { (owner,1,scene.Slots), (other,41,scene.Opposing) })
        {
            state.SetMaxKredits(side,slots);
            state.SetKredits(side,slots);
            state.CreateWithId("fixture_hq",side,id,side.HqOf(),0);
            state.SetHqDefense(side,20);
            string[] deck=[scene.Pack=="odd" ? "fixture_odd" : "fixture_tank",
                           "fixture_infantry","fixture_fighter","fixture_order"];
            for(int i=0;i<deck.Length;i++)
            {
                var top=state.CreateWithId(deck[i],side,(side==owner ? 61 : 71)+i,side.DeckOf(),i);
                if (side==owner && i==1 && scene.Pack=="navy") api.AddCustomGameplayTag(top,"subtype.navy");
            }
        }
        var zone=hand ? owner.HandOf() : order ? CardLocation.Discard :
                 scene.Zone=="front" ? CardLocation.BoardFrontline : owner.HqOf();
        if (zone==CardLocation.BoardFrontline) state.FrontlineOwner=owner;
        var source=state.CreateWithId(scene.Name,owner,31,zone,zone==owner.HqOf()?1:0);
        if (!hand) source.EnteredPlayOnTurn=7-scene.Amount;
        CardInstance Board(string name, Side side, int id)
        {
            int index=state.AllCards.Count(c=>c.Location==side.HqOf());
            var unit=state.CreateWithId(name,side,id,side.HqOf(),index);
            unit.EnteredPlayOnTurn=5;
            return unit;
        }
        CardInstance Hand(string name, Side side, int id)
            => state.CreateWithId(name,side,id,side.HandOf(),state.AllCards.Count(c=>c.Location==side.HandOf()));
        if (scene.Pack is "enemy" or "mixed" or "full")
            Board("fixture_infantry",other,42);
        if (scene.Pack is "mixed" or "full")
            Board("fixture_tank",owner,32);
        if (scene.Pack=="air")
            Board(scene.Witness!,owner,32);
        if (scene.Pack=="mixed")
        {
            Board("fixture_tank",other,43);
            Board("fixture_tank",owner,33);
        }
        if (scene.Pack=="full")
        {
            foreach(var side in new[] { owner,other })
                while(state.AllCards.Count(c=>c.Location==side.HqOf())<5)
                    Board("fixture_infantry",side,(side==owner ? 32 : 42)+state.AllCards.Count(c=>c.Location==side.HqOf()));
        }
        if (scene.Pack=="stock")
        {
            Hand("fixture_order",owner,51);
            Hand("fixture_tank",owner,52);
            Hand("fixture_order",other,53);
            Hand("fixture_tank",other,54);
        }
        CardInstance? witness=null;
        if (scene.Stimulus is "witness" or "veteran_play")
        {
            witness=Hand(scene.Witness!,state.ActiveSide,22);
            if (scene.Tag != null) api.AddCustomGameplayTag(witness,scene.Tag);
        }
        if (scene.Stimulus is "destroy" or "convert" or "return")
            witness=Board("fixture_infantry",other,22);
        if (scene.Stimulus=="other_veteran")
            witness=Board(scene.Witness!,owner,22);

        var calls=vm.Trace=[];
        var steps=vm.StepTrace=[];
        var receipts=new List<object>();
        var created=new List<object>();
        var moved=new List<object>();
        var evidence=new List<object>();
        var options=new List<object>();
        var requested=new List<string>();
        api.WatchTurn(receipts);
        if(data.Variant is not ("native" or "legacy"))
        {
            api.InstallTrial(data.Variant,evidence,requested);
            if(scene.Choice>=0 && scene.Stimulus!="play_target")
                api.InstallSelectionOutput(KismetLibrary.Default!.Find(scene.Name)!,source,evidence);
        }
        if(scene.Choice>=0 && scene.Stimulus!="play_target") engine.ChooseHandTarget=(sender,handOptions)=>{
            var selected=handOptions[scene.Choice];
            options.Add(new { source=sender.CardId, pos=Position, target=selected.CardId,
                              cards=handOptions.Select(c=>c.CardId).ToArray() });
            return selected;
        };
        state.CardCreated+=card=>created.Add(new { pos=Position,unit=Unit(api,card),template=Template(card.Definition) });
        state.CardMoved+=(card,old,_,_,reason)=>moved.Add(new { pos=Position,id=card.CardId,from=(int)old,
            to=(int)card.Location, slot=card.LocationNumber, reason=reason.ToString() });

        object Snapshot()=>new {
            active=(int)state.ActiveSide, front=(int)state.FrontlineOwner, turn=state.Turn,
            expiring=state.GetBuffsToRemoveEndOfTurn(),
            credits=state.Kredits(owner), opposing=state.Kredits(other),
            max=state.MaxKredits(owner), opponentMax=state.MaxKredits(other),
            hq=new[] { state.HqDefense(owner),state.HqDefense(other) },
            cursor=state.Random.ConsumedCount, seed=state.Random.Seed,
            units=state.AllCards.OrderBy(c=>c.CardId).Select(c=>Unit(api,c)).ToArray(),
            restrictions=state.GameplayRestrictions.Select(r=>new { side=(int)r.Side, type=(int)r.Type,
                r.SourceCardId,r.TurnsRemaining }).ToArray(), effects=state.GameplaySideEffects.Count,
            state.IsFinished,winner=(int)state.Winner,state.WinnerReason
        };
        var initial=Snapshot();
        bool acted=false;
        string? error=null;
        object? before=null;
        int setup=0, actions=0;
        try
        {
            void Play(CardInstance card)
            {
                if(!engine.CanPlay(card,out string reason) || !engine.PlayCard(card))
                    throw new InvalidDataException("fixture_play_"+reason);
            }
            switch(scene.Stimulus)
            {
                case "play": Play(source); break;
                case "play_target":
                    var affected=state.AllCards.Single(c=>c.CardId==32);
                    if (scene.Choice<0 || scene.Choice>=source.Definition.ChooseOneOptionCount ||
                        !source.Definition.ChooseOneSelectTargets[scene.Choice])
                        throw new InvalidDataException("unbound_choice");
                    source.ChooseOne=scene.Choice;
                    var valid=api.CanTarget(source,affected);
                    if (!valid.Can)
                        throw new InvalidDataException("fixture_target_denied_"+valid.Reason);
                    if (!engine.CanPlay(source,out string reason,affected) || !engine.PlayCard(source,affected))
                        throw new InvalidDataException("fixture_target_"+reason);
                    break;
                case "witness": Play(witness!); break;
                case "veteran_play": api.MakeVeteran(source); Play(witness!); break;
                case "return":
                    api.InvokeByName("MoveUnitFromBoardToOwnersHand",null,[witness!,source.CardId],
                        new EffectContext { Engine=engine,State=state,Self=source,Controller=owner },out bool movedHand);
                    if (!movedHand || witness!.Location!=other.HandOf()) throw new InvalidDataException("failed_return");
                    break;
                case "veteran": api.MakeVeteran(source); break;
                case "other_veteran": api.MakeVeteran(witness!); break;
                case "destroy": engine.Destroy(witness!,source); break;
                case "extra": api.GainKreditSlot(owner,1,source); break;
                case "lose": api.GainKreditSlot(owner,-1,source); break;
                case "attack":
                    if(!engine.Attack(source,state.Hq(other),out var why))
                        throw new InvalidDataException("fixture_attack_"+why);
                    break;
                case "convert":
                    var converted=api.InvokeByName("ConvertCard",null,
                        [new[] { witness!.CardId }, source.CardId, "fixture_tank", 0, false, null],
                        new EffectContext { Engine=engine,State=state,Self=source,Controller=owner },out bool handled);
                    if (!handled || converted==null) throw new InvalidDataException("fixture_conversion");
                    break;
                case "reveal": api.RevealCard(source,source.CardId); break;
                case "ordinary": break;
                default: throw new InvalidDataException("unknown_setup");
            }
            for(int i=0;i<scene.Warmup;i++) engine.EndTurn(state.ActiveSide);
            if (state.ActiveSide!=ending || engine.Waiting || state.StopFurtherActions || state.IsFinished)
                throw new InvalidDataException("unsafe_start");
            setup=Position;
            actions=state.ActionLog.Count;
            before=Snapshot();
            current=scene;
            sample=Snapshot;
            engine.EndTurn(ending);
            acted=true;
        }
        catch(Exception ex) { error=ex.GetType().Name+": "+ex.Message; }
        finally { current=null; sample=null; }
        return new {
            scene,initial,before,after=Snapshot(),windows,setup,actions,created,moved,receipts,evidence,requested,reveals,variables,targetQueries,
            acted,error,options,template=Template(source.Definition),trace=trace.Take(2048).ToArray(),
            applied=applied.ToArray(),phases=phases.ToArray(), privateCalls=privateCalls.ToArray(),
            outputFrames=frames.ToArray(),outputs=writes.ToArray(),missing=misses.ToArray(),calls=calls.Take(2048).ToArray(),
            truncated=trace.Count>2048 || calls.Count>2048 || steps.Count>4096,
            diagnostics=steps.Where(s=>s.Contains("[!]")||s.Contains("[!!]")).Select(s=>s.Trim()).Take(128).ToArray(),
            db.VariantFallbacks,engine.Waiting,state.StopFurtherActions,
            faults=vm.FaultedPrograms+vm.UnresolvedJumps+vm.StepLimitHits+vm.UnsupportedInstructions,
            vm.UnimplementedCalls,vm.UnsupportedOps,vm.ProgramsExecuted,state_issues=state.UnimplementedCalls,
            history=state.ActionLog.Select(a=>new { name=a.ActionType,actor=(int)a.Player,turn=a.TurnNumber,
                parts=a.SubActions.Select(s=>s.Name).ToArray() }).ToArray()
        };
    }
}
