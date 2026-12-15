using KLink.Bot.Cards;
using KLink.Bot.Engine;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;

namespace KLink.Bot.Engine
{
    public sealed partial class MatchEngine
    {
        internal bool WaitsForHand(int source) => _waitPlayContinuations.ContainsKey(source);
    }
}

static partial class VeteranProbe
{
    static List<object> options=[], filters=[], offers=[], responses=[];
    internal static void Filter(CardInstance selector, CardInstance candidate,
                                IReadOnlyDictionary<string,object?>? result)
    {
        filters.Add(new { source=selector.CardId, target=candidate.CardId, position=Position,
            output=result?.ToDictionary(p=>p.Key,p=>Value(p.Value)) });
    }

    static object[] Items(IEnumerable<CardInstance> cards) => cards.Select(c=>(object)new {
        id=c.CardId,c.Name,owner=(int)c.Owner,zone=(int)c.Location,slot=c.LocationNumber,
        cost=c.TotalKreditCost,c.CardSeen
    }).ToArray();

    internal static void QueryPool(EffectContext ctx, IReadOnlyDictionary<string,object?> values)
    {
        var src=values.GetValueOrDefault("cards") as List<CardInstance>;
        offers.Add(new { source=ctx.Self?.CardId, position=Position,
            valid=src!=null, items=Items(src??[]),
            seen=Value(values.GetValueOrDefault("markAsSeen")),keep=Value(values.GetValueOrDefault("keepOrder")),
            seed=ctx.State.Random.Seed,cursor=ctx.State.Random.ConsumedCount });
    }

    internal static void Shuffled(CardInstance source, List<CardInstance> pool, GameState s,
                                  bool seen, bool keep)
    {
        offers.Add(new { source=source.CardId,position=Position,items=Items(pool),seen,keep,
                         seed=s.Random.Seed,cursor=s.Random.ConsumedCount });
    }

    internal static void Respond(MatchEngine engine,CardInstance card,string phase)
    {
        responses.Add(new { phase,source=card.CardId,position=Position,pending=engine.PendingReplies,
                           deferred=engine.WaitsForHand(card.CardId),
                           awaiting=engine.ContinuationPending(card.CardId),engine.State.StopFurtherActions,
                           handTarget=engine.LastHandTarget?.ChosenCardId });
    }

    static List<object> SetResponses(MatchEngine engine, CardInstance source, Scene scene, Func<object> snapshot)
    {
        filters=[]; offers=[]; responses=[]; options=[];
        var replies=new List<object>();
        CardInstance? Choose(CardInstance card,IReadOnlyList<CardInstance> list,string kind)
        {
            int pick=replies.Count<scene.Picks.Length?scene.Picks[replies.Count]:-1;
            bool valid=card==source && pick>=0 && pick<list.Count;
            var chosen=valid?list[pick]:null;
            bool empty=card==source && list.Count==0 && pick==0 && kind=="hand";
            int? id=empty?0:chosen?.CardId;
            replies.Add(new { source=card.CardId,kind,pick,position=Position,items=Items(list),id,empty,
                        actual=chosen==null||ReferenceEquals(engine.State.ById(chosen.CardId),chosen),
                        deferred=engine.WaitsForHand(card.CardId),
                        pending=engine.PendingReplies,awaiting=engine.ContinuationPending(card.CardId),
                        engine.State.StopFurtherActions,before=snapshot() });
            options.Add(new { source=card.CardId,kind,id,empty });
            return chosen;
        }
        engine.PickHandTargetId=(card,list)=>
        {
            var item=Choose(card,list,"hand");
            return list.Count==0 && scene.Picks.ElementAtOrDefault(replies.Count-1)==0
                   && replies.Count<=scene.Picks.Length && card==source?0:item?.CardId;
        };
        engine.ChooseSpawnCard=(card,list)=>Choose(card,list,"develop");
        return replies;
    }
}
