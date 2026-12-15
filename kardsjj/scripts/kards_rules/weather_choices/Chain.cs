using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

static partial class Selection
{
    static List<object> windows=[], addresses=[], pins=[], lookups=[], turns=[];
    static int preludes, response;
    static Scene current=null!;

    static void Reset(Scene scene)
    {
        current=scene;
        windows=[]; addresses=[]; pins=[]; lookups=[]; turns=[];
        preludes=0;
        response=0;
    }

    public static bool Prelude(CardInstance card)
    {
        if (card.CardId!=31 || card.Name!=current.Id) throw new InvalidDataException("unbound prelude");
        ++preludes;
        return current.Picks.Length==2;
    }

    public static void NameRead(CardInstance card,string key)
        => lookups.Add(new { id=card.CardId,key });

    public static void Advance(EffectContext ctx,KismetStep step)
    {
        if (collecting) At(step.Index);
        else addresses.Add(new { turn=ctx.State.Turn,source=ctx.Self?.CardId,pc=step.Index });
    }

    static object? Encode(object? value,GameState state) => value switch
    {
        CardInstance c => new { id=c.CardId,name=c.Name,exact=ReferenceEquals(state.ById(c.CardId),c) },
        int or bool or string => value,
        null => null,
        _ => throw new InvalidDataException("unknown value")
    };

    public static void Pin(EffectContext ctx,KismetStep step,string slot,object? result,object? actual,bool handled)
    {
        if (collecting) return;
        pins.Add(new { source=ctx.Self?.CardId,turn=ctx.State.Turn,fn=step.Function,pc=step.Index,slot,handled,
                       same=ReferenceEquals(result,actual),value=Encode(actual,ctx.State) });
    }

    static object Values(CardInstance card,GameState state) =>
        card.BlueprintVariables.Where(x=>x.Value is not System.Collections.IList)
            .ToDictionary(x=>x.Key,x=>Encode(x.Value,state));

    static object Snapshot(GameState s)
    {
        var source=s.ById(31)!;
        return new { state=Status(s),source=Values(source,s),options=Arrays(source),weather=s.HasPlayedWeatherCardThisTurn,
                     entered=s.AllCardsInBattleOrder.ToDictionary(c=>c.CardId,c=>c.EnteredPlayOnTurn),
                     deck=new[]{Side.Left,Side.Right}.Select(side=>s.Deck(side).Select(c=>c.CardId).ToArray()).ToArray(),
                     seen=s.AllCardsInBattleOrder.Where(c=>c.CardSeen).Select(c=>c.CardId).ToArray(),
                     auto=s.GetAutoPlayCards(),stop=s.StopFurtherActions,
                     hq=new[]{s.HqDefense(Side.Left),s.HqDefense(Side.Right)} };
    }

    static void AcrossTurns(GameState state)
    {
        // Freeze snapshots at each real EndTurn / StartTurn boundary, including normal deck draws.
        turns.Add(Snapshot(state));
        for (int i=0; i<4; i++)
        {
            engine.EndTurn(state.ActiveSide);
            turns.Add(Snapshot(state));
        }
    }

    public sealed class Window(EffectContext context,string name,bool mute):IDisposable
    {
        readonly object before=Snapshot(context.State);
        readonly int start=addresses.Count,first=pins.Count;
        public bool Muted => mute;
        public void Dispose()
        {
            var c=context;
            windows.Add(new { name,source=c.Self?.CardId,actor=c.Trigger?.CardId,side=(int)c.Controller,
                              muted=mute,start,end=addresses.Count,first,last=pins.Count,
                              args=c.EventArgs.Select(x=>Encode(x,c.State)).ToArray(),before,after=Snapshot(c.State) });
        }
    }

    public static Window Enter(EffectContext ctx,string name)
    {
        bool muted=false;
        if (ctx.Self?.CardId==31)
        {
            if (name=="OnHandTargetSelected")
            {
                ++response;
                muted=current.Variant=="skip_all" || (current.Variant=="skip_last" && response==current.Picks.Length);
            }
            if (name=="OnStartOfTurn" && ctx.State.Turn==9)
                muted=current.Variant=="skip_turn";
        }
        return new Window(ctx,name,muted);
    }
}
