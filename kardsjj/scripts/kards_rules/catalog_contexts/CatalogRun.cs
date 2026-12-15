// Temporary read-only hooks around KLink calls. No replacement return values.
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

record CatalogCase(string Id, string Event, int? Option, ulong Seed);
record CatalogInput(Entry[] Entries, CatalogCase[] Trials);

static partial class PoolProbe
{
    internal static void ObserveEntry(KismetProgram program) => entered = program;
}

static class CatalogRun
{
    static KismetProgram? active;
    static List<object> entries = [], draws = [], ranges = [], writes = [], other = [];
    static List<int> executed = [], prelude = [];
    internal static List<object> Spawns = [];

    internal static void Begin(KismetProgram? program)
    {
        active = program;
        entries = []; draws = []; ranges = []; writes = []; other = [];
        executed = []; prelude = []; Spawns = [];
    }

    internal static void Invocation(EffectContext ctx, string name)
    {
        if (active != null)
            entries.Add(new { name, source = ctx.Self?.CardId });
    }

    internal static void Step(EffectContext ctx, KismetProgram program, KismetStep step)
    {
        if (active == null) return;
        if (ctx.Self?.CardId != 31 || !ReferenceEquals(program, active))
        {
            if (other.Count < 16) other.Add(new { step.Index, source = ctx.Self?.CardId });
            return;
        }
        (step.Index < 0 ? prelude : executed).Add(step.Index);
    }

    internal static void Range(int min, int max, int value, uint before, uint after, long cursor)
    {
        if (active != null) ranges.Add(new { low = min, high = max, value, before, after, cursor });
    }

    internal static void Draw(IReadOnlyList<CardInstance> input, IReadOnlyList<CardInstance> actual, bool skip,
                              int index, uint before, long cursor, GameState state)
    {
        if (active == null) return;
        draws.Add(new {
            input = input.Select(c => c.Name).ToArray(), actual = actual.Select(c => c.Name).ToArray(),
            skip, index, selected = actual[index].Name, before, after = state.Random.Seed,
            cursor, consumed = state.Random.ConsumedCount
        });
    }

    internal static void Assigned(string fn, EffectContext ctx, KismetStep step, object result, object? stored,
                                  bool handled, string slot)
    {
        if (active == null || fn is not ("GetRandomCard" or "WhichChooseOne")) return;
        writes.Add(new {
            fn, source = ctx.Self?.CardId, step.Index, slot,
            written = handled && ReferenceEquals(result, stored) && active.Steps.Contains(step),
            value = stored is CardInstance c ? (object)c.Name : stored as int?
        });
    }

    // KLink's installed VM already writes CardId to the implicit final slot.
    // Observe the actual frame immediately afterwards, including in offer trials.
    internal static void Implicit(EffectContext ctx, KismetStep step, string slot, object? stored,
                                  CardInstance result, bool handled)
    {
        Spawns.Add(new {
            source = ctx.Self?.CardId, fn = step.Function, step.Index, slot,
            arity = step.Args.Count, implicitOut = step.OutParams.Count == 0,
            written = handled && stored is int id && id == result.CardId,
            actual = stored as int?, returned = result.CardId, result.Name,
            owner = (int)result.Owner, destination = result.Location.ToString()
        });
    }

    static object Play(CatalogInput input, KismetLibrary library, CatalogCase trial)
    {
        PoolProbe.Bind(input.Entries, trial.Id, library);
        var program = library.FindProgram(trial.Id, trial.Event) ?? throw new InvalidDataException("entry");
        PoolProbe.ObserveEntry(program);
        Begin(program);
        var db = CardDatabase.FromPool(input.Entries);
        var engine = new MatchEngine(db, [], [], trial.Seed);
        var state = engine.State;
        state.ActiveSide = Side.Left;
        db.PlaceHeadquarters(state);
        var hand = trial.Event == "OnPlayedFromHand";
        var source = state.CreateWithId(trial.Id, Side.Left, 31,
            hand ? CardLocation.HandLeft : CardLocation.BoardHqLeft, hand ? 0 : 1);
        if (trial.Option is int index)
        {
            source.ChooseOne = index;
            source.SelectTargetOnPlayedFromHand = source.Definition.ChooseOneSelectTargets[index];
        }
        state.SetKredits(Side.Left, source.TotalKreditCost);
        var vm = engine.Api.Vm;
        vm.StepTrace = [];
        engine.Api.TriggerTrace = [];
        var creations = new List<object>();
        var moves = new List<object>();
        var followups = new List<object>();
        engine.Api.ObserveFollowups(followups);
        state.CardCreated += c => creations.Add(ChoiceRun.Read(c));
        state.CardMoved += (c, old, _, _, _) =>
            moves.Add(new { id = c.CardId, from = old.ToString(), to = c.Location.ToString() });
        var before = ChoiceRun.Snapshot(state);
        bool? can = null, played = null;
        string? error = null;
        try
        {
            if (CardEffectScripts.TryGet(trial.Id, out _)) throw new InvalidDataException("manual_override");
            if (hand)
            {
                can = engine.CanPlay(source, out var why);
                if (can == true) played = engine.PlayCard(source);
                else error = why;
            }
            else if (trial.Event == "OnDestroyed")
                engine.Destroy(source, state.RequireById(41));
            else throw new InvalidDataException("unreviewed_entry");
        }
        catch (Exception exc) { error = $"{exc.GetType().Name}: {exc.Message}"; }
        var digest = SHA256.HashData(Encoding.UTF8.GetBytes(string.Join(",", executed)));
        return new {
            trial.Id, trial.Event, trial.Seed, trial.Option, before, after = ChoiceRun.Snapshot(state),
            can, played, error, db.Count, engine.Waiting, engine.LastPick, chosen = source.ChooseOne,
            requestedTarget = source.SelectTargetOnPlayedFromHand, entries, draws, ranges, writes,
            creations, moves, followups, Spawns, prelude, other, steps = executed.Count,
            traceSha256 = Convert.ToHexStringLower(digest), evidence = PoolProbe.Evidence(),
            triggers = engine.Api.TriggerTrace,
            faults = vm.FaultedPrograms + vm.UnsupportedInstructions + vm.UnresolvedJumps + vm.StepLimitHits,
            warnings = vm.StepTrace.Where(line => line.Contains("[!]") || line.Contains("[!!]"))
                .Select(line => line.Split('\n')[0]).Distinct().Take(16).ToArray(),
            diagnostics = state.UnimplementedCalls, unsupported = vm.UnsupportedOps, unresolved = vm.UnimplementedCalls
        };
    }

    public static void Main(string[] args)
    {
        if (args.Length == 2 && args[1] == "offers")
        {
            ChoiceRun.Main([args[0]]);
            return;
        }
        var json = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        var input = JsonSerializer.Deserialize<CatalogInput>(Console.OpenStandardInput(), json)!;
        KismetLibrary.Initialize(args[0]);
        var library = KismetLibrary.Default ?? throw new InvalidDataException();
        var restores = new Dictionary<string, Dictionary<string, int>>();
        foreach (var name in input.Trials.Select(t => t.Id).Distinct())
        {
            var ir = library.Find(name);
            if (ir is null || ir.Name != name) throw new InvalidDataException("unbound_subject");
            restores[name] = LegacyProbe.RestoreDispatchReturns(library, ir);
        }
        var results = input.Trials.Select(t => Play(input, library, t)).ToArray();
        JsonSerializer.Serialize(Console.OpenStandardOutput(), new { restores, results }, json);
    }
}
