using System.Security.Cryptography;
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

namespace KLink.Bot.Engine
{
    public sealed partial class MatchEngine
    {
        internal Action<object>? TrialLog;
        internal void LogDraw(Side deckSide, Side handSide, int? selectedId,
            IReadOnlyList<CardInstance> before, CardInstance actual, int handCount, bool full)
        {
            TrialLog?.Invoke(new {
                kind = "draw", deckSide = (int)deckSide, handSide = (int)handSide, selectedId,
                deckBefore = before.Select(c => c.CardId).ToArray(), chosenId = actual.CardId,
                deckAfter = State.Deck(deckSide).Select(c => c.CardId).ToArray(),
                handAfter = State.Hand(handSide).Select(c => c.CardId).ToArray(),
                handCount, full, location = actual.Location.ToString()
            });
        }
    }

    public sealed partial class UeRandomStream
    {
        internal Action<object>? TrialLog;
        static object?[] Items<T>(IList<T> list) => list.Select(value => value switch {
            CardInstance c => (object)new { id = c.CardId, c.Name },
            int or string => value,
            _ => null
        }).ToArray();
    }
}

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        static object Item(CardInstance c) => new
        {
            id = c.CardId, c.Name, owner = (int)c.Owner, location = (int)c.Location,
            slot = c.LocationNumber, priority = CardCustomNames.Has(c, "customName1", "AlwaysSelectedAsRandom")
        };

        void LogPool(IReadOnlyList<CardInstance> input, IReadOnlyList<CardInstance> effective,
                     bool skipPriority, int index, uint before, long cursor)
        {
            if (_engine.TrialLog == null) return;
            var zones = new Dictionary<string, object[]>();
            foreach (var side in new[] { Side.Left, Side.Right })
            {
                zones[side + ".hand"] = State.Hand(side).Select(Item).ToArray();
                zones[side + ".deck"] = State.Deck(side).Select(Item).ToArray();
                zones[side + ".board"] = State.Board(side).Select(Item).ToArray();
                zones[side + ".discard"] = State.Discard(side).Select(Item).ToArray();
            }
            _engine.TrialLog(new {
                kind = "pool", input = input.Select(Item).ToArray(), effective = effective.Select(Item).ToArray(),
                skipPriority, index, chosen = Item(effective[index]), zones,
                seedBefore = before, cursorBefore = cursor, seedAfter = State.Random.Seed,
                cursorAfter = State.Random.ConsumedCount
            });
        }
    }
}

static partial class LegacyProbe
{
    sealed record Settings(string[] Hand, string[] Deck, ulong[] Seeds);
    static Settings settings = null!;
    static string TrialMode = "baseline";
    static object? registry;
    sealed partial class Observation
    {
        public object? Registry => registry;
        public List<Observation>? Samples { get; set; }
        public List<object> RandomTrace { get; } = [];
        public bool RandomTruncated { get; set; }
        public long CursorBefore { get; set; }
        public long CursorAfter { get; set; }
        public uint SeedBefore { get; set; }
        public uint SeedAfter { get; set; }
        public List<object> Evidence { get; } = [];
        public List<string> RequestedSpawns { get; } = [];
    }

    static void ConfigureRandom(string directory, JsonSerializerOptions options)
    {
        // Record the actual registry visible to each executed batch, even if
        // the driver had to bisect a batch following a timeout.
        var cards = File.ReadAllBytes(Path.Combine(directory, "cards.json"));
        var rules = File.ReadAllBytes(Path.Combine(directory, "card-ir.json"));
        using var definitions = JsonDocument.Parse(cards);
        registry = new {
            count = definitions.RootElement.EnumerateObject().Count(),
            cardsSha256 = Convert.ToHexStringLower(SHA256.HashData(cards)),
            rulesSha256 = Convert.ToHexStringLower(SHA256.HashData(rules))
        };
        settings = JsonSerializer.Deserialize<Settings>(File.ReadAllBytes(Path.Combine(directory, "fixture.json")),
            options) ?? throw new InvalidDataException("随机试验未设置局面");
        TrialMode = File.ReadAllText(Path.Combine(directory, "mode.txt"));
    }

    // Keep original IDs for the standard single-card hand and four-card deck.
    static void FillStock(GameState state, Side side, int id)
    {
        for (int i = 0; i < settings.Hand.Length; ++i)
            state.CreateWithId(settings.Hand[i], side, i == 0 ? id + 2 : id + 14 + i, side.HandOf(), i);
        for (int i = 0; i < settings.Deck.Length; ++i)
            state.CreateWithId(settings.Deck[i], side, id + 3 + i, side.DeckOf(), i);
    }

    static void BeginTrial(MatchEngine engine, Observation row)
    {
        engine.Api.InstallTrial(TrialMode, row.Evidence, row.RequestedSpawns);
        var random = engine.State.Random;
        row.CursorBefore = random.ConsumedCount;
        row.SeedBefore = random.Seed;
        engine.TrialLog = random.TrialLog = value =>
        {
            if (row.RandomTrace.Count < TraceLimit) row.RandomTrace.Add(value);
            else row.RandomTruncated = true;
        };
    }

    static void ObserveSeeds(CardDatabase db, KismetLibrary library, Observation group)
    {
        group.Samples = [];
        foreach (var seed in settings.Seeds)
        {
            var sample = new Observation(group.Name, seed) { RestoredReturns = group.RestoredReturns };
            group.Samples.Add(sample);
            try { Inspect(db, library, sample); }
            catch (Exception error) { sample.Stop("error", $"{error.GetType().Name}: {error.Message}"); }
        }
        group.Stop("sampled");
    }
}
