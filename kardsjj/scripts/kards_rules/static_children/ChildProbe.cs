// Real creation APIs, checked independently against a projection containing
// only current static fields. No hand/deck, session or card scripts are loaded.
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

record Stats(string Kind, string Faction, string CardSet, string Rarity, int Cost, int Attack,
             int Defense, int OperationCost, int Range);
record Profile(string Id, Stats Stats, int HeavyArmor, int EffectType, int Cipher, int TargetTax,
               string[] Keywords, Dictionary<string, int[]> InnateAbilities);
record Scene(string Name, string Method, int Side, bool Flag, bool GiveBlitz);
record Input(ulong Seed, Profile[] Current, Scene[] Cases);

namespace KLink.Bot.Cards
{
    public sealed partial class CardDatabase
    {
        internal static CardDatabase Current(Profile[] profiles) => new(
            profiles.ToDictionary(p => p.Id, p => new CardDefinition
            {
                Name = p.Id, Type = p.Stats.Kind, Faction = p.Stats.Faction,
                FactionId = FactionIdOf(p.Stats.Faction), CardSet = p.Stats.CardSet,
                Rarity = p.Stats.Rarity, Range = p.Stats.Range, Kredits = p.Stats.Cost,
                Attack = p.Stats.Attack, Defense = p.Stats.Defense, OperationCost = p.Stats.OperationCost,
                Keywords = p.Keywords, HeavyArmor = p.HeavyArmor, EffectType = p.EffectType,
                Cipher = p.Cipher, TargetTax = p.TargetTax, InnateAbilities = p.InnateAbilities
            }, StringComparer.Ordinal), new(StringComparer.Ordinal));

        internal void AddFixtures()
        {
            _byName.Add("fixture_hq", new CardDefinition { Name = "fixture_hq", Type = "location", Defense = 20 });
            _byName.Add("fixture_unit", new CardDefinition { Name = "fixture_unit", Type = "infantry",
                Attack = 2, Defense = 3, Range = 1, OperationCost = 1, Kredits = 2 });
        }
    }
}

static class ChildProbe
{
    static string subject = "";
    static bool strip;
    static List<object> chronology = [];
    static List<string> lookups = [];

    internal static void At(string kind, CardInstance? card, int extra = 0)
    {
        if (card is null || card.Name == subject)
            chronology.Add(new { kind, id = card?.CardId, extra });
    }

    // Disabled only for the stripped projection; record *every* attempted read.
    internal static bool Lookup(string name, string key)
    {
        if (name != subject) return false;
        lookups.Add(key);
        return strip && key.StartsWith("tag:", StringComparison.Ordinal);
    }

    static object Declaration(CardDefinition d) => new {
        id = d.Name, stats = new { kind = d.Type, d.Faction, d.CardSet, d.Rarity, cost = d.Kredits,
            d.Attack, d.Defense, d.OperationCost, d.Range },
        d.HeavyArmor, d.EffectType, d.Cipher, d.TargetTax, d.InnateAbilities,
        keywords = d.Keywords.Order(StringComparer.Ordinal).ToArray(),
        triggers = d.UsedTriggers.Count, exceptions = d.SuppressionExceptionTriggers.Count,
        targets = d.SelectTargetOnPlayedFromHand || d.WaitForHandTarget
                  || d.ChooseOneOptionCount != 0 || d.ChooseOneSelectTargets.Count != 0,
        scripted = CardEffectScripts.TryGet(d.Name, out _) || d.ExternalCalls.Count > 0 || d.FunctionCalls.Count > 0,
        custom = (d.CustomName1 != "None" ? 1 : 0) + (d.CustomName2 != "None" ? 1 : 0)
    };

    static object Read(CardInstance c) => new {
        id = c.CardId, c.Name, side = (int)c.Owner, zone = (int)c.Location, slot = c.LocationNumber,
        c.Attack, c.Defense, c.MaxDefense, cost = c.TotalKreditCost, operation = c.TotalOperationCost,
        c.Range, c.HeavyArmor, c.Cipher, tax = c.KreditsTaxAsEnemyTarget, c.EffectType,
        c.EnteredPlayOnTurn, c.IsGold, c.IsSalvaged, c.IsSuppressed,
        keywords = c.Keywords.Order(StringComparer.Ordinal).ToArray(),
        abilities = c.ReceivedAbilitiesFromCards.ToDictionary(x => x.Key, x => x.Value.ToArray())
    };

    static object Run(CardDatabase db, Scene scene, ulong seed, bool current)
    {
        subject = "";
        strip = current;
        var engine = new MatchEngine(db, [], [], seed);
        var s = engine.State;
        var side = (Side)scene.Side;
        s.ActiveSide = side;
        s.Turn = 7;
        foreach (var (team, id) in new[] { (Side.Left, 1), (Side.Right, 41) })
        {
            s.SetMaxKredits(team, 12);
            s.SetKredits(team, 12);
            s.CreateWithId("fixture_hq", team, id, team.HqOf(), 0);
            s.SetHqDefense(team, 20);
        }
        var producer = s.CreateWithId("fixture_unit", side, 31, side.HqOf(), 1);
        producer.EnteredPlayOnTurn = 6;
        var ctx = new EffectContext { Engine = engine, State = s, Controller = side, Self = producer };
        var api = engine.Api;
        var vm = api.Vm;
        var evidence = new List<object>();
        var requested = new List<string>();
        api.InstallTrial("both", evidence, requested);
        api.ProbePlaying = true;
        var created = new List<CardInstance>();
        var initial = new List<object>();
        var moved = new List<object>();
        subject = scene.Name;
        lookups = [];
        chronology = [];
        s.CardCreated += card => { At("created", card); created.Add(card); initial.Add(Read(card)); };
        s.CardMoved += (card, old, _, _, _) =>
            moved.Add(new { id = card.CardId, from = (int)old, to = (int)card.Location });
        object?[] args = scene.Method switch
        {
            "SpawnCardOnBattlefield" => [side, false, subject, 31, null, scene.GiveBlitz, -1, 0,
                                         false, false, false, scene.Flag],
            "SpawnCardInFrontline" => [subject, side, 31, null, false, 0, false, -1, false, scene.Flag],
            "SpawnNextToCard" => [subject, 31, side, null, false, false, 0, false, scene.Flag],
            "SpawnMultipleCardsOnBattlefield" => [side, false, new List<string> { subject, subject }, 31, false, 0,
                                                   false, scene.Flag],
            "SpawnCardInHandBySide" => [side, subject, 31, false, false, false, false, false, 0, null],
            "SpawnCardInDeckBySide" => [side, subject, 31, 1, 0, false, false, false, false, false],
            _ => throw new InvalidDataException()
        };
        var output = api.InvokeByName(scene.Method, null, args, ctx, out bool handled);
        api.ProbePlaying = false;
        int[] ids = output switch {
            CardInstance card => [card.CardId], int value => [value], List<int> list => list.ToArray(), _ => []
        };
        var reads = lookups.ToArray();
        var final = created.Select(Read).ToArray();
        // A *later* action may read an unresolved name even though creation did not.
        var post = created.Select(c => new { moveAttack = c.CanMoveAndAttackInSameTurn,
                                             tag = GameplayTagTable.Any(c.Name) }).ToArray();
        subject = "";
        return new {
            handled, ids, requested, evidence, chronology, reads, initial, final, moved, post,
            owner = (int)s.FrontlineOwner, total = s.AllCards.Count(), s.Random.Seed, s.Random.ConsumedCount,
            credits = new[] { s.Kredits(side), s.Kredits(side.Opposite()) },
            hq = new[] { s.HqDefense(side), s.HqDefense(side.Opposite()) },
            pending = s.StopFurtherActions, diagnostics = s.UnimplementedCalls, db.VariantFallbacks,
            faults = vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
            vm.UnimplementedCalls, vm.UnsupportedOps, vm.ProgramsExecuted,
            actions = s.ActionLog.SelectMany(action => action.SubActions).Select(action => action.Name).ToArray()
        };
    }

    static object Compare(Input input, Scene scene, CardDatabase loaded, CardDatabase projection)
    {
        try { return new { scene, original = Run(loaded, scene, input.Seed, false),
                                  current = Run(projection, scene, input.Seed, true) }; }
        catch (Exception ex) { return new { scene, error = ex.GetType().Name }; }
    }

    static void Main()
    {
        var snake = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        var input = JsonSerializer.Deserialize<Input>(Console.OpenStandardInput(), snake)!;
        KismetLibrary.Initialize("card-ir.json");
        if (KismetLibrary.Default?.CardCount != 0) throw new InvalidDataException("unexpected script");
        var original = CardDatabase.Load(".");
        var current = CardDatabase.Current(input.Current);
        var pairs = input.Current.Select(c => new { original = Declaration(original.Find(c.Id)!),
                                                    current = Declaration(current.Find(c.Id)!) }).ToArray();
        original.AddFixtures();
        current.AddFixtures();
        var cases = input.Cases.Select(scene => Compare(input, scene, original, current)).ToArray();
        JsonSerializer.Serialize(Console.OpenStandardOutput(), new { pairs, cases }, snake);
    }
}
