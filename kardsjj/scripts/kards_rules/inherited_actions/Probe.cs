using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

namespace KLink.Bot.Cards
{
    public sealed partial class CardDatabase
    {
        internal void AddObservationHq()
        {
            _byName.Add(ActionProbe.Hq, new CardDefinition { Name=ActionProbe.Hq, Type="location", Defense=20 });
        }
    }
}

// Compare lookup and effect entry separately. The lookup-only path uses
// reconstructed definitions, and never calls any of their handlers.
record Link(string Name, string BaseName);
record Stimulus(string Id, string Control, string Order, int Owner, bool Reverse, bool Skip, ulong Seed);

static class InheritanceProbe
{
    static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy=JsonNamingPolicy.SnakeCaseLower };

    static object Inspect(Link link, KismetLibrary library)
    {
        var name = link.Name;
        var parent = link.BaseName;
        var available = library.ProgramNames(parent).Order(StringComparer.Ordinal).ToArray();
        var shared = available.Where(key => library.FindProgram(parent, key) is { } candidate
            && ReferenceEquals(candidate, library.FindProgram(name, key))).ToArray();
        return new {
            name, legacy_base=CardDatabase.ResolveBaseName(name),
            resolved=library.ResolveCardName(name), direct=library.Find(name) != null,
            names=library.ProgramNames(name).Order(StringComparer.Ordinal).ToArray(),
            hand=library.FindProgram(name, "OnPlayedFromHand") != null, available, shared,
            own_script=CardEffectScripts.TryGet(name, out _)
        };
    }

    // Controlled, pre-existing units. Only the attack is a real player
    // action. Target and random queries never play a card or run an order.
    static object Challenge(CardDatabase db, Stimulus t)
    {
        var engine = new MatchEngine(db, [], [], t.Seed);
        var state = engine.State;
        var api = engine.Api;
        var side = (Side)t.Owner;
        var other = side.Opposite();
        state.Turn=7;
        state.ActiveSide=side;
        foreach (var (who, number) in new[] { (Side.Left, 1), (Side.Right, 41) })
        {
            state.CreateWithId(ActionProbe.Hq, who, number, who.HqOf(), 0);
            state.SetHqDefense(who, MatchEngine.InitialHqDefense);
            state.SetMaxKredits(who, 12);
            state.SetKredits(who, 12);
        }
        state.FrontlineOwner=side;
        var source=state.CreateWithId(t.Id, side, 31, CardLocation.BoardFrontline, 0);
        var control=state.CreateWithId(t.Control, side, 33, side.HqOf(), 1);
        source.EnteredPlayOnTurn=control.EnteredPlayOnTurn=6;
        var enemyOrder=state.CreateWithId(t.Order, other, 51, other.HandOf(), 0);
        var ownOrder=state.CreateWithId(t.Order, side, 53, side.HandOf(), 0);
        var enemy=api.CanSelectAsTarget(enemyOrder, source, true).Can;
        var friendly=api.CanSelectAsTarget(ownOrder, source, true).Can;
        var selected=api.GetRandomCard(t.Reverse ? [control, source] : [source, control], t.Skip);
        var hq=state.Hq(other)!;
        var legal=engine.LegalTargets(source).Contains(hq);
        var hit=engine.Attack(source, hq, out _);
        api.PinUnit(source, 51);
        var vm=api.Vm;
        return new { scene=t, source.Name, source.Definition.CustomName1, source.Definition.CustomName2,
            order_type=enemyOrder.Definition.Type, order_cost=enemyOrder.TotalKreditCost,
            source.CanMoveAndAttackInSameTurn, enemy, friendly, selected=selected?.CardId,
            legal, hit, pinned=source.IsPinned, remaining=state.HqDefense(other), own=state.HqDefense(side),
            spent=state.OperationKreditsSpentThisTurn, credits=state.Kredits(side),
            seed=state.Random.Seed, cursor=state.Random.ConsumedCount,
            unresolved=state.UnimplementedCalls, vm_missing=vm.UnimplementedCalls, vm.UnsupportedOps,
            faults=vm.FaultedPrograms+vm.UnresolvedJumps+vm.StepLimitHits+vm.UnsupportedInstructions,
            vm.ProgramsExecuted, pending=state.StopFurtherActions, queue=state.TriggerQueue.Count,
            actions=state.ActionLog.SelectMany(a => a.SubActions).Select(a => a.Name).ToArray() };
    }

    public static void Main(string[] args)
    {
        KismetLibrary.Initialize("programs.json");
        var library = KismetLibrary.Default ?? throw new InvalidDataException("invalid_staged_library");
        if (args[0] == "lookup")
        {
            var requested = JsonSerializer.Deserialize<Link[]>(Console.OpenStandardInput(), Json)!;
            var results = requested.Select(x => new { lookup=Inspect(x, library),
                reserved=CardPoolTable.IsReserved(x.Name) }).ToArray();
            JsonSerializer.Serialize(Console.OpenStandardOutput(), new {library.CardCount, results}, Json);
            return;
        }
        if (args[0] is not ("action" or "legacy" or "fields"))
            throw new InvalidDataException("unknown_mode");
        var profiles = JsonSerializer.Deserialize<Profile[]>(File.ReadAllBytes("profiles.json"), Json)!;
        var db = args[0] == "action" ? CardDatabase.FromProfiles(profiles) : CardDatabase.Load(".");
        if (args[0] != "action")
        {
            if (library.CardCount != 0) throw new InvalidDataException("unexpected_library");
            db.AddObservationHq();
        }
        if (profiles.Any(p => db.Find(p.Id)?.Name != p.Id || CardEffectScripts.TryGet(p.Id, out _)))
            throw new InvalidDataException("ineligible_definition");
        if (args[0] == "fields")
        {
            var trials = JsonSerializer.Deserialize<Stimulus[]>(Console.OpenStandardInput(), Json)!;
            var results = trials.Select(x => Challenge(db, x)).ToArray();
            JsonSerializer.Serialize(Console.OpenStandardOutput(), new {library.CardCount, results}, Json);
            return;
        }
        var cases = JsonSerializer.Deserialize<Combat[]>(Console.OpenStandardInput(), Json)!;
        var rows = new List<object>();
        foreach (var t in cases)
        {
            try
            {
                var lookup = Inspect(new Link(t.Id, CardDatabase.ResolveBaseName(t.Id)), library);
                var observation = StaticActions.Observe(db, t);
                rows.Add(new { lookup, observation });
            }
            catch (Exception e)
            {
                rows.Add(new { error=e.GetType().Name });
            }
        }
        JsonSerializer.Serialize(Console.OpenStandardOutput(), new {library.CardCount, results=rows}, Json);
    }
}
