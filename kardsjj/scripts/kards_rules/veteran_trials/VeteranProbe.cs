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
               bool WaitForHandTarget, bool[] ChoiceTargets, string[] Observers);
record Scene(string Name, string Mode, int Owner, string Zone, string? Witness, bool Enabled);
record Input(ulong Seed, Profile[] Profiles, string[] Programs, Scene[] Cases);

namespace KLink.Bot.Cards
{
    public sealed partial class CardDatabase
    {
        internal static CardDatabase Current(Profile[] profiles, Scene scene)
        {
            var entries = profiles.Where(p => scene.Mode != "missing" || p.Id != scene.Name + "_vet")
                .ToDictionary(p => p.Id, p => new CardDefinition
                {
                    Name = p.Id, Type = p.Stats.Kind, Faction = p.Stats.Faction,
                    FactionId = FactionIdOf(p.Stats.Faction), CardSet = p.Stats.CardSet,
                    Rarity = p.Stats.Rarity, Range = p.Stats.Range, Kredits = p.Stats.Cost,
                    Attack = p.Stats.Attack, Defense = p.Stats.Defense, OperationCost = p.Stats.OperationCost,
                    Keywords = p.Keywords, HeavyArmor = p.HeavyArmor, EffectType = p.EffectType,
                    TargetTax = p.TargetTax, Cipher = p.Cipher, InnateAbilities = p.InnateAbilities,
                    SelectTargetOnPlayedFromHand = p.SelectTarget, WaitForHandTarget = p.WaitForHandTarget,
                    ChooseOneOptionCount = p.ChoiceTargets.Length, ChooseOneSelectTargets = p.ChoiceTargets,
                    // Registration is a separate, explicitly inferred experimental condition.
                    UsedTriggers = scene.Enabled && scene.Witness == p.Id ? p.Observers : []
                }, StringComparer.Ordinal);
            entries.Add("fixture_hq", new CardDefinition { Name = "fixture_hq", Type = "location", Defense = 20 });
            return new CardDatabase(entries, new(StringComparer.Ordinal));
        }
    }
}

namespace KLink.Bot.Engine
{
    public sealed partial class MatchEngine
    {
        internal bool Waiting => _pendingSelections is { Count: > 0 } || _waitPlayContinuations.Count > 0
                                 || State.StopFurtherActions;
    }
}

static class VeteranProbe
{
    static List<object> trace = [];
    static object Unit(CardApi api, CardInstance c) => new {
        id = c.CardId, c.Name, owner = (int)c.Owner, zone = (int)c.Location, slot = c.LocationNumber,
        c.Attack, c.Defense, c.MaxDefense, cost = c.TotalKreditCost, operation = c.TotalOperationCost,
        c.HeavyArmor, c.EffectType, c.EnteredPlayOnTurn, c.HasMovedThisTurn, c.AttacksThisTurn,
        words = c.Keywords.Order(StringComparer.Ordinal).ToArray(), flag = api.JsonGetBool(c, "veteran"),
        abilities = c.ReceivedAbilitiesFromCards.ToDictionary(p => p.Key, p => p.Value.ToArray())
    };

    internal static void Trigger(EffectContext ctx, string name)
        => trace.Add(new { kind = "event", source = ctx.Self?.CardId, target = ctx.Trigger?.CardId, name });

    internal static void Advanced(CardApi api, CardInstance card, CardDefinition variant)
        => trace.Add(new { kind = "upgrade", source = card.CardId, variant = variant.Name, unit = Unit(api, card) });

    internal static void Step(EffectContext ctx, KismetStep step)
    {
        if (step.Index >= 0)
            trace.Add(new { kind = "step", source = ctx.Self?.CardId, pc = step.Index, fn = step.Function });
    }

    internal static void Written(EffectContext ctx, KismetStep step, object? receiver, object result, object? stored)
    {
        if (step.Function is "getHasVeteranUpgrade" or "IsVeteran")
            trace.Add(new { kind = "result", source = ctx.Self?.CardId, receiver = (receiver as CardInstance)?.CardId,
                            fn = step.Function, pc = step.Index, value = result as bool?, slot = stored as bool? });
    }

    internal static void Unwritten(EffectContext ctx, KismetStep step)
        => trace.Add(new { kind = "unwritten", source = ctx.Self?.CardId, fn = step.Function, pc = step.Index });

    static object Observe(Input data, Scene scene)
    {
        trace = [];
        var db = CardDatabase.Current(data.Profiles, scene);
        var engine = new MatchEngine(db, [], [], data.Seed);
        var s = engine.State;
        var api = engine.Api;
        var vm = api.Vm;
        var owner = (Side)scene.Owner;
        s.Turn = 7;
        s.ActiveSide = owner;
        foreach (var (side, id) in new[] { (Side.Left, 1), (Side.Right, 41) })
        {
            s.SetMaxKredits(side, 12);
            s.SetKredits(side, 12);
            s.CreateWithId("fixture_hq", side, id, side.HqOf(), 0);
            s.SetHqDefense(side, 20);
        }
        bool hand = scene.Zone == "hand", front = scene.Zone == "front";
        if (front) s.FrontlineOwner = owner;
        var target = s.CreateWithId(scene.Name, owner, 31, hand ? owner.HandOf() :
            front ? CardLocation.BoardFrontline : owner.HqOf(), hand || front ? 0 : 1);
        if (!hand) target.EnteredPlayOnTurn = 6;
        if (scene.Mode == "dead") target.Defense = 0;
        CardInstance? witness = null;
        if (scene.Witness is not null)
        {
            bool order = scene.Mode == "order";
            var side = scene.Mode == "opponent" ? owner.Opposite() : owner;
            witness = s.CreateWithId(scene.Witness, side, 32, order ? side.HandOf() : side.HqOf(),
                                     order ? 0 : hand || front || side != owner ? 1 : 2);
            if (!order) witness.EnteredPlayOnTurn = 6;
            if (scene.Mode == "deploy") api.MakeVeteran(witness);
        }
        if (scene.Mode == "advanced_move") api.MakeVeteran(target);
        if (scene.Mode == "move" && !scene.Enabled)
            s.SetKredits(owner, Math.Max(0, target.TotalOperationCost - 1));
        var ctx = new EffectContext { Engine = engine, State = s, Controller = owner, Self = target };
        object? Query(string name)
        {
            var result = api.InvokeByName(name, target, [], ctx, out bool handled);
            if (!handled) throw new InvalidDataException("unhandled");
            return result;
        }
        object Snapshot() => new {
            target = Unit(api, target), witness = witness is null ? null : Unit(api, witness),
            has = Query("getHasVeteranUpgrade") as bool?, veteran = Query("IsVeteran") as bool?,
            lookup = (Query("getStaticVeteranUpgrade") as CardInstance)?.Definition.Name,
            front = (int)s.FrontlineOwner, active = (int)s.ActiveSide, credits = s.Kredits(owner),
            enemy = s.Kredits(owner.Opposite()), hq = new[]{ s.HqDefense(owner), s.HqDefense(owner.Opposite()) },
            cursor = s.Random.ConsumedCount, seed = s.Random.Seed, actions = s.ActionLog.Count,
            cards = s.AllCards.OrderBy(c => c.CardId).Select(c => c.CardId).ToArray(),
            restrictions = s.GameplayRestrictions.Count, effects = s.GameplaySideEffects.Count
        };
        var setup = trace;
        trace = [];
        var moved = new List<object>();
        var created = new List<CardInstance>();
        s.CardMoved += (card, old, _, _, _) =>
            moved.Add(new { card.CardId, from = (int)old, destination = (int)card.Location, slot = card.LocationNumber });
        s.CardCreated += card => created.Add(card);
        int previous = s.ActionLog.Count;
        var before = Snapshot();
        bool acted = false;
        string? error = null;
        object? second = null;
        try
        {
            switch (scene.Mode)
            {
                case "move": case "advanced_move": acted = engine.MoveUnit(target, 0); break;
                case "order": acted = engine.PlayCard(witness!, target); break;
                case "deploy": acted = engine.PlayCard(target); break;
                case "lookup": break;
                default: api.MakeVeteran(target); break;
            }
        }
        catch (Exception ex) { error = ex.GetType().Name; }
        var after = Snapshot();
        int span = trace.Count;
        if (scene.Mode is "direct" or "dead" or "missing")
        {
            api.MakeVeteran(target);
            second = Snapshot();
        }
        return new {
            scene, before, after, second, span, acted, error, setup, trace, moved,
            created = created.Select(c => Unit(api, c)).ToArray(), db.VariantFallbacks, engine.Waiting,
            faults = vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
            vm.UnimplementedCalls, vm.UnsupportedOps, vm.ProgramsExecuted, state_issues = s.UnimplementedCalls,
            actions = s.ActionLog.Skip(previous).SelectMany(a => a.SubActions).Select(a => a.Name).ToArray()
        };
    }

    public static void Main()
    {
        var snake = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        var input = JsonSerializer.Deserialize<Input>(Console.OpenStandardInput(), snake)!;
        KismetLibrary.Initialize("programs.json");
        var library = KismetLibrary.Default ?? throw new InvalidDataException();
        if (library.CardCount != input.Programs.Length ||
            input.Profiles.Any(p => CardEffectScripts.TryGet(p.Id, out _))) throw new InvalidDataException("manual script");
        var restores = new Dictionary<string, Dictionary<string, int>>();
        foreach (var name in input.Programs)
        {
            var ir = library.Find(name);
            if (ir is null || ir.Name != name) throw new InvalidDataException("program lookup");
            restores.Add(name, LegacyProbe.RestoreDispatchReturns(library, ir));
        }
        var cases = new List<object>();
        foreach (var scene in input.Cases)
        {
            try { cases.Add(Observe(input, scene)); }
            catch (Exception ex) { cases.Add(new { scene, error = ex.GetType().Name }); }
        }
        JsonSerializer.Serialize(Console.OpenStandardOutput(), new { restores, cases }, snake);
    }
}
