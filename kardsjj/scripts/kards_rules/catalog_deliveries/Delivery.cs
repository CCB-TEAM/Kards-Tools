using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

static partial class Selection
{
    static List<object> writes=[], menus=[], completions=[], altered=[];

    static void ResetDelivery()
    {
        writes=[]; menus=[]; completions=[]; altered=[];
    }

    static object Ref(CardInstance c) =>
        new { id=c.CardId, c.Name, bound=ReferenceEquals(c,engine.State.ById(c.CardId)) };

    static object? Value(object? v) => v switch {
        null => null,
        CardInstance c => Ref(c),
        IEnumerable<CardInstance> cards => cards.Select(Ref).ToList(),
        bool or int or string => v,
        _ => throw new InvalidDataException("unverified pin type")
    };

    public static void Record(EffectContext ctx,KismetStep step,string slot,object? receiver,
                              object? result,object? stored,bool handled)
    {
        if (collecting || step.Function=="JSON_SetBool") return;
        writes.Add(new { source=ctx.Self?.CardId, pc=step.Index, fn=step.Function, slot, handled,
                         same=ReferenceEquals(result,stored), value=Value(stored),
                         target=(receiver as CardInstance)?.CardId });
    }

    public static bool Lookup(CardInstance card,string tag,bool native)
    {
        // Instrument only the isolated template test, never a board, hand or completion tag.
        if (!collecting || Current.Label!=tag || !Current.Extra.Contains(card.Name)) return native;
        if (card.CardId!=0 || native) throw new InvalidDataException("invalid extra tag");
        altered.Add(new { card.Name, tag, native });
        return true;
    }

    static object Snapshot(GameState s) => new {
        state=Status(s), auto=s.GetAutoPlayCards(),
        variables=s.ById(31)!.BlueprintVariables.Where(x=>x.Value is bool)
                     .ToDictionary(x=>x.Key,x=>(bool)x.Value!),
        counts=new[]{Side.Left, Side.Right}.Select(x=>engine.Api.CountCardsForHandCapacity(x.HandOf())).ToArray(),
        hq=new[]{Side.Left,Side.Right}.Select(x=>s.Hq(x)!.ReceivedAbilitiesFromCards
            .ToDictionary(k=>k.Key,v=>v.Value.Order().ToArray())).ToArray()
    };

    static void Menu(CardInstance source,IReadOnlyList<CardInstance> cards,CardInstance? picked) =>
        menus.Add(new { source=Ref(source), index=cards.ToList().FindIndex(c=>ReferenceEquals(c,picked)),
                        choices=cards.Select(Ref).ToArray(), before=Snapshot(engine.State) });

    public static void Completion(CardInstance selecting,CardInstance created,string? completion) =>
        completions.Add(new { source=Ref(selecting),created=Ref(created),completion,after=Snapshot(engine.State) });
}
