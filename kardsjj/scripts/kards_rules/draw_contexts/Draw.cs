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
               bool WaitForHandTarget, bool[] ChoiceTargets, string[] Observers, string[] Suppression,
               int? ExileCode = null, string? ExileFaction = null);
record Scene(string Name, string Event, string Case, int Owner, int Actor, int Zone, int Active,
             string? Child, bool Salvaged, bool Opening, bool Full, bool Muted, string[] Flags,
             bool Suppressed, bool Force, bool Deck, int TargetSide, string? Parent, string? Opaque);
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
        internal void ProbeExile(bool useField, Dictionary<string, Profile> profiles, List<object> receipts)
        {
            var original = _dispatch["IsExile"];
            _dispatch["IsExile"] = (ctx, receiver, args) =>
            {
                object? prior = original(ctx, receiver, args);
                if (prior is not false || receiver is not CardInstance card || args.Length != 1 ||
                    !profiles.TryGetValue(card.Name, out var p) ||
                    p.ExileCode.HasValue != (p.ExileFaction != null) ||
                    p.ExileCode.HasValue && CardDatabase.FactionIdOf(p.ExileFaction) != p.ExileCode.Value)
                    throw new InvalidDataException("unconfirmed exile predicate");
                bool actual = useField && p.ExileCode.HasValue;
                receipts.Add(new { id = card.CardId, key = p.Id, p.ExileCode, p.ExileFaction, prior, useField, actual });
                return actual;
            };
        }
        internal void ProbeDetails(bool high)
        {
            foreach (string key in new[] { "AddIntelToCard", "GiveAlpine" })
                InstallPerturbation(key, key == "AddIntelToCard" ? 4 : 3, high ? 1 : 0);
        }
        // Compare the native CardInstance against its integer identifier.
        // Perturb only this unused slot, after creation.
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

static class Draw
{
    static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
    static readonly Side[] Sides = [Side.Left, Side.Right];
    static readonly Dictionary<KismetProgram, string> Names = new(ReferenceEqualityComparer.Instance);
    static List<object> events = [], calls = [], trace = [], stores = [];
    static string segment = "";
    static Scene scene = null!;
    internal static bool EmptyLiteral;
    static List<object> custom = [];
    internal static void NameRead(CardInstance card, string key)
    {
        if (scene?.Opaque != null && card.CardId == 31) custom.Add(new { id = card.CardId, key });
    }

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
        salvaged = c.IsSalvaged, faction = c.Definition.FactionId, kind = c.Definition.Type, base_cost = c.KreditCost,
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
        auto = s.GetAutoPlayCards(),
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

    static object Run(CardDatabase db, Scene item, ulong seed, string mode, Dictionary<string, Profile> profiles)
    {
        scene = item;
        EmptyLiteral = false;
        events = []; calls = []; trace = []; stores = []; custom = [];
        var engine = new MatchEngine(db, [], [], seed);
        var api = engine.Api;
        var vm = api.Vm;
        var state = engine.State;
        var owner = (Side)item.Owner;
        var actorSide = (Side)item.Actor;
        bool draw = item.Event == "OnOtherCardDrawnFromDeck";
        bool spawn = item.Event == "OnOtherCardSpawnedInHand";
        bool discard = item.Event == "OnOtherCardDiscarded";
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
                bool child = draw && team == actorSide && j == 0;
                state.CreateWithId(child ? item.Child! : "fixture_unit", team, i + 6 + j, team.DeckOf(), j,
                                   isSalvaged: child && item.Salvaged);
            }
        }
        var zone = (CardLocation)item.Zone;
        var self = state.CreateWithId(item.Name, owner, 31, zone,
                                      zone == owner.HqOf() ? 2 : zone == CardLocation.BoardFrontline ? 0 :
                                      zone == CardLocation.Discard ? 0 : 3);
        if (zone == CardLocation.BoardFrontline) state.FrontlineOwner = owner;
        if (zone.IsBoard()) self.EnteredPlayOnTurn = 2;
        if (zone == CardLocation.Discard) self.EnteredPlayOnTurn = item.Case.EndsWith("expired", StringComparison.Ordinal) ? 7 : 8;
        if (item.Suppressed) self.Keywords.Add(Keyword.Suppressed);
        if (item.Opaque != null) api.JsonSetString(self, item.Opaque, "__probe_marker");
        foreach (var flag in item.Flags)
        {
            self.BlueprintVariables[flag] = "fixture_flag";
            if (!item.Case.EndsWith("absent", StringComparison.Ordinal))
                api.JsonSetBool(self, "fixture_flag", !item.Case.EndsWith("disabled", StringComparison.Ordinal));
        }
        bool play = item.Parent != null && (draw || spawn);
        var actor = item.Parent != null
            ? state.CreateWithId(item.Parent, actorSide, 51, play ? actorSide.HandOf() : CardLocation.Discard,
                                 play ? state.AllCards.Count(c => c.Location == actorSide.HandOf()) : 0)
            : state.ById(actorSide == owner ? 2 : 42)!;
        if (item.Full)
            for (int slot = state.AllCards.Count(c => c.Location == actorSide.HandOf()); slot < GameState.HandCapacity; ++slot)
                state.CreateWithId("fixture_unit", actorSide, 100 + slot, actorSide.HandOf(), slot);
        api.RefreshLocationStatus([Side.Left.HqOf(), Side.Right.HqOf(), CardLocation.BoardFrontline]);
        List<object> effects = [];
        List<string> requested = [];
        List<object> exile = [];
        api.ProbeExile(mode != "native", profiles, exile);
        if (mode is "spawn0" or "spawn1")
        {
            api.InstallTrial(mode, effects, requested);
            api.ProbeDetails(mode == "spawn1");
            if (mode == "spawn1" && play && spawn) api.ProbeHandId();
        }
        var before = State(state);
        bool handled = true;
        object? result;
        string fn;
        object?[] args;
        var ctx = new EffectContext { Engine = engine, State = state, Self = actor, Controller = actorSide };
        api.ProbePlaying = true;
        if (play)
        {
            fn = "PlayCard";
            args = [actor.CardId];
            handled = engine.CanPlay(actor, out _);
            result = handled && engine.PlayCard(actor);
        }
        else if (draw)
        {
            fn = "DrawCard";
            args = [item.Actor, item.Opening, actor.CardId];
            result = engine.DrawCard(actorSide, item.Opening, actor.CardId);
        }
        else if (spawn)
        {
            fn = "SpawnCardInHandBySide";
            args = [item.Actor, item.Child, actor.CardId, true, false, false, "", null, item.Salvaged ? 1 : 0, null];
            result = api.InvokeByName(fn, actor, args, ctx, out handled);
        }
        else
        {
            var target = discard ? state.ById(item.TargetSide == item.Owner ? 3 : 43)! : self;
            fn = item.Deck ? "DiscardCardFromDeck" : "DiscardCardFromHand";
            args = item.Deck ? [target, actor.CardId, item.Force, false] : [target, actor.CardId, false, item.Force];
            result = api.InvokeByName(fn, actor, args, ctx, out handled);
        }
        api.ProbePlaying = false;
        return new {
            scene, mode, fn, actor = actor.CardId, args = args.Select(Value).ToArray(), handled, custom, exile,
            result = Value(result), before, after = State(state), events, trace, calls, stores, requested, effects,
            pending = engine.Waiting, scripted = state.AllCards.Any(c => CardEffectScripts.TryGet(c.Name, out _)),
            db.VariantFallbacks,
            faults = vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
            diagnostics = state.UnimplementedCalls, vm.UnimplementedCalls, vm.UnsupportedOps,
            vm.ProgramsExecuted, vm.StepsExecuted
        };
    }
    static object Safely(CardDatabase db, Scene scene, ulong seed, string mode, Dictionary<string, Profile> profiles)
    {
        try { return Run(db, scene, seed, mode, profiles); }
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
        var profiles = request.Profiles.ToDictionary(p => p.Id, StringComparer.Ordinal);
        JsonSerializer.Serialize(Console.OpenStandardOutput(), new {
            restores, mode = request.Mode,
            cases = request.Scenes.Select(s => Safely(db, s, request.Seed, request.Mode, profiles))
        }, Json);
    }
}
