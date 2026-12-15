// Only compiled in an isolated scratch directory. The control skips the
// observed body's execution after normal targeting, payment, and placement.
static partial class LegacyProbe
{
    sealed record Marker(string Name, string[] Keywords, string? Tag, bool Attacked, int Damage);
    sealed record Variant(string Label, Fixture Scene, Marker[] Markers, int? Preferred);
    static Dictionary<string,Variant[]> plans = new();
    static Variant focus = null!;
    static bool controlOnly;

    sealed partial class Observation
    {
        public List<Observation>? Variants { get; set; }
        public Observation? Control { get; set; }
        public string? Label { get; set; }
        public int EntryCount { get; set; }
        public int Skipped { get; set; }
        public Piece[] AtStart { get; set; } = [];
        public Piece[] AtEnd { get; set; } = [];
        public object[] CheckedInputs { get; set; } = [];
    }

    static Piece[] CardsInOrder(GameState state) =>
        state.AllCards.OrderBy(c => c.CardId).Select(Read).ToArray();

    static void Configure(MatchEngine engine, Observation row)
    {
        var state = engine.State;
        engine.Api.InspectPredicate = () =>
        {
            row.EntryCount++;
            if (controlOnly) row.Skipped++;
            return controlOnly;
        };
        var actual = new List<object>();
        foreach (var card in state.AllCards.OrderBy(c => c.CardId))
        {
            var mark = focus.Markers.SingleOrDefault(m => m.Name == card.Name);
            if (mark == null) continue;
            foreach (string keyword in mark.Keywords) card.Keywords.Add(keyword);
            if (mark.Tag != null)
            {
                engine.Api.AddCustomGameplayTag(card, mark.Tag);
                if (!CardApi.HasInstanceGameplayTag(card, mark.Tag))
                    throw new InvalidDataException("unregistered synthetic tag");
            }
            if (mark.Attacked) card.HasBeenAttackedThisTurn = true;
            if (mark.Damage > 0 && card.Defense > mark.Damage) card.Defense -= mark.Damage;
            actual.Add(new {
                card.Name, card.CardId, card.Definition.Type, card.Definition.Faction,
                card.Definition.Rarity, card.HasBeenAttackedThisTurn, mark.Tag, card.Attack,
                card.TotalKreditCost, card.Defense, card.MaxDefense, owner = (int)card.Owner,
                location = (int)card.Location, slot = card.LocationNumber,
                keywords = card.Keywords.Order(StringComparer.Ordinal).ToArray()
            });
        }
        row.CheckedInputs = actual.ToArray();
    }

    static void Exercise(CardDatabase db, KismetLibrary library, Observation group)
    {
        group.Variants = [];
        foreach (Variant option in plans[group.Name])
        {
            focus = option;
            // A negative assertion about one specific target must never
            // silently select the next legal unit or HQ.
            fixture = option.Preferred is int wanted
                ? option.Scene with { Targets = [wanted] }
                : option.Scene;
            Observation Trial(bool omit)
            {
                controlOnly = omit;
                var row = new Observation(group.Name, group.Seed) { RestoredReturns = group.RestoredReturns, Label = focus.Label };
                try { Inspect(db, library, row); }
                catch (Exception error) { row.Stop("error", error.GetType().Name + ": " + error.Message); }
                return row;
            }
            var trial = Trial(false);
            if (trial.ExtraChange && trial.Played && trial.EntryCount == 1) trial.Control = Trial(true);
            group.Variants.Add(trial);
        }
        group.Stop("predicates_sampled");
    }
}
