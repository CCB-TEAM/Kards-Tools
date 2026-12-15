using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        // A using scope inside the temporary RunTriggerProgram copy captures
        // only an actual VM invocation. This hook never dispatches an event.
        internal Func<EffectContext, string, IDisposable?>? ObserveWindow { get; set; }
    }
}

static partial class LegacyProbe
{
    static string EventName = "", Operation = "", TrialMode = "";

    static void LoadEvent(string directory)
    {
        string[] parts = File.ReadAllLines(Path.Combine(directory, "event.txt"));
        if (parts.Length != 2) throw new InvalidDataException("事件或局面参数缺失");
        (EventName, Operation) = (parts[0], parts[1]);
        TrialMode = File.ReadAllText(Path.Combine(directory, "mode.txt"));
    }
    sealed record Changed(int Id, Piece? Before, Piece? After);
    sealed partial class Observation
    {
        public string? Stimulus { get; set; }
        public bool StimulusAccepted { get; set; }
        public int DispatchCount { get; set; }
        public int? EventSubject { get; set; }
        public object?[] EventArguments { get; set; } = [];
        public string[] TriggerTrace { get; set; } = [];
        public Changed[] ChangedCards { get; set; } = [];
        public Board? SceneBefore { get; set; }
        public Board? SceneAfter { get; set; }
        public bool Registered { get; set; }
        public bool NestedDispatch { get; set; }
        public List<object> Evidence { get; } = [];
        public List<string> RequestedSpawns { get; } = [];
    }

    sealed class Window(Action done) : IDisposable
    {
        public void Dispose() => done();
    }

    static object? Argument(object? value) => value switch
    {
        CardInstance card => new { card.CardId, card.Name },
        int or bool or string or null => value,
        _ => value.ToString()
    };

    static void InspectEvent(CardDatabase db, KismetLibrary library, Observation row)
    {
        string name = row.Name;
        var definition = db.Find(name);
        if (definition is null || definition.Name != name) { row.Stop("missing_card"); return; }
        var ir = library.Find(name);
        if (ir is null || ir.Name != name) { row.Stop("missing_ir"); return; }
        if (!ir.Entrypoints.TryGetValue(EventName, out int entry)) { row.Stop("missing_event"); return; }
        row.Entry = entry;
        if (CardEffectScripts.TryGet(name, out _)) { row.Stop("manual_override"); return; }
        if (!definition.IsOrder && !definition.IsUnit) { row.Stop("unsupported_type"); return; }
        if (Operation is "enter" or "destroy" or "suppress" && !definition.IsUnit)
        { row.Stop("unsupported_type"); return; }
        var engine = Scene(db, row.Seed);
        var state = engine.State;
        state.Turn = 7;
        var card = state.CreateWithId(name, Side.Left, Source,
            definition.IsOrder ? CardLocation.Discard : CardLocation.BoardHqLeft, definition.IsOrder ? 0 : 2);
        card.EnteredPlayOnTurn = state.Turn;
        if (Operation == "play")
            state.CreateWithId("card_unit_kardsjj_observer_stimulus", Side.Left, 32, CardLocation.HandLeft, 1);
        var api = engine.Api;
        api.InstallTrial(TrialMode, row.Evidence, row.RequestedSpawns);
        var vm = api.Vm;
        var calls = vm.Trace = [];
        var steps = vm.StepTrace = [];
        var triggers = api.TriggerTrace = [];
        var generated = new HashSet<string>(StringComparer.Ordinal);
        state.CardCreated += c => generated.Add(c.Name);
        var priorMissing = new Dictionary<string, int>(state.UnimplementedCalls);
        row.Registered = definition.IsRegisteredFor(EventName);
        row.SceneBefore = Snapshot(state, card);
        api.ObserveWindow = (context, trigger) =>
        {
            if (context.Self != card || trigger != EventName) return null;
            if (++row.DispatchCount != 1) return null;
            int start = steps.Count, firstCall = calls.Count, firstTrigger = triggers.Count;
            var before = state.AllCards.ToDictionary(c => c.CardId, Read);
            row.Before = Snapshot(state, card);
            row.EventSubject = context.Trigger?.CardId;
            row.EventArguments = context.EventArgs.Select(Argument).ToArray();
            return new Window(() =>
            {
                row.After = Snapshot(state, card);
                var after = state.AllCards.ToDictionary(c => c.CardId, Read);
                row.ChangedCards = before.Keys.Union(after.Keys).Order()
                    .Select(id => new Changed(id, before.GetValueOrDefault(id), after.GetValueOrDefault(id)))
                    .Where(delta => JsonSerializer.Serialize(delta.Before) != JsonSerializer.Serialize(delta.After))
                    .ToArray();
                row.ExtraChange = row.ChangedCards.Length != 0 ||
                    JsonSerializer.Serialize(row.Before) != JsonSerializer.Serialize(row.After);
                row.CounterOnly = row.ExtraChange && row.ChangedCards.Length == 0 &&
                    JsonSerializer.Serialize(row.Before with { Flags = row.After.Flags }) ==
                    JsonSerializer.Serialize(row.After);
                row.NestedDispatch = triggers.Count > firstTrigger;
                row.ChoicePending = state.StopFurtherActions;
                row.Calls = calls.Skip(firstCall).Take(TraceLimit).ToArray();
                row.GuardCalls = calls.Take(firstCall).Take(TraceLimit).ToArray();
                row.Steps = steps.Skip(start).Where(s => s.StartsWith("pc=", StringComparison.Ordinal))
                    .Take(TraceLimit).Select(s => int.Parse(s.Split(' ', 3)[1][2..])).ToArray();
                row.EntryReached = row.Steps.Contains(entry) &&
                    triggers.Any(t => t.StartsWith($"{trigger} → {name}#{Source}（", StringComparison.Ordinal));
            });
        };
        try
        {
            switch (Operation)
            {
                case "end":
                    row.Stimulus = "CardApi.ExecuteEndOfTurnEvents";
                    api.ExecuteEndOfTurnEvents();
                    row.StimulusAccepted = true;
                    break;
                case "start":
                    row.Stimulus = "MatchEngine.StartTurn(left, draw=false)";
                    engine.StartTurn(Side.Left, draw: false);
                    row.StimulusAccepted = true;
                    break;
                case "enter":
                    // Existing ordinary unit in its support slot, entry method
                    // 3. The act of creating the unit is outside the window.
                    row.Stimulus = "MatchEngine.ExecuteOnEnterPlayEvents(31, 3)";
                    engine.ExecuteOnEnterPlayEvents(card, 3);
                    row.StimulusAccepted = true;
                    break;
                case "play":
                    var other = state.RequireById(32);
                    row.Stimulus = "MatchEngine.PlayCard(32)";
                    row.CanPlay = engine.CanPlay(other, out string reason);
                    if (row.CanPlay != true) { row.Stop("play_rejected", reason); break; }
                    row.Played = engine.PlayCard(other);
                    row.StimulusAccepted = row.Played && calls.Contains($"GetStopFurtherActions({other.Name}#32)");
                    if (!row.Played) row.Stop("play_rejected");
                    break;
                case "destroy":
                case "destroyOther":
                    var removed = Operation == "destroy" ? card : state.RequireById(2);
                    row.Stimulus = $"MatchEngine.Destroy({removed.CardId}, 42)";
                    engine.Destroy(removed, state.RequireById(42));
                    row.StimulusAccepted = true;
                    break;
                case "reset":
                case "resetOther":
                    var reset = Operation == "reset" ? card : state.RequireById(2);
                    row.Stimulus = $"CardApi.ResetCardInBattle({reset.CardId})";
                    api.ResetCardInBattle(reset);
                    row.StimulusAccepted = true;
                    break;
                case "suppress":
                case "suppressOther":
                    var suppressed = Operation == "suppress" ? card : state.RequireById(2);
                    row.Stimulus = $"CardApi.SuppressUnit({suppressed.CardId})";
                    api.SuppressUnit(suppressed);
                    row.StimulusAccepted = true;
                    break;
                default: throw new InvalidDataException("未核对的触发事件");
            }
        }
        finally
        {
            row.ChoicePending |= state.StopFurtherActions;
            row.SceneAfter = Snapshot(state, card);
            row.TriggerTrace = triggers.Take(TraceLimit).ToArray();
            row.Dependencies = generated.Order(StringComparer.Ordinal).ToArray();
            row.Unimplemented = state.UnimplementedCalls
                .Where(v => v.Value > priorMissing.GetValueOrDefault(v.Key))
                .ToDictionary(v => v.Key, v => v.Value - priorMissing.GetValueOrDefault(v.Key));
            foreach (var (fn, count) in vm.UnimplementedCalls) row.Unimplemented.TryAdd(fn, count);
            ReadOutputTrace(row, ir, steps, vm);
            row.UnsupportedOps = vm.UnsupportedOps;
            row.Faults = vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions;
            row.Warnings = steps.Where(s => s.Contains("[!]") || s.Contains("[!!]"))
                .Select(s => s.Split('\n')[0].Trim()).Distinct().Take(16).ToArray();
            row.Events = state.ActionLog.SelectMany(e => e.SubActions).Select(e => e.Name).Take(TraceLimit).ToArray();
            row.Truncated = calls.Count > TraceLimit || row.Steps.Length == TraceLimit ||
                row.Outputs.Length == TraceLimit || triggers.Count > TraceLimit || row.Events.Length == TraceLimit;
        }
        if (row.Faults > 0 || row.UnsupportedOps.Count > 0) row.Stop("vm_fault");
        else if (row.UnresolvedCalls.Count > 0) row.Stop("unimplemented");
        else if (row.Warnings.Length > 0) row.Stop("vm_warning");
        else if (row.Truncated) row.Stop("trace_truncated");
        else if (row.ChoicePending) row.Stop("choice_pending");
        else if (!row.StimulusAccepted) row.Stop("play_rejected", row.Error);
        else if (row.DispatchCount == 0) row.Stop(row.Registered ? "event_not_dispatched" : "not_registered");
        else if (row.DispatchCount > 1) row.Stop("multiple_dispatches");
        else if (!row.EntryReached) row.Stop("entry_not_reached");
        else if (!row.Calls.Any(fn => fn.EndsWith($"({name}#{Source})", StringComparison.Ordinal)))
            row.Stop("no_effect_calls");
        else if (!row.ExtraChange) row.Stop("effect_not_observed");
        else if (row.NestedDispatch) row.Stop("nested_dispatch");
        else if (row.Unimplemented.Count > 0) row.Stop("local_diagnostic");
        else row.Stop("observed_effect");
    }
}
