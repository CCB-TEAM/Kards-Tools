// Observe a real MatchEngine.PlayCard and its deferred selection on a fresh board.
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

record Profile(int Range, int HeavyArmor, int Cipher, int TargetTax, int EffectType,
               string[] Keywords, bool Wait, bool Select, bool[] Targets, Dictionary<string, int[]> Innate);
record Attempt(string Id, int Index);
record Input(Entry[] Entries, ulong Seed, Attempt[] Trials);

namespace KLink.Bot.Cards
{
    public sealed partial class CardDatabase
    {
        internal void PlaceHeadquarters(GameState state)
        {
            // This temporary definition is unreachable by every catalog query.
            const string marker = "fixture_hq";
            _byName.Add(marker, new CardDefinition { Name = marker, Type = "location", Defense = 20 });
            try
            {
                foreach (var (side, id) in new[] { (Side.Left, 1), (Side.Right, 41) })
                {
                    state.CreateWithId(marker, side, id, side.HqOf(), 0);
                    state.SetHqDefense(side, MatchEngine.InitialHqDefense);
                    state.SetMaxKredits(side, 12);
                }
            }
            finally { _byName.Remove(marker); }
        }
    }
}

namespace KLink.Bot.Engine
{
    public sealed partial class MatchEngine
    {
        internal int Queued => _pendingSelections?.Count ?? 0;
        internal bool Waiting => Queued > 0 || _waitPlayContinuations.Count > 0 || State.StopFurtherActions;
    }
}

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal void ObserveFollowups(List<object> calls)
        {
            static object? Arg(object? item) => item switch
            {
                CardInstance card => card.CardId, Side side => (int)side,
                int or bool or string => item, _ => null
            };
            foreach (string name in new[] { "ChangeKreditCost", "MoveCardToTopOfOwnersDeck",
                                            "SpawnCardInHandBySide", "CustomAbilityAdd" })
            {
                var original = _dispatch[name];
                _dispatch[name] = (ctx, receiver, args) =>
                {
                    var actual = args.Select(Arg).ToArray();
                    var answer = original(ctx, receiver, args);
                    calls.Add(new { name, source = ctx.Self?.CardId, args = actual, output = Arg(answer) });
                    return answer;
                };
            }
        }
    }
}

static partial class PoolProbe
{
    internal static void Bind(Entry[] entries, string name, KismetLibrary library)
    {
        Current = true;
        Reserved = entries.Where(e => e.Reserved).Select(e => e.Id).ToHashSet(StringComparer.Ordinal);
        Stop = false;
        choosing = true;
        entered = library.FindLocalProgram(name, "GetChooseSpawnCards");
        subject = name;
        reads = [];
        flags = [];
        rawChoice = null;
    }

    internal static object Evidence() => new { reads, flags, rawChoice };
}

static class ChoiceRun
{
    static List<object> assignments = [], pools = [], shuffles = [], developed = [], triggers = [];
    static HashSet<string> missing = [];
    static KismetProgram? play;

    internal static void Assigned(EffectContext ctx, KismetStep step, object?[] args,
                                  object result, object? stored, bool handled)
    {
        assignments.Add(new { step.Index, source = ctx.Self?.CardId, args = args.Length,
            id = args.ElementAtOrDefault(0) as int?, deck = args.ElementAtOrDefault(1) as bool?,
            effect = args.ElementAtOrDefault(2) as bool?, queued = ctx.Engine.Queued,
            written = handled && ReferenceEquals(result, stored)
                      && play?.Steps.Any(s => ReferenceEquals(s, step)) == true, immediate = stored as int? });
    }

    internal static void Missing(string fn, int index) => missing.Add($"{fn}@{index}");

    internal static void Trigger(EffectContext ctx, string name)
    {
        triggers.Add(new { name, source = ctx.Self?.CardId, target = ctx.Trigger?.CardId,
                           selected = ctx.EventArg(0) as int?, instigator = ctx.EventArg(1) as int? });
    }

    internal static void Options(EffectContext ctx, CardInstance selecting, List<CardInstance> cards,
                                 bool mark, bool keep)
    {
        pools.Add(new { source = selecting.CardId, ids = cards.Select(c => c.Name).ToArray(),
                        mark, keep, seed = ctx.State.Random.Seed, cursor = ctx.State.Random.ConsumedCount });
    }

    internal static void Shuffled(GameState state, List<CardInstance> cards)
    {
        shuffles.Add(new { ids = cards.Select(c => c.Name).ToArray(),
                           seed = state.Random.Seed, cursor = state.Random.ConsumedCount });
    }

    internal static void Developed(CardInstance selecting, CardInstance card, bool effect)
    {
        developed.Add(new { source = selecting.CardId, effect, card = Read(card) });
    }

    static object Read(CardInstance c) => new {
        id = c.CardId, c.Name, owner = (int)c.Owner, zone = c.Location.ToString(), slot = c.LocationNumber,
        cost = c.TotalKreditCost, c.Attack, c.Defense, c.MaxDefense, operation = c.TotalOperationCost,
        c.HeavyArmor, c.Cipher, c.PinnedTurns, c.CustomAbility, c.IsGold,
        keywords = c.Keywords.Order(StringComparer.Ordinal).ToArray()
    };

    static object Snapshot(GameState s) => new {
        left = s.Kredits(Side.Left), right = s.Kredits(Side.Right),
        slots = new[] { s.MaxKredits(Side.Left), s.MaxKredits(Side.Right) },
        cards = s.AllCards.OrderBy(c => c.CardId).Select(Read).ToArray(),
        restrictions = s.GameplayRestrictions.Count, effects = s.GameplaySideEffects.Count,
        seed = s.Random.Seed, cursor = s.Random.ConsumedCount
    };

    static object Play(Input input, KismetLibrary library, Attempt trial)
    {
        assignments = []; pools = []; shuffles = []; developed = []; triggers = []; missing = [];
        PoolProbe.Bind(input.Entries, trial.Id, library);
        play = library.FindProgram(trial.Id, "OnPlayedFromHand");
        var db = CardDatabase.FromPool(input.Entries);
        var engine = new MatchEngine(db, [], [], input.Seed);
        var s = engine.State;
        s.ActiveSide = Side.Left;
        db.PlaceHeadquarters(s);
        var source = s.CreateWithId(trial.Id, Side.Left, 31, CardLocation.HandLeft, 0);
        // Exact cost leaves zero credits; the probe does not claim high-resource branches.
        s.SetKredits(Side.Left, source.TotalKreditCost);
        var vm = engine.Api.Vm;
        var offers = new List<object>();
        var creations = new List<object>();
        var moves = new List<object>();
        var followups = new List<object>();
        engine.Api.ObserveFollowups(followups);
        s.CardCreated += card => creations.Add(Read(card));
        s.CardMoved += (card, old, _, _, _) =>
            moves.Add(new { id = card.CardId, from = old.ToString(), to = card.Location.ToString() });
        engine.ChooseSpawnCard = (selecting, cards) =>
        {
            bool valid = selecting == source && offers.Count == 0 && trial.Index >= 0 && trial.Index < cards.Count;
            var chosen = valid ? cards[trial.Index] : null;
            offers.Add(new { source = selecting.CardId, options = cards.Select(Read).ToArray(),
                             selected = chosen?.Name, trial.Index });
            return chosen;
        };
        var before = Snapshot(s);
        bool can = false, played = false;
        string? error = null;
        try
        {
            if (CardEffectScripts.TryGet(trial.Id, out _)) throw new InvalidDataException("manual override");
            can = engine.CanPlay(source, out _);
            if (can) played = engine.PlayCard(source);
        }
        catch (Exception ex) { error = ex.GetType().Name; }
        return new {
            trial.Id, trial.Index, before, after = Snapshot(s), can, played, error,
            engine.LastPick, engine.Waiting, db.Count, offers, creations, moves,
            assignments, pools, shuffles, developed, triggers, followups, missing = missing.Order().ToArray(),
            evidence = PoolProbe.Evidence(), faults = vm.FaultedPrograms, steps = vm.StepsExecuted,
            unsupported = vm.UnsupportedOps, unresolved = vm.UnimplementedCalls,
            diagnostics = s.UnimplementedCalls
        };
    }

    public static void Main(string[] args)
    {
        var json = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        var input = JsonSerializer.Deserialize<Input>(Console.OpenStandardInput(), json)!;
        KismetLibrary.Initialize(args[0]);
        var library = KismetLibrary.Default ?? throw new InvalidDataException();
        var restores = new Dictionary<string, Dictionary<string, int>>();
        foreach (var name in input.Trials.Select(t => t.Id).Distinct())
        {
            var ir = library.Find(name);
            if (ir is null || ir.Name != name) throw new InvalidDataException();
            restores[name] = LegacyProbe.RestoreDispatchReturns(library, ir);
        }
        var results = input.Trials.Select(t => Play(input, library, t)).ToArray();
        JsonSerializer.Serialize(Console.OpenStandardOutput(), new { restores, results }, json);
    }
}
