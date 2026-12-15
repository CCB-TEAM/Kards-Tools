using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal void ObserveSelectors(CardInstance card, List<object> queries)
        {
            foreach (var fn in new[] { "selectCardToDraw", "selectTargetFromHand" })
            {
                var original = _dispatch[fn];
                _dispatch[fn] = (ctx, receiver, args) =>
                {
                    bool draws = fn == "selectCardToDraw";
                    if (ctx.Self != card || args.Length != (draws ? 4 : 2) ||
                        args[0] is not int id || id != card.CardId ||
                        (draws && (args[1] is not bool || args[2] is not bool)))
                    {
                        NotifyUnimplemented(fn + "<unbound-query>");
                        return null;
                    }
                    int before = _engine.PendingReplies;
                    var actual = original(ctx, receiver, args);
                    queries.Add(new
                    {
                        fn, sourceId = id, fromDeck = draws && args[1] is true,
                        isEffect = draws && args[2] is true, queued = _engine.PendingReplies - before,
                        immediate = actual as int?, originalNull = actual == null
                    });
                    return actual;
                };
            }
        }
    }
}

static partial class LegacyProbe
{
    sealed record Stock(string[] Hand, string[] Deck, int MaxDepth, int MaxPaths);
    static Stock stock = null!;
    static void Configure(string directory, JsonSerializerOptions options)
    {
        stock = JsonSerializer.Deserialize<Stock>(File.ReadAllBytes(Path.Combine(directory, "fixture.json")), options)
            ?? throw new InvalidDataException("未提供离线手牌和牌库");
        TrialMode = File.ReadAllText(Path.Combine(directory, "mode.txt"));
    }

    static void DealStock(GameState state, Side side, int id)
    {
        for (int i = 0; i < stock.Hand.Length; ++i)
            state.CreateWithId(stock.Hand[i], side, id + 9 + i, side.HandOf(), i);
        for (int i = 0; i < stock.Deck.Length; ++i)
            state.CreateWithId(stock.Deck[i], side, id + 19 + i, side.DeckOf(), i);
    }

    sealed partial class Observation
    {
        public int[] Planned { get; set; } = [];
        public bool TreeLimited { get; set; }
        public List<object> Queries { get; } = [];
        public List<object> Created { get; } = [];
        public int NextIndex(int count)
        {
            if (Replies.Count >= stock.MaxDepth || count > GameState.HandCapacity)
            {
                TreeLimited = true;
                return -1;
            }
            // Take the first actual child now. Queue every sibling for a fresh
            // replay below. No index can select a card outside the offered set.
            return Replies.Count < Planned.Length ? Planned[Replies.Count] : 0;
        }
    }

    static void TrackSelection(MatchEngine engine, CardInstance card, Observation row)
    {
        engine.Api.ObserveSelectors(card, row.Queries);
        engine.State.CardCreated += created =>
            row.Created.Add(new { id = created.CardId, created.Name, owner = (int)created.Owner,
                                  location = created.Location.ToString() });
    }

    static void Explore(CardDatabase db, KismetLibrary library, Observation group)
    {
        group.Paths = [];
        var d = db.Find(group.Name);
        var ir = library.Find(group.Name);
        if (d == null || d.Name != group.Name) { group.Stop("missing_card"); return; }
        if (ir == null || ir.Name != group.Name) { group.Stop("missing_ir"); return; }
        if (d.ChooseOneOptionCount != 0) { group.Stop("separate_binary_choice"); return; }
        var selectors = ir.Steps.Concat(ir.Locals.Values.SelectMany(s => s))
            .Where(s => s.Op == "call" && s.Function is "selectTargetFromHand" or "selectCardToDraw").ToList();
        if (selectors.Count == 0) { group.Stop("no_selection"); return; }
        foreach (var instruction in selectors)
        {
            int last = instruction.Function == "selectCardToDraw" ? 3 : 1;
            if (instruction.Args.Count != last + 1 || !instruction.OutParams.SequenceEqual(new[] { last })
                || string.IsNullOrWhiteSpace(instruction.Args[last].Var))
            { group.Stop("unknown_selection_signature"); return; }
        }
        var pending = new Queue<int[]>();
        pending.Enqueue([]);
        while (pending.TryDequeue(out var plan))
        {
            if (group.Paths.Count >= stock.MaxPaths) { group.TreeLimited = true; break; }
            var row = new Observation(group.Name, group.Seed) {
                Planned = plan, WaitForHandTarget = d.WaitForHandTarget, RestoredReturns = group.RestoredReturns
            };
            group.Paths.Add(row);
            try { Inspect(db, library, row); }
            catch (Exception ex) { row.Stop("error", $"{ex.GetType().Name}: {ex.Message}"); }
            var outputs = row.Evidence.OfType<CardApi.SelectionOutput>().ToArray();
            if (outputs.Length == row.Replies.Count && outputs.Length == row.SelectionEvents.Count)
                for (int i = 0; i < outputs.Length; ++i)
                    if (row.SelectionEvents[i].Instigator == Source &&
                        row.SelectionEvents[i].ChosenId == row.Replies[i].Selected?.Id)
                        outputs[i].Target = row.SelectionEvents[i].ChosenId;
            if (row.TreeLimited || row.Replies.Count < plan.Length) group.TreeLimited = true;
            for (int depth = plan.Length; depth < row.Replies.Count; ++depth)
            {
                var answer = row.Replies[depth];
                if (answer.Index != 0 || answer.Offers.Length == 0) break;
                for (int i = 1; i < answer.Offers.Length; ++i)
                {
                    if (pending.Count + group.Paths.Count >= stock.MaxPaths)
                    { group.TreeLimited = true; break; }
                    pending.Enqueue(row.Replies.Take(depth).Select(reply => reply.Index).Append(i).ToArray());
                }
            }
        }
        group.Stop(group.TreeLimited ? "tree_limited" : "choices_probed");
    }
}
