using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

namespace KLink.Bot.Engine
{
    public sealed partial class MatchEngine
    {
        internal bool HasPendingChoice => _waitPlayContinuations.Count != 0 || _pendingSelections is { Count: > 0 };
    }
}

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal Action<CardInstance>? ObserveHistoryPlay { get; set; }

        // Observe the evaluated names before the built-in handlers can
        // discard unknown definitions. Do not modify arguments or results.
        internal void WatchDependencies(Action<string, string[]> watch)
        {
            foreach (string fn in _dispatch.Keys.Where(k => k.StartsWith("Spawn", StringComparison.Ordinal)
                     || k is "ConvertCard" or "Forecast" or "GetAllForecastCards").ToArray())
            {
                var original = _dispatch[fn];
                _dispatch[fn] = (context, receiver, args) =>
                {
                    var names = args.SelectMany(v => v is System.Collections.IList list
                        ? list.Cast<object?>() : new[] { v }).OfType<string>()
                        .Where(n => n.StartsWith("card_", StringComparison.Ordinal))
                        .Distinct(StringComparer.Ordinal).Order(StringComparer.Ordinal).ToArray();
                    watch(fn, names);
                    return original(context, receiver, args);
                };
            }
        }
    }
}

static partial class LegacyProbe
{
    static string SceneName = "";
    record Field(string Type, string Value);
    record CounterDelta(int Id, string Key, Field? Before, Field? After);
    sealed partial class Observation
    {
        public bool SetupAccepted { get; set; }
        public Board? SetupBefore { get; set; }
        public string? SetupAction { get; set; }
        public string? SetupEntry { get; set; }
        public string? SetupIssue { get; set; }
        public int? SetupTarget { get; set; }
        public int[] SetupSteps { get; set; } = [];
        public string[] SetupTriggers { get; set; } = [];
        public string[] SetupCalls { get; set; } = [];
        public bool SetupHandProgram { get; set; }
        public string[] SetupWarnings { get; set; } = [];
        public Dictionary<string, int> SetupUnimplemented { get; set; } = [];
        public Dictionary<string, int> SetupUnsupportedOps { get; set; } = [];
        public int SetupFaults { get; set; }
        public string[] SetupDependencies { get; set; } = [];
        public List<string> SetupRequested { get; } = [];
        public List<string> UnverifiedDependencies { get; } = [];
        public List<string> SetupUnverifiedDependencies { get; } = [];
        public CounterDelta[] SetupCounters { get; set; } = [];
        public CounterDelta[] ChangedCounters { get; set; } = [];
        public int ActiveSide { get; set; }
        public int Turn { get; set; }
    }

    static Dictionary<(int Id, string Key), Field> CaptureCounters(GameState state) =>
        state.AllCards.SelectMany(c => c.CustomJson.Select(p =>
            (Id: c.CardId, p.Key, Field: new Field(c.CustomJson.TypeOf(p.Key).ToString(), p.Value))))
            .ToDictionary(x => (x.Id, x.Key), x => x.Field);

    // Track actual typed values, separately from visible board mutations.
    static CounterDelta[] Differences(Dictionary<(int Id, string Key), Field> before, GameState state)
    {
        var after = CaptureCounters(state);
        return before.Keys.Union(after.Keys).OrderBy(x => x.Id).ThenBy(x => x.Key, StringComparer.Ordinal)
            .Select(k => new CounterDelta(k.Id, k.Key, before.GetValueOrDefault(k), after.GetValueOrDefault(k)))
            .Where(c => c.Before != c.After).ToArray();
    }

    static bool Opposing => SceneName is "opponent" or "opponent_order";
    static CardInstance SetUpBoard(GameState state, string name, bool order)
    {
        state.Turn = Opposing ? 8 : 7;
        state.ActiveSide = Opposing ? Side.Right : Side.Left;
        bool hand = SceneName is "after_play" or "in_hand" or "from_hand";
        bool front = SceneName == "frontline";
        var zone = hand ? CardLocation.HandLeft : front ? CardLocation.BoardFrontline
            : order ? CardLocation.Discard : CardLocation.BoardHqLeft;
        var card = state.CreateWithId(name, Side.Left, Source, zone, hand ? 1 : order || front ? 0 : 2);
        if (!hand) card.EnteredPlayOnTurn = SceneName == "previous_turn" ? state.Turn - 2 : state.Turn;
        if (front) state.FrontlineOwner = Side.Left;
        if (SceneName == "injured")
        {
            foreach (var id in new[] { 2, 42, Source })
            {
                var unit = state.RequireById(id);
                if (unit.Location.IsBoard() && unit.Defense > 1) unit.Defense--;
            }
            state.SetHqDefense(Side.Left, MatchEngine.InitialHqDefense - 4);
            state.UpdateHQDamagedAmountThisTurn(Side.Left, 4);
        }
        return card;
    }

    static bool PlaySource(MatchEngine engine, KismetLibrary library, CardInstance card, Observation row)
    {
        if (card.Definition.WaitForHandTarget || card.Definition.ChooseOneOptionCount > 0)
        { row.SetupIssue = "choice_required"; return false; }
        CardInstance? target = null;
        if (card.SelectTargetOnPlayedFromHand)
        {
            if (library.FindLocalProgram(card.Name, "CanPlayFromHand") == null)
            { row.SetupIssue = "target_guard_missing"; return false; }
            foreach (int id in new[] { 42, 2, 41, 1 })
            {
                var candidate = engine.State.RequireById(id);
                if (engine.Api.CanTarget(card, candidate).Can) { target = candidate; break; }
            }
            if (target is null) { row.SetupIssue = "no_legal_target"; return false; }
            row.SetupTarget = target.CardId;
        }
        if (!engine.CanPlay(card, out string reason, target))
        { row.SetupIssue = "play_rejected"; row.Error = reason; return false; }
        if (!engine.PlayCard(card, target)) { row.SetupIssue = "play_rejected"; return false; }
        return true;
    }

    static bool Prime(MatchEngine engine, KismetLibrary library, KismetCard ir, CardInstance card, Observation row,
                      HashSet<string> generated)
    {
        var state = engine.State;
        var api = engine.Api;
        row.SetupBefore = Snapshot(state, card);
        row.ActiveSide = (int)state.ActiveSide;
        row.Turn = state.Turn;
        var initial = CaptureCounters(state);
        var originals = state.AllCards.ToDictionary(c => c.CardId, c => c.Name);
        var missing = new Dictionary<string, int>(state.UnimplementedCalls);
        api.ObserveHistoryPlay = played => { if (!row.SetupAccepted && played == card) row.SetupHandProgram = true; };
        api.WatchDependencies((fn, names) =>
        {
            row.RequestedSpawns.AddRange(names);
            if (!row.SetupAccepted) row.SetupRequested.AddRange(names);
            if (names.Length == 0 || fn is "Forecast" or "GetAllForecastCards")
            {
                row.UnverifiedDependencies.Add(fn);
                if (!row.SetupAccepted) row.SetupUnverifiedDependencies.Add(fn);
            }
        });
        try
        {
            if (SceneName == "after_entry")
            {
                row.SetupAction = "MatchEngine.ExecuteOnEnterPlayEvents(31, 3)";
                row.SetupEntry = "OnEnterPlay";
                if (!ir.Entrypoints.ContainsKey(row.SetupEntry))
                { row.SetupIssue = "missing_entry"; return false; }
                engine.ExecuteOnEnterPlayEvents(card, 3);
            }
            if (SceneName == "after_play")
            {
                row.SetupAction = "MatchEngine.PlayCard(31)";
                row.SetupEntry = ir.Entrypoints.ContainsKey("OnPlayedFromHand") ? "OnPlayedFromHand" : "OnEnterPlay";
                if (!ir.Entrypoints.ContainsKey(row.SetupEntry))
                { row.SetupIssue = "missing_entry"; return false; }
                if (!PlaySource(engine, library, card, row)) return false;
            }
            if (row.SetupEntry != null)
            {
                if (state.StopFurtherActions || engine.HasPendingChoice)
                { row.SetupIssue = "choice_pending"; return false; }
                if (!card.Definition.IsOrder && !card.Location.IsBoard())
                { row.SetupIssue = "subject_left_board"; return false; }
                if (card.Definition.IsOrder && card.Location != CardLocation.Discard)
                { row.SetupIssue = "order_not_settled"; return false; }
                if (state.IsFinished || state.ActiveSide != Side.Left || state.Turn != row.Turn)
                { row.SetupIssue = "turn_changed"; return false; }
                if (Operation.EndsWith("Other", StringComparison.Ordinal) &&
                    !state.RequireById(2).Location.IsBoard())
                { row.SetupIssue = "stimulus_unavailable"; return false; }
            }
        }
        finally
        {
            row.SetupSteps = api.Vm.StepTrace!.Where(s => s.StartsWith("pc=", StringComparison.Ordinal))
                .Take(TraceLimit).Select(s => int.Parse(s.Split(' ', 3)[1][2..])).ToArray();
            row.SetupTriggers = api.TriggerTrace!.Take(TraceLimit).ToArray();
            row.SetupCalls = api.Vm.Trace!.Take(TraceLimit).ToArray();
            row.SetupWarnings = api.Vm.StepTrace!.Where(s => s.Contains("[!]") || s.Contains("[!!]"))
                .Select(s => s.Split('\n')[0].Trim()).Distinct().ToArray();
            row.SetupUnimplemented = state.UnimplementedCalls
                .Where(v => v.Value > missing.GetValueOrDefault(v.Key))
                .ToDictionary(v => v.Key, v => v.Value - missing.GetValueOrDefault(v.Key));
            foreach (var (fn, count) in api.Vm.UnimplementedCalls) row.SetupUnimplemented.TryAdd(fn, count);
            row.SetupUnsupportedOps = new(api.Vm.UnsupportedOps);
            row.SetupFaults = api.Vm.FaultedPrograms + api.Vm.UnresolvedJumps + api.Vm.StepLimitHits
                + api.Vm.UnsupportedInstructions;
            foreach (var c in state.AllCards)
                if (originals.GetValueOrDefault(c.CardId) != c.Name) generated.Add(c.Name);
            row.SetupDependencies = generated.Order(StringComparer.Ordinal).ToArray();
            row.SetupCounters = Differences(initial, state);
            row.SceneBefore = Snapshot(state, card);
        }
        if (row.SetupEntry is { } entry && ((entry == "OnPlayedFromHand" && !row.SetupHandProgram) ||
            !row.SetupSteps.Contains(ir.Entrypoints[entry]) ||
            row.SetupSteps.Length == TraceLimit || (entry == "OnEnterPlay" &&
                !row.SetupTriggers.Any(t => t.StartsWith($"OnEnterPlay → {card.Name}#{Source}（", StringComparison.Ordinal)))))
        { row.SetupIssue = "entry_not_reached"; return false; }
        row.SetupAccepted = true;
        return true;
    }
}
