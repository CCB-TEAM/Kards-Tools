// Test-only observer in a private, temporary KLink build. No live game or deck.
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

record Scene(string Id, int Owner, string Faction, string Other, ulong Seed, Marker[] Markers,
             int Credits, string? Flag, int? Target, int[] Picks, string Mode, bool Local);
record Batch(Entry[] Entries, Scene[] Trials, string[] Tags);

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal void ObserveSelections(List<object> events)
        {
            static object? Arg(object? item) => item switch
            {
                CardInstance card => new { card = card.CardId }, Side side => (int)side,
                List<int> ids => ids.ToArray(),
                int or bool or string => item, _ => null
            };
            foreach (string method in new[] {
                "ChangeKreditCost", "ChangeOperationCost", "ChangeAttack", "ChangeDefense",
                "MoveCardToTopOfOwnersDeck", "SpawnCardInHandBySide", "CustomAbilityAdd",
                "DiscardCardFromHand", "ConvertCard", "SetCardSeen", "LoseKreditSlot",
                "JSON_GetBool", "JSON_SetBool", "PersistCustomFields", "AddToTriggerQueue",
                "GetKreditsBySide", "DamageMultipleCards", "GetMainNationForSide",
                "AddCustomGameplayTag", "RandomIntFromRangeWithStream" })
            {
                if (!_dispatch.TryGetValue(method, out var original)) continue;
                _dispatch[method] = (ctx, recv, args) =>
                {
                    var inputs = args.Select(Arg).ToArray();
                    var answer = original(ctx, recv, args);
                    events.Add(new { method, source = ctx.Self?.CardId, args = inputs, output = Arg(answer) });
                    return answer;
                };
            }
        }

        // Used only when a local CanPlayFromHand rejected the empty hand/deck.
        // Its boundary result is never counted as PlayCard or a legal move.
        internal int? ProbeEmpty(MatchEngine engine, CardInstance source)
        {
            var ctx = new EffectContext { Engine=engine, State=engine.State, Controller=source.Owner, Self=source };
            return _dispatch["selectCardToDraw"](ctx, null, [source.CardId, false, false, null]) as int?;
        }
    }
}

static class Selection
{
    static readonly List<int> visits = [];
    static List<object> costs = [];
    static bool collecting;
    static MatchEngine engine = null!;
    static KismetProgram? play;
    static object? entered;
    static List<object> choices = [], assignments = [], pools = [], shuffles = [],
                        developed = [], triggers = [], replies = [];
    static readonly HashSet<string> missing = [];

    static object Flags(CardInstance c) => c.CustomJson.OrderBy(k => k.Key).Select(k => new {
        k.Key, k.Value, type=c.CustomJson.TypeOf(k.Key).ToString() }).ToArray();

    static object Arrays(CardInstance c) => c.BlueprintVariables
        .Where(p => p.Value is System.Collections.IList)
        .OrderBy(p => p.Key)
        .ToDictionary(p => p.Key, p => ((System.Collections.IList)p.Value!).Cast<object?>()
            .Select(item => item is CardInstance card ? new { id=card.CardId, card.Name } : null).ToArray());

    static string[] Aliases(List<CardInstance>? cards) => engine.State.ById(31)!.BlueprintVariables
        .Where(k => cards != null && ReferenceEquals(cards, k.Value)).Select(k => k.Key)
        .Order(StringComparer.Ordinal).ToArray();

    static object Status(GameState s) => new {
        turn=s.Turn, active=(int)s.ActiveSide, left=s.Kredits(Side.Left), right=s.Kredits(Side.Right),
        slots=new[] { s.MaxKredits(Side.Left), s.MaxKredits(Side.Right) },
        restrictions=s.GameplayRestrictions.Count, effects=s.GameplaySideEffects.Count,
        seed=s.Random.Seed, cursor=s.Random.ConsumedCount,
        queued=engine.Queued, pending=engine.Waiting,
        queue=s.TriggerQueue.Select(c => c.CardId).ToArray(),
        cards=s.AllCardsInBattleOrder.Select(c => new {
            card=ChoiceRun.Read(c), location=(int)c.Location, flags=Flags(c),
            references=c.BlueprintVariables.Where(k => k.Value is CardInstance)
                .OrderBy(k => k.Key).ToDictionary(k => k.Key, k => ((CardInstance)k.Value!).CardId)
        }).ToArray()
    };

    public static void Begin(EffectContext context)
    {
        if (collecting || choices.Count >= 4) throw new InvalidDataException("unexpected query recursion");
        visits.Clear();
        costs = [];
        var s = context.State;
        var self = context.Self!;
        entered = new { source=self.CardId, side=(int)self.Owner, state=Status(s), arrays=Arrays(self),
                        faction=s.GetMainFactionBySide(self.Owner) };
        collecting = true;
    }

    public static void At(int pc)
    {
        if (collecting) visits.Add(pc);
    }

    public static void Cost(KismetStep step, object? receiver, object? stored, bool handled)
    {
        if (!collecting) return;
        var card = receiver as CardInstance;
        costs.Add(new { pc=step.Index, id=card?.CardId, name=card?.Name,
                        total=card?.TotalKreditCost, result=stored as int?, handled });
    }

    public static void End(IReadOnlyDictionary<string, object?> values)
    {
        if (!collecting) throw new InvalidDataException("no query frame");
        collecting = false;
        var cards = values.GetValueOrDefault("cards") as List<CardInstance>;
        var pcHash = SHA256.HashData(MemoryMarshal.AsBytes(CollectionsMarshal.AsSpan(visits)));
        choices.Add(new { entered, after=Status(engine.State), count=visits.Count, costs,
            arrays=Arrays(engine.State.ById(31)!), aliases=Aliases(cards),
            pc_sha256=Convert.ToHexString(pcHash).ToLowerInvariant(),
            output = new { names=cards?.Select(c => c.Name).ToArray(), ids=cards?.Select(c => c.CardId).ToArray(),
                           mark=values.GetValueOrDefault("markAsSeen") as bool?,
                           keep=values.GetValueOrDefault("keepOrder") as bool? } });
    }

    public static void Assigned(EffectContext ctx, KismetStep step, object?[] args,
                                object result, object? stored, bool handled)
    {
        assignments.Add(new { step.Index, source = ctx.Self?.CardId, args = args.Length,
            id = args.ElementAtOrDefault(0) as int?, deck = args.ElementAtOrDefault(1) as bool?,
            effect = args.ElementAtOrDefault(2) as bool?, queued = ctx.Engine.Queued,
            written = handled && ReferenceEquals(result, stored)
                      && play?.Steps.Any(s => ReferenceEquals(s, step)) == true, immediate = stored as int? });
    }

    public static void Missing(string fn, int index) => missing.Add($"{fn}@{index}");

    public static void Trigger(EffectContext ctx, string name) =>
        triggers.Add(new { name, source = ctx.Self?.CardId, target = ctx.Trigger?.CardId,
                           selected = ctx.EventArg(0) as int?, instigator = ctx.EventArg(1) as int? });

    static object Pack(List<CardInstance> cards) => new {
        names=cards.Select(c => c.Name).ToArray(), ids=cards.Select(c => c.CardId).ToArray() };

    public static void Options(EffectContext ctx, CardInstance selecting, List<CardInstance> cards,
                               bool mark, bool keep) =>
        pools.Add(new { source=selecting.CardId, cards=Pack(cards), mark, keep,
                        seed=ctx.State.Random.Seed, cursor=ctx.State.Random.ConsumedCount });

    public static void Shuffled(GameState state, List<CardInstance> cards) =>
        shuffles.Add(new { cards=Pack(cards), seed=state.Random.Seed, cursor=state.Random.ConsumedCount,
                           aliases=Aliases(cards), arrays=Arrays(state.ById(31)!) });

    public static void Developed(CardInstance selecting, CardInstance card, bool effect) =>
        developed.Add(new { source=selecting.CardId, effect, card=ChoiceRun.Read(card), pick=engine.LastPick });

    public static void Replied(CardInstance selecting, CardInstance card) =>
        replies.Add(new { source=selecting.CardId, card=ChoiceRun.Read(card), flags=Flags(selecting),
                          queue=engine.State.TriggerQueue.Select(c => c.CardId).ToArray() });

    static object Play(Entry[] entries, KismetLibrary library, Scene scene)
    {
        choices=[]; assignments=[]; pools=[]; shuffles=[]; developed=[]; triggers=[]; replies=[];
        missing.Clear();
        collecting = false;
        PoolProbe.Bind(entries, scene.Id, library);
        play = library.FindProgram(scene.Id, "OnPlayedFromHand");
        var db = CardDatabase.FromPool(entries);
        engine = new MatchEngine(db, [], [], scene.Seed);
        var s = engine.State;
        var owner = (Side)scene.Owner;
        s.Turn=7;
        s.ActiveSide = owner;
        foreach (var side in new[] { Side.Left, Side.Right })
        {
            db.Place(s, side, side == owner ? scene.Faction : scene.Other);
            s.SetKredits(side, side == owner ? scene.Credits : 0);
        }
        var source = s.CreateWithId(scene.Id, owner, 31, owner.HandOf(), 0);
        foreach (var m in scene.Markers)
            s.CreateWithId(m.Name, (Side)m.Owner, m.Id, (CardLocation)m.Location, m.Slot);
        var target = scene.Target is int id ? s.ById(id) : null;
        if (scene.Flag != null) engine.Api.JsonSetBool(source, scene.Flag, true);
        var vm = engine.Api.Vm;
        var offers = new List<object>();
        var creations = new List<object>();
        var moves = new List<object>();
        var events = new List<object>();
        engine.Api.ObserveSelections(events);
        s.CardCreated += card => creations.Add(ChoiceRun.Read(card));
        s.CardMoved += (card, old, _, _, _) =>
            moves.Add(new { id = card.CardId, from = old.ToString(), to = card.Location.ToString() });
        engine.ChooseSpawnCard = (selecting, cards) =>
        {
            var index = offers.Count < scene.Picks.Length ? scene.Picks[offers.Count] : -1;
            var chosen = selecting == source && index >= 0 && index < cards.Count ? cards[index] : null;
            offers.Add(new { source=selecting.CardId, options=cards.Select(ChoiceRun.Read).ToArray(),
                             selected=chosen?.Name, selected_id=chosen?.CardId, index });
            return chosen;
        };
        var before = Status(s);
        bool can = false, played = false, attempted = false;
        bool? local = null;
        int? direct = null;
        string? error = null, reason = null;
        try
        {
            if (CardEffectScripts.TryGet(scene.Id, out _)) throw new InvalidDataException("manual override");
            if (scene.Local)
                local = (target == null ? engine.Api.CanPlayFromHandOn(source, null)
                                        : engine.Api.CanTarget(source, target)).Can;
            can = engine.CanPlay(source, out reason, target);
            if (scene.Mode == "direct_empty")
            {
                if (local != false) throw new InvalidDataException("invalid empty control");
                direct = engine.Api.ProbeEmpty(engine, source);
            }
            else if (local != false)
            {
                attempted = true;
                played = engine.PlayCard(source, target);
            }
        }
        catch (Exception ex) { error = ex.GetType().Name; }
        return new {
            scene, before, after=Status(s), local, can, attempted, played, error, direct, reason,
            seen=s.AllCardsInBattleOrder.Where(c => c.CardSeen).Select(c => c.CardId).Order().ToArray(),
            engine.LastPick, db.Count, offers, creations, moves, events, assignments, choices, pools, shuffles,
            developed, triggers, replies, missing=missing.Order().ToArray(), evidence=PoolProbe.Evidence(),
            faults=vm.FaultedPrograms, steps=vm.StepsExecuted, unsupported=vm.UnsupportedOps,
            unresolved=vm.UnimplementedCalls, diagnostics=s.UnimplementedCalls
        };
    }

    public static void Main(string[] args)
    {
        if (!BitConverter.IsLittleEndian) throw new InvalidDataException();
        var json = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        var batch = JsonSerializer.Deserialize<Batch>(Console.OpenStandardInput(), json)!;
        KismetLibrary.Initialize(args[0]);
        var library = KismetLibrary.Default ?? throw new InvalidDataException();
        var restores = new Dictionary<string, Dictionary<string, int>>();
        foreach (var name in batch.Trials.Select(t => t.Id).Distinct())
        {
            var ir = library.Find(name);
            if (ir is null || ir.Name != name) throw new InvalidDataException();
            restores[name] = LegacyProbe.RestoreDispatchReturns(library, ir);
        }
        var tags = batch.Tags.ToDictionary(tag => tag, tag =>
            batch.Entries.Where(e => GameplayTagTable.Has(e.Id, tag)).Select(e => e.Id)
                         .Order(StringComparer.Ordinal).ToArray());
        var results = batch.Trials.Select(t => Play(batch.Entries, library, t)).ToArray();
        JsonSerializer.Serialize(Console.OpenStandardOutput(), new { tags, restores, results }, json);
    }
}
