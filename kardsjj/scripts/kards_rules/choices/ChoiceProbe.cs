using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

namespace KLink.Bot.Engine
{
    public sealed partial class MatchEngine
    {
        internal int PendingReplies => _pendingSelections?.Count ?? 0;
        // StopFurtherActions alone does not show an unanswered deferred request.
        internal bool ContinuationPending(int id) =>
            _waitPlayContinuations.ContainsKey(id) || _pendingSelections is { Count: > 0 };
    }
}

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal Func<EffectContext, string, IDisposable?>? ObserveAnswer { get; set; }

        internal sealed class SelectionOutput(int id, int before, int after)
        {
            public string Fn => "selectTargetFromHand";
            public int Instigator => id;
            public int? Target { get; set; }
            public int QueueBefore => before;
            public int QueueAfter => after;
            public bool OriginalNull => true;
            public int Value => 0;
        }

        internal void InstallSelectionOutput(KismetCard ir, CardInstance source, List<object> evidence)
        {
            const string fn = "selectTargetFromHand";
            var calls = ir.Steps.Concat(ir.Locals.Values.SelectMany(s => s))
                .Where(s => s.Op == "call" && s.Function == fn).ToArray();
            if (calls.Length == 0) return;
            if (calls.Any(s => s.Args.Count != 2 || !s.OutParams.SequenceEqual(new[] { 1 })
                || string.IsNullOrWhiteSpace(s.Args[1].Var)))
                throw new InvalidDataException("选择手牌函数的第二个参数必须为唯一输出槽");
            var original = _dispatch[fn];
            _dispatch[fn] = (context, receiver, args) =>
            {
                if (context.Self != source || (AsCard(receiver) ?? context.Self) != source ||
                    args.Length != 2 || args[0] is not int id || id != source.CardId)
                {
                    NotifyUnimplemented(fn + "<ambiguous-instigator>");
                    return null;
                }
                int before = _engine.PendingReplies;
                var result = original(context, receiver, args);
                if (result != null) return result;
                int after = _engine.PendingReplies;
                if (after != before + 1)
                {
                    NotifyUnimplemented(fn + "<unconfirmed-reply-queue>");
                    return null;
                }
                // Inferred #266 PC0 calls the selector, PC45 writes integer
                // zero to its immediate output. The actual target is supplied
                // later via the untouched OnHandTargetSelected continuation.
                evidence.Add(new SelectionOutput(id, before, after));
                return 0;
            };
        }
    }
}

static partial class LegacyProbe
{
    static string TrialMode = "baseline";
    sealed record Option(int Index, int Id, string Name, int Owner, int Location, int Cost);
    sealed record Response(string Kind, int SourceId, Option[] Offers, int Index, Option? Selected);
    sealed record Answer(int? ChosenId, int? Instigator, int? SubjectId, string? Name,
                         int? Entry, bool EntryReached, bool Changed, int[] Steps);
    sealed class Scope(Action close) : IDisposable { public void Dispose() => close(); }

    sealed partial class Observation
    {
        public List<Observation>? Paths { get; set; }
        public int? ChoiceIndex { get; set; }
        public int? FinalChoiceIndex { get; set; }
        public int AnswerIndex { get; set; }
        public bool WaitForHandTarget { get; set; }
        public bool CallbackExpected { get; set; }
        public bool TargetRequired { get; set; }
        public List<object> TargetAttempts { get; } = [];
        public bool ContinuationPending { get; set; }
        public int? LastHandTarget { get; set; }
        public List<Response> Replies { get; } = [];
        public List<Answer> SelectionEvents { get; } = [];
        public List<object> Evidence { get; } = [];
        public List<string> RequestedSpawns { get; } = [];
    }

    static void InspectChoices(CardDatabase db, KismetLibrary library, Observation group)
    {
        group.Paths = [];
        var d = db.Find(group.Name);
        if (d == null || d.Name != group.Name) { group.Stop("missing_card"); return; }
        if (d.ChooseOneOptionCount != d.ChooseOneSelectTargets.Count ||
            d.ChooseOneOptionCount is not (0 or 2)) { group.Stop("unknown_choice_shape"); return; }
        if (!d.WaitForHandTarget && d.ChooseOneOptionCount == 0)
        { group.Stop("no_selection"); return; }
        for (int branch = 0; branch < Math.Max(1, d.ChooseOneOptionCount); ++branch)
        {
            int answers = 1;
            for (int pick = 0; pick < answers; ++pick)
            {
                var row = new Observation(group.Name, group.Seed) {
                    RestoredReturns = group.RestoredReturns,
                    ChoiceIndex = d.ChooseOneOptionCount == 0 ? null : branch,
                    AnswerIndex = pick, WaitForHandTarget = d.WaitForHandTarget
                };
                group.Paths.Add(row);
                try { Inspect(db, library, row); }
                catch (Exception error) { row.Stop("error", $"{error.GetType().Name}: {error.Message}"); }
                // Explore one actual picker only. More than one request is
                // retained as evidence but needs a separate answer tree.
                if (pick == 0 && row.Replies.Count == 1)
                    answers = Math.Clamp(row.Replies[0].Offers.Length, 1, GameState.HandCapacity);
            }
        }
        group.Stop("choices_probed");
    }

    static CardInstance? Pick(Observation row, CardInstance selecting, IReadOnlyList<CardInstance> cards,
                              string kind)
    {
        int answer = row.AnswerIndex;
        var options = cards.Select((c, i) => new Option(i, c.CardId, c.Name,
            (int)c.Owner, (int)c.Location, c.TotalKreditCost)).ToArray();
        bool valid = selecting.CardId == Source && row.Replies.Count == 0 && answer < cards.Count;
        row.Replies.Add(new(kind, selecting.CardId, options, answer, valid ? options[answer] : null));
        return valid ? cards[answer] : null;
    }

    static void SetUpChoice(MatchEngine engine, KismetCard ir, CardInstance card, Observation row)
    {
        var state = engine.State;
        if (row.ChoiceIndex is int index)
        {
            card.ChooseOne = index;
            card.SelectTargetOnPlayedFromHand = card.Definition.ChooseOneSelectTargets[index];
        }
        row.TargetRequired = card.SelectTargetOnPlayedFromHand;
        row.CallbackExpected = ir.Entrypoints.ContainsKey("OnHandTargetSelected") ||
            ir.Locals.ContainsKey("OnHandTargetSelected") || card.Definition.IsRegisteredFor("OnHandTargetSelected");
        engine.Api.InstallTrial(TrialMode, row.Evidence, row.RequestedSpawns);
        if (TrialMode is "selection" or "damage" or "both" or "bool0" or "bool1")
            engine.Api.InstallSelectionOutput(ir, card, row.Evidence);
        engine.PickHandTargetId = (selecting, cards) =>
        {
            var chosen = Pick(row, selecting, cards, "hand");
            // A true empty answer is sent as ID zero by the game's selection
            // path. Never map an invalid nonempty index to that empty answer.
            return cards.Count == 0 && row.Replies.Count == 1 && selecting == card ? 0 : chosen?.CardId;
        };
        engine.ChooseSpawnCard = (selecting, cards) =>
            Pick(row, selecting, cards, cards.All(c => c.Location == selecting.Owner.DeckOf()) ? "deck" : "pool");
        engine.Api.ObserveAnswer = (context, trigger) =>
        {
            if (context.Self != card || trigger != "OnHandTargetSelected") return null;
            string ReadState() => JsonSerializer.Serialize(new {
                board = Snapshot(state, card), all = state.AllCards.Select(Read).ToArray()
            });
            string before = ReadState();
            var trace = engine.Api.Vm.StepTrace!;
            int start = trace.Count;
            return new Scope(() =>
            {
                int[] steps = trace.Skip(start).Where(s => s.StartsWith("pc=", StringComparison.Ordinal))
                    .Take(TraceLimit).Select(s => int.Parse(s.Split(' ', 3)[1][2..])).ToArray();
                int? entry = ir.Entrypoints.TryGetValue(trigger, out int pc) ? pc : null;
                row.SelectionEvents.Add(new(context.EventArgs.ElementAtOrDefault(0) as int?,
                    context.EventArgs.ElementAtOrDefault(1) as int?, context.Trigger?.CardId, context.Trigger?.Name,
                    entry, entry is int address && steps.Contains(address), ReadState() != before, steps));
            });
        };
    }

    static void FinishChoice(MatchEngine engine, CardInstance card, Observation row)
    {
        row.FinalChoiceIndex = row.ChoiceIndex == null ? null : card.ChooseOne;
        row.ContinuationPending = engine.ContinuationPending(Source);
        row.ChoicePending = engine.State.StopFurtherActions || row.ContinuationPending;
        row.LastHandTarget = engine.LastHandTarget?.ChosenCardId;
        var selectors = row.Evidence.OfType<CardApi.SelectionOutput>().ToArray();
        if (selectors.Length == 1 && row.SelectionEvents.Count == 1 &&
            row.SelectionEvents[0].ChosenId == row.LastHandTarget && row.SelectionEvents[0].Instigator == Source)
            selectors[0].Target = row.LastHandTarget;
    }
}
