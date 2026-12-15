using KLink.Bot.Cards;
using KLink.Bot.Engine;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;

internal record DeckEntity(int Id, string Name, int Player, string Zone, int Slot);

static partial class VeteranProbe
{
    static List<object> drawChecks=[];
    internal static IDisposable ObserveDraw(GameState state, Side side, bool auto, int cause,
                                            bool seen, bool opposite, int? id)
    {
        int start=Position;
        var card=id.HasValue ? state.ById(id.Value) : state.Deck(side).FirstOrDefault();
        object Read()=>new {
            deck=state.Deck(side).Select(x=>x.CardId).ToArray(),
            hand=state.Cards(side,side.HandOf()).Select(x=>x.CardId).ToArray(),
            location=(int?)card?.Location, slot=card?.LocationNumber, visible=card?.CardSeen
        };
        var before=Read();
        return new Close(()=>drawChecks.Add(new {
            start, end=Position, side=(int)side, requested=id, actual=card?.CardId, cause, auto, seen,
            opposite, before, after=Read(), same=card!=null && ReferenceEquals(card,state.ById(card.CardId))
        }));
    }

    static object RunDeck(Input input, Scene scene)
    {
        current=null; sample=null; windows=[]; trace=[]; drawChecks=[];
        targetQueries=[]; variables=[];
        var reveals=LookupReceipts.Begin(false,()=>Position);
        frames.Clear(); writes.Clear(); misses.Clear(); privateCalls.Clear();
        skipped=null; skips=0; phases.Clear(); applied.Clear(); assigned.Clear();
        var db=CardDatabase.Current(input.Profiles,scene);
        var engine=new MatchEngine(db, [], [], input.Seed);
        var state=engine.State;
        var api=engine.Api;
        var vm=api.Vm;
        var owner=(Side)scene.Owner;
        var other=owner.Opposite();
        state.Turn=7;
        state.ActiveSide=scene.Ending==2 ? other : owner;
        foreach (var (side,id) in new[] { (owner,1),(other,41) })
        {
            state.SetMaxKredits(side,12);
            state.SetKredits(side,side==owner ? scene.Slots : 10);
            state.CreateWithId("fixture_hq",side,id,side.HqOf(),0);
            state.SetHqDefense(side,20);
        }
        foreach (var c in scene.Entities)
        {
            Side side=c.Player==1 ? owner : other;
            CardLocation location=c.Zone switch {
                "deck"=>side.DeckOf(), "hand"=>side.HandOf(), "support"=>side.HqOf(),
                _=>throw new InvalidDataException("unknown_deck_zone")
            };
            var obj=state.CreateWithId(c.Name,side,c.Id,location,c.Slot);
            if(c.Zone=="support") obj.EnteredPlayOnTurn=5;
        }
        var source=state.ById(31)!;
        var calls=vm.Trace=[];
        var steps=vm.StepTrace=[];
        var receipts=new List<object>();
        var created=new List<object>();
        var moved=new List<object>();
        var evidence=new List<object>();
        var requested=new List<string>();
        api.WatchTurn(receipts);
        if(input.Variant!="native")
            api.InstallTrial(input.Variant,evidence,requested);
        state.CardCreated+=card=>created.Add(new { pos=Position,unit=Unit(api,card),template=Template(card.Definition) });
        state.CardMoved+=(card,old,_,_,reason)=>moved.Add(new { pos=Position,id=card.CardId,from=(int)old,
            to=(int)card.Location, slot=card.LocationNumber, reason=reason.ToString() });
        object Snapshot()=>new {
            active=(int)state.ActiveSide, front=(int)state.FrontlineOwner, turn=state.Turn,
            credits=state.Kredits(owner), opposing=state.Kredits(other),
            max=state.MaxKredits(owner), opponentMax=state.MaxKredits(other),
            hq=new[] { state.HqDefense(owner), state.HqDefense(other) },
            cursor=state.Random.ConsumedCount, seed=state.Random.Seed,
            units=state.AllCards.OrderBy(c=>c.CardId).Select(c=>Unit(api,c)).ToArray(),
            battle=state.AllCardsInBattleOrder.Select(c=>c.CardId).ToArray(),
            deck=state.Deck(owner).Select(c=>c.CardId).ToArray(),
            enemyDeck=state.Deck(other).Select(c=>c.CardId).ToArray(),
            effects=state.GameplaySideEffects.Count, state.IsFinished,winner=(int)state.Winner,state.WinnerReason
        };
        var templates=state.AllCards.Where(c=>!c.IsHq).Select(c=>c.Definition).Distinct()
            .OrderBy(c=>c.Name,StringComparer.Ordinal).Select(Template).ToArray();
        var initial=Snapshot();
        bool acted=false,legal=false;
        string? error=null,reason=null;
        object? before=null;
        int setup=0, actions=0;
        try
        {
            if (source.Name!=scene.Name || CardEffectScripts.TryGet(scene.Name,out _))
                throw new InvalidDataException("unbound_source");
            if (scene.Choice>=0)
            {
                if(scene.Choice>=source.Definition.ChooseOneOptionCount ||
                   source.Definition.ChooseOneSelectTargets[scene.Choice])
                    throw new InvalidDataException("target_required");
                source.ChooseOne=scene.Choice;
                if (!api.CanPlayFromHandOn(source,null).Can) throw new InvalidDataException("choice_denied");
            }
            if (scene.Event=="OnPlayedFromHand")
                legal=engine.CanPlay(source,out reason);
            else legal=true;
            before=Snapshot();
            setup=Position;
            actions=state.ActionLog.Count;
            current=scene; sample=Snapshot;
            switch(scene.Event)
            {
                case "OnPlayedFromHand": acted=engine.PlayCard(source); break;
                case "OnDestroyed": engine.Destroy(source,state.ById(42)!); acted=true; break;
                case "OnOtherCardBecomingVeteran": api.MakeVeteran(state.ById(22)!); acted=true; break;
                case "OnOtherCardDiscarded":
                    api.DiscardCard(state.ById(22)!,state.ById(42)!); acted=true; break;
                case "OnEndOfTurn": engine.EndTurn(state.ActiveSide); acted=true; break;
                default: throw new InvalidDataException("unknown_event");
            }
        }
        catch(Exception ex) { error=ex.GetType().Name+": "+ex.Message; }
        finally { current=null; sample=null; }
        return new {
            scene,initial,before,after=Snapshot(),templates,windows,setup,actions,created,moved,receipts,evidence,
            requested,reveals,variables,targetQueries,drawChecks,legal,acted,reason,error,limit=GameState.HandCapacity,
            trace=trace.Take(4096).ToArray(),applied=applied.ToArray(),privateCalls=privateCalls.ToArray(),
            outputFrames=frames.ToArray(),outputs=writes.ToArray(),missing=misses.ToArray(),calls=calls.Take(4096).ToArray(),
            truncated=trace.Count>4096 || calls.Count>4096 || steps.Count>8192,
            diagnostics=steps.Where(s=>s.Contains("[!]")||s.Contains("[!!]")).Select(s=>s.Trim()).Take(128).ToArray(),
            db.VariantFallbacks,engine.Waiting,state.StopFurtherActions,
            faults=vm.FaultedPrograms+vm.UnresolvedJumps+vm.StepLimitHits+vm.UnsupportedInstructions,
            vm.UnimplementedCalls,vm.UnsupportedOps,vm.ProgramsExecuted,state_issues=state.UnimplementedCalls,
            history=state.ActionLog.Select(a=>new { name=a.ActionType,actor=(int)a.Player,turn=a.TurnNumber,
                parts=a.SubActions.Select(s=>s.Name).ToArray() }).ToArray(),
            movements=state.ActionLog.SelectMany(a=>a.SubActions)
                .Where(s=>s.Name is "ZActionDrawCardFromDeck" or "ZActionSpawnCardInHand" or "ZActionPlayCardFromHand"
                          or "ZActionPlayOrderCardFromHand").Select(s=>new {s.Name,s.Values}).ToArray()
        };
    }
}
