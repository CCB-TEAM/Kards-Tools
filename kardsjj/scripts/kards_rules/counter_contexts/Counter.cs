// Isolated KLink actions. Only fresh client programs from this run are loaded.
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

record Stats(string Kind, string Faction, string CardSet, string Rarity, int Cost, int Attack,
             int Defense, int OperationCost, int Range);
record Profile(string Id, Stats Stats, int HeavyArmor, int EffectType, int Cipher, int TargetTax,
               string[] Keywords, Dictionary<string, int[]> InnateAbilities, bool SelectTarget,
               bool WaitForHandTarget, bool[] ChoiceTargets, string[] Observers, string[] Suppression);
record Scene(string Name, string Event, string Case, int Owner, int Actor, int Zone, int Active,
             int Subject, bool Seen, string? Tag, string[] Flags, bool Muted,
             string? Parent = null, string? Counter = null);
record Input(ulong Seed, Profile[] Profiles, Scene[] Scenes, string Mode);

namespace KLink.Bot.Cards
{
    public sealed partial class CardDatabase
    {
        internal static CardDatabase Current(Profile[] profiles)
        {
            var entries = profiles
                .ToDictionary(p => p.Id, p => new CardDefinition
                {
                    Name = p.Id, Type = p.Stats.Kind == "countermeasure" ? "gotcha" : p.Stats.Kind,
                    Faction = p.Stats.Faction,
                    FactionId = FactionIdOf(p.Stats.Faction), CardSet = p.Stats.CardSet,
                    Rarity = p.Stats.Rarity, Range = p.Stats.Range, Kredits = p.Stats.Cost,
                    Attack = p.Stats.Attack, Defense = p.Stats.Defense, OperationCost = p.Stats.OperationCost,
                    Keywords = p.Keywords, HeavyArmor = p.HeavyArmor, EffectType = p.EffectType,
                    TargetTax = p.TargetTax, Cipher = p.Cipher, InnateAbilities = p.InnateAbilities,
                    SelectTargetOnPlayedFromHand = p.SelectTarget, WaitForHandTarget = p.WaitForHandTarget,
                    ChooseOneOptionCount = p.ChoiceTargets.Length, ChooseOneSelectTargets = p.ChoiceTargets,
                    // Registration is a separate, explicitly inferred experimental condition.
                    UsedTriggers = p.Observers, SuppressionExceptionTriggers = p.Suppression
                }, StringComparer.Ordinal);
            entries.Add("fixture_hq", new CardDefinition { Name = "fixture_hq", Type = "location", Defense = 20 });
            entries.Add("fixture_unit", new CardDefinition { Name = "fixture_unit", Type = "infantry",
                Attack = 2, Defense = 8, Kredits = 2, OperationCost = 1, Range = 1 });
            entries.Add("fixture_counter", new CardDefinition { Name = "fixture_counter", Type = "gotcha",
                Kredits = 1 });
            return new CardDatabase(entries, new(StringComparer.Ordinal));
        }
    }
}

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        // Native KLink returns a CardInstance. The current local operand is
        // typed as an integer. Perturb only this unused slot, after creation.
        internal void ProbeHandId()
        {
            const string fn = "SpawnCardInHandBySide";
            var original = _dispatch[fn];
            _dispatch[fn] = (ctx, receiver, args) =>
            {
                if (original(ctx, receiver, args) is not CardInstance child || args.Length != 10 ||
                    child.Location != child.Owner.HandOf() || child.Name != args[1] as string)
                    throw new InvalidDataException("unbound hand result");
                return child.CardId;
            };
        }
    }
}

namespace KLink.Bot.Engine
{
    public sealed partial class MatchEngine
    {
        internal bool Waiting => _pendingSelections is { Count: > 0 } || _waitPlayContinuations.Count > 0
                                 || _pendingGotchaPlayReceipts.Count > 0;
    }
}

static class Counter
{
    static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
    static readonly Side[] Sides = [Side.Left, Side.Right];
    static readonly Dictionary<KismetProgram, string> Names = new(ReferenceEqualityComparer.Instance);
    static List<object> events = [], calls = [], trace = [], stores = [];
    static string segment = "";
    static Scene scene = null!;
    internal static bool EmptyLiteral;

    static object? Value(object? v) => v switch {
        CardInstance c => new { id = c.CardId },
        string or int or bool or double or null => v,
        float f => (double)f,
        Enum e => Convert.ToInt32(e),
        System.Collections.IEnumerable items => items.Cast<object?>().Select(Value).ToArray(),
        _ => throw new InvalidDataException("unbound value " + v.GetType().Name)
    };
    static object Unit(CardInstance c) => new {
        id = c.CardId, name = c.Name, owner = (int)c.Owner, zone = (int)c.Location, slot = c.LocationNumber,
        original = c.OriginalOwner == c.Owner, gotcha = c.GotchaActivated, base_cost = c.KreditCost,
        cost = c.TotalKreditCost, operation = c.TotalOperationCost, raw = c.OperationCost, c.Attack,
        c.Defense, max = c.MaxDefense, armor = c.HeavyArmor, entered = c.EnteredPlayOnTurn,
        c.Cipher, c.EffectType, seen = c.CardSeen, revealed = c.IsRevealed, guarded = c.IsBeingGuarded,
        words = c.Keywords.Order(StringComparer.Ordinal).ToArray(),
        fields = c.CustomJson.ToDictionary(x => x.Key, x => new { type = (int)c.CustomJson.TypeOf(x.Key), value = x.Value }),
        abilities = c.ReceivedAbilitiesFromCards.ToDictionary(x => x.Key, x => x.Value.ToArray()),
        variables = c.BlueprintVariables.ToDictionary(x => x.Key, x => Value(x.Value)),
        buffs = c.BuffsBySource.Select(x => new { id = x.Key.SourceCardId, x.Key.Temporary, x.Value.Attack,
            x.Value.Defense, operation = x.Value.OperationCost, cost = x.Value.KreditCost }).ToArray()
    };
    static object State(GameState s) => new {
        active = (int)s.ActiveSide, front = (int)s.FrontlineOwner, turn = s.Turn, stop = s.StopFurtherActions,
        kredits = Sides.Select(s.Kredits).ToArray(), hq = Sides.Select(s.HqDefense).ToArray(),
        maximum = Sides.Select(s.MaxKredits).ToArray(), spent = s.OperationKreditsSpentThisTurn,
        cards = s.AllCardsInBattleOrder.Select(Unit).ToArray(),
        decks = Sides.Select(side => s.Deck(side).Select(x => x.CardId).ToArray()).ToArray(),
        played = s.CardsPlayedThisTurn.Select(c => c.CardId).ToArray(),
        destroyed = s.DestroyedCardIdsAll.ToArray(), s.UnitDestroyedThisTurn,
        seed = s.Random.Seed, cursor = s.Random.ConsumedCount
    };

    internal sealed class Receipt(Action done, bool muted = false) : IDisposable
    {
        public bool Muted { get; } = muted;
        internal Dictionary<string,object?> Results { get; } = new();
        public void Capture(IReadOnlyDictionary<string,object?> values)
        {
            foreach (var pair in values) Results.Add(pair.Key, Value(pair.Value));
        }
        public void Dispose() => done();
    }
    internal static Receipt Window(EffectContext ctx, string entry,
                                    IReadOnlyDictionary<string,object?>? seed, string[]? wanted = null)
    {
        var before = State(ctx.State);
        bool muted = scene.Muted && ctx.Self?.CardId == 31 && ctx.Self.Name == scene.Name && entry == scene.Event;
        int start = trace.Count, begin = calls.Count;
        var inputs = seed?.ToDictionary(x => x.Key, x => Value(x.Value));
        Receipt? window = null;
        return window = new Receipt(() => events.Add(new {
            entry, muted, inputs, wanted, outputs = window!.Results, source = ctx.Self?.CardId, actor = ctx.Trigger?.CardId, controller = (int)ctx.Controller,
            args = ctx.EventArgs.Select(Value).ToArray(),
            named = ctx.NamedArgs.ToDictionary(x => x.Key, x => Value(x.Value)),
            start, end = trace.Count, begin, finish = calls.Count, before, after = State(ctx.State)
        }), muted);
    }
    internal static IDisposable Segment(EffectContext ctx, KismetProgram program)
    {
        var previous = segment;
        segment = Names[program];
        return new Receipt(() => segment = previous);
    }
    internal static void At(EffectContext ctx, KismetStep step)
    {
        if (step.Index >= 0) trace.Add(new { entry = segment, source = ctx.Self?.CardId, pc = step.Index });
    }
    internal static void Store(KismetStep step, string slot, object? value) =>
        stores.Add(new { entry = segment, pc = step.Index, slot, value = Value(value) });

    internal static void Call(EffectContext ctx, KismetStep step, string fn, object? receiver, object?[] args,
                              bool handled, object? result)
    {
        calls.Add(new { entry = segment, source = ctx.Self?.CardId, receiver = (receiver as CardInstance)?.CardId,
                        pc = step.Index, fn, handled,
                        inputs = args.Where((_, i) => !step.OutParams.Contains(i)).Select(Value).ToArray(),
                        result = Value(result), seed = ctx.State.Random.Seed, cursor = ctx.State.Random.ConsumedCount });
    }

    static object Run(CardDatabase db, Scene item, ulong seed, string mode)
    {
        scene = item;
        EmptyLiteral = mode != "native";
        events = []; calls = []; trace = []; stores = [];
        var engine = new MatchEngine(db, [], [], seed);
        var api = engine.Api;
        var vm = api.Vm;
        var state = engine.State;
        var owner = (Side)item.Owner;
        var actorSide = (Side)item.Actor;
        state.ActiveSide = (Side)item.Active;
        state.Turn = 9;
        foreach (var team in new[] { owner, owner.Opposite() })
        {
            int i = team == owner ? 0 : 40;
            state.SetMaxKredits(team, 12);
            state.SetKredits(team, 12);
            state.CreateWithId("fixture_hq", team, i + 1, team.HqOf(), 0);
            state.SetHqDefense(team, 20);
            state.CreateWithId("fixture_unit", team, i + 2, team.HqOf(), 1);
            for (int j = 0; j < 3; ++j)
            {
                var hand = state.CreateWithId("fixture_unit", team, i + 3 + j, team.HandOf(), j);
                hand.CardSeen = j == 2;
                state.CreateWithId("fixture_unit", team, i + 6 + j, team.DeckOf(), j);
            }
        }
        var zone = (CardLocation)item.Zone;
        var self = state.CreateWithId(item.Name, owner, 31, zone,
                                      zone == owner.HqOf() ? 2 : zone == CardLocation.BoardFrontline ? 0 : 3);
        if (zone == CardLocation.BoardFrontline) state.FrontlineOwner = owner;
        if (zone.IsBoard()) self.EnteredPlayOnTurn = 2;
        if (item.Case is "suppressed" or "play_suppressed") self.Keywords.Add(Keyword.Suppressed);
        foreach (var flag in item.Flags) self.BlueprintVariables[flag] = item.Case == "flagged";
        bool destruction = item.Event == "OnDestructionEffectTriggered";
        bool counter = item.Event == "OnCounterMeasureTriggered";
        var from = destruction ? actorSide.HqOf() : actorSide.HandOf();
        var actor = state.CreateWithId(item.Parent ?? "fixture_counter", actorSide, item.Counter == null ? item.Subject : 51, from,
            state.AllCards.Count(c => c.Location == from));
        CardInstance? armed = null;
        if (item.Counter != null)
        {
            var team = actorSide.Opposite();
            state.ActiveSide = team;
            state.Turn = 8;
            armed = state.CreateWithId(item.Counter, team, item.Subject, team.HandOf(),
                                       state.AllCards.Count(c => c.Location == team.HandOf()));
            if (!api.IsGotcha(armed) || !api.IsOrder(actor)) throw new InvalidDataException("wrong order fixture");
            armed.CardSeen = item.Seen;
        }
        else if (counter)
        {
            if (!api.IsGotcha(actor)) throw new InvalidDataException("not a countermeasure");
            actor.GotchaActivated = 1;
            actor.CardSeen = item.Seen;
            if (item.Tag != null) api.AddCustomGameplayTag(actor, item.Tag);
        }
        if (destruction) actor.EnteredPlayOnTurn = 4;
        var instigator = state.ById(actorSide == owner ? 42 : 2)!;
        api.RefreshLocationStatus([Side.Left.HqOf(), Side.Right.HqOf(), CardLocation.BoardFrontline]);
        List<object> effects = [];
        List<string> requested = [];
        if (mode != "native") api.InstallTrial(mode, effects, requested);
        if (mode == "spawn1") api.ProbeHandId();
        var before = State(state);
        var ctx = new EffectContext { Engine = engine, State = state, Self = actor, Controller = actorSide };
        bool handled = true;
        object? result;
        string fn;
        object?[] args;
        List<object> setup = [];
        api.ProbePlaying = true;
        switch (item.Event)
        {
            case "OnCounterMeasureTriggered" when armed != null:
                for (var i = 0; i < (item.Case.StartsWith("play_unarmed", StringComparison.Ordinal) ? 2 : 1); ++i)
                {
                    bool played = engine.CanPlay(armed, out _) && engine.PlayCard(armed);
                    setup.Add(new { played, id = armed.CardId, pending = engine.Waiting,
                                    ordered = api.GetActiveGotchasOrdered(), after = State(state) });
                }
                // Controlled boundary only. No simulated intervening turn or draw.
                state.ActiveSide = actorSide;
                state.Turn = 9;
                fn = "PlayCard";
                args = [actor.CardId];
                handled = engine.CanPlay(actor, out _);
                result = handled && engine.PlayCard(actor);
                break;
            case "OnCounterMeasureTriggered":
                fn = "GotchaTriggered";
                args = [actor, instigator.CardId, false, false, null];
                result = api.InvokeByName(fn, actor, args, ctx, out handled);
                break;
            case "OnDestructionEffectTriggered":
                fn = "Destroy";
                args = [actor.CardId, instigator.CardId];
                engine.Destroy(actor, instigator);
                result = null;
                break;
            case "OnDeploymentEffectTriggered":
                fn = "PlayCard";
                args = [actor.CardId];
                handled = engine.CanPlay(actor, out _);
                result = handled && engine.PlayCard(actor);
                break;
            default: throw new InvalidDataException("unknown event");
        }
        api.ProbePlaying = false;
        return new {
            scene, mode, fn, actor = actor.CardId, args = args.Select(Value).ToArray(), handled, setup,
            result = Value(result), before, after = State(state), events, trace, calls, stores, requested, effects,
            pending = engine.Waiting, scripted = CardEffectScripts.TryGet(self.Name, out _) ||
                CardEffectScripts.TryGet(actor.Name, out _), db.VariantFallbacks,
            faults = vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
            diagnostics = state.UnimplementedCalls, vm.UnimplementedCalls, vm.UnsupportedOps,
            vm.ProgramsExecuted, vm.StepsExecuted
        };
    }
    static object Safely(CardDatabase db, Scene scene, ulong seed, string mode)
    {
        try { return Run(db, scene, seed, mode); }
        catch (Exception ex) { return new { scene, error = ex.GetType().Name, ex.Message }; }
    }

    static void Main()
    {
        var request = JsonSerializer.Deserialize<Input>(Console.OpenStandardInput(), Json)!;
        KismetLibrary.Initialize("card-ir.json");
        var library = KismetLibrary.Default ?? throw new InvalidDataException(KismetLibrary.LoadError);
        var db = CardDatabase.Current(request.Profiles);
        var restores = new Dictionary<string, Dictionary<string, int>>();
        foreach (var (name, ir) in library.AllCards)
        {
            if (ir.Name != name || !request.Profiles.Any(p => p.Id == name))
                throw new InvalidDataException("unbound program");
            restores[name] = LegacyProbe.RestoreDispatchReturns(library, ir);
            foreach (var key in ir.ProgramNames) Names.Add(library.FindProgram(name, key)!, key);
            foreach (var key in ir.Locals.Keys) Names.Add(library.FindLocalProgram(name, key)!, key);
        }
        JsonSerializer.Serialize(Console.OpenStandardOutput(), new {
            restores, mode = request.Mode,
            cases = request.Scenes.Select(s => Safely(db, s, request.Seed, request.Mode))
        }, Json);
    }
}
