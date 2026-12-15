using KLink.Bot.Cards;
using KLink.Bot.Engine;
using KLink.Bot.Effects;

namespace KLink.Bot.Engine
{
    public sealed partial class MatchEngine
    {
        internal int PaymentCost(CardInstance card, CardInstance? target) => GetPlayCardCost(card, target);
    }
}

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        // Disable only the callback under test. The actor and all remaining observers still resolve normally.
        internal void PaymentEvidence(Input data, List<object> requests, List<object> exile)
        {
            var profiles = data.Profiles.Where(p=>p.ExileBound).ToDictionary(p=>p.Id);
            foreach (var (fn, original) in _dispatch.ToArray())
            {
                _dispatch[fn] = (ctx, receiver, args) =>
                {
                    int start = VeteranProbe.Position;
                    var inputs = args.Select(VeteranProbe.Value).ToArray();
                    var target = receiver as CardInstance;
                    long cursor = State.Random.ConsumedCount;
                    var result = original(ctx, receiver, args);
                    if (fn == "IsExile")
                    {
                        if (target == null || !profiles.TryGetValue(target.Name, out var profile))
                            throw new InvalidDataException("exile_receiver_unbound");
                        bool mapped = data.Variant != "legacy";
                        var offered = profile.ExileNation != null;
                        exile.Add(new { start, source=ctx.Self?.CardId, actor=target.CardId, target.Name,
                                        host=profile.ExileNation, original=VeteranProbe.Value(result), offered, mapped });
                        if (mapped) result = offered;
                    }
                    requests.Add(new { fn, source=ctx.Self?.CardId, start, end=VeteranProbe.Position,
                        receiver=target?.CardId, inputs, result=VeteranProbe.Value(result), cursor,
                        consumed=State.Random.ConsumedCount-cursor });
                    return result;
                };
            }
        }
    }
}

static partial class VeteranProbe
{
    static Scene? payment;
    static Func<object>? snapshot;
    static List<object> receipts=[], omitted=[];

    internal static IDisposable? PaymentWindow(EffectContext ctx, string name, out bool skip)
    {
        skip=false;
        if (payment == null || ctx.Self?.CardId != 31 || ctx.Self.Name != payment.Name || snapshot == null)
            return null;
        if (payment.Alternate == name)
        {
            omitted.Add(new { name, start=Position, source=ctx.Self.CardId, subject=ctx.Trigger?.CardId });
            skip=true;
            return null;
        }
        if (name != payment.Event) return null;
        skip = !payment.Enabled;
        var before = snapshot();
        int start = Position;
        var subject=ctx.Trigger?.CardId;
        var args=ctx.EventArgs.Select(Value).ToArray();
        return new Close(()=>receipts.Add(new { start, end=Position, subject, args, before, after=snapshot() }));
    }

    static object RunPayment(Input data, Scene scene)
    {
        payment=null; snapshot=null; trace=[]; receipts=[]; omitted=[];
        frames.Clear(); writes.Clear(); misses.Clear(); privateCalls.Clear();
        skipped=null; skips=0; phases.Clear(); applied.Clear(); assigned.Clear();
        var db=CardDatabase.Current(data.Profiles,scene);
        var engine=new MatchEngine(db, [], [], data.Seed);
        var state=engine.State;
        var api=engine.Api;
        var vm=api.Vm;
        var owner=(Side)scene.Owner;
        var other=owner.Opposite();
        var active=scene.Actor==1 ? owner : other;
        state.ActiveSide=active;
        state.Turn=7;
        foreach (var (side,id) in new[] { (owner,1), (other,41) })
        {
            state.SetMaxKredits(side, scene.Slots);
            state.SetKredits(side, side==active ? scene.Budget : scene.Slots);
            state.CreateWithId("fixture_hq",side,id,side.HqOf(),0);
            state.SetHqDefense(side,20);
            for (int i=0;i<3;++i) state.CreateWithId("fixture_infantry",side,id+1+i,side.DeckOf(),i);
        }
        bool front=scene.Zone=="front", hand=scene.Zone=="hand", salvage=scene.Zone=="salvage";
        bool discarded=scene.Zone=="discard";
        if (front) state.FrontlineOwner=owner;
        int ownHand=0, otherHand=0;
        int Slot(Side side) => side==owner ? ownHand++ : otherHand++;
        var source=state.CreateWithId(scene.Name,owner,31,hand ? owner.HandOf() :
              discarded ? CardLocation.Discard : front ? CardLocation.BoardFrontline : owner.HqOf(),
              hand ? Slot(owner) : discarded || front ? 0 : 1,
              isSalvaged:salvage, salvageFaction:salvage ? "Soviet" : null);
        if (!hand) source.EnteredPlayOnTurn=scene.Zone=="current" ? 7 : 6;
        if (scene.Ally!=null)
            state.CreateWithId(scene.Ally, owner,11,owner.HqOf(),hand||discarded||front ? 1 : 2).EnteredPlayOnTurn=6;
        if (scene.Opponent!=null)
            state.CreateWithId(scene.Opponent,other,51,other.HqOf(),1).EnteredPlayOnTurn=6;
        var prior = Enumerable.Range(0,scene.Prior).Select(i=>
            state.CreateWithId("fixture_order",active,60+i,active.HandOf(),Slot(active))).ToArray();
        for (int i=0;i<scene.Left;++i) state.CreateWithId("fixture_infantry",active,70+i,active.HandOf(),Slot(active));
        var actor=state.CreateWithId(scene.Witness!,active,scene.ActorId,active.HandOf(),Slot(active),
            isSalvaged:scene.Captured,salvageFaction:scene.Captured ? "Soviet" : null);
        if (scene.Tag!=null) api.AddCustomGameplayTag(actor, scene.Tag);
        for (int i=0;i<scene.Right;++i) state.CreateWithId("fixture_infantry",active,80+i,active.HandOf(),Slot(active));
        CardInstance? target=scene.Target==0 ? null : state.AllCards.Single(c=>c.CardId==scene.Target);
        var created=new List<object>();
        var moved=new List<object>();
        var evidence=new List<object>();
        var requested=new List<string>();
        var queries=new List<object>();
        var exiles=new List<object>();
        var calls=vm.Trace=[];
        var steps=vm.StepTrace=[];
        if (data.Variant is not ("legacy" or "native")) api.InstallTrial(data.Variant,evidence,requested);
        api.PaymentEvidence(data,queries,exiles);
        state.CardCreated += c=>created.Add(new { pos=Position, card=Unit(api,c), template=Template(c.Definition) });
        state.CardMoved += (card, old, _, _, reason) =>
            moved.Add(new { id=card.CardId, pos=Position, from=(int)old, to=(int)card.Location,
                            slot=card.LocationNumber, reason=reason.ToString() });
        object Read() => new {
            active=(int)state.ActiveSide, front=(int)state.FrontlineOwner, turn=state.Turn,
            credits=state.Kredits(owner), opposing=state.Kredits(other),
            max=state.MaxKredits(owner), opponentMax=state.MaxKredits(other),
            hq=new[] { state.HqDefense(owner),state.HqDefense(other) },
            cursor=state.Random.ConsumedCount, seed=state.Random.Seed,
            units=state.AllCards.OrderBy(c=>c.CardId).Select(c=>Unit(api,c)).ToArray(),
            played=state.CardsPlayedThisTurn.Select(c=>c.CardId).ToArray(),
            restrictions=state.GameplayRestrictions.Count, effects=state.GameplaySideEffects.Count,
            state.IsFinished, winner=(int)state.Winner, state.WinnerReason
        };
        foreach (var card in prior)
            if (!engine.CanPlay(card,out string why) || !engine.PlayCard(card) || engine.Waiting)
                throw new InvalidDataException("prior_play_"+why);
        var before=Read();
        int previous=state.ActionLog.Sum(a=>a.SubActions.Count);
        int setup=Position;
        int charge=engine.PaymentCost(actor,target);
        bool acted=false, allowed=false;
        string reason="", error="";
        try
        {
            payment=scene; snapshot=Read;
            allowed=engine.CanPlay(actor,out reason);
            if (allowed && scene.MarkEdges && data.Variant!="legacy") api.SetHandEdgesWhenPlayed(actor);
            acted=engine.PlayCard(actor,target);
        }
        catch (Exception ex) { error=ex.GetType().Name+": "+ex.Message; }
        finally { payment=null; snapshot=null; }
        return new {
            scene, before, after=Read(), charge, allowed, reason, acted, error, setup, created, moved,
            evidence, requested, queries, exiles, receipts, omitted, privateCalls=privateCalls.ToArray(),
            actor=actor.CardId, template=Template(source.Definition), stimulus=Template(actor.Definition),
            applied=applied.ToArray(), outputFrames=frames.ToArray(), outputs=writes.ToArray(), missing=misses.ToArray(),
            trace=trace.Take(2048).ToArray(), calls=calls.Take(2048).ToArray(),
            truncated=trace.Count>2048 || calls.Count>2048 || steps.Count>4096,
            diagnostics=steps.Where(s=>s.Contains("[!]") || s.Contains("[!!]")).Select(s=>s.Trim()).Take(128).ToArray(),
            db.VariantFallbacks, engine.Waiting, state.StopFurtherActions,
            faults=vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
            vm.UnimplementedCalls, vm.UnsupportedOps, vm.ProgramsExecuted, state_issues=state.UnimplementedCalls,
            actions=state.ActionLog.SelectMany(a=>a.SubActions).Skip(previous).Select(a=>a.Name).ToArray()
        };
    }
}
