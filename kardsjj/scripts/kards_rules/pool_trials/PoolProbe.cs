// Compiled only in a temporary, pinned copy of KLink. No match is started.
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

record Entry(string Id, string CardSet, bool Reserved, string Kind, string Faction,
             int Cost, string? Rarity, int? Attack, int? Defense, int? OperationCost);
record Trial(string Id, string Function, bool Local);
record Request(Entry[] Entries, ulong Seed, Trial[] Trials);

namespace KLink.Bot.Cards
{
    public sealed partial class CardDatabase
    {
        // No fallback to cards.live.json, a fixture card, or legacy innate abilities.
        // The only trusted fields are those checked by the caller for its query.
        internal static CardDatabase FromPool(Entry[] entries) => new(
            entries.ToDictionary(e => e.Id, e => new CardDefinition
            {
                Name = e.Id, CardSet = e.CardSet, Faction = e.Faction,
                FactionId = FactionIdOf(e.Faction), Kredits = e.Cost,
                Type = e.Kind == "countermeasure" ? "gotcha" : e.Kind,
                Rarity = e.Rarity, Attack = e.Attack ?? 0, Defense = e.Defense ?? 0,
                OperationCost = e.OperationCost ?? 0
            }, StringComparer.Ordinal), new(StringComparer.Ordinal));
    }
}

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal string[] PoolNames(EffectContext ctx, bool special, bool reserve)
        {
            var result = _dispatch["GetAllActiveStaticCards"](ctx, null, [special, reserve, null]);
            return ((List<CardInstance>)result!).Select(c => c.Name).ToArray();
        }
    }
}

static class PoolProbe
{
    // Each invocation is one private console process, sequential inside that process.
    internal static bool Current;
    internal static HashSet<string> Reserved = new(StringComparer.Ordinal);
    internal static bool Stop;
    static bool choosing;
    static KismetProgram? entered;
    static string? subject;
    static List<object> reads = [];
    static List<object> flags = [];
    static object? rawChoice;

    // Called immediately AFTER the actual VM assignment. Record the frame, not
    // the predicted return value. Stop active effects before any later selection.
    internal static void Assigned(string fn, KismetStep step, EffectContext ctx, object?[] args,
                                  string slot, object result, object? stored, bool handled)
    {
        int index = step.Index;
        bool written = handled && ReferenceEquals(result, stored)
                       && ctx.Self is { CardId: 31 } self && self.Name == subject
                       && entered?.Steps.Any(s => ReferenceEquals(s, step)) == true;
        if (fn == "IsCardReserved")
            flags.Add(new { index, slot, written, name = args.ElementAtOrDefault(0) as string,
                            value = stored as bool? });
        if (fn != "GetAllActiveStaticCards") return;
        var list = stored as List<CardInstance>;
        reads.Add(new { index, slot, written, special = args.ElementAtOrDefault(0) as bool?,
                        reserve = args.ElementAtOrDefault(1) as bool?,
                        ids = list?.Select(c => c.Name).ToArray() });
        if (!choosing) Stop = true;
    }

    internal static void CaptureChoice(IReadOnlyDictionary<string, object?> outs)
    {
        var list = outs.GetValueOrDefault("cards") as List<CardInstance>;
        rawChoice = new { ids = list?.Select(c => c.Name).ToArray(),
                          mark = outs.GetValueOrDefault("markAsSeen") as bool?,
                          keep = outs.GetValueOrDefault("keepOrder") as bool? };
    }

    static EffectContext Context(MatchEngine engine) =>
        new() { Engine = engine, State = engine.State, Controller = Side.Left };

    static object Matrix(CardDatabase db, ulong seed, bool current)
    {
        Current = current;
        var engine = new MatchEngine(db, [], [], seed);
        var ctx = Context(engine);
        var groups = new List<object>();
        foreach (bool special in new[] { false, true })
        foreach (bool reserve in new[] { false, true })
        {
            var ids = engine.Api.PoolNames(ctx, special, reserve);
            bool repeat = ids.SequenceEqual(engine.Api.PoolNames(ctx, special, reserve));
            groups.Add(new { special, reserve, ids, repeat });
        }
        return new { groups, allStaticImplemented = engine.Api.ImplementedNames.Contains("GetAllStaticCards") };
    }

    static object Observe(CardDatabase db, ulong seed, Trial t)
    {
        Stop = false;
        choosing = t.Local && t.Function == "GetChooseSpawnCards";
        reads = [];
        flags = [];
        rawChoice = null;
        subject = t.Id;
        entered = null;
        object? choice = null;
        var engine = new MatchEngine(db, [], [], seed);
        var ctx = Context(engine);
        var vm = engine.Api.Vm;
        string? error = null;
        try
        {
            var lib = KismetLibrary.Default!;
            if (lib.Find(t.Id)?.Name != t.Id) throw new InvalidDataException();
            var program = t.Local ? lib.FindLocalProgram(t.Id, t.Function)
                                  : lib.FindProgram(t.Id, t.Function);
            if (program == null) throw new InvalidDataException();
            entered = program;
            ctx.Self = engine.State.CreateWithId(t.Id, Side.Left, 31, CardLocation.HandLeft, 0);
            if (choosing)
            {
                var candidates = engine.Api.GetChooseSpawnCards(ctx, ctx.Self, out bool mark, out bool keep);
                choice = new { ids = candidates.Select(c => c.Name).ToArray(), mark, keep };
            }
            else if (t.Local) vm.RunLocalProgramMulti(program, ctx, null);
            else vm.Run(program, ctx);
        }
        catch (Exception ex) { error = ex.GetType().Name; }
        return new { t.Id, t.Function, t.Local, reads, flags, rawChoice, choice, error,
                     faults = vm.FaultedPrograms, steps = vm.StepsExecuted, unsupported = vm.UnsupportedOps,
                     missing = vm.UnimplementedCalls, diagnostics = engine.State.UnimplementedCalls };
    }

    public static void Main(string[] args)
    {
        var json = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        var request = JsonSerializer.Deserialize<Request>(Console.OpenStandardInput(), json)!;
        var db = CardDatabase.FromPool(request.Entries);
        Reserved = request.Entries.Where(e => e.Reserved).Select(e => e.Id).ToHashSet(StringComparer.Ordinal);
        // The engine caches static variants across engines by database identity.
        // Never let the legacy and candidate projections share the same cache.
        var legacy = Matrix(CardDatabase.FromPool(request.Entries), request.Seed, false);
        var candidate = Matrix(db, request.Seed, true);
        if (request.Trials.Length > 0)
        {
            KismetLibrary.Initialize(args[0]);
            if (KismetLibrary.Default is null) throw new InvalidDataException();
        }
        var observations = request.Trials.Select(t =>
            Observe(CardDatabase.FromPool(request.Entries), request.Seed, t)).ToArray();
        var database = db.All.Select(d => d.Name).OrderBy(id => id, StringComparer.Ordinal).ToArray();
        JsonSerializer.Serialize(Console.OpenStandardOutput(), new { database, legacy, candidate, observations }, json);
    }
}
