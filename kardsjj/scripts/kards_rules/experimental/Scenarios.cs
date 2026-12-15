// Included only in the temporary experimental driver. No input names other
// than the manifest's audited, static-only units are admitted by Python.
static partial class LegacyProbe
{
    sealed record Fixture(string[] Left, string[] Right, string[] Deck, string[] Hand,
                          int Front, int HqLoss, bool Injured, int SourceSlot, int[] Targets);
    static Fixture? fixture;
    static void ReadFixture(string folder, JsonSerializerOptions options)
    {
        var file = Path.Combine(folder, "fixture.json");
        if (!File.Exists(file)) return;
        fixture = JsonSerializer.Deserialize<Fixture>(File.ReadAllBytes(file), options)
            ?? throw new InvalidDataException("Missing fixture data");
    }

    static MatchEngine WithFixture(CardDatabase db, ulong seed)
    {
        if (fixture is not { } scene) return Scene(db, seed);
        var engine = new MatchEngine(db, [], [], seed);
        var s = engine.State;
        s.Turn = 7;
        s.ActiveSide = Side.Left;
        foreach (var (side, offset, names) in new[] {
            (Side.Left, 0, scene.Left), (Side.Right, 40, scene.Right) })
        {
            s.SetMaxKredits(side, 12);
            s.SetKredits(side, 12);
            s.CreateWithId("card_location_berlin", side, offset+1, side.HqOf(), 0);
            s.SetHqDefense(side, MatchEngine.InitialHqDefense - scene.HqLoss);
            if (scene.HqLoss > 0) s.UpdateHQDamagedAmountThisTurn(side, scene.HqLoss);
            for (int i=0; i<names.Length; ++i)
            {
                bool front = scene.Front == (int)side && i == 0;
                int slot = front ? 0 : i+1 - (scene.Front == (int)side ? 1 : 0);
                var unit = s.CreateWithId(names[i], side, offset + 2+i,
                    front ? CardLocation.BoardFrontline : side.HqOf(), slot);
                unit.EnteredPlayOnTurn = s.Turn-2;
                if (front) s.FrontlineOwner = side;
                if (scene.Injured && i == 0)
                {
                    unit.PinnedTurns = 1;
                    if (unit.Defense > 1) unit.Defense--;
                }
            }
            for (int i=0; i<scene.Hand.Length; ++i)
                s.CreateWithId(scene.Hand[i], side, offset+10+i, side.HandOf(),
                               side == Side.Left && i >= scene.SourceSlot ? i+1 : i);
            for (int i=0; i<scene.Deck.Length; ++i)
                s.CreateWithId(scene.Deck[i], side, offset+20+i, side.DeckOf(), i);
        }
        return engine;
    }
}
