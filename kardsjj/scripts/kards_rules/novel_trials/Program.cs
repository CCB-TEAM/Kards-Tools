// A single fresh scene per direct entry. No effect library is installed on
// the engine. In particular no old rules may fire on the source or fixtures.
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

var options = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
var db = CardDatabase.Load(".");
var ir = KismetLibrary.Load("entry.json");
if (KismetLibrary.Default is not null) throw new InvalidDataException("Unexpected global library");
var trials = JsonSerializer.Deserialize<Trial[]>(Console.In.ReadToEnd(), options)!;
foreach (var trial in trials)
{
    try
    {
        Console.WriteLine(JsonSerializer.Serialize(Run(trial), options));
    }
    catch (Exception error)
    {
        Console.WriteLine(JsonSerializer.Serialize(new { trial.Index, error = error.GetType().Name, error.Message }, options));
    }
}

object Run(Trial trial)
{
    var card = ir.Find(trial.Source) ?? throw new InvalidDataException("Missing candidate");
    var engine = new MatchEngine(db, [], [], trial.Seed);
    var vm = engine.Api.Vm;
    var g = engine.State;
    var actor = g.ActiveSide = trial.Mirror ? Side.Right : Side.Left;
    foreach (var (side, id) in new[] { (Side.Left, 1), (Side.Right, 41) })
    {
        g.SetMaxKredits(side, 12);
        g.SetKredits(side, 12);
        g.CreateWithId("card_location_berlin", side, id, side.HqOf(), 0);
        g.SetHqDefense(side, MatchEngine.InitialHqDefense);
        for (int i = 1; i <= 2; ++i)
        {
            var unit = g.CreateWithId("card_unit_30th_regiment", side, id + i, side.HqOf(), i);
            unit.Attack = (side == Side.Left ? 0 : 2) + i;
            unit.Defense = unit.MaxDefense = 9;  // Keep target death out of this trial.
        }
    }
    g.SetKredits(actor, trial.Kredits);
    var location = trial.Entry switch
    {
        "OnPlayedFromHand" when !trial.Insufficient =>
            trial.IsOrder ? CardLocation.Discard : actor.HqOf(),
        "OnMoveToFrontline" => CardLocation.BoardFrontline,
        _ => actor.HandOf()
    };
    if (location == CardLocation.BoardFrontline) g.FrontlineOwner = actor;
    var source = g.CreateWithId(trial.Source, actor, 31, location, location == actor.HqOf() ? 3 : 0);
    if (source.TotalKreditCost != trial.Cost || source.Definition.IsOrder != trial.IsOrder)
        throw new InvalidDataException("Incorrect fixture definition");

    object Board() => new
    {
        kredits = g.Kredits(actor),
        hq = new[] {g.HqDefense(Side.Left), g.HqDefense(Side.Right)},
        actions = g.ActionLog.Count,
        pieces = g.AllCards.OrderBy(c => c.CardId).ToDictionary(c => c.CardId, c => new
        {
            c.Attack, c.Defense, zone = (int)c.Location, side = (int)c.Owner,
            abilities = c.ReceivedAbilitiesFromCards.ToDictionary(p => p.Key, p => p.Value.ToArray())
        })
    };
    var before = Board();
    bool? canPlay = null, played = null;
    string reason = "";
    var slots = new Dictionary<string, object?>(StringComparer.Ordinal);
    var trace = vm.StepTrace = [];
    if (trial.Insufficient)
    {
        if (trial.Entry != "OnPlayedFromHand" || trial.Kredits >= trial.Cost)
            throw new InvalidDataException("Invalid credit control");
        // This is the only case that goes through the play gate. It must stop
        // before a target or effect can be selected.
        canPlay = engine.CanPlay(source, out reason);
        if (canPlay == false) played = engine.PlayCard(source);
    }
    else
    {
        var bindings = new Dictionary<string, object?>(StringComparer.Ordinal);
        if (trial.Arguments.Length != trial.Inputs.Length)
            throw new InvalidDataException("An argument was omitted");
        for (var n = 0; n < trial.Inputs.Length; n++)
        {
            var value = trial.Arguments[n];
            // Null is an explicit argument, it never borrows the first target.
            object? argument = trial.Entry == "OnMoveToFrontline"
                ? n == 0 ? value.GetBoolean() : value.GetInt32()
                : value.ValueKind == JsonValueKind.Null ? null
                : g.ById(value.GetInt32()) ?? throw new InvalidDataException("Missing fixture target");
            bindings.Add(trial.Inputs[n], argument);
        }
        var context = new EffectContext { Engine = engine, State = g, Self = source, Controller = actor };
        var program = Entry(card, trial.Entry);
        var result = vm.RunLocalProgramMulti(program, context, bindings, trial.Capture);
        foreach (var (name, value) in result)
            slots.Add(name, value is CardInstance obj ? new { card = obj.CardId } : value);
    }
    var pcs = trace.Where(line => line.StartsWith("pc=", StringComparison.Ordinal))
                   .Select(line => int.Parse(line.Split(' ')[1].AsSpan(2))).ToArray();
    return new
    {
        trial.Index, before, after = Board(), canPlay, played, reason, slots, pcs,
        events = g.ActionLog.SelectMany(a => a.SubActions).Select(ev => new
        {
            ev.Name,
            fields = ev.Values.Where(v => v.Name is "cardID" or "attackerCardID" or "damage"
                                                        or "giverID" or "ability")
                .ToDictionary(v => v.Name, v => v.Name == "ability" ? (object?)v.Text : v.Value)
        }).ToArray(),
        warnings = trace.Where(line => line.Contains("[!")).Select(line => line.Trim()).ToArray(),
        engineGaps = g.UnimplementedCalls, vmGaps = vm.UnimplementedCalls, vm.UnsupportedOps,
        vm.ProgramsExecuted, vm.StepsExecuted, vm.FaultedPrograms, vm.UnresolvedJumps,
        vm.UnsupportedInstructions, vm.StepLimitHits
    };
}

static KismetProgram Entry(KismetCard card, string name)
{
    if (card.Locals.TryGetValue(name, out var local)) return new(local, local[0].Index);
    int pc = card.Entrypoints[name];
    if (card.Steps[0] is not {Op: "pushFlow", Index: 0} || pc == 0)
        return new(card.Steps, pc);
    // Restore the graph's original push. Only the dispatch to the selected
    // entry is synthetic. Keep all real addresses, including backward jumps
    // and the actual return, and compare every executed offset in Python.
    var steps = card.Steps.ToList();
    steps.Insert(1, new KismetStep(-1, "jump", null, [], [], null, null, pc, null, null));
    return new(steps, 0);
}

record Trial(int Index, string Source, string Entry, string[] Inputs, JsonElement[] Arguments,
             string[] Capture, bool Mirror, bool Insufficient, int Cost, int Kredits, bool IsOrder, ulong Seed);
