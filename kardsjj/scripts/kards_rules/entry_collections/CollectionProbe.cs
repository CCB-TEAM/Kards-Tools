using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

// Executes only isolated, typed iteration fragments with a caller-provided
// collection. No card action, deck, selection or game client is involved.
static class LegacyProbe
{
    record Pins(string Source, string Item, string Index, string? Stop, string? Output,
                int ItemPc, int ConditionPc);
    record Sample(int Index, string Alias, Pins Pins, string Kind, int[] Items, bool Stop, ulong Seed,
                  string? DrawSource=null, int[]? Prior=null, bool Full=false);

    public static void Main()
    {
        var options = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        var db = CardDatabase.Load(".");
        KismetLibrary.Initialize("parts.json");
        var library = KismetLibrary.Default ?? throw new InvalidDataException(KismetLibrary.LoadError);
        var cases = JsonSerializer.Deserialize<Sample[]>(Console.In.ReadToEnd(), options)!;
        foreach (var sample in cases)
        {
            try
            {
                var part = library.Find(sample.Alias) ?? throw new InvalidDataException("Missing fragment");
                Console.WriteLine(JsonSerializer.Serialize(Observe(sample, db, part), options));
            }
            catch (Exception ex)
            {
                Console.WriteLine(JsonSerializer.Serialize(new {sample.Index, error=ex.GetType().Name}, options));
            }
        }
    }

    static object Observe(Sample sample, CardDatabase db, KismetCard part)
    {
        var engine = new MatchEngine(db, [], [], sample.Seed);
        var g = engine.State;
        var self = g.CreateWithId(sample.DrawSource ?? "card_unit_30th_regiment",
                                  Side.Left, 31, Side.Left.HqOf(), 0);
        var ctx = new EffectContext { Engine=engine, State=g, Controller=Side.Left, Self=self };
        var vm = engine.Api.Vm;
        var trace = vm.StepTrace = [];
        var existing = sample.Kind == "Object" ? sample.Items.Distinct().ToArray() : [];
        for (int i = 0; i < existing.Length; i++)
            g.CreateWithId("card_unit_30th_regiment", Side.Right, existing[i], Side.Right.HqOf(), i);
        object ConvertItem(int id) => sample.Kind switch
        {
            "Object" => g.ById(id) ?? throw new InvalidDataException("Missing test object"),
            "Int" => id,
            _ => throw new InvalidDataException("Unsupported element")
        };
        var input = sample.Items.Select(ConvertItem).ToList();
        var pins = sample.Pins;
        var bindings = new Dictionary<string,object?>();
        if (sample.DrawSource != null)
        {
            if (sample.Items.Length != 0 || pins.Output == null)
                throw new InvalidDataException("Draw input cannot be supplied externally");
            g.ActiveSide = Side.Left;
            foreach (var side in new[] {Side.Left, Side.Right})
            {
                int first = side == Side.Left ? 81 : 91;
                for (int i=0; i<4; i++)
                    g.CreateWithId("card_unit_30th_regiment", side, first+i, side.DeckOf(), i);
            }
            if (sample.Full)
                for (int i=0; i<10; i++)
                    g.CreateWithId("card_unit_30th_regiment", Side.Left, 50+i, Side.Left.HandOf(), i);
        }
        else if (pins.Source.StartsWith("__member_", StringComparison.Ordinal))
            self.BlueprintVariables.Add(pins.Source, input);
        else bindings.Add(pins.Source, input);
        if (pins.Stop != null) bindings.Add(pins.Stop, sample.Stop);
        if (pins.Output != null)
            self.BlueprintVariables.Add(pins.Output, (sample.Prior ?? []).Cast<object?>().ToList());
        var steps = new List<int>();
        var reads = new List<object>();
        var conditions = new List<bool>();
        static object Typed(object? value) => value switch
        {
            CardInstance card => new { card=card.CardId },
            int n => n,
            _ => throw new InvalidDataException("Unexpected value")
        };
        vm.CursorObservation = (step, read) =>
        {
            steps.Add(step.Index);
            if (step.Index == pins.ConditionPc)
            {
                if (step.Condition?.Var is not string slot || read(slot) is not bool flag)
                    throw new InvalidDataException("Missing boolean");
                conditions.Add(flag);
            }
            if (step.Index == pins.ItemPc)
            {
                if (read(pins.Index) is not int index) throw new InvalidDataException("Missing index");
                reads.Add(new { index, item=Typed(read(pins.Item)) });
            }
        };
        var code = new KismetProgram(part.Steps, part.Entrypoints["CursorProbe"]);
        var values = vm.RunLocalProgramMulti(code, ctx, bindings, pins.Source);
        static object[] Items(object? seq) => seq is System.Collections.IList list
            ? list.Cast<object?>().Select(Typed).ToArray()
            : throw new InvalidDataException("Missing list");
        return new
        {
            sample.Index, steps, reads, conditions,
            input=Items(pins.Source.StartsWith("__member_", StringComparison.Ordinal)
                        ? self.BlueprintVariables[pins.Source] : values[pins.Source]),
            output=pins.Output != null ? Items(self.BlueprintVariables[pins.Output]) : null,
            zones=sample.DrawSource == null ? null : new
            {
                deck=g.Deck(Side.Left).Select(c => c.CardId).ToArray(),
                hand=g.Hand(Side.Left).Select(c => c.CardId).ToArray(),
                other=g.Deck(Side.Right).Select(c => c.CardId).ToArray(),
                discard=g.AllCards.Where(c => c.Location == CardLocation.Discard)
                         .Select(c => c.CardId).Order().ToArray()
            },
            warnings=trace.Count(x => x.Contains("[!")),
            vm.StepsExecuted, vm.ProgramsExecuted, vm.UnresolvedJumps, vm.StepLimitHits, vm.FaultedPrograms,
            vm.UnsupportedInstructions, vm.UnsupportedOps, vm.UnimplementedCalls, engineGaps = g.UnimplementedCalls
        };
    }
}
