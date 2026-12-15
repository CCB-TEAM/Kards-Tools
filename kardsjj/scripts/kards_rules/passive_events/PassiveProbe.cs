// Real KLink query entry points, in fresh, offline states. Only checked current
// method bodies are loaded. No game session, replay, legacy card IR or deck.
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

record Profile(string Name, string Kind, string Faction, string Rarity, int Cost, int Attack,
               int Defense, bool Select, string[] Keywords);
record Piece(string Name, int Id, int Owner, int Zone, int Slot, int Damage, bool Attacked,
             Dictionary<string, JsonElement>? Fields, string? Ability);
record Scene(string Name, string Query, int Owner, int? Target, int Spent, bool Prior, Piece[] Cards);
record Input(ulong Seed, Profile[] Profiles, Scene[] Scenes);

namespace KLink.Bot.Cards
{
    public sealed partial class CardDatabase
    {
        internal static CardDatabase Current(Profile[] profiles) => new(
            profiles.ToDictionary(p => p.Name, p => new CardDefinition {
                Name = p.Name, Type = p.Kind, Faction = p.Faction, FactionId = FactionIdOf(p.Faction),
                Rarity = p.Rarity, Kredits = p.Cost, Attack = p.Attack, Defense = p.Defense,
                Keywords = p.Keywords, SelectTargetOnPlayedFromHand = p.Select
            }, StringComparer.Ordinal), new(StringComparer.Ordinal));
    }
}

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal bool ProbeHand(CardInstance self, CardInstance other) => IsHandTargetValid(self, other);
    }
}

static class PassiveProbe
{
    static List<int> trace = [];
    static List<object> writes = [];
    static List<object> returns = [];

    // Preserve the type of a card reference, even when the id equals a cost.
    static object? Value(object? raw) => raw switch {
        CardInstance c => new { id = c.CardId },
        IEnumerable<CardInstance> cards => cards.Select(c => new { id = c.CardId }).ToArray(),
        IEnumerable<int> numbers => numbers.ToArray(),
        int or string or bool or null => raw,
        _ => throw new InvalidDataException("unsupported query value")
    };
    internal static void At(int pc) => trace.Add(pc);
    internal static void Write(int pc, string fn, object? receiver, string slot, object? value) =>
        writes.Add(new { pc, fn, receiver = (receiver as CardInstance)?.CardId, slot, value = Value(value) });
    internal static void Result(string fn, IReadOnlyDictionary<string, object?> outputs) =>
        returns.Add(new { fn, outputs = outputs.ToDictionary(x => x.Key, x => Value(x.Value)) });

    static object Snapshot(GameState s) => new {
        active = (int)s.ActiveSide, s.Turn, front = (int)s.FrontlineOwner,
        spent = s.OperationKreditsSpentThisTurn,
        credits = new[] { s.Kredits(Side.Left), s.Kredits(Side.Right) },
        hq = new[] { s.HqDefense(Side.Left), s.HqDefense(Side.Right) },
        cards = s.AllCards.Select(c => new {
            id = c.CardId, c.Name, owner = (int)c.Owner, zone = (int)c.Location, slot = c.LocationNumber,
            cost = c.KreditCost, c.Attack, c.Defense, c.MaxDefense, kind = c.Definition.Type,
            c.Definition.FactionId, c.Definition.RarityId, select = c.SelectTargetOnPlayedFromHand,
            attacked = c.HasBeenAttackedThisTurn, keywords = c.Keywords.Order(StringComparer.Ordinal).ToArray(),
            fields = c.CustomJson.ToDictionary(x => x.Key, x => new { type = (int)c.CustomJson.TypeOf(x.Key),
                                                                       value = x.Value }),
            abilities = c.ReceivedAbilitiesFromCards.ToDictionary(x => x.Key, x => x.Value.ToArray()),
            variables = c.BlueprintVariables.ToDictionary(x => x.Key, x => Value(x.Value)),
            target = c.CurrentTarget?.CardId
        }).ToArray()
    };

    static object Run(CardDatabase db, Scene scene, ulong seed)
    {
        var engine = new MatchEngine(db, [], [], seed);
        var api = engine.Api;
        var vm = api.Vm;
        var s = engine.State;
        var side = (Side)scene.Owner;
        s.ActiveSide = side;
        s.Turn = 7;
        foreach (var team in new[] { Side.Left, Side.Right })
        {
            s.SetMaxKredits(team, 12);
            s.SetKredits(team, 12);
        }
        foreach (var item in scene.Cards)
        {
            var c = s.CreateWithId(item.Name, (Side)item.Owner, item.Id, (CardLocation)item.Zone, item.Slot);
            c.Defense -= item.Damage;
            c.HasBeenAttackedThisTurn = item.Attacked;
            if (item.Ability is not null) c.ReceivedAbilitiesFromCards.Add(item.Ability, [31]);
            if (item.Fields is not null)
            {
                foreach (var (key, value) in item.Fields)
                    switch (value.ValueKind)
                    {
                        case JsonValueKind.True:
                        case JsonValueKind.False: api.JsonSetBool(c, key, value.GetBoolean()); break;
                        case JsonValueKind.Number: api.JsonSetInt(c, key, value.GetInt32()); break;
                        case JsonValueKind.String: c.CustomJson[key] = value.GetString()!; break;
                        default: throw new InvalidDataException();
                    }
            }
            if (c.Location == CardLocation.BoardFrontline) s.FrontlineOwner = c.Owner;
            if (c.Definition.IsLocationCard) s.SetHqDefense(c.Owner, c.Defense);
        }
        s.AddOperationKreditsSpentThisTurn(scene.Spent);
        var source = s.ById(31)!;
        var target = scene.Target is int id ? s.ById(id) : null;
        if (scene.Prior) source.BlueprintVariables["targetOverride"] = source;
        var before = Snapshot(s);
        var ctx = new EffectContext { Engine = engine, State = s, Controller = side, Self = source, Target = target };
        var program = KismetLibrary.Default!.FindLocalProgram(source.Name, scene.Query);
        trace = [];
        writes = [];
        returns = [];
        bool handled = true;
        object? result;
        switch (scene.Query)
        {
            case "CanPlayFromHand":
                result = api.CanPlayFromHandOn(source, target);
                break;
            case "IsValidHandTarget":
                result = api.ProbeHand(source, target ?? throw new InvalidDataException());
                break;
            case "GetPlayFromHandDamage":
                result = api.InvokeByName(scene.Query, source, [target], ctx, out handled);
                break;
            default: throw new InvalidDataException();
        }
        return new {
            scene.Name, scene.Query, scene.Target, before,
            unchanged = JsonSerializer.Serialize(before) == JsonSerializer.Serialize(Snapshot(s)),
            entry = program?.Entry, length = program?.Steps.Count, handled, result, returns, trace, writes,
            s.Random.Seed, s.Random.ConsumedCount, pending = s.StopFurtherActions, actions = s.ActionLog.Count(),
            faults = vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
            diagnostics = s.UnimplementedCalls, vm.UnimplementedCalls, vm.UnsupportedOps, db.VariantFallbacks,
            vm.ProgramsExecuted, vm.StepsExecuted, scripted = CardEffectScripts.TryGet(source.Name, out _)
        };
    }

    static object Try(CardDatabase db, Scene scene, ulong seed)
    {
        try { return Run(db, scene, seed); }
        catch (Exception e) { return new { scene.Name, scene.Query, error = e.GetType().Name }; }
    }

    static void Main()
    {
        var options = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        var input = JsonSerializer.Deserialize<Input>(Console.OpenStandardInput(), options)!;
        KismetLibrary.Initialize("card-ir.json");
        var db = CardDatabase.Current(input.Profiles);
        if (KismetLibrary.Default?.CardCount != input.Scenes.Select(s => s.Name).Distinct().Count())
            throw new InvalidDataException("unexpected scripts");
        var cases = input.Scenes.Select(s => Try(db, s, input.Seed)).ToArray();
        JsonSerializer.Serialize(Console.OpenStandardOutput(), cases, options);
    }
}
