// Isolated Kismet VM probe. All contexts are synthetic, methods are the checked
// read-only instruction(s), no subscriptions, actual decks or old IR are loaded.
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

record Piece(int Owner, string Kind, int Zone, bool High);
record Binding(string Scope, string Var, string Type, int Value);
record Scene(string Key, int Active, Piece Self, Piece Other, int Current, int Override, bool Event,
             Binding[] Bindings, string[] Capture, string? Attribute, int SelfGiver, int OtherGiver,
             string? Compare);
record Input(ulong Seed, Scene[] Scenes);

namespace KLink.Bot.Cards
{
    public sealed partial class CardDatabase
    {
        internal static CardDatabase Fixtures()
        {
            string[] kinds = ["order", "location", "infantry", "tank", "fighter", "bomber", "artillery"];
            return new(kinds.ToDictionary(k => "probe_" + k, k => new CardDefinition {
                Name = "probe_" + k, Type = k, Defense = k == "location" ? 20 : 3, Attack = 2, Kredits = 1,
                OperationCost = 1
            }, StringComparer.Ordinal), new(StringComparer.Ordinal));
        }
    }
}

static class ReceiverProbe
{
    static List<int> pcs = [];
    static List<object> calls = [];
    static List<object> stores = [];
    static List<int?> used = [];

    static object? Val(object? raw) => raw switch {
        CardInstance c => new { id = c.CardId },
        IEnumerable<CardInstance> cards => cards.Select(Val).ToArray(),
        IEnumerable<int> ids => ids.ToArray(),
        object?[] values => values.Select(Val).ToArray(),
        int or string or bool or null => raw,
        _ => throw new InvalidDataException()
    };

    internal static void At(int pc) => pcs.Add(pc);
    internal static CardInstance? Use(CardInstance? card)
    {
        used.Add(card?.CardId);
        return card;
    }
    internal static void Call(string fn, object? recv, object?[] args, bool handled, object? result)
        => calls.Add(new { fn, recv = Val(recv), args = Val(args), handled, result = Val(result) });
    internal static void Write(string slot, object? value)
        => stores.Add(new { slot, value = Val(value) });

    static string Snapshot(GameState state) => JsonSerializer.Serialize(new {
        state.Turn, state.ActiveSide,
        cards = state.AllCards.Select(c => new {
            c.CardId, c.Owner, c.Name, c.Location, c.Attack, c.Defense, c.MaxDefense, c.OperationCost, c.KreditCost,
            target = c.CurrentTarget?.CardId, keywords = c.Keywords.ToArray(),
            abilities = c.ReceivedAbilitiesFromCards.ToDictionary(x => x.Key, x => x.Value.ToArray()),
            vars = c.BlueprintVariables.ToDictionary(x => x.Key, x => Val(x.Value))
        }).ToArray()
    });

    static object Run(CardDatabase db, Scene scene, ulong seed)
    {
        var engine = new MatchEngine(db, [], [], seed);
        var s = engine.State;
        var vm = engine.Api.Vm;
        s.Turn = 5;
        s.ActiveSide = (Side)scene.Active;
        foreach (var (side, id) in new[] { (Side.Left, 1), (Side.Right, 41) })
        {
            if (!(scene.Self.Kind == "location" && scene.Self.Owner == (int)side)
                && !(scene.Other.Kind == "location" && scene.Other.Owner == (int)side))
                s.CreateWithId("probe_location", side, id, side.HqOf(), 0);
            s.CreateWithId("probe_infantry", side, id + 1, side.HqOf(), 1);
            s.CreateWithId("probe_infantry", side, id + 2, side.HandOf(), 0);
            s.CreateWithId("probe_infantry", side, id + 3, side.DeckOf(), 0);
        }
        var decoy = s.CreateWithId("probe_artillery", Side.Left, 61, CardLocation.Discard, 0);
        CardInstance Create(Piece item, int id)
        {
            var c = s.CreateWithId("probe_" + item.Kind, (Side)item.Owner, id, (CardLocation)item.Zone,
                                   item.Kind == "location" ? 0 : 2);
            if (item.High)
            {
                c.Attack = 7;
                c.Defense = c.MaxDefense = 9;
                c.KreditCost = 103;
                c.OperationCost = 4;
                c.Keywords.Add(Keyword.Veteran);
            }
            return c;
        }
        var self = Create(scene.Self, 31);
        var other = Create(scene.Other, 51);
        if (scene.Attribute is not null)
        {
            self.ReceivedAbilitiesFromCards.Add(scene.Attribute, [scene.SelfGiver]);
            other.ReceivedAbilitiesFromCards.Add(scene.Attribute, [scene.OtherGiver]);
        }
        self.CurrentTarget = s.ById(scene.Current);
        if (scene.Override != 0) self.BlueprintVariables["targetOverride"] = s.ById(scene.Override);
        var locals = new Dictionary<string,object?>();
        foreach (var b in scene.Bindings)
        {
            object? value = b.Type switch {
                "ref" => s.ById(b.Value),
                "int" => b.Value,
                "list" => new List<int> { b.Value },
                _ => throw new InvalidDataException()
            };
            if (b.Scope == "local") locals.Add(b.Var, value);
            else if (b.Scope == "instance") self.BlueprintVariables.Add(b.Var, value);
            else throw new InvalidDataException();
        }
        var ctx = new EffectContext {
            Engine = engine, State = s, Self = self, Controller = self.Owner.Opposite(),
            Target = decoy, Trigger = scene.Event ? other : decoy,
            EventArgs = scene.Event ? [other] : [],
        };
        var program = KismetLibrary.Default!.FindLocalProgram("fixture", scene.Key)!;
        var before = Snapshot(s);
        pcs = [];
        calls = [];
        stores = [];
        used = [];
        var result = vm.RunLocalProgramMulti(program, ctx, locals, scene.Capture);
        // Contrast using the ordinary typed API. No dispatch rule is patched.
        object? alternative = null;
        if (scene.Compare is not null)
        {
            var side = engine.Api.GetOppositeSide(other.Owner);
            object? value = scene.Compare switch {
                "GetLocationCardBySide" => engine.Api.GetLocationCardBySide(side) is { } hq ?
                    new object?[] { hq, hq.CardId } : null,
                "IsSideActive" => engine.Api.IsSideActive(side),
                "EqualEqual_ByteByte" => side == self.Owner,
                _ => throw new InvalidDataException()
            };
            alternative = new { side = (int)side, value = Val(value) };
        }
        return new {
            scene.Key, pcs, calls, stores, used, alternative,
            result = result.ToDictionary(x => x.Key, x => Val(x.Value)),
            unchanged = before == Snapshot(s), s.Random.Seed, s.Random.ConsumedCount, actions = s.ActionLog.Count(),
            s.StopFurtherActions, vm.ProgramsExecuted, vm.StepsExecuted,
            faults = vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
            unsupported = vm.UnsupportedOps.Count + vm.UnimplementedCalls.Count + s.UnimplementedCalls.Count()
                        + db.VariantFallbacks
        };
    }

    static object TryRun(CardDatabase db, Scene scene, ulong seed)
    {
        try { return Run(db, scene, seed); }
        catch (Exception e) { return new { scene.Key, error = e.GetType().Name }; }
    }

    static void Main()
    {
        var options = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        var input = JsonSerializer.Deserialize<Input>(Console.OpenStandardInput(), options)!;
        KismetLibrary.Initialize("card-ir.json");
        var db = CardDatabase.Fixtures();
        if (KismetLibrary.Default?.CardCount != 1 || KismetLibrary.Default.Find("fixture") is not { } card
            || card.Steps.Count != 0 || card.Entrypoints.Count != 0
            || card.Locals.Count != input.Scenes.Select(s => s.Key).Distinct().Count())
            throw new InvalidDataException("unexpected scripts");
        JsonSerializer.Serialize(Console.OpenStandardOutput(),
                                 input.Scenes.Select(s => TryRun(db, s, input.Seed)), options);
    }
}
