using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;
using System.Runtime.InteropServices;
using System.Security.Cryptography;

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal void WatchResponse(string variant,List<object> writes)
        {
            if (variant=="original") return;
            if (variant is not ("low" or "high")) throw new InvalidDataException("bad variant");
            bool high=variant=="high";
            foreach (string fn in new [] { "ChangeKreditCost","MoveCardToTopOfOwnersDeck","JSON_SetBool",
                                            "selectTargetFromHand" })
            {
                var original=_dispatch[fn];
                _dispatch[fn]=(ctx,recv,args)=>
                {
                    int queued=ctx.Engine.Queued;
                    var answer=original(ctx,recv,args);
                    if (answer!=null) return answer;
                    if (fn=="selectTargetFromHand")
                    {
                        if (args.Length!=2 || args[0] is not int instigator || instigator!=ctx.Self?.CardId
                            || queued!=0 || ctx.Engine.Queued!=1) throw new InvalidDataException("unbound hand queue");
                        writes.Add(new { fn,source=instigator,originalNull=true,before=queued,after=ctx.Engine.Queued,
                                         value=0 });
                        return 0;
                    }
                    if (fn=="JSON_SetBool")
                    {
                        if (args.Length!=4 || AsCardOrId(ctx,args[0]) is not { } target ||
                            args[1] is not string key || args[2] is not bool value ||
                            !target.CustomJson.HasType(key,CardJsonType.Boolean) || JsonGetBool(target,key)!=value)
                            throw new InvalidDataException("unconfirmed counter");
                        writes.Add(new { fn,source=ctx.Self?.CardId,target=target.CardId,typed=true,key,value });
                        return true;
                    }
                    if (args.Length!=(fn=="ChangeKreditCost" ? 6 : 4))
                        throw new InvalidDataException("unknown call");
                    object forced=fn=="ChangeKreditCost" ? high : high ? 1 : 0;
                    writes.Add(new { fn,source=ctx.Self?.CardId,originalNull=true,forced });
                    return forced;
                };
            }
        }
    }
}

static partial class PoolProbe
{
    internal static void BindResponse(KismetProgram program) => entered=program;
}

static partial class Selection
{
    internal static Scene Current=null!;
    static List<object> windows=[], addresses=[], pins=[], patches=[];
    static int steps;
    static readonly List<int> responsePcs=[];
    static List<object> ranges=[], draws=[], identities=[], repliesFromHand=[];
    static bool responding;

    static void Reset(Scene scene)
    {
        Current=scene;
        windows=[]; addresses=[]; pins=[]; patches=[];
        ranges=[]; draws=[]; identities=[]; repliesFromHand=[]; responding=false;
        responsePcs.Clear();
        steps=0;
    }

    static int? Pick(CardInstance selecting,IReadOnlyList<CardInstance> cards)
    {
        int index=Current.Picks.Single();
        int? id=index>=0 && index<cards.Count ? cards[index].CardId : null;
        repliesFromHand.Add(new { source=selecting.CardId,index,id,cards=cards.Select(ChoiceRun.Read).ToArray(),
            same=cards.All(c=>ReferenceEquals(engine.State.ById(c.CardId),c)),before=Status(engine.State) });
        return id;
    }

    static object? HandTrace() => Current.Hand ? new {
        ranges,draws,identities,repliesFromHand,count=responsePcs.Count,engine.LastHandTarget,
        digest=Convert.ToHexString(SHA256.HashData(MemoryMarshal.AsBytes(CollectionsMarshal.AsSpan(responsePcs))))
               .ToLowerInvariant()
    } : null;

    internal static void Implicit(EffectContext ctx,KismetStep step,string slot,CardInstance result,
                                  object? actual,bool handled)
    {
        identities.Add(new { fn=step.Function,pc=step.Index,source=ctx.Self?.CardId,slot,handled,
                             same=ReferenceEquals(ctx.State.ById(result.CardId),result),result=result.CardId,
                             stored=actual as int? });
    }

    internal static void Draw(IReadOnlyList<CardInstance> candidates,IReadOnlyList<CardInstance> actual,
                              bool skip,int index,uint before,long cursor,GameState s)
    {
        if (!Current.Hand) return;
        draws.Add(new { input=candidates.Select(c=>c.Name).ToArray(),actual=actual.Select(c=>c.Name).ToArray(),
                        skip,index,selected=actual[index].Name,before,after=s.Random.Seed,cursor,
                        consumed=s.Random.ConsumedCount });
    }

    internal static void Range(int low,int high,int value,uint before,uint after,long cursor)
    {
        if (Current?.Hand==true && responding) ranges.Add(new { low,high,value,before,after,cursor });
    }

    internal static void Advance(EffectContext ctx,KismetStep step,KismetProgram program)
    {
        ++steps;
        if (responding && Current.Hand)
        {
            if (ctx.Self?.CardId!=31) throw new InvalidDataException("foreign response");
            PoolProbe.BindResponse(program);
            if (step.Index>=0) { responsePcs.Add(step.Index); return; }
        }
        if (collecting) At(step.Index);
        else addresses.Add(new { pos=steps,source=ctx.Self?.CardId,pc=step.Index,fn=step.Function });
    }

    internal static void Pin(EffectContext ctx,KismetStep step,string slot,object? result,object? stored,bool handled)
    {
        if (step.Function is not ("ChangeKreditCost" or "MoveCardToTopOfOwnersDeck" or "JSON_SetBool"
                                  or "selectTargetFromHand")) return;
        pins.Add(new { source=ctx.Self?.CardId,pc=step.Index,fn=step.Function,slot,
                       matched=handled && ReferenceEquals(result,stored),stored });
    }

    internal static IDisposable? Window(EffectContext ctx,string name)
    {
        if (name!="OnHandTargetSelected" || ctx.Self?.CardId!=31) return null;
        responding=true;
        return new Scope(ctx);
    }

    private sealed class Scope(EffectContext ctx):IDisposable
    {
        readonly object before=Status(ctx.State);
        readonly int start=steps;
        public void Dispose()
        {
            responding=false;
            windows.Add(new { before,after=Status(ctx.State),start,end=steps });
        }
    }
}
