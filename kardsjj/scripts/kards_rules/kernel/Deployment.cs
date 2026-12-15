using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Engine;

// The caller supplies a scene, never a pass/fail label or the predicted slot.
// No card-specific overrides or fabricated empty card programs are installed.
static class Deployment
{
    record Scene(string Name, int Owner, int Active, int Kredits, int Occupied, ulong Seed, string Test);
    record Unit(int Id, int Owner, int At, int Slot, int Cost, int Attack, int Defense,
                int Operation, int Armor, string[] Keywords);
    record Board(int Kredits, int Other, int[] Hq, int[] InHand, Unit[] Pieces, Unit Card, int Actions);

    public static void Run(CardDatabase db, JsonSerializerOptions json)
    {
        var cases = JsonSerializer.Deserialize<Scene[]>(Console.OpenStandardInput(), json)!;
        var observations = new List<object>();
        foreach (var scene in cases)
        {
            try { observations.Add(Observe(db, scene)); }
            catch (Exception e) { observations.Add(new { scene.Name, scene.Test, error = e.Message }); }
        }
        JsonSerializer.Serialize(Console.OpenStandardOutput(), observations, json);
    }

    static object Observe(CardDatabase db, Scene scene)
    {
        var engine = new MatchEngine(db, [], [], scene.Seed);
        var state = engine.State;
        var actor = (Side)scene.Owner;
        var other = actor == Side.Left ? Side.Right : Side.Left;
        state.ActiveSide = (Side)scene.Active;
        foreach (var (side, id) in new[] { (Side.Left, 1), (Side.Right, 41) })
        {
            state.SetMaxKredits(side, 12);
            state.SetKredits(side, side == actor ? scene.Kredits : 12);
            state.CreateWithId("card_location_berlin", side, id, side.HqOf(), 0);
            state.SetHqDefense(side, MatchEngine.InitialHqDefense);
        }
        for (int i=1; i<=scene.Occupied; ++i)
            state.CreateWithId("card_unit_30th_regiment", actor, 10+i, actor.HqOf(), i);
        var card = state.CreateWithId(scene.Name, actor, 31, actor.HandOf(), 0);
        if (!card.Definition.IsUnit || CardEffectScripts.TryGet(scene.Name, out _))
            throw new InvalidDataException("static-unit-scope");
        Unit Read(CardInstance u) => new(u.CardId, (int)u.Owner, (int)u.Location, u.LocationNumber,
            u.TotalKreditCost, u.Attack, u.Defense, u.TotalOperationCost,
            u.HeavyArmor, u.Keywords.Order(StringComparer.Ordinal).ToArray());
        Board Snap() => new(state.Kredits(actor), state.Kredits(other),
            [state.HqDefense(actor), state.HqDefense(other)], state.Hand(actor).Select(c => c.CardId).ToArray(),
            state.AllCards.Where(c => c.Location.IsBoard() && !c.IsHq).OrderBy(c => c.CardId)
                .Select(Read).ToArray(), Read(card), state.ActionLog.Count);
        var before = Snap();
        Board? atMove = null;
        int moves = 0, unresolvedAtMove = 0;
        state.CardMoved += (who, _, _, _, _) =>
        {
            if (who != card) return;
            moves++;
            atMove ??= Snap();
            unresolvedAtMove = state.UnimplementedCalls.Count;
        };
        bool canPlay = engine.CanPlay(card, out _);
        bool played = engine.PlayCard(card);
        return new {
            scene.Name, scene.Test, active=(int)state.ActiveSide, owner=(int)card.Owner,
            canPlay, played, before, after=Snap(), atMove, moves, unresolvedAtMove,
            unresolved=state.UnimplementedCalls, pending=state.StopFurtherActions,
            effects=state.ActionLog.SelectMany(x=>x.SubActions).Select(s=>s.Name).ToArray()
        };
    }
}
