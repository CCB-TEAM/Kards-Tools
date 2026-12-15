using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

// Only direct event invocation. No play legalizer, matchmaking, persistent cards or live sessions.
static class LegacyProbe
{
    record Case(int Index, string Key, string Name, string[] Inputs, int?[] Targets, bool Front,
                int[] Health, int Choice, bool Mirror, string? Field, int? Override, ulong Seed);
    static List<object> Calls = [];

    static object? Value(object? v) => v switch
    {
        CardInstance c => new {card=c.CardId},
        null or bool or int or string or byte or double or float => v,
        System.Collections.IEnumerable seq => seq.Cast<object?>().Select(Value).ToArray(),
        _ => throw new InvalidDataException("unexpected observation type")
    };

    public static object? Observe(CardApi api, KismetStep step, string name, object? receiver,
                                  object?[] args, EffectContext ctx, out bool handled)
    {
        var supplied = args.Select(Value).ToArray();
        var answer = api.InvokeByName(name, receiver, args, ctx, out handled);
        Calls.Add(new {pc=step.Index, name, handled, args=supplied, result=Value(answer)});
        return answer;
    }

    public static void Main()
    {
        var options = new JsonSerializerOptions { PropertyNamingPolicy=JsonNamingPolicy.SnakeCaseLower };
        var db = CardDatabase.Load(".");
        KismetLibrary.Initialize("entries.json");
        var library = KismetLibrary.Default ?? throw new InvalidDataException(KismetLibrary.LoadError);
        foreach (var sample in JsonSerializer.Deserialize<Case[]>(Console.In.ReadToEnd(), options)!)
        {
            try
            {
                var body = library.Find(sample.Key) ?? throw new InvalidDataException("entry not loaded");
                Console.WriteLine(JsonSerializer.Serialize(Run(sample, db, body), options));
            }
            catch (Exception e)
            {
                Console.WriteLine(JsonSerializer.Serialize(new {sample.Index, error=e.GetType().Name}, options));
            }
        }
    }

    static object Run(Case s, CardDatabase db, KismetCard body)
    {
        var engine = new MatchEngine(db, [], [], s.Seed);
        var g = engine.State;
        var own = s.Mirror ? Side.Right : Side.Left;
        var other = own.Opposite();
        g.ActiveSide = own;
        foreach (var (side, id) in new[] {(own, 1), (other, 41)})
        {
            g.CreateWithId("card_location_berlin", side, id, side.HqOf(), 0);
            g.SetHqDefense(side, MatchEngine.InitialHqDefense);
        }
        if (s.Front) g.FrontlineOwner = other;
        for (int j=0; j<2; j++)
        {
            bool front = s.Front && j==1;
            var unit = g.CreateWithId("card_unit_30th_regiment", other, 42+j,
                                      front ? CardLocation.BoardFrontline : other.HqOf(), front ? 0 : 1+j);
            unit.Defense = unit.MaxDefense = s.Health[j];
        }
        var source = g.CreateWithId(s.Key, own, 31, CardLocation.Discard, 0);
        source.ChooseOne = s.Choice;
        if (s.Field != null && s.Override is int value)
            source.BlueprintVariables[s.Field] = value;
        var ctx = new EffectContext {Engine=engine, State=g, Controller=own, Self=source};
        var bindings = new Dictionary<string, object?>();
        if (s.Inputs.Length != 2 || s.Targets.Length != 2) throw new InvalidDataException("expected two inputs");
        for (int j=0; j<2; j++)
            bindings.Add(s.Inputs[j], s.Targets[j] is int id
                ? g.ById(id) ?? throw new InvalidDataException("missing target") : null);

        object Snapshot() => new
        {
            own=g.HqDefense(own), other=g.HqDefense(other), front=(int)g.FrontlineOwner,
            units=g.AllCards.OrderBy(c=>c.CardId).Select(c=>new
            {
                id=c.CardId, owner=(int)c.Owner, zone=(int)c.Location, slot=c.LocationNumber, hp=c.Defense
            }).ToArray()
        };
        var before = Snapshot();
        var steps = body.Steps.ToList();
        var start = body.Entrypoints[s.Name];
        if (steps[0].Op=="pushFlow" && start != steps[0].Index)
        {
            steps.Insert(1, new KismetStep(-1, "jump", null, [], [], null, null, start, null, null));
            start = steps[0].Index;
        }
        var entry = new KismetProgram(steps, start);
        var vm = engine.Api.Vm;
        var logs = vm.StepTrace = [];
        var pcs = new List<int>();
        var guards = new List<object>();
        Calls = [];
        vm.SignatureObserver = (program, step, condition) =>
        {
            if (!ReferenceEquals(program, entry)) throw new InvalidDataException("nested event");
            pcs.Add(step.Index);
            if (step.Condition != null) guards.Add(new {pc=step.Index, value=Value(condition)});
        };
        var capture = steps.Where(v => v.DestinationVar != null && v.DestinationScope != "instance")
            .Select(v=>v.DestinationVar!).Concat(steps.SelectMany(v=>v.OutParams.Select(i=>v.Args[i].Var!)))
            .Concat(bindings.Keys).Distinct().ToArray();
        var values = vm.RunLocalProgramMulti(entry, ctx, bindings, capture);
        var warnings = logs.Where(x => x.Contains("[!")).ToArray();
        return new
        {
            s.Index, before, after=Snapshot(), pcs, guards, calls=Calls,
            variables=source.BlueprintVariables.Where(k=>k.Key.StartsWith("__class_"))
                .ToDictionary(k=>k.Key, k=>Value(k.Value)),
            values=values.ToDictionary(k=>k.Key, k=>Value(k.Value)),
            warnings=warnings.Length, damageWarnings=warnings.Count(w => w.Contains("[!] DamageCard ") && w.Contains("null")),
            vm.ProgramsExecuted, vm.StepsExecuted, vm.UnresolvedJumps, vm.StepLimitHits, vm.FaultedPrograms,
            vm.UnsupportedInstructions, vm.UnsupportedOps, vm.UnimplementedCalls, engineGaps=g.UnimplementedCalls
        };
    }
}
