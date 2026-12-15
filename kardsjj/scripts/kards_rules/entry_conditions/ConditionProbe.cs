using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

// Compiled in a private folder against the pinned independent source tree.
// Trial inputs are explicit. No hand-play legalizer or automatic deck builder.
static class LegacyProbe
{
    record Sample(int Index, string Alias, string Name, int Choice, int?[] Targets,
                  int[] Health, int HqSlot, string Mode, ulong Seed);

    public static void Main()
    {
        var options = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        var db = CardDatabase.Load(".");
        KismetLibrary.Initialize("sources.json");
        var library = KismetLibrary.Default ?? throw new InvalidDataException(KismetLibrary.LoadError);
        var cases = JsonSerializer.Deserialize<Sample[]>(Console.In.ReadToEnd(), options)!;
        foreach (var sample in cases)
        {
            try
            {
                var body = library.Find(sample.Alias) ?? throw new InvalidDataException("Missing entry");
                Console.WriteLine(JsonSerializer.Serialize(Run(sample, db, body), options));
            }
            catch (Exception ex)
            {
                Console.WriteLine(JsonSerializer.Serialize(new {sample.Index, error=ex.GetType().Name}, options));
            }
        }
    }

    static object Run(Sample s, CardDatabase db, KismetCard body)
    {
        var engine = new MatchEngine(db, [], [], s.Seed);
        var g = engine.State;
        g.ActiveSide = Side.Left;
        foreach (var (side, id) in new[] { (Side.Left, 1), (Side.Right, 41) })
        {
            g.SetMaxKredits(side, 12);
            g.SetKredits(side, 12);
            if (s.HqSlot == 1)
                g.CreateWithId("card_unit_30th_regiment", side, id + 4, side.HqOf(), 0);
            g.CreateWithId("card_location_berlin", side, id, side.HqOf(), s.HqSlot);
            g.SetHqDefense(side, MatchEngine.InitialHqDefense);
        }
        for (var i = 0; i < s.Health.Length; i++)
        {
            var u = g.CreateWithId("card_unit_30th_regiment", Side.Right, 42+i, Side.Right.HqOf(), s.HqSlot+1+i);
            u.Defense = u.MaxDefense = s.Health[i];
        }
        bool moved = s.Name == "OnMoveToFrontline";
        bool order = db.Find(s.Alias)!.IsOrder;
        var location = moved ? CardLocation.BoardFrontline : order ? CardLocation.Discard : Side.Left.HqOf();
        if (moved) g.FrontlineOwner = Side.Left;
        var source = g.CreateWithId(s.Alias, Side.Left, 31, location, moved || order ? 0 : s.HqSlot+1);
        source.ChooseOne = s.Choice;
        var context = new EffectContext { Engine = engine, State = g, Controller = Side.Left, Self = source };
        object Board() => new
        {
            hq = new[] {g.HqDefense(Side.Left), g.HqDefense(Side.Right)},
            units = g.AllCards.OrderBy(c => c.CardId).Select(c => new
            {
                id = c.CardId, c.Name, owner = (int)c.Owner, zone = (int)c.Location,
                slot = c.LocationNumber, c.Defense,
                abilities = c.ReceivedAbilitiesFromCards.ToDictionary(v => v.Key, v => v.Value.ToArray())
            }).ToArray()
        };
        var before = Board();
        var evidence = new List<object>();
        engine.Api.InstallTrial(s.Mode, evidence, []);
        var vm = engine.Api.Vm;
        var trace = vm.StepTrace = [];
        var pcs = new List<int>();
        var nested = new List<int>();
        var conditions = new List<object>();
        int start = body.Entrypoints[s.Name];
        var steps = body.Steps.ToList();
        if (steps[0].Op == "pushFlow" && start != steps[0].Index)
        {
            steps.Insert(1, new KismetStep(-1, "jump", null, [], [], null, null, start, null, null));
            start = steps[0].Index;
        }
        var entry = new KismetProgram(steps, start);
        vm.EntryObservation = (program, step, condition) =>
        {
            if (!ReferenceEquals(program, entry)) { nested.Add(step.Index); return; }
            pcs.Add(step.Index);
            if (step.Condition != null) conditions.Add(new { pc=step.Index, value=condition });
        };
        var bindings = new Dictionary<string,object?>();
        if (moved)
        {
            bindings.Add("__input_0", false);
            bindings.Add("__input_1", 0);
        }
        else
        {
            if (s.Targets.Length != 2) throw new InvalidDataException("Require both explicit slots");
            for (int i = 0; i < 2; i++)
                bindings.Add(i == 0 ? "K2Node_Event_targetCard" : "__input_1",
                    s.Targets[i] is int id ? g.ById(id) ?? throw new InvalidDataException("Missing object") : null);
        }
        var capture = steps.Select(x => x.DestinationVar).OfType<string>()
            .Concat(steps.SelectMany(v => v.OutParams.Select(i => v.Args[i].Var!)))
            .Concat(bindings.Keys).Distinct().ToArray();
        engine.Api.ProbePlaying = true;
        var values = vm.RunLocalProgramMulti(entry, context, bindings, capture);
        engine.Api.ProbePlaying = false;
        object? Simplify(object? value) => value switch
        {
            CardInstance c => new { card=c.CardId },
            null or int or bool or double or float or string or byte => value,
            System.Collections.IEnumerable seq => seq.Cast<object?>().Select(Simplify).ToArray(),
            _ => throw new InvalidDataException("Unknown result type")
        };
        return new
        {
            s.Index, before, after = Board(), pcs, nested, conditions, evidence, moves = engine.Api.ObservedMoves,
            values = values.ToDictionary(x => x.Key, x => Simplify(x.Value)),
            warnings = trace.Where(x => x.Contains("[!")).Select(x => x.Trim()).ToArray(),
            vm.ProgramsExecuted, vm.StepsExecuted, vm.UnresolvedJumps, vm.StepLimitHits, vm.FaultedPrograms,
            vm.UnsupportedInstructions, vm.UnsupportedOps, vm.UnimplementedCalls, engineGaps = g.UnimplementedCalls
        };
    }
}

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal List<object> ObservedMoves { get; } = [];
    }
}
