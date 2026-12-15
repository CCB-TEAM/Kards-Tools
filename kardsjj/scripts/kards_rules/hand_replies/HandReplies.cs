// Compare a real reply with the same pick that exits just before the callback.
static partial class LegacyProbe
{
    sealed record Scenario(string Label, Fixture Scene);
    sealed record Pair(string Label, Observation Active, Observation Idle);
    static Dictionary<string,Scenario[]> handCases = new();
    static bool idle;

    sealed partial class Observation
    {
        public List<Pair>? Comparisons { get; set; }
        public Piece[] AtStart { get; set; } = [];
        public Piece[] AtEnd { get; set; } = [];
        public int AnswerEntries { get; set; }
        public int Skipped { get; set; }
        public bool? StandaloneGuard { get; set; }
        public object[] CheckedInputs { get; set; } = [];
    }

    static Piece[] Material(GameState s) => s.AllCards.OrderBy(c => c.CardId).Select(Read).ToArray();

    static void SetControl(MatchEngine engine, Observation row)
    {
        row.CheckedInputs = engine.State.AllCards.Where(c => c.Name.StartsWith("fixture_predicate_", StringComparison.Ordinal))
            .OrderBy(c => c.CardId).Select(c => new {
                c.Name, c.CardId, c.Definition.Type, c.Definition.Faction, c.Definition.Rarity,
                c.HasBeenAttackedThisTurn, tag = (string?)null, c.Attack, c.TotalKreditCost, c.Defense,
                c.MaxDefense, owner = (int)c.Owner, location = (int)c.Location, slot = c.LocationNumber,
                keywords = c.Keywords.Order(StringComparer.Ordinal).ToArray()
            }).ToArray();
        engine.Api.OmitHandReply = () =>
        {
            row.AnswerEntries++;
            if (idle) row.Skipped++;
            return idle;
        };
    }

    static void TrialSeries(CardDatabase db, KismetLibrary library, Observation outer)
    {
        outer.Comparisons = [];
        foreach (var plan in handCases[outer.Name])
        {
            fixture = plan.Scene;
            Observation Call(bool skip)
            {
                idle = skip;
                var run = new Observation(outer.Name, outer.Seed) {RestoredReturns = outer.RestoredReturns};
                InspectChoices(db, library, run);
                return run;
            }
            outer.Comparisons.Add(new Pair(plan.Label, Call(false), Call(true)));
        }
        outer.Stop("paired_offers");
    }
}
