using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

// No game process or online data. The only externally supplied values are
// explicit board fixtures, a target object or the initial typed member state.
static class LegacyProbe
{
    record Pins(string Source, string? Target, string? Found, string? Field, string? Consumer, string? Output,
                int ReadAt, string Item, int LookupAt, string? Result=null, int Amount=0);
    record Case(int Index, string Alias, Pins Pins, string Layout, bool Mirror, string? Actor, ulong Seed);

    public static void Main()
    {
        var settings = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        var db = CardDatabase.Load(".");
        KismetLibrary.Initialize("segments.json");
        var library = KismetLibrary.Default ?? throw new InvalidDataException(KismetLibrary.LoadError);
        foreach (var sample in JsonSerializer.Deserialize<Case[]>(Console.In.ReadToEnd(), settings)!)
        {
            try
            {
                var part = library.Find(sample.Alias) ?? throw new InvalidDataException("Missing segment");
                Console.WriteLine(JsonSerializer.Serialize(Run(sample, db, part), settings));
            }
            catch (Exception ex)
            {
                Console.WriteLine(JsonSerializer.Serialize(new {sample.Index, error=ex.GetType().Name}, settings));
            }
        }
    }

    static object? Typed(object? value) => value switch
    {
        CardInstance card => new {card=card.CardId},
        bool or int or null => value,
        System.Collections.IList list => list.Cast<object?>().Select(Typed).ToArray(),
        _ => throw new InvalidDataException("Unexpected value")
    };

    static object Run(Case sample, CardDatabase db, KismetCard part)
    {
        var engine = new MatchEngine(db, [], [], sample.Seed);
        var g = engine.State;
        var own = sample.Mirror ? Side.Right : Side.Left;
        var other = sample.Mirror ? Side.Left : Side.Right;
        var pins = sample.Pins;
        g.ActiveSide = own;
        const string inert = "card_unit_30th_regiment";
        foreach (var (side,id) in new[] { (own,1), (other,41) })
        {
            g.CreateWithId("card_location_berlin", side, id, side.HqOf(), 0);
            g.SetHqDefense(side, MatchEngine.InitialHqDefense);
        }
        bool moved = sample.Actor != null && sample.Layout != "opposing_front";
        if (moved) g.FrontlineOwner = own;
        var self = g.CreateWithId(sample.Actor ?? inert, own, 31,
                                  moved ? CardLocation.BoardFrontline : own.HqOf(), moved ? 0 : 1);
        var ctx = new EffectContext { Engine=engine, State=g, Controller=own, Self=self };
        var bindings = new Dictionary<string,object?>();
        if (pins.Output != null)
            self.BlueprintVariables.Add(pins.Output, new List<int> { 31, 31 });
        void Add(int id, int slot, bool front=false, int hp=4)
        {
            if (front) g.FrontlineOwner = other;
            var card = g.CreateWithId(inert, other, id, front ? CardLocation.BoardFrontline : other.HqOf(), slot);
            card.Defense = card.MaxDefense = hp;
        }
        switch (sample.Layout)
        {
            case "empty":
            case "missing":
                break;
            case "ordered":
                Add(42, 1); Add(43, 2); break;
            case "reversed":
                Add(42, 2); Add(43, 1); break;
            case "lethal":
                Add(42, 1, hp:pins.Amount); Add(43, 2); break;
            case "opposing_front":
                Add(42, 1); Add(43, 0, true); break;
            case "zones":
                g.CreateWithId(inert, other, 44, other.HandOf(), 0);
                g.CreateWithId(inert, own, 42, own.DeckOf(), 0);
                g.CreateWithId(inert, other, 43, CardLocation.Discard, 0);
                Add(46, 1); break;
            case "isolated":
                Add(42, 0, true); break;
            case "beside_hq":
                Add(42, 1); Add(43, 2); Add(44, 3); break;
            case "between":
                Add(42, 2); Add(43, 3); Add(44, 1); break;
            case "blank":
                engine.Api.JsonSetIntArray(self, pins.Field!, []); break;
            case "duplicates":
                Add(42, 1); Add(43, 2);
                engine.Api.JsonSetIntArray(self, pins.Field!, [43, 42, 43]); break;
            default:
                throw new InvalidDataException("Unknown layout");
        }
        if (pins.Target is string target)
        {
            var card = g.ById(42) ?? throw new InvalidDataException("No target");
            if (target.StartsWith("__member_", StringComparison.Ordinal)) self.BlueprintVariables.Add(target, card);
            else bindings.Add(target, card);
        }
        object Snapshot() => new
        {
            own=g.HqDefense(own), other=g.HqDefense(other),
            cards=g.AllCards.OrderBy(c => c.CardId).Select(c => new
            {
                id=c.CardId, side=(int)c.Owner, slot=c.LocationNumber, zone=(int)c.Location,
                hp=c.Defense, pinned=c.IsPinned,
                pinSources=c.ReceivedAbilitiesFromCards.TryGetValue("pinned", out var src) ? src.ToArray() : Array.Empty<int>()
            }).ToArray()
        };
        var before = Snapshot();
        var vm = engine.Api.Vm;
        var trace = vm.StepTrace = [];
        var steps = new List<int>();
        var items = new List<object?>();
        var resolved = new List<object?>();
        var branches = new List<bool>();
        vm.SourceObservation = (step, read) =>
        {
            steps.Add(step.Index);
            if (step.Condition?.Var is string v)
            {
                if (read(v) is not bool flag) throw new InvalidDataException("Unknown branch");
                branches.Add(flag);
            }
            if (step.Index == pins.ReadAt) items.Add(Typed(read(pins.Item)));
            if (step.Index == pins.LookupAt) resolved.Add(Typed(read(pins.Consumer!)));
        };
        var code = new KismetProgram(part.Steps, part.Entrypoints["ProviderProbe"]);
        var slots = new[] {pins.Source, pins.Result, pins.Found}.OfType<string>().ToArray();
        var values = vm.RunLocalProgramMulti(code, ctx, bindings, slots);
        return new
        {
            sample.Index, before, after=Snapshot(), steps, items, resolved, branches, source=Typed(values[pins.Source]),
            found=pins.Found == null ? null : Typed(values[pins.Found]),
            output=pins.Output == null ? null : Typed(self.BlueprintVariables[pins.Output]),
            result=pins.Result == null ? null : Typed(values[pins.Result]),
            warnings=trace.Count(x => x.Contains("[!")), vm.StepsExecuted, vm.ProgramsExecuted,
            vm.UnresolvedJumps, vm.StepLimitHits, vm.FaultedPrograms,
            vm.UnsupportedInstructions, vm.UnsupportedOps, vm.UnimplementedCalls, engineGaps=g.UnimplementedCalls
        };
    }
}
