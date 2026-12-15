// Extra observations in an isolated copy of the verified catalog driver.
// The only counterfactual skips the single OnPlayedFromHand of the subject.
using System.Security.Cryptography;
using System.Runtime.InteropServices;
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

record Placement(string Id, int Owner, ulong Seed, string? Target, bool Front, bool Enemy, bool Short, bool Enabled);
record Placements(Entry[] Entries, Placement[] Trials);

static partial class CatalogRun
{
    static List<int> addresses = [];
    static List<object> returns = [], extra = [];
    static Placement? current;
    static int events;
    static bool inFrame;

    static void ResetPhase(KismetProgram? program)
    {
        Begin(program);
        addresses = []; returns = []; extra = [];
        inFrame = program is not null;
    }

    internal static bool StartEffect(EffectContext ctx, KismetProgram program)
    {
        if (ctx.Self?.CardId != 31 || current == null) return true;
        ++events;
        if (current.Enabled) ResetPhase(program);
        return current.Enabled;
    }

    static void Trace(EffectContext ctx, KismetProgram program, KismetStep step)
    {
        if (!inFrame) return;
        if (ctx.Self?.CardId != 31)
        {
            if (extra.Count < 10) extra.Add(new { step.Index, source = ctx.Self?.CardId });
            return;
        }
        PoolProbe.ObserveEntry(program);
        if (step.Index >= 0) addresses.Add(step.Index);
    }

    internal static void Emission(EffectContext ctx, KismetStep step, object?[] args, object? result)
    {
        if (!inFrame || step.Function is not ("SpawnCardOnBattlefield" or "SpawnCardInHandBySide" or "DestroyCard"))
            return;
        bool board = step.Function == "SpawnCardOnBattlefield";
        returns.Add(new {
            fn = step.Function, source = ctx.Self?.CardId, pc = step.Index, count = args.Length,
            side = args.FirstOrDefault() is Side side ? (int)side : args.FirstOrDefault() as int?,
            target = (args.FirstOrDefault() as CardInstance)?.CardId,
            front = board ? args[1] as bool? : null, key = args[board ? 2 : 1] as string,
            instigator = args.ElementAtOrDefault(board ? 3 : 2) as int?,
            returned = result is CardInstance c ? c.CardId : result as int?,
            kind = result?.GetType().Name
        });
    }

    internal static void ObservedPin(EffectContext ctx, KismetStep step, object? stored)
    {
        if (inFrame && step.Function == "SpawnCardOnBattlefield")
            Spawns.Add(new { source = ctx.Self?.CardId, fn = step.Function, step.Index,
                 slot = step.Args[step.OutParams[0]].Var, kind = stored?.GetType().Name,
                 actual = stored is CardInstance c ? c.CardId : stored as int? });
    }

    static object Phase()
    {
        var sum = SHA256.HashData(MemoryMarshal.AsBytes(CollectionsMarshal.AsSpan(addresses)));
        return new {
            pcs = addresses.Count, trace = Convert.ToHexStringLower(sum), evidence = PoolProbe.Evidence(),
            extra, returns, Spawns, ranges, draws, writes, prelude
        };
    }

    static object RunOne(Placements input, KismetLibrary library, Placement trial)
    {
        var sub = trial.Id;
        PoolProbe.Bind(input.Entries, sub, library);
        events = 0;
        current = trial;
        var db = CardDatabase.FromPool(input.Entries);
        var engine = new MatchEngine(db, [], [], trial.Seed);
        var state = engine.State;
        var owner = (Side)trial.Owner;
        state.ActiveSide = owner;
        db.PlaceHeadquarters(state);
        var source = state.CreateWithId(sub, owner, 31, owner.HandOf(), 0);
        var friend = trial.Enemy ? (Side)(3-trial.Owner) : owner;
        CardInstance? target = null;
        if (trial.Target != null)
        {
            target = state.CreateWithId(trial.Target, friend, 12,
                trial.Front ? CardLocation.BoardFrontline : friend.HqOf(), trial.Front ? 0 : 1);
            if (trial.Front) state.FrontlineOwner = friend;
            target.EnteredPlayOnTurn = 0;
        }
        state.SetKredits(owner, source.TotalKreditCost - (trial.Short ? 1 : 0));
        var vm = engine.Api.Vm;
        var creations = new List<object>();
        var moves = new List<object>();
        state.CardCreated += c => creations.Add(ChoiceRun.Read(c));
        state.CardMoved += (c, old, _, _, _) =>
             moves.Add(new { id = c.CardId, from = old.ToString(), to = c.Location.ToString() });
        var before = ChoiceRun.Snapshot(state);
        bool? legal = null, allowed = null;
        bool played = false;
        string? error = null, reason = null;
        object? predicate = null;
        ResetPhase(null);
        try
        {
            if (CardEffectScripts.TryGet(sub, out _)) throw new InvalidDataException("manual_override");
            if (source.SelectTargetOnPlayedFromHand)
            {
                ResetPhase(library.FindLocalProgram(sub, "CanPlayFromHand")!);
                allowed = engine.Api.CanTarget(source, target).Can;
                predicate = Phase();
                ResetPhase(null);
                PoolProbe.Bind(input.Entries, sub, library);
            }
            legal = engine.CanPlay(source, out reason, target);
            PoolProbe.Bind(input.Entries, sub, library);
            if (legal == true && allowed != false) played = engine.PlayCard(source, target);
        }
        catch (Exception exc) { error = $"{exc.GetType().Name}: {exc.Message}"; }
        current = null;
        return new {
            trial, legal, allowed, played, error, reason, events, db.Count, engine.Waiting, engine.LastPick,
            before, after = ChoiceRun.Snapshot(state), predicate, action = Phase(), moves, creations,
            faults = vm.FaultedPrograms + vm.UnsupportedInstructions + vm.UnresolvedJumps + vm.StepLimitHits,
            diagnostics = state.UnimplementedCalls, unsupported = vm.UnsupportedOps, unresolved = vm.UnimplementedCalls
        };
    }

    public static void PlacementMain(string[] args)
    {
        var json = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        var input = JsonSerializer.Deserialize<Placements>(Console.OpenStandardInput(), json)!;
        KismetLibrary.Initialize(args[0]);
        var library = KismetLibrary.Default ?? throw new InvalidDataException();
        var restores = new Dictionary<string, Dictionary<string, int>>();
        foreach (var name in input.Trials.Select(t => t.Id).Distinct())
        {
            var ir = library.Find(name);
            if (ir is null || ir.Name != name) throw new InvalidDataException("unbound_subject");
            restores[name] = LegacyProbe.RestoreDispatchReturns(library, ir);
        }
        var results = input.Trials.Select(t => RunOne(input, library, t)).ToArray();
        JsonSerializer.Serialize(Console.OpenStandardOutput(), new { restores, results }, json);
    }
}
