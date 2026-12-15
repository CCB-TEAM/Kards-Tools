using System.Security.Cryptography;
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

namespace KLink.Bot.Engine
{
    public sealed partial class MatchEngine
    {
        internal bool HasPendingChoice => _waitPlayContinuations.Count != 0 || _pendingSelections is { Count: > 0 };
    }
}

namespace KLink.Bot.Effects.Blueprint
{
    public sealed partial class KismetVm
    {
        internal Func<KismetProgram, EffectContext, IDisposable?>? ObserveReaction;
    }
}

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal void ObserveCounterCalls(Func<string, EffectContext, object?[], Action<object?>> start)
        {
            foreach (var fn in new[] { "ShouldGotchaTrigger", "GotchaTriggered" })
            {
                var native = _dispatch[fn];
                _dispatch[fn] = (ctx, receiver, args) =>
                {
                    var finish = start(fn, ctx, args);
                    var result = native(ctx, receiver, args);
                    finish(result);
                    return result;
                };
            }
        }
    }
}

static partial class LegacyProbe
{
    static Dictionary<string, string[]> plans = [];
    static string mode = "baseline";
    static void LoadPlans(string directory, JsonSerializerOptions options)
    {
        plans = JsonSerializer.Deserialize<Dictionary<string, string[]>>(
            File.ReadAllBytes(Path.Combine(directory, "fixture.json")), options)
            ?? throw new InvalidDataException("缺少反制局面");
        mode = File.ReadAllText(Path.Combine(directory, "mode.txt"));
    }

    sealed class Scope(Action close) : IDisposable
    {
        public void Dispose() => close();
    }

    sealed record Marker(int ActiveSide, int Owner, int Location, int Activated, bool Stop, bool Pending);
    sealed record ReactionCall(string Fn, bool Signature, int? Instigator, bool? StopRequested,
        bool? SkipDiscard, Marker Before, Marker After, bool? Value, bool OriginalNull);
    sealed class ReactionWindow(string name, int entry, bool local, bool registered, int? subject,
                                Marker before, int[] played)
    {
        public string Event => name;
        public int Entry => entry;
        public bool Local => local;
        public bool Registered => registered;
        public int? Subject => subject;
        public Marker Before => before;
        public int[] PlayedThisTurn => played;
        public Marker? After { get; set; }
        public bool EntryReached { get; set; }
        public List<ReactionCall> Log { get; } = [];
        public bool Resolved
        {
            get
            {
                int guard = Log.FindIndex(c => c is { Fn: "ShouldGotchaTrigger", Signature: true, Value: true });
                int take = Log.FindIndex(c => c.Fn == "GotchaTriggered");
                if (!EntryReached || guard < 0 || take <= guard || !Log[take].Signature) return false;
                var call = Log[take];
                return call.Before.Activated > 0 && call.Before.Location == (int)CardLocation.HandLeft &&
                    call.Before.ActiveSide != call.Before.Owner && call.After.Activated == 0 &&
                    call.After.Location == (int)CardLocation.Discard;
            }
        }
    }

    sealed partial class Observation
    {
        public List<Observation>? Samples { get; set; }
        public object? Toggle { get; set; }
        public Observation? Control { get; set; }
        public string Scene { get; init; } = "";
        public bool Armed { get; init; }
        public bool ActivationVerified { get; set; }
        public object? Activation { get; set; }
        public bool SetupReady { get; set; }
        public List<string> SetupIssues { get; } = [];
        public object? Setup { get; set; }
        public List<ReactionWindow> Windows { get; } = [];
        public List<object> Evidence { get; } = [];
        public List<string> RequestedSpawns { get; } = [];
        public string[] TriggerTrace { get; set; } = [];
        public string? BeforeDigest { get; set; }
        public string? AfterDigest { get; set; }
        public uint? SeedAtAction { get; set; }
        public long? CursorAtAction { get; set; }
        public bool StimulusAccepted { get; set; }
        public int TriggerCount { get; set; }
        public bool Spent { get; set; }
        public bool StopFurtherActions { get; set; }
    }

    static Marker Mark(MatchEngine engine, CardInstance source) =>
        new((int)engine.State.ActiveSide, (int)source.Owner, (int)source.Location, source.GotchaActivated,
            engine.State.StopFurtherActions, engine.HasPendingChoice);

    // Ignore only the source itself and its activation metadata. The inactive
    // comparison already has the same resource budget as the active player.
    static string Others(GameState state) =>
        Convert.ToHexStringLower(SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(new {
            state.Turn, state.ActiveSide, state.FrontlineOwner,
            cards = state.AllCards.Where(c => c.CardId != Source).OrderBy(c => c.CardId).Select(Read),
            flags = Flags(state).Where(pair => pair.Key != Source),
            left = state.Kredits(Side.Left), right = state.Kredits(Side.Right),
            leftMax = state.MaxKredits(Side.Left), rightMax = state.MaxKredits(Side.Right)
        })));

    static void InspectReactions(CardDatabase db, KismetLibrary library, Observation group)
    {
        var name = group.Name;
        if (db.Find(name) is not { } definition || definition.Name != name)
        { group.Stop("missing_card"); return; }
        if (definition.Type != "gotcha") { group.Stop("unsupported_type"); return; }
        if (library.Find(name) is not { } ir || ir.Name != name) { group.Stop("missing_ir"); return; }
        if (CardEffectScripts.TryGet(name, out _)) { group.Stop("manual_override"); return; }
        if (definition.ChooseOneOptionCount > 0 || definition.WaitForHandTarget)
        { group.Stop("choice_required"); return; }
        group.Toggle = CheckToggle(db, group);
        group.Samples = [];
        if (plans[name].Length == 0) { group.Stop("no_known_event"); return; }
        foreach (var scene in plans[name])
        {
            Observation Run(bool armed)
            {
                var row = new Observation(name, group.Seed) {
                    Scene = scene, Armed = armed, RestoredReturns = group.RestoredReturns
                };
                try { InspectResponse(db, library, ir, row); }
                catch (Exception e) { row.Stop("error", $"{e.GetType().Name}: {e.Message}"); }
                return row;
            }
            var sample = Run(true);
            sample.Control = Run(false);
            group.Samples.Add(sample);
        }
        group.Stop("sampled");
    }

    static object CheckToggle(CardDatabase db, Observation group)
    {
        var engine = Scene(db, group.Seed);
        var state = engine.State;
        state.Turn = 7;
        var card = state.CreateWithId(group.Name, Side.Left, Source, CardLocation.HandLeft, 1);
        int initial = state.Kredits(Side.Left), cost = card.KreditCost;
        bool first = engine.PlayCard(card);
        int remaining = state.Kredits(Side.Left);
        int paid = engine.Api.JsonGetInt(card, "kreditsPayed");
        var active = Mark(engine, card);
        bool listed = engine.Api.GetActiveGotchasOrdered().Contains(Source);
        bool second = first && engine.PlayCard(card);
        var cancelled = Mark(engine, card);
        int refund = state.Kredits(Side.Left) - remaining;
        bool verified = first && second && remaining == initial - cost && paid == cost && refund == cost &&
            listed && active.Activated > 0 && active.Location == (int)CardLocation.HandLeft &&
            cancelled.Activated == 0 && cancelled.Location == active.Location &&
            !engine.Api.GetActiveGotchasOrdered().Contains(Source) &&
            !active.Stop && !active.Pending && !cancelled.Stop && !cancelled.Pending;
        return new { verified, initial, cost, first, paid, remaining, active, listed, second, refund, cancelled };
    }

    static void InspectResponse(CardDatabase db, KismetLibrary library, KismetCard ir, Observation row)
    {
        var engine = Scene(db, row.Seed);
        var state = engine.State;
        state.Turn = 7;
        string scene = row.Scene;
        var source = state.CreateWithId(row.Name, Side.Left, Source, CardLocation.HandLeft, 1);
        var api = engine.Api;
        var vm = api.Vm;
        var calls = vm.Trace = [];
        var steps = vm.StepTrace = [];
        var triggers = api.TriggerTrace = [];
        var ally = state.RequireById(2);
        var rival = state.RequireById(42);
        if (scene == "destroy_with_allies")
        {
            state.CreateWithId(UnitName, Side.Left, 21, CardLocation.BoardHqLeft, 2);
            state.CreateWithId(UnitName, Side.Left, 22, CardLocation.BoardHqLeft, 3);
        }
        if (scene is "attack_hq" or "attack_unit" or "survive" or "lethal_hq")
        {
            rival.Location = CardLocation.BoardFrontline;
            rival.LocationNumber = 0;
            state.FrontlineOwner = Side.Right;
            if (scene == "lethal_hq") state.SetHqDefense(Side.Left, 1);
            if (scene == "survive")
            {
                rival.Defense = rival.MaxDefense = 8;
                ally.Defense = ally.MaxDefense = 8;
            }
        }
        CardInstance? play = null;
        if (scene is "unit" or "covert" or "deployment" or "order" or "expensive_order" or "second_order" or "third_order")
        {
            string name = scene switch {
                "order" or "second_order" or "third_order" => "card_order_kardsjj_reaction_1",
                "expensive_order" => "card_order_kardsjj_reaction_6",
                _ => "card_infantry_kardsjj_reaction_2",
            };
            play = state.CreateWithId(name, Side.Right, 71, CardLocation.HandRight, 1);
            if (scene == "covert") play.Keywords.Add(Keyword.Covert);
            if (scene == "deployment") play.Keywords.Add(Keyword.Deployment);
            if (scene is "second_order" or "third_order")
                state.CreateWithId(name, Side.Right, 72, CardLocation.HandRight, 2);
            if (scene == "third_order")
                state.CreateWithId(name, Side.Right, 73, CardLocation.HandRight, 3);
        }

        var generated = new HashSet<string>(StringComparer.Ordinal);
        state.CardCreated += c => generated.Add(c.Name);
        var programs = new Dictionary<KismetProgram, (string Name, int Entry, bool Local)>(
            ReferenceEqualityComparer.Instance);
        foreach (var (name, address) in ir.Entrypoints)
            if (library.FindProgram(row.Name, name) is { } p) programs.Add(p, (name, address, false));
        foreach (var name in ir.Locals.Keys.Where(k => k.StartsWith("On", StringComparison.Ordinal)))
            if (library.FindLocalProgram(row.Name, name) is { } p) programs.Add(p, (name, p.Entry, true));

        ReactionWindow? active = null;
        vm.ObserveReaction = (program, ctx) =>
        {
            if (ctx.Self != source || !programs.TryGetValue(program, out var body)) return null;
            var outer = active;
            var window = new ReactionWindow(body.Name, body.Entry, body.Local,
                source.Definition.IsRegisteredFor(body.Name), ctx.Trigger?.CardId, Mark(engine, source),
                state.CardsPlayedThisTurn.Select(c => c.CardId).ToArray());
            int start = steps.Count;
            active = window;
            row.Windows.Add(window);
            return new Scope(() =>
            {
                active = outer;
                window.EntryReached = steps.Skip(start).Any(s =>
                    s.StartsWith("pc=", StringComparison.Ordinal) && s.Split(' ', 3)[1] == $"i={body.Entry}");
                window.After = Mark(engine, source);
            });
        };

        // Register before perturbation so a forced return cannot be mistaken
        // for the original function result.
        api.ObserveCounterCalls((fn, ctx, args) =>
        {
            var current = active;
            if (ctx.Self != source) return _ => { };
            bool trigger = fn == "GotchaTriggered";
            if (trigger) row.TriggerCount++;
            bool valid = trigger
                ? args.Length == 5 && args[0] == source && args[1] is int && args[2] is bool && args[3] is bool
                : args.Length == 2;
            var before = Mark(engine, source);
            int? id = args.ElementAtOrDefault(trigger ? 1 : 0) switch {
                int i => i, CardInstance c => c.CardId, _ => null,
            };
            bool? stop = trigger ? args.ElementAtOrDefault(2) as bool? : null;
            bool? skip = trigger ? args.ElementAtOrDefault(3) as bool? : null;
            return value => current?.Log.Add(new ReactionCall(fn, valid, id, stop, skip,
                before, Mark(engine, source), value as bool?, value is null));
        });
        api.InstallTrial(mode, row.Evidence, row.RequestedSpawns);

        int Faults() => vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions;
        string[] Warnings() => steps.Where(s => s.Contains("[!]") || s.Contains("[!!]"))
            .Select(s => s.Split('\n')[0].Trim()).Distinct().Take(16).ToArray();
        Dictionary<string, int> Missing()
        {
            var result = new Dictionary<string, int>(state.UnimplementedCalls);
            foreach (var (key, count) in vm.UnimplementedCalls) result.TryAdd(key, count);
            return result;
        }

        int initial = state.Kredits(Side.Left), cost = source.KreditCost;
        if (row.Armed)
        {
            row.CanPlay = engine.CanPlay(source, out string reason);
            if (row.CanPlay == true) row.Played = engine.PlayCard(source);
            if (!row.Played) { row.Stop("activation_rejected", reason); return; }
        }
        else if (initial >= cost) state.SetKredits(Side.Left, initial - cost);
        int remaining = state.Kredits(Side.Left);
        int paid = api.JsonGetInt(source, "kreditsPayed");
        var marker = Mark(engine, source);
        bool listed = api.GetActiveGotchasOrdered().Contains(Source);
        bool ownGate = api.ShouldGotchaTrigger(source, rival);
        row.Activation = new { initial, cost, remaining, paid, marker, listed, ownGate };
        row.ActivationVerified = marker.Location == (int)CardLocation.HandLeft && !marker.Pending &&
            !marker.Stop && !ownGate && remaining == initial - cost && listed == row.Armed &&
            (row.Armed ? marker.Activated > 0 && paid == cost : marker.Activated == 0);
        if (!row.ActivationVerified) { row.Stop("activation_failed"); return; }
        if (scene != "start") engine.EndTurn(Side.Left);
        if (scene is "second_order" or "third_order" && !engine.PlayCard(state.RequireById(72)))
            row.SetupIssues.Add("first_order_rejected");
        if (scene == "third_order" && row.TriggerCount == 0 && !state.StopFurtherActions &&
            !engine.HasPendingChoice && !engine.PlayCard(state.RequireById(73)))
            row.SetupIssues.Add("second_order_rejected");
        bool opposingGate = api.ShouldGotchaTrigger(source, rival);
        if (state.ActiveSide != (scene == "start" ? Side.Left : Side.Right) ||
            opposingGate != (scene != "start" && row.Armed)) row.SetupIssues.Add("wrong_gate_or_turn");
        if (row.TriggerCount > 0) row.SetupIssues.Add("already_triggered");
        if (state.StopFurtherActions || engine.HasPendingChoice) row.SetupIssues.Add("blocked");
        if (Faults() > 0 || vm.UnsupportedOps.Count > 0) row.SetupIssues.Add("vm_fault");
        var setupMissing = Missing();
        if (setupMissing.Count > 0)
        {
            bool localOnly = setupMissing.Keys.All(key => key.StartsWith("<local-ran:", StringComparison.Ordinal)
                && key.EndsWith('>') && ir.Locals.ContainsKey(key[11..^1]) && !vm.UnimplementedCalls.ContainsKey(key));
            row.SetupIssues.Add(localOnly ? "local_diagnostic" : "unimplemented");
        }
        if (Warnings().Length > 0) row.SetupIssues.Add("warning");
        if (calls.Count > TraceLimit || steps.Count > TraceLimit || triggers.Count > TraceLimit)
            row.SetupIssues.Add("trace_truncated");
        row.Setup = new {
            opposingGate, atAction = Mark(engine, source), calls = calls.Take(TraceLimit).ToArray(),
            windows = row.Windows.ToArray(), triggers = triggers.Take(TraceLimit).ToArray(),
            warnings = Warnings(), faults = Faults(), unimplemented = setupMissing,
            unsupportedOps = new Dictionary<string, int>(vm.UnsupportedOps), triggerCount = row.TriggerCount,
            dependencies = generated.Order(StringComparer.Ordinal).ToArray(),
            requestedSpawns = row.RequestedSpawns.ToArray()
        };
        // Exact local-run diagnostics permit observing the next action, but
        // stay in SetupIssues. This trial never upgrades an output to known.
        row.SetupReady = row.SetupIssues.All(issue => issue == "local_diagnostic");
        row.Windows.Clear();
        row.TriggerCount = 0;
        steps.Clear();
        calls.Clear();
        triggers.Clear();
        row.Dependencies = generated.Order(StringComparer.Ordinal).ToArray();
        if (!row.SetupReady) { row.Stop("setup_issue"); return; }
        row.Before = Snapshot(state, source);
        row.BeforeDigest = Others(state);
        row.SeedAtAction = state.Random.Seed;
        row.CursorAtAction = state.Random.ConsumedCount;
        int previousEvents = state.ActionLog.Sum(a => a.SubActions.Count);
        try
        {
            switch (scene)
            {
                case "unit": case "order": case "expensive_order": case "second_order": case "third_order":
                case "covert": case "deployment":
                    row.StimulusAccepted = engine.PlayCard(play!);
                    break;
                case "move": row.StimulusAccepted = engine.MoveUnit(rival, 0); break;
                case "attack_hq": case "lethal_hq":
                    row.StimulusAccepted = engine.Attack(rival, state.RequireById(1)); break;
                case "attack_unit": case "survive":
                    row.StimulusAccepted = engine.Attack(rival, ally); break;
                case "start": engine.EndTurn(Side.Left); row.StimulusAccepted = state.ActiveSide == Side.Right; break;
                case "end": engine.EndTurn(Side.Right); row.StimulusAccepted = state.ActiveSide == Side.Left; break;
                case "draw": row.StimulusAccepted = engine.DrawCard(Side.Right) != null; break;
                case "damage": api.DealDamage(ally, 1, rival); row.StimulusAccepted = true; break;
                case "destroy_ally": case "destroy_with_allies":
                    engine.Destroy(ally, rival); row.StimulusAccepted = true; break;
                case "destroy_enemy": engine.Destroy(rival, ally); row.StimulusAccepted = true; break;
                default: throw new InvalidDataException("未知反制局面");
            }
        }
        finally
        {
            row.After = Snapshot(state, source);
            row.AfterDigest = Others(state);
            row.Dependencies = generated.Order(StringComparer.Ordinal).ToArray();
            row.StopFurtherActions = state.StopFurtherActions;
            row.ChoicePending = engine.HasPendingChoice || row.Windows.Any(w => w.After?.Pending == true);
            row.Spent = source.GotchaActivated == 0 && source.Location == CardLocation.Discard &&
                !api.GetActiveGotchasOrdered().Contains(Source);
            row.Unimplemented = Missing().Where(kv => kv.Value > setupMissing.GetValueOrDefault(kv.Key))
                .ToDictionary(kv => kv.Key, kv => kv.Value - setupMissing.GetValueOrDefault(kv.Key));
            row.Faults = Faults();
            row.UnsupportedOps = vm.UnsupportedOps;
            row.Warnings = Warnings();
            row.Calls = calls.Take(TraceLimit).ToArray();
            row.Steps = steps.Where(s => s.StartsWith("pc=", StringComparison.Ordinal))
                .Take(TraceLimit).Select(s => int.Parse(s.Split(' ', 3)[1][2..])).ToArray();
            row.TriggerTrace = triggers.Take(TraceLimit).ToArray();
            row.Events = state.ActionLog.SelectMany(e => e.SubActions).Skip(previousEvents)
                .Select(e => e.Name).Take(TraceLimit).ToArray();
            row.EntryReached = row.Windows.Any(w => w.EntryReached);
            ReadOutputTrace(row, ir, steps, vm);
            row.Truncated = calls.Count > TraceLimit || steps.Count > TraceLimit ||
                triggers.Count > TraceLimit || row.Events.Length == TraceLimit || row.Outputs.Length == TraceLimit;
        }
        if (!row.StimulusAccepted) row.Stop("action_rejected");
        else if (row.Faults > 0 || row.UnsupportedOps.Count > 0) row.Stop("vm_fault");
        else if (row.Truncated) row.Stop("trace_truncated");
        else if (row.UnresolvedCalls.Count > 0) row.Stop("unimplemented");
        else if (row.Warnings.Length > 0) row.Stop("vm_warning");
        else if (row.ChoicePending) row.Stop("choice_pending");
        else if (row.Unimplemented.Count > 0) row.Stop("local_diagnostic");
        else if (row.TriggerCount > 0) row.Stop("trigger_output_unverified");
        else if (!row.EntryReached) row.Stop("entry_not_reached");
        else row.Stop("condition_not_met");
    }
}
