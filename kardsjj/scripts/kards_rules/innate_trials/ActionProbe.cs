// Current static declarations only. No base-name substitution and no card scripts.
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

record Stats(string Kind, string Faction, string CardSet, string Rarity, int Cost, int Attack,
             int Defense, int OperationCost, int Range);
record Profile(string Id, Stats Stats, int HeavyArmor, int EffectType, int Cipher, int TargetTax,
               string[] Keywords, Dictionary<string, int[]> InnateAbilities);

namespace KLink.Bot.Cards
{
    public sealed partial class CardDatabase
    {
        internal static CardDatabase FromProfiles(Profile[] profiles)
        {
            var entries = profiles.ToDictionary(p => p.Id, p => new CardDefinition
            {
                Name = p.Id, Type = p.Stats.Kind, Faction = p.Stats.Faction,
                FactionId = FactionIdOf(p.Stats.Faction), CardSet = p.Stats.CardSet,
                Rarity = p.Stats.Rarity, Range = p.Stats.Range, Kredits = p.Stats.Cost,
                Attack = p.Stats.Attack, Defense = p.Stats.Defense, OperationCost = p.Stats.OperationCost,
                Keywords = p.Keywords, HeavyArmor = p.HeavyArmor, EffectType = p.EffectType,
                TargetTax = p.TargetTax, Cipher = p.Cipher, InnateAbilities = p.InnateAbilities
            }, StringComparer.Ordinal);
            // These are isolated test counters from the shared deployment/keyword fixtures.
            // Neither is eligible as a subject, and no static pool query is performed.
            entries.Add(ActionProbe.Hq, new CardDefinition { Name = ActionProbe.Hq, Type = "location", Defense = 20 });
            entries.Add(ActionProbe.Unit, new CardDefinition {
                Name = ActionProbe.Unit, Type = "infantry", Attack = 4, Defense = 4,
                OperationCost = 1, Range = 1, Kredits = 3 });
            return new CardDatabase(entries, new(StringComparer.Ordinal));
        }
    }
}

static class ActionProbe
{
    internal const string Unit = "card_unit_30th_regiment";
    internal const string Hq = "card_location_berlin";
    record Scene(string Name, int Owner, string Skill, string Variant, bool Enabled, ulong Seed);

    internal static void Main(string[] args)
    {
        var snake = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        var profiles = JsonSerializer.Deserialize<Profile[]>(File.ReadAllBytes("profiles.json"), snake)!;
        var db = CardDatabase.FromProfiles(profiles);
        KismetLibrary.Initialize("programs.json");
        if (KismetLibrary.Default?.CardCount != 0 || profiles.Any(p =>
            db.Find(p.Id)?.Name != p.Id || CardEffectScripts.TryGet(p.Id, out _)))
            throw new InvalidDataException("unexpected script or profile");
        var json = new JsonSerializerOptions(JsonSerializerDefaults.Web);
        if (args[0] == "deploy") { Deployment.Run(db, json); return; }
        if (args[0] == "keywords") { KeywordProbe.Run(db); return; }
        var scenes = JsonSerializer.Deserialize<Scene[]>(Console.OpenStandardInput(), json)!;
        var rows = new List<object>();
        foreach (var s in scenes)
        {
            try { rows.Add(Observe(db, s)); }
            catch (Exception ex) { rows.Add(new { scene = s, error = ex.GetType().Name }); }
        }
        JsonSerializer.Serialize(Console.OpenStandardOutput(), rows, json);
    }

    static object Observe(CardDatabase db, Scene scene)
    {
        var engine = new MatchEngine(db, [], [], scene.Seed);
        var state = engine.State;
        var owner = (Side)scene.Owner;
        var enemy = owner.Opposite();
        string skill = scene.Skill, variant = scene.Variant;
        state.Turn = 7;
        state.ActiveSide = skill == "target_tax" || variant == "inactive" ? enemy : owner;
        foreach (var (side, id) in new[] { (Side.Left, 1), (Side.Right, 41) })
        {
            state.SetMaxKredits(side, 12);
            state.SetKredits(side, 12);
            state.CreateWithId(Hq, side, id, side.HqOf(), 0);
            state.SetHqDefense(side, 20);
        }
        bool cipher = skill == "cipher";
        var source = state.CreateWithId(scene.Name, owner, 31, cipher ? owner.HandOf() : owner.HqOf(), cipher ? 0 : 1);
        if (!cipher) source.EnteredPlayOnTurn = variant == "new" ? 7 : 6;
        var original = new { source.EffectType, source.Cipher, tax = source.KreditsTaxAsEnemyTarget,
            abilities = source.ReceivedAbilitiesFromCards.ToDictionary(p => p.Key, p => p.Value.ToArray()),
            source.Definition.Range, source.Definition.Type, source.Definition.Faction,
            source.Definition.CardSet, source.Definition.Rarity };
        if (!scene.Enabled)
        {
            if (cipher) source.Cipher = 0;
            else if (skill == "target_tax") source.KreditsTaxAsEnemyTarget = 0;
            else if (!source.ReceivedAbilitiesFromCards.Remove(skill)) throw new InvalidDataException();
        }

        CardInstance? other = null;
        if (cipher)
        {
            int size = variant == "empty" ? 0 : variant == "short_hand" ? 1 : 5;
            for (int i = 0; i < size; ++i)
            {
                var card = state.CreateWithId(Unit, enemy, 51 + i, enemy.HandOf(), i);
                if (i == 0 && variant == "seen") card.CardSeen = true;
            }
        }
        else if (skill == "move")
        {
            int cost = source.TotalOperationCost;
            state.SetKredits(owner, variant == "short" ? cost - 1 : cost);
        }
        else
        {
            state.FrontlineOwner = enemy;
            other = state.CreateWithId(Unit, enemy, 51, CardLocation.BoardFrontline, 0);
            other.EnteredPlayOnTurn = 6;
            other.Attack = skill == "target_tax" ? 1 : 0;
            other.Defense = other.MaxDefense = skill switch
            {
                "lethal" => source.Attack + (variant == "survive" ? 2 : 0),
                "excess" => source.Attack - (variant == "overflow" ? 2 : 0),
                "target_tax" => 20,
                _ => throw new InvalidDataException()
            };
            if (skill == "target_tax")
                state.SetKredits(enemy, other.TotalOperationCost + original.tax - (variant == "short" ? 1 : 0));
        }
        object UnitState(CardInstance card) => new {
            id = card.CardId, card.Name, side = (int)card.Owner, zone = (int)card.Location,
            slot = card.LocationNumber, card.Attack, card.Defense, cost = card.TotalKreditCost,
            operation = card.TotalOperationCost, card.EnteredPlayOnTurn, card.HasMovedThisTurn,
            card.AttacksThisTurn, armor = card.HeavyArmor, words = card.Keywords.Order(StringComparer.Ordinal).ToArray()
        };
        object Snapshot() => new {
            active = (int)state.ActiveSide, credits = state.Kredits(owner), opponent = state.Kredits(enemy),
            friendlyHq = state.HqDefense(owner), enemyHq = state.HqDefense(enemy), front = (int)state.FrontlineOwner,
            source = UnitState(source), target = other is null ? null : UnitState(other),
            hand = state.Hand(enemy).Select(c => c.CardId).ToArray(),
            seen = state.Hand(enemy).Where(c => c.CardSeen).Select(c => c.CardId).ToArray(),
            seed = state.Random.Seed, cursor = state.Random.ConsumedCount,
            source.Cipher, tax = source.KreditsTaxAsEnemyTarget,
            activeAbility = engine.Api.HasCustomAbility(source, skill),
            actions = state.ActionLog.Count
        };
        var vm = engine.Api.Vm;
        var before = Snapshot();
        bool acted = skill switch {
            "move" => engine.MoveUnit(source, 0),
            "cipher" => engine.PlayCard(source),
            "target_tax" => engine.Attack(other!, source),
            _ => engine.Attack(source, other!)
        };
        return new { scene, original, acted, before, after = Snapshot(),
                     unresolved = state.UnimplementedCalls, pending = state.StopFurtherActions,
                     faults = vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
                     vm.UnimplementedCalls, vm.UnsupportedOps, vm.ProgramsExecuted,
                     effects = state.ActionLog.SelectMany(a => a.SubActions).Select(a => a.Name).ToArray() };
    }
}
