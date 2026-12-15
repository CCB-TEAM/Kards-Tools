// Fresh offline engines for each arm. Only the exact receiver-checked
// instruction in the approved entry can return a different side.
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

record Profile(string Name, string Kind, string Faction, string Rarity, int Cost, int Attack,
               int Defense, int Operation, int Range, bool Select, string[] Keywords, string[] Triggers,
               string Entry, int Pc, string Receiver);
record Scene(string Name, string Case, int Owner, int Subject, int Active, bool Play,
             bool Destroy, bool Transfer, bool Grant, bool Full, bool Poor);
record Request(ulong Seed, Profile[] Profiles, Scene[] Scenes);

namespace KLink.Bot.Cards
{
    public sealed partial class CardDatabase
    {
        internal static CardDatabase Current(Profile p)
        {
            var definitions = new Dictionary<string, CardDefinition>(StringComparer.Ordinal) {
                [p.Name] = new() {
                    Name = p.Name, Type = p.Kind, Faction = p.Faction, FactionId = FactionIdOf(p.Faction),
                    Rarity = p.Rarity, Kredits = p.Cost, Attack = p.Attack, Defense = p.Defense,
                    OperationCost = p.Operation, Range = p.Range, Keywords = p.Keywords,
                    SelectTargetOnPlayedFromHand = p.Select, UsedTriggers = p.Triggers }
            };
            foreach (string key in new[] { "hq", "infantry", "foreign" })
            {
                bool hq = key == "hq";
                string faction = key == "foreign" ? "Germany" : "Japan";
                definitions.Add(key, new() { Name = key, Type = hq ? "location" : "infantry",
                    Faction = faction, FactionId = FactionIdOf(faction),
                    Attack = hq ? 0 : 4, Defense = hq ? 20 : 4, Kredits = hq ? 0 : 3, OperationCost = 1 });
            }
            return new(definitions, new(StringComparer.Ordinal));
        }
    }
}

static class Contexts
{
    static readonly Side[] Sides = [Side.Left, Side.Right];
    static readonly JsonSerializerOptions Options = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
    static List<object> calls = [], stores = [], events = [], trace = [], locals = [];
    static Profile profile = null!;
    static KismetProgram intended = null!;
    static KismetProgram current = null!;
    static Dictionary<KismetProgram, string> labels = null!;
    static bool candidate;
    static string phase = "";

    static object? Value(object? value) => value switch {
        CardInstance c => new { id = c.CardId },
        IEnumerable<CardInstance> cards => cards.Select(c => new { id = c.CardId }).ToArray(),
        IEnumerable<object?> items => items.Select(Value).ToArray(),
        int or bool or string or null => value,
        _ => throw new InvalidDataException("unmeasured output: " + value.GetType().Name)
    };
    internal static void At(KismetProgram program, EffectContext ctx, KismetStep step)
    {
        current = program;
        if (ctx.Self?.CardId != 31 || ctx.Self.Name != profile.Name || !labels.ContainsKey(program))
            throw new InvalidDataException("unexpected call context");
        if (step.Index >= 0) trace.Add(new { phase, entry = labels[program], pc = step.Index });
    }
    internal static object? Invoke(CardApi api, KismetStep step, string fn, object? receiver,
                                   object?[] args, EffectContext ctx, out bool handled)
    {
        if (fn is "GetAllActiveStaticCards" or "GetAllStaticCards" or "SpawnCardOnBattlefield")
            throw new InvalidDataException("requires independently verified pool");
        var program = current;
        bool explicitSite = fn == "GetOppositeSide" && step.Receiver is not null;
        var card = receiver as CardInstance;
        if (explicitSite && (!ReferenceEquals(program, intended) || !program.Steps.Any(s => ReferenceEquals(s, step))
            || step.Index != profile.Pc || step.Receiver!.Var != profile.Receiver
            || step.Receiver.Scope != "local" || ctx.Self?.CardId != 31 || ctx.Self.Name != profile.Name
            || card == null || card.Owner is not (Side.Left or Side.Right)
            || !ReferenceEquals(card, ctx.State.ById(card.CardId))))
            throw new InvalidDataException("unbound receiver");
        var original = api.InvokeByName(fn, receiver, args, ctx, out handled);
        bool changed = explicitSite && candidate;
        object? result = original;
        if (changed)
        {
            if (!handled || original is not int || args.Length != 1 || !step.OutParams.SequenceEqual([0]))
                throw new InvalidDataException("unexpected side contract");
            result = (int)api.GetOppositeSide(card!.Owner);
        }
        if (fn is "GetOppositeSide" or "GetLocationCardBySide" or "IsSideActive" or "IsLocationFull"
            or "HasCustomAbilityFromCard" or "DamageCard" or "GetTargetedCard" or "CustomAbilityAdd"
            or "GetSupportLineLocationBySide" or "LoseKreditSlot" or "GainKreditSlot")
            calls.Add(new { phase, entry = labels[program], pc = step.Index, fn, handled,
                self = ctx.Self?.CardId, receiver = card?.CardId, owner = (int?)card?.Owner,
                explicitSite, changed, original = Value(original), result = Value(result),
                inputs = args.Where((_, i) => !step.OutParams.Contains(i)).Select(Value).ToArray() });
        return result;
    }
    internal static void Store(KismetStep step, string slot, object? value)
    {
        if (step.Function is "GetOppositeSide" or "GetLocationCardBySide" or "IsSideActive" or "IsLocationFull"
            or "HasCustomAbilityFromCard" or "DamageCard" or "GetTargetedCard" or "GetPlayFromHandDamage"
            or "GetSupportLineLocationBySide")
            stores.Add(new { phase, pc = step.Index, fn = step.Function, slot, value = Value(value) });
    }
    internal static void Local(string fn, IReadOnlyDictionary<string, object?> values) =>
        locals.Add(new { phase, fn, outputs = values.ToDictionary(x => x.Key, x => Value(x.Value)) });
    static object State(GameState s) => new {
        active = (int)s.ActiveSide, s.Turn, front = (int)s.FrontlineOwner,
        spent = s.OperationKreditsSpentThisTurn, pending = s.StopFurtherActions,
        kredits = Sides.Select(s.Kredits).ToArray(), maximum = Sides.Select(s.MaxKredits).ToArray(),
        hq = Sides.Select(s.HqDefense).ToArray(), random = s.Random.ConsumedCount,
        cards = s.AllCards.OrderBy(c => c.CardId).Select(c => new {
            id = c.CardId, c.Name, owner = (int)c.Owner, origin = (int)c.OriginalOwner,
            zone = (int)c.Location, slot = c.LocationNumber, c.UnderEnemyControl,
            cost = c.KreditCost, c.Attack, c.Defense, c.MaxDefense, kind = c.Definition.Type,
            c.Definition.FactionId, c.Definition.UsedTriggers, select = c.SelectTargetOnPlayedFromHand,
            c.IsSuppressed, c.HasAttackedThisTurn, c.HasMovedThisTurn, c.HasBeenAttackedThisTurn,
            keywords = c.Keywords.Order(StringComparer.Ordinal).ToArray(),
            fields = c.CustomJson.ToDictionary(x => x.Key, x => new {
                type = (int)c.CustomJson.TypeOf(x.Key), value = x.Value }),
            abilities = c.ReceivedAbilitiesFromCards.ToDictionary(x => x.Key, x => x.Value.ToArray()),
            variables = c.BlueprintVariables.ToDictionary(x => x.Key, x => Value(x.Value)),
            target = c.CurrentTarget?.CardId
        }).ToArray()
    };

    sealed class Receipt(Action onExit) : IDisposable { public void Dispose() => onExit(); }
    internal static IDisposable Window(EffectContext ctx, string entry)
    {
        var before = State(ctx.State);
        int start = trace.Count;
        return new Receipt(() => events.Add(new { phase, entry, self = ctx.Self?.CardId, subject = ctx.Trigger?.CardId,
            start, end = trace.Count, before, after = State(ctx.State) }));
    }

    static object Run(Scene scene, ulong seed, bool corrected, bool bindDamage)
    {
        phase = "setup";
        candidate = corrected;
        calls = []; stores = []; events = []; trace = []; locals = [];
        var db = CardDatabase.Current(profile);
        var engine = new MatchEngine(db, [], [], seed);
        var api = engine.Api;
        var vm = api.Vm;
        var s = engine.State;
        List<object> effects = [];
        if (bindDamage) api.InstallTrial("damage", effects, []);
        var side = (Side)scene.Owner;
        s.ActiveSide = side;
        s.Turn = 7;
        foreach (var team in Sides)
        {
            int offset = team == Side.Left ? 0 : 40;
            s.SetMaxKredits(team, 12);
            s.SetKredits(team, scene.Poor && team == side ? profile.Cost - 1 : 12);
            s.CreateWithId("hq", team, offset + 1, team.HqOf(), 0);
            s.SetHqDefense(team, 20);
            s.CreateWithId("infantry", team, offset + 2, team.HqOf(), 1);
            s.CreateWithId("infantry", team, offset + 3, team.HandOf(), 0);
            s.CreateWithId("infantry", team, offset + 4, team.DeckOf(), 0);
            s.CreateWithId("foreign", team, offset + 5, team.HandOf(), 1);
        }
        bool order = profile.Kind == "order";
        var source = s.CreateWithId(scene.Name, side, 31,
            scene.Play ? side.HandOf() : order ? CardLocation.Discard : side.HqOf(), 2);
        var subject = scene.Subject == 0 ? null : s.ById(scene.Subject)!;
        if (scene.Full)
        {
            var owner = subject!.Owner;
            s.Move(subject, CardLocation.BoardFrontline, 0);
            s.FrontlineOwner = owner;
            for (int i = 1; i < GameState.HalfBoardCapacity; ++i)
                if (!s.Cards(owner, owner.HqOf()).Any(c => c.LocationNumber == i))
                    s.CreateWithId("infantry", owner, 60 + i, owner.HqOf(), i);
        }
        if (scene.Grant && !api.CustomAbilityAdd(subject!, "destruction", source))
            throw new InvalidDataException("marker unavailable");
        var before = State(s);
        var target = profile.Select ? subject : null;
        bool? canTarget = null, canPlay = null;
        bool played = false, transferred = false, targetPreserved = true;
        string rejection = "", targetRejection = "";
        api.ProbePlaying = true;
        if (scene.Play)
        {
            phase = "target";
            if (profile.Select)
            {
                var check = api.CanTarget(source, target);
                canTarget = check.Can;
                targetRejection = check.Reason;
            }
            targetPreserved = JsonSerializer.Serialize(before) == JsonSerializer.Serialize(State(s));
            phase = "guard";
            canPlay = engine.CanPlay(source, out rejection, target);
        }
        var guarded = State(s);
        if (canPlay == true && canTarget != false)
        {
            phase = "play";
            played = engine.PlayCard(source, target);
        }
        var playedState = State(s);
        if (scene.Transfer)
        {
            phase = "transfer";
            var old = subject!.Owner;
            transferred = engine.ChangeUnitOwnership(subject, old == Side.Left ? 42 : 2,
                old, old.Opposite(), CardLocation.NotAvailable, releaseControl: false);
        }
        s.ActiveSide = (Side)scene.Active;
        var prepared = State(s);
        if (scene.Destroy)
        {
            phase = "destroy";
            engine.Destroy(subject!, s.ById(subject!.Owner == Side.Left ? 42 : 2));
        }
        api.ProbePlaying = false;
        return new {
            candidate, scene, before, guarded, playedState, prepared, after = State(s),
            canTarget, canPlay, rejection, targetRejection, played, transferred, targetPreserved,
            trace, calls, stores, events, effects, locals,
            s.Random.Seed, vm.ProgramsExecuted, vm.StepsExecuted,
            faults = vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
            diagnostics = s.UnimplementedCalls, vm.UnimplementedCalls, vm.UnsupportedOps, db.VariantFallbacks,
            scripted = CardEffectScripts.TryGet(source.Name, out _)
        };
    }

    static object TryRun(Scene scene, ulong seed, bool corrected, bool bindDamage = true)
    {
        try { return Run(scene, seed, corrected, bindDamage); }
        catch (Exception error) { return new { scene, error = error.GetType().Name, error.Message }; }
    }

    static void Main()
    {
        var input = JsonSerializer.Deserialize<Request>(Console.OpenStandardInput(), Options)!;
        KismetLibrary.Initialize("card-ir.json");
        var lib = KismetLibrary.Default ?? throw new InvalidDataException(KismetLibrary.LoadError);
        if (lib.CardCount != input.Profiles.Length) throw new InvalidDataException("unexpected card count");
        var receipts = new List<object>();
        foreach (var p in input.Profiles)
        {
            profile = p;
            var ir = lib.Find(p.Name)!;
            if (ir.Name != p.Name) throw new InvalidDataException();
            var restored = LegacyProbe.RestoreDispatchReturns(lib, ir);
            labels = new(ReferenceEqualityComparer.Instance);
            foreach (string key in ir.ProgramNames) labels.Add(lib.FindProgram(p.Name, key)!, key);
            foreach (string key in ir.Locals.Keys) labels.Add(lib.FindLocalProgram(p.Name, key)!, key);
            intended = lib.FindProgram(p.Name, p.Entry) ?? throw new InvalidDataException("no entry");
            foreach (var scene in input.Scenes.Where(s => s.Name == p.Name))
                receipts.Add(new { restored, original = TryRun(scene, input.Seed, false),
                    explicitReceiver = TryRun(scene, input.Seed, true),
                    nativeOriginal = p.Kind == "order" ? TryRun(scene, input.Seed, false, false) : null,
                    nativeReceiver = p.Kind == "order" ? TryRun(scene, input.Seed, true, false) : null });
        }
        JsonSerializer.Serialize(Console.OpenStandardOutput(), receipts, Options);
    }
}
