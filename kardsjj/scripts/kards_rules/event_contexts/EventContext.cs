using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        // Only a second, separate control engine can omit the observed body.
        // The real run never uses this flag. Both go through normal dispatch.
        internal bool OmitWindowBody { get; set; }
    }
}

static partial class LegacyProbe
{
    record Plan(string Label, string Scene, bool Opposite, string? Other, bool Left,
                string? Keyword, string? Tag, string? TaggedFixture, int Method,
                string[] Bench, bool Wounded, int Front);
    static Dictionary<string, Plan[]> Tests = new();
    static Plan Current = null!;
    sealed partial class Observation
    {
        public List<Observation>? Samples { get; set; }
        public string? Context { get; set; }
        public bool ControlOnly { get; set; }
        public Observation? Control { get; set; }
        public object[] Fixture { get; set; } = [];
        public uint? SeedAtWindow { get; set; }
        public long? CursorAtWindow { get; set; }
        public string? WindowCards { get; set; }
        public string? SettledCards { get; set; }
    }

    static string CardsDigest(GameState state) => Convert.ToHexString(
        System.Security.Cryptography.SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(
            state.AllCards.OrderBy(c => c.CardId).Select(Read))));

    static void LoadContexts(string directory, JsonSerializerOptions json)
    {
        Tests = JsonSerializer.Deserialize<Dictionary<string, Plan[]>>(
            File.ReadAllText(Path.Combine(directory, "fixture.json")), json)
            ?? throw new InvalidDataException("缺少事件测试局面");
    }

    static void InspectContexts(CardDatabase db, KismetLibrary library, Observation group)
    {
        group.Samples = [];
        foreach (var plan in Tests[group.Name])
        {
            Current = plan;
            SceneName = plan.Scene;
            Observation Run(bool control)
            {
                var row = new Observation(group.Name, group.Seed)
                {
                    RestoredReturns = group.RestoredReturns, Context = plan.Label, ControlOnly = control,
                };
                try { InspectEvent(db, library, row); }
                catch (Exception error) { row.Stop("error", $"{error.GetType().Name}: {error.Message}"); }
                return row;
            }
            Observation result = Run(false);
            if (result.DispatchCount == 1 && result.EntryReached && result.ExtraChange)
                result.Control = Run(true);
            group.Samples.Add(result);
        }
        group.Stop("contexts_recorded");
    }

    static CardInstance PrepareContext(MatchEngine engine, string name, bool order, Observation row)
    {
        var state = engine.State;
        var source = SetUpBoard(state, name, order);
        var extra = new List<CardInstance>();
        if (Current.Bench.Length != 0)
        {
            // Board row capacity includes HQ. Keep a free slot for a unit played
            // from hand and use only ground units on one side of the frontline.
            foreach (var player in new[] { Side.Left, Side.Right })
            {
                int start = player == Side.Left ? 60 : 80;
                int slot = player == Side.Left && source.Location == CardLocation.BoardHqLeft ? 3 : 2;
                int room = 5 - slot - ((Operation == "play" && player == state.ActiveSide
                    || SceneName == "from_hand" && player == Side.Left) ? 1 : 0);
                for (int i = 0; i < Math.Min(2, room); ++i)
                    extra.Add(state.CreateWithId(Current.Bench[i], player, start + i, player.HqOf(), slot + i));
                for (int i = 0; i < Current.Bench.Length; ++i)
                    extra.Add(state.CreateWithId(Current.Bench[i], player, start + 2 + i, player.HandOf(),
                        state.Hand(player).Count));
                if (Current.Front == (int)player)
                {
                    state.FrontlineOwner = player;
                    for (int i = 0; i < 2; ++i)
                        extra.Add(state.CreateWithId(Current.Bench[2 + i], player, start + 10 + i,
                            CardLocation.BoardFrontline, i));
                }
            }
        }
        if (Operation == "play")
        {
            var hand = state.Hand(state.ActiveSide);
            if (Current.Left)
                foreach (var prior in hand) prior.LocationNumber++;
            extra.Add(state.CreateWithId(Current.Other!, state.ActiveSide, 32, state.ActiveSide.HandOf(),
                Current.Left ? 0 : hand.Count));
        }
        foreach (var card in extra)
        {
            if (Current.Tag != null && card.Name == Current.TaggedFixture)
            {
                engine.Api.AddCustomGameplayTag(card, Current.Tag);
                if (!CardApi.HasInstanceGameplayTag(card, Current.Tag))
                    throw new InvalidDataException("测试标签写入后不匹配");
            }
            if (Current.Keyword != null && card.Definition.IsUnit) card.Keywords.Add(Current.Keyword);
            if (card.Location.IsBoard()) card.EnteredPlayOnTurn = state.Turn - 2;
        }
        if (Current.Wounded)
        {
            foreach (var unit in state.AllCards.Where(c => c.Location.IsBoard() && c.Definition.IsUnit && c.Defense > 1))
                unit.Defense--;
            state.SetHqDefense(Side.Left, MatchEngine.InitialHqDefense - 5);
            state.UpdateHQDamagedAmountThisTurn(Side.Left, 5);
        }
        row.Fixture = extra.Select(c => (object)new
        {
            c.CardId, c.Name, c.Definition.Type, c.Definition.Faction, owner = (int)c.Owner,
            location = (int)c.Location, slot = c.LocationNumber, c.Attack, c.Defense, c.TotalKreditCost,
            keywords = c.Keywords.Order(StringComparer.Ordinal).ToArray(),
            tag = c.Name == Current.TaggedFixture ? Current.Tag : null
        }).ToArray();
        if (state.AllCards.Where(c => c.Location.IsBoard() || c.Location is CardLocation.HandLeft
                or CardLocation.HandRight).GroupBy(c => (c.Location, c.LocationNumber)).Any(g => g.Count() > 1))
            throw new InvalidDataException("测试单位槽位重叠");
        return source;
    }
}
