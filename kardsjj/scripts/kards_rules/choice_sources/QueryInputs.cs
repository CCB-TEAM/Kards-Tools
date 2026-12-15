// Invoke the real local query in an isolated kernel. Only the pool gate is replaced.
// The two synthetic headquarters are removed from the catalog before any query.
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

record Marker(int Id, string Name, int Owner, int Location, int Slot);
record QueryCase(string Id, ulong Seed, int Owner, string Faction, string Other,
                 string? Flag, bool? Value, bool AsText, bool ProbeAttack, Marker[] Markers);
record QueryRequest(Entry[] Entries, QueryCase[] Cases, string[] Tags);

namespace KLink.Bot.Cards
{
    public sealed partial class CardDatabase
    {
        internal void Place(GameState state, Side side, string faction)
        {
            const string fixture = "query_headquarters";
            _byName.Add(fixture, new CardDefinition {
                Name = fixture, Faction = faction, FactionId = FactionIdOf(faction), Type = "location", Defense = 20 });
            try {
                state.CreateWithId(fixture, side, side == Side.Left ? 1 : 41, side.HqOf(), 0);
                state.SetHqDefense(side, 20);
                state.SetMaxKredits(side, 12);
                state.SetKredits(side, 12);
            }
            finally { _byName.Remove(fixture); }
        }
    }
}

static class QueryInputs
{
    static readonly List<int> visits = [];
    static object? output;
    static int finishes;
    public static void At(int pc) => visits.Add(pc);

    static object Pack(List<CardInstance>? cards, bool? mark, bool? keep) =>
        new { names = cards?.Select(c => c.Name).ToArray(), ids = cards?.Select(c => c.CardId).ToArray(), mark, keep };

    public static void Finish(IReadOnlyDictionary<string, object?> values)
    {
        finishes++;
        output = Pack(values.GetValueOrDefault("cards") as List<CardInstance>,
                      values.GetValueOrDefault("markAsSeen") as bool?, values.GetValueOrDefault("keepOrder") as bool?);
    }

    static object Inspect(Entry[] entries, QueryCase scene)
    {
        visits.Clear();
        finishes = 0;
        output = null;
        if (scene.ProbeAttack)
            entries = entries.Select(e => e.Attack is null && e.Kind is ("order" or "countermeasure")
                ? e with { Attack = 99 } : e).ToArray();
        var db = CardDatabase.FromPool(entries);
        var engine = new MatchEngine(db, [], [], scene.Seed);
        var state = engine.State;
        var owner = (Side)scene.Owner;
        state.Turn = 7;
        state.ActiveSide = owner;
        foreach (var side in new[] { Side.Left, Side.Right })
            db.Place(state, side, side == owner ? scene.Faction : scene.Other);
        var subject = state.CreateWithId(scene.Id, owner, 31, owner.HandOf(), 0);
        foreach (var m in scene.Markers)
            state.CreateWithId(m.Name, (Side)m.Owner, m.Id, (CardLocation)m.Location, m.Slot);
        if (scene.Flag != null && scene.Value is bool flag)
        {
            if (scene.AsText) subject.CustomJson.Set(scene.Flag, flag ? "1" : "0", CardJsonType.String);
            else engine.Api.JsonSetBool(subject, scene.Flag, flag);
        }
        var ctx = new EffectContext { Engine = engine, State = state, Controller = owner, Self = subject };
        object Snapshot() => new {
            turn=state.Turn, active=(int)state.ActiveSide,
            credits=new[] {state.Kredits(Side.Left), state.Kredits(Side.Right)},
            hq=new[] {state.HqDefense(Side.Left), state.HqDefense(Side.Right)},
            cards=state.AllCardsInBattleOrder.Select(c => new {
                id=c.CardId, c.Name, owner=(int)c.Owner, location=(int)c.Location, slot=c.LocationNumber,
                c.Attack, c.Defense, c.TotalKreditCost, flags=c.CustomJson.OrderBy(k => k.Key).Select(k => new {
                    k.Key, k.Value, type=c.CustomJson.TypeOf(k.Key).ToString() }).ToArray()
            }).ToArray(), actions=state.ActionLog.Count
        };
        var before = Snapshot();
        var vm = engine.Api.Vm;
        object? observed = null;
        string? error = null;
        try {
            if (KismetLibrary.Default!.Find(scene.Id)?.Name != scene.Id ||
                KismetLibrary.Default.FindLocalProgram(scene.Id, "GetChooseSpawnCards") == null)
                throw new InvalidDataException();
            var list = engine.Api.GetChooseSpawnCards(ctx, subject, out bool mark, out bool keep);
            observed = Pack(list, mark, keep);
        } catch (Exception e) { error = e.GetType().Name; }
        var pcHash = SHA256.HashData(MemoryMarshal.AsBytes(CollectionsMarshal.AsSpan(visits)));
        return new {
            scene, before, after=Snapshot(), observed, output, finishes, error,
            pc_sha256=Convert.ToHexString(pcHash).ToLowerInvariant(), count=visits.Count, steps=vm.StepsExecuted,
            first=visits.Take(5).ToArray(), last=visits.TakeLast(5).ToArray(),
            faults=vm.FaultedPrograms, unsupported=vm.UnsupportedOps, missing=vm.UnimplementedCalls,
            diagnostics=state.UnimplementedCalls, end=state.Random.Seed, consumed=state.Random.ConsumedCount,
            faction=state.GetMainFactionBySide(owner),
        };
    }

    public static void Main(string[] args)
    {
        if (!BitConverter.IsLittleEndian) throw new InvalidDataException();
        var json = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        var request = JsonSerializer.Deserialize<QueryRequest>(Console.OpenStandardInput(), json)!;
        PoolProbe.Current = true;
        PoolProbe.Reserved = request.Entries.Where(e => e.Reserved).Select(e => e.Id).ToHashSet(StringComparer.Ordinal);
        KismetLibrary.Initialize(args[0]);
        if (KismetLibrary.Default is null) throw new InvalidDataException();
        var tags = request.Tags.ToDictionary(tag => tag, tag =>
            request.Entries.Where(e => GameplayTagTable.Has(e.Id, tag)).Select(e => e.Id)
                   .Order(StringComparer.Ordinal).ToArray());
        var results = request.Cases.Select(c => Inspect(request.Entries, c)).ToArray();
        JsonSerializer.Serialize(Console.OpenStandardOutput(), new { tags, results }, json);
    }
}
