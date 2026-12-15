// Inspect the old engine's actual ordinary play path on an isolated board.
// An observed effect here is not evidence of compatibility with a new client.
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

static class LegacyProbe
{
    const string UnitName = "card_unit_30th_regiment";
    const int Source = 31;
    const int TraceLimit = 2048;
    record Request(string[] Names, ulong Seed, bool RepairDispatch);
    record Piece(int Id, string Name, int Owner, int Location, int Slot, int Attack, int Defense,
                 int MaxDefense, int Kredits, int Operation, int Pinned, int Armor,
                 string? CustomAbility, string[] Keywords);
    record Board(int Kredits, int Cost, string Zone, int Location, int[] Hq, int[] Resources,
                 Piece[] Units, int[][] Hands, int[][] Decks, int[][] Discards, Dictionary<int, string> Flags);
    record OutputEvidence(string Fn, int Index, string[] ExpectedSlots, string? Write, string? Warning,
                          bool IsLocal, bool SignatureMatched);

    sealed class Observation(string name, ulong seed)
    {
        public string Name => name;
        public ulong Seed => seed;
        public string Status { get; set; } = "unverified";
        public bool Ok => Status == "observed_effect";
        public bool ChoicePending { get; set; }
        public bool ObservedWithoutDiagnostic => ObservedAfterLocalAudit(this);
        public bool? CanPlay { get; set; }
        public bool Played { get; set; }
        public int? Target { get; set; }
        public string? Error { get; set; }
        public Board? Before { get; set; }
        public Board? After { get; set; }
        public int? Entry { get; set; }
        public bool EntryReached { get; set; }
        public bool ExtraChange { get; set; }
        public bool CounterOnly { get; set; }
        public string[] Calls { get; set; } = [];
        public string[] GuardCalls { get; set; } = [];
        public int[] Steps { get; set; } = [];
        public string[] Events { get; set; } = [];
        public string[] Warnings { get; set; } = [];
        public Dictionary<string, int> Unimplemented { get; set; } = [];
        public Dictionary<string, int> LocalRuns { get; set; } = [];
        public Dictionary<string, int> EntrypointRuns { get; set; } = [];
        public Dictionary<string, int> UnresolvedCalls { get; set; } = [];
        public OutputEvidence[] Outputs { get; set; } = [];
        public Dictionary<string, int> UnsupportedOps { get; set; } = [];
        public int Faults { get; set; }
        public bool Truncated { get; set; }
        public Dictionary<string, int> RestoredReturns { get; set; } = [];
        public string[] Dependencies { get; set; } = [];
        public void Stop(string status, string? error = null) { Status = status; Error = error; }
    }

    // Supplemental evidence only. Preserve Status, Ok and every original counter.
    // A local execution marker cannot bypass pending choices or missing outputs.
    static bool ObservedAfterLocalAudit(Observation row)
    {
        if (row.Status is not ("observed_effect" or "local_diagnostic") ||
            row.CanPlay != true || !row.Played || row.ChoicePending || row.Entry == null ||
            !row.EntryReached || !row.ExtraChange || row.Truncated || row.Error != null ||
            row.Faults != 0 || row.UnsupportedOps.Count != 0 || row.Warnings.Length != 0 ||
            row.EntrypointRuns.Count != 0 || row.UnresolvedCalls.Count != 0 ||
            row.Unimplemented.Count != row.LocalRuns.Count ||
            !row.Calls.Any(s => s.EndsWith($"({row.Name}#{Source})", StringComparison.Ordinal)))
            return false;
        if (row.LocalRuns.Count == 0) return row.Ok;
        foreach (var (fn, count) in row.LocalRuns)
        {
            string expected = $"{fn}({row.Name}#{Source})";
            if (count <= 0 || row.Unimplemented.GetValueOrDefault($"<local-ran:{fn}>") != count ||
                row.GuardCalls.Concat(row.Calls).Count(call => call == expected) != count)
                return false;
            var local = row.Outputs.Where(o => o.IsLocal && o.Fn == fn).ToArray();
            if (local.Length != count) return false;
            foreach (var o in local)
            {
                if (!o.SignatureMatched || o.Warning != null || o.ExpectedSlots.Length == 0 ||
                    string.IsNullOrWhiteSpace(o.Write)) return false;
                string[] writes = o.Write.Split(", ", StringSplitOptions.None);
                if (writes.Length != o.ExpectedSlots.Length) return false;
                for (int i = 0; i < writes.Length; ++i)
                {
                    string[] pair = writes[i].Split('=', StringSplitOptions.TrimEntries);
                    if (pair.Length != 2 || pair[0] != o.ExpectedSlots[i] || pair[1] is "" or "null")
                        return false;
                }
            }
        }
        return true;
    }

    public static void Main(string[] args)
    {
        var json = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase };
        string directory = args[0];
        var request = JsonSerializer.Deserialize<Request>(Console.OpenStandardInput(), json)!;
        var db = CardDatabase.Load(directory);
        KismetLibrary.Initialize(Path.Combine(directory, "card-ir.json"));
        var library = KismetLibrary.Default ?? throw new InvalidDataException(KismetLibrary.LoadError);
        var restored = new Dictionary<string, Dictionary<string, int>>();
        var outputs = request.Names.Select(name =>
        {
            var result = new Observation(name, request.Seed);
            try
            {
                if (request.RepairDispatch && library.Find(name) is { } ir && ir.Name == name)
                {
                    if (!restored.TryGetValue(name, out var added))
                        restored.Add(name, added = RestoreDispatchReturns(library, ir));
                    result.RestoredReturns = added;
                }
                Inspect(db, library, result);
            }
            catch (Exception error) { result.Stop("error", $"{error.GetType().Name}: {error.Message}"); }
            return result;
        }).ToArray();
        JsonSerializer.Serialize(Console.OpenStandardOutput(), outputs, json);
    }

    // The integrated BuildEntryProgram prepends a synthetic pushFlow, then
    // computes reachability starting at the event body. Its prelude's target
    // can be omitted. Only restore the *existing* exact return statement.
    // Programs live in this diagnostic process's private KismetLibrary cache.
    static Dictionary<string, int> RestoreDispatchReturns(KismetLibrary library, KismetCard ir)
    {
        var added = new Dictionary<string, int>();
        if (ir.Steps.FirstOrDefault() is not { Op: "pushFlow", Index: 0 } dispatch) return added;
        int address = dispatch.JumpTarget;
        if (address < 0 || ir.Steps.Select(s => s.Index).Distinct().Count() != ir.Steps.Count)
            throw new InvalidDataException("分派地址无效或语句编号有冲突");
        var original = ir.Steps.SingleOrDefault(s => s.Index == address);
        // Unknown, absent, or nonterminal destinations must never become a return.
        if (original == null || original.Op != "return" || original.UnknownInst != null) return added;
        foreach (var (name, entry) in ir.Entrypoints)
        {
            var program = library.FindProgram(ir.Name, name);
            if (program == null || program.Steps.Any(s => s.Index == address)) continue;
            if (program.Steps is not List<KismetStep> steps || steps.Count < 4 ||
                steps[0].Index >= 0 || steps[0].Index != program.Entry ||
                steps[0].Op != "pushFlow" || steps[0].JumpTarget != address ||
                steps[1].Index >= 0 || steps[1].Op != "jump" || steps[1].JumpTarget != entry ||
                !steps.Any(s => s.Index == entry) || steps[^1].Index >= 0 || steps[^1].Op != "return")
                throw new InvalidDataException($"无法确认 {name} 的分派前导");
            // After the synthetic terminal, never on the old fall-through path.
            steps.Add(original);
            if (!ReferenceEquals(library.FindProgram(ir.Name, name)?.Steps[^1], original))
                throw new InvalidDataException($"无法核实 {name} 的原始返回语句");
            added[name] = address;
        }
        return added;
    }

    static MatchEngine Scene(CardDatabase db, ulong seed)
    {
        var engine = new MatchEngine(db, [], [], seed);
        var state = engine.State;
        state.ActiveSide = Side.Left;
        foreach (var (side, id) in new[] { (Side.Left, 1), (Side.Right, 41) })
        {
            state.SetMaxKredits(side, 12);
            state.SetKredits(side, 12);
            state.CreateWithId("card_location_berlin", side, id, side.HqOf(), 0);
            state.SetHqDefense(side, MatchEngine.InitialHqDefense);
            state.CreateWithId(UnitName, side, id + 1, side.HqOf(), 1);
            state.CreateWithId(UnitName, side, id + 2, side.HandOf(), 0);
            for (int i = 0; i < 4; ++i) state.CreateWithId(UnitName, side, id + 3 + i, side.DeckOf(), i);
        }
        return engine;
    }

    // KLink also puts execution diagnostics in the "unimplemented" counter.
    // Keep the raw counts and distinguish confirmed local bodies from misses.
    // Shape agreement alone is not proof that an input value was non-null.
    static void ReadOutputTrace(Observation row, KismetCard ir, List<string> steps, KismetVm vm)
    {
        foreach (var (key, count) in row.Unimplemented)
        {
            if (key.StartsWith("<local-ran:", StringComparison.Ordinal) && key.EndsWith('>') &&
                ir.Locals.ContainsKey(key[11..^1]) && !vm.UnimplementedCalls.ContainsKey(key))
                row.LocalRuns[key[11..^1]] = count;
            else if (key.StartsWith("<entrypoint-ran:", StringComparison.Ordinal) && key.EndsWith('>') &&
                ir.Entrypoints.ContainsKey(key[16..^1]) && !vm.UnimplementedCalls.ContainsKey(key))
                row.EntrypointRuns[key[16..^1]] = count;
            else row.UnresolvedCalls[key] = count;
        }
        var calls = ir.Steps.Concat(ir.Locals.Values.SelectMany(x => x))
            .Where(s => s.Op == "call").ToLookup(s => (s.Index, s.Function));
        var stack = new List<(int Index, string Function)>();
        var output = new List<OutputEvidence>();
        for (int i = 0; i < steps.Count && output.Count < TraceLimit; ++i)
        {
            string line = steps[i].TrimStart();
            if (line.StartsWith("pc=", StringComparison.Ordinal))
            {
                var parts = line.Split(' ', 4);
                if (parts.Length == 4 && parts[2] == "call" && int.TryParse(parts[1][2..], out int address))
                    stack.Add((address, parts[3]));
                continue;
            }
            int marker = line.IndexOf(" → ", StringComparison.Ordinal);
            if (marker < 0) continue;
            string fn = line[..marker];
            int position = stack.FindLastIndex(call => call.Function == fn);
            if (position < 0) continue;
            var site = stack[position];
            stack.RemoveAt(position);
            var matches = calls[site].ToList();
            var call = matches.Count == 1 ? matches[0] : null;
            bool local = row.LocalRuns.ContainsKey(fn);
            string next = i + 1 < steps.Count ? steps[i + 1].TrimStart() : "";
            string? warning = next.StartsWith("[!]", StringComparison.Ordinal) ? next : null;
            string? write = next.StartsWith("写入 ", StringComparison.Ordinal) ? next[3..] :
                            next.StartsWith("写入多输出 ", StringComparison.Ordinal) ? next[6..] : null;
            if (!local && warning == null && write == null) continue;
            string[] slots = call?.OutParams.Select(p => p >= 0 && p < call.Args.Count
                ? call.Args[p].Var ?? "" : "").ToArray() ?? [];
            bool matched = local && call != null &&
                ir.LocalInputs.TryGetValue(fn, out var inputs) && inputs.Count == call.Args.Count - slots.Length &&
                ir.LocalOutputs.TryGetValue(fn, out var outputs) && outputs.Count == slots.Length &&
                slots.All(s => s.Length > 0) && slots.Distinct().Count() == slots.Length;
            output.Add(new(fn, site.Index, slots, write, warning, local, matched));
        }
        row.Outputs = output.ToArray();
    }

    static Piece Read(CardInstance c) =>
        new(c.CardId, c.Name, (int)c.Owner, (int)c.Location, c.LocationNumber, c.Attack, c.Defense,
            c.MaxDefense, c.TotalKreditCost, c.TotalOperationCost, c.PinnedTurns,
            c.HeavyArmor, c.CustomAbility, c.Keywords.Order(StringComparer.Ordinal).ToArray());

    // Hash typed, ordered fixture data. The digest can reveal a change even
    // when a counter or boolean is the only effect of an event.
    static Dictionary<int, string> Flags(GameState state) => state.AllCards
        .Where(c => c.CustomJson.Count != 0).OrderBy(c => c.CardId)
        .ToDictionary(c => c.CardId, c => Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(
            JsonSerializer.SerializeToUtf8Bytes(c.CustomJson.OrderBy(p => p.Key, StringComparer.Ordinal)
                .Select(kv => new { kv.Key, kv.Value, Type = c.CustomJson.TypeOf(kv.Key) })))));

    static Board Snapshot(GameState state, CardInstance card)
    {
        Side[] sides = [Side.Left, Side.Right];
        int[][] Ids(Func<Side, List<CardInstance>> zone) =>
            sides.Select(s => zone(s).Select(c => c.CardId).ToArray()).ToArray();
        string zone = card.Location switch
        {
            CardLocation.HandLeft or CardLocation.HandRight => "hand",
            CardLocation.BoardHqLeft or CardLocation.BoardHqRight => "support",
            CardLocation.BoardFrontline => "front",
            CardLocation.Discard => "discard",
            CardLocation.DeckLeft or CardLocation.DeckRight => "deck",
            _ => "other"
        };
        return new(state.Kredits(Side.Left), card.TotalKreditCost, zone, (int)card.Location,
            sides.Select(state.HqDefense).ToArray(),
            [state.MaxKredits(Side.Left), state.MaxKredits(Side.Right), state.Kredits(Side.Right)],
            state.AllCards.Where(c => c.Location.IsBoard() && !c.IsHq).Select(Read).ToArray(),
            Ids(state.Hand), Ids(state.Deck), Ids(state.Discard), Flags(state));
    }

    // Payment, normal placement and discarding the order alone cannot prove
    // that its effect ran. Ignore the played card's normal zone transition.
    static string ExtraState(GameState state) => JsonSerializer.Serialize(new
    {
        cards = state.AllCards.Select(c => c.CardId == Source
            ? Read(c) with { Location = 0, Slot = 0 } : Read(c)),
        leftMax = state.MaxKredits(Side.Left),
        rightMax = state.MaxKredits(Side.Right),
        right = state.Kredits(Side.Right),
        state.GameplayRestrictions,
        state.GameplaySideEffects
    });

    static void Inspect(CardDatabase db, KismetLibrary library, Observation row)
    {
        string name = row.Name;
        var definition = db.Find(name);
        if (definition is null || definition.Name != name) { row.Stop("missing_card"); return; }
        if (!definition.IsOrder && !definition.IsUnit) { row.Stop("unsupported_type"); return; }
        var ir = library.Find(name);
        if (ir is null || ir.Name != name) { row.Stop("missing_ir"); return; }
        if (CardEffectScripts.TryGet(name, out _)) { row.Stop("manual_override"); return; }
        var engine = Scene(db, row.Seed);
        var state = engine.State;
        var vm = engine.Api.Vm;
        var calls = vm.Trace = [];
        var steps = vm.StepTrace = [];
        int callStart = -1, stepStart = -1;
        state.CardMoved += (c, from, _, _, _) =>
        {
            if (c.CardId == Source && from == CardLocation.HandLeft && callStart == -1)
                (callStart, stepStart) = (calls.Count, steps.Count);
        };
        var priorMissing = new Dictionary<string, int>(state.UnimplementedCalls);
        var card = state.CreateWithId(name, Side.Left, Source, CardLocation.HandLeft, 1);
        var initial = state.AllCards.ToDictionary(c => c.CardId, c => c.Name);
        var generated = new HashSet<string>(StringComparer.Ordinal);
        state.CardCreated += c => generated.Add(c.Name);
        row.Before = Snapshot(state, card);
        string previous = ExtraState(state);
        if (ir.Entrypoints.TryGetValue("OnPlayedFromHand", out int entry)) row.Entry = entry;
        else if (ir.Locals.TryGetValue("OnPlayedFromHand", out var body) && body.Count > 0)
            row.Entry = body[0].Index;

        try
        {
            if (definition.ChooseOneOptionCount > 0 || definition.WaitForHandTarget)
            {
                row.Stop("choice_required");
                return;
            }
            CardInstance? target = null;
            if (card.SelectTargetOnPlayedFromHand)
            {
                if (library.FindLocalProgram(name, "CanPlayFromHand") == null)
                {
                    row.Stop("target_guard_missing");
                    return;
                }
                foreach (int id in new[] { 42, 2, 41, 1 })
                {
                    var unit = state.RequireById(id);
                    if (engine.Api.CanTarget(card, unit).Can) { target = unit; break; }
                }
                if (target == null) { row.Stop("no_legal_target"); return; }
                row.Target = target.CardId;
            }
            row.CanPlay = engine.CanPlay(card, out string reason, target);
            if (row.CanPlay != true) { row.Stop("play_rejected", reason); return; }
            row.Played = engine.PlayCard(card, target);
            if (!row.Played) row.Stop("play_rejected");
        }
        finally
        {
            row.ChoicePending = state.StopFurtherActions;
            row.After = Snapshot(state, card);
            foreach (var c in state.AllCards)
                if (initial.GetValueOrDefault(c.CardId) != c.Name) generated.Add(c.Name);
            row.Dependencies = generated.Order(StringComparer.Ordinal).ToArray();
            row.ExtraChange = ExtraState(state) != previous ||
                (row.Played && row.After.Kredits != row.Before.Kredits - row.Before.Cost);
            row.CounterOnly = !row.ExtraChange && !row.Before.Flags.SequenceEqual(row.After.Flags);
            row.ExtraChange |= row.CounterOnly;
            row.Unimplemented = state.UnimplementedCalls
                .Where(v => v.Value > priorMissing.GetValueOrDefault(v.Key))
                .ToDictionary(v => v.Key, v => v.Value - priorMissing.GetValueOrDefault(v.Key));
            foreach (var (fn, count) in vm.UnimplementedCalls) row.Unimplemented.TryAdd(fn, count);
            ReadOutputTrace(row, ir, steps, vm);
            row.UnsupportedOps = vm.UnsupportedOps;
            row.Faults = vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions;
            row.Warnings = steps.Where(s => s.Contains("[!]") || s.Contains("[!!]"))
                .Select(s => s.Split('\n')[0].Trim()).Distinct().Take(16).ToArray();
            row.GuardCalls = calls.Take(callStart < 0 ? calls.Count : callStart).Take(TraceLimit).ToArray();
            row.Events = state.ActionLog.SelectMany(e => e.SubActions).Select(e => e.Name).Take(TraceLimit).ToArray();
            if (callStart >= 0)
            {
                row.Calls = calls.Skip(callStart).Take(TraceLimit).ToArray();
                row.Steps = steps.Skip(stepStart).Where(s => s.StartsWith("pc=", StringComparison.Ordinal))
                    .Take(TraceLimit).Select(s => int.Parse(s.Split(' ', 3)[1][2..])).ToArray();
                row.EntryReached = row.Entry is int pc && row.Steps.Contains(pc);
            }
            row.Truncated = calls.Count > TraceLimit || row.Steps.Length == TraceLimit ||
                row.Events.Length == TraceLimit || row.Outputs.Length == TraceLimit;
            if (row.Faults > 0 || row.UnsupportedOps.Count > 0) row.Stop("vm_fault");
            else if (row.UnresolvedCalls.Count > 0) row.Stop("unimplemented");
            else if (row.Warnings.Length > 0) row.Stop("vm_warning");
            else if (row.Unimplemented.Count > 0) row.Stop("local_diagnostic");
            else if (row.Truncated) row.Stop("trace_truncated");
            else if (row.Played)
            {
                if (state.StopFurtherActions) row.Stop("choice_pending");
                else if (row.Entry == null) row.Stop("no_play_entry");
                else if (!row.EntryReached) row.Stop("entry_not_reached");
                else if (!row.Calls.Any(fn => fn.EndsWith($"({name}#{Source})", StringComparison.Ordinal)))
                    row.Stop("no_effect_calls");
                else if (!row.ExtraChange) row.Stop("effect_not_observed");
                else row.Stop("observed_effect");
            }
        }
    }
}
