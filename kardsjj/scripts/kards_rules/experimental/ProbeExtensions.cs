using KLink.Bot.Engine;

namespace KLink.Bot.Effects;

// Isolated opt-in, not loaded by the release DLL, launcher or ordinary probes.
public sealed partial class CardApi
{
    private sealed record SpawnRequest(string Function, bool Flag, int? Spawner);
    private SpawnRequest? _pendingEntry;
    private List<object> _trial = [];
    private List<string> _spawnRequests = [];
    internal bool ProbePlaying { get; set; }

    internal void InstallTrial(string mode, List<object> evidence, List<string> spawnRequests)
    {
        _trial = evidence;
        _spawnRequests = spawnRequests;
        bool spawnTrial = mode is "spawn0" or "spawn1";
        bool displayTrial = mode is "display0" or "display1";
        bool positive = mode is "bool1" or "spawn1" or "display1";
        if (displayTrial || spawnTrial) InstallNumericDisplay(positive ? 1 : 0);
        if (displayTrial) mode = positive ? "bool1" : "bool0";
        if (spawnTrial) mode = "both";
        if (mode is "damage" or "both" or "bool0" or "bool1") InstallDamageResult();
        if (mode is "damage" or "both" or "bool0" or "bool1" or "counters")
        {
            InstallCounter("JSON_SetInt");
            InstallCounter("JSON_SetBool");
            InstallCounter("JSON_SetString");
        }
        if (mode is "damage" or "bool0" or "bool1" or "counters")
        {
            InstallArrayCounter("JSON_SetIntArray", append: false);
            InstallArrayCounter("JSON_AddToIntArray", append: true);
        }
        if (spawnTrial || mode is "bool0" or "bool1")
        {
            bool flag = positive;
            foreach (var (fn, size, numeric) in new (string, int, bool)[] {
                ("ChangeAttack", 6, false), ("ChangeDefense", 6, false),
                ("ChangeHeavyArmor", 6, false), ("ChangeKreditCost", 6, false),
                ("CustomAbilityAdd", 7, false), ("CustomAbilityRemove", 5, false),
                ("GotchaTriggered", 5, false), ("MakeVeteran", 2, true),
                ("RemoveCardFromBoard", 3, false), ("RemoveBlitz", 4, false),
                ("GiveImmune", 3, false), ("RemoveImmune", 4, false), ("RemovePin", 2, true),
                ("SuppressMultipleUnits", 3, false), ("MoveCardToTopOfOwnersDeck", 4, true),
                ("MoveMultipleCardsToTopOfOwnersDeck", 4, true), ("GiveKreditsBySide", 4, false),
                ("SuppressUnit", 3, false), ("DestroyMultipleCards", 3, true),
                ("MakeCardsFight", 4, true), ("ShuffleDeckBySide", 4, false),
                ("DiscardCardFromHand", 5, false), ("DiscardCardFromDeck", 5, false),
                ("GiveShock", 3, true), ("GiveBond", 3, true), ("RemoveBond", 3, true),
                ("GiveSalvage", 3, true), ("RemoveSalvage", 4, true), ("GiveMobilize", 3, true)
            })
                InstallPerturbation(fn, size, numeric ? (flag ? 1 : 0) : flag);
        }
        if (mode is "spawn" or "both")
        {
            InstallSpawn("SpawnCardOnBattlefield", 11, 3);
            InstallSpawn("SpawnCardInFrontline", 9, 2);
            InstallSpawn("SpawnNextToCard", 8, 1);
            InstallSpawn("SpawnMultipleCardsOnBattlefield", 7, 3);
            InstallZone("SpawnCardInHandBySide", true);
            InstallZone("SpawnCardInDeckBySide", false);
        }
    }

    private void InstallNumericDisplay(int forced)
    {
        const string fn = "AddNumberToText";
        var original = _dispatch[fn];
        // A local overlay avoids copying localized labels or mutating any
        // gameplay field. The unobserved notification branch is excluded.
        var suffixes = new Dictionary<int, string>();
        _dispatch[fn] = (context, receiver, args) =>
        {
            if (args.Length != 4 || args[0] is not int target || target <= 0 ||
                context.State.ById(target) is not { } owner || context.Self != owner ||
                args[1] is not string input || input.Length > 11 ||
                input.Length > 0 && !System.Text.RegularExpressions.Regex.IsMatch(input, @"^-?[0-9]{1,10}$") ||
                args[2] is not int style || style is < 0 or > 2)
            {
                NotifyUnimplemented(fn + "<display-input>");
                return null;
            }
            var prior = original(context, receiver, args);
            if (prior != null)
            {
                NotifyUnimplemented(fn + "<result-changed>");
                return prior;
            }
            var before = suffixes.GetValueOrDefault(target, "");
            var label = style switch { 1 => $"<green>{input}</>", 2 => $"<red>{input}</>", _ => input };
            string suffix = input.Length == 0 ? "" : $" ({label})";
            suffixes[target] = suffix;
            _trial.Add(new { fn, source = owner.CardId, target, input, style, observer = false,
                             before, suffix, readback = suffixes[target], written = true,
                             forced, originalNull = true, duringPlay = ProbePlaying });
            return forced;
        };
    }

    private void InstallZone(string fn, bool hand)
    {
        var original = _dispatch[fn];
        _dispatch[fn] = (context, receiver, args) =>
        {
            // Record the evaluated request before the engine filters unavailable
            // definitions. Neither argument selection nor dispatch is replaced.
            string? key = StrArgOrNull(args, 1);
            int spawner = IntArg(args, 2);
            int count = hand ? 1 : IntArg(args, 3, 1);
            int side = (int)SideArg(receiver, args, 0, context.Controller);
            if (!ProbePlaying || key == null || !key.StartsWith("card_", StringComparison.Ordinal))
                NotifyUnimplemented(fn + "<unbound-zone-request>");
            else _spawnRequests.Add(key);
            var old = context.State.AllCards.Select(c => c.CardId).ToHashSet();
            var result = original(context, receiver, args);
            var ids = context.State.AllCards.Where(c => !old.Contains(c.CardId)).Select(c => c.CardId).ToArray();
            _trial.Add(new { fn, spawner, count, side, key, ids, zone = hand ? "hands" : "decks" });
            return result;
        };
    }

    private void InstallCounter(string fn)
    {
        var original = _dispatch[fn];
        _dispatch[fn] = (context, receiver, args) =>
        {
            if (args.Length != 4 || AsCardOrId(context, args[0]) is not { } target ||
                args[1] is not string key || string.IsNullOrEmpty(key) ||
                (fn == "JSON_SetInt" ? args[2] is not int :
                 fn == "JSON_SetString" ? args[2] is not string : args[2] is not bool))
            {
                NotifyUnimplemented(fn + "<unbound-writer>");
                return null;
            }
            var old = original(context, receiver, args);
            CardJsonType kind = fn == "JSON_SetInt" ? CardJsonType.Number :
                                fn == "JSON_SetString" ? CardJsonType.String : CardJsonType.Boolean;
            bool typed = target.CustomJson.HasType(key, kind);
            object readback = kind == CardJsonType.Number ? JsonGetInt(target, key) :
                              kind == CardJsonType.String ? JsonGetString(target, key) : JsonGetBool(target, key);
            if (!typed || !Equals(readback, args[2]) || old != null)
            {
                NotifyUnimplemented(fn + "<value-not-confirmed>");
                return null;
            }
            _trial.Add(new { fn, target=target.CardId, typed, value=readback, written=true });
            return true;
        };
    }

    private void InstallArrayCounter(string fn, bool append)
    {
        var original = _dispatch[fn];
        _dispatch[fn] = (context, receiver, args) =>
        {
            if (args.Length != 4 || AsCardOrId(context, args[0]) is not { } target ||
                args[1] is not string key || key.Length == 0)
            {
                NotifyUnimplemented(fn + "<unbound-array>");
                return null;
            }
            // Do not let the legacy conversion silently treat a bad input as
            // an empty list or a zero. Preserve duplicates and input order.
            var input = new List<int>();
            if (append && args[2] is int value)
                input.Add(value);
            else if (!append && args[2] is System.Collections.IList list)
            {
                foreach (object? item in list)
                {
                    if (item is int number) input.Add(number);
                    else { NotifyUnimplemented(fn + "<array-element>"); return null; }
                }
            }
            else { NotifyUnimplemented(fn + "<array-type>"); return null; }
            var before = JsonGetIntArray(target, key).ToArray();
            var old = original(context, receiver, args);
            bool typed = target.CustomJson.HasType(key, CardJsonType.IntArray);
            var readback = JsonGetIntArray(target, key).ToArray();
            var expected = append ? before.Concat(input).ToArray() : input.ToArray();
            if (!typed || old != null || !readback.SequenceEqual(expected))
            {
                NotifyUnimplemented(fn + "<array-write>");
                return null;
            }
            // Both writers store the field. Their observed output literals
            // differ: replacement writes false, append writes true.
            _trial.Add(new { fn, target = target.CardId, key, before, input, typed, value = readback,
                             written = true, returned = append, originalNull = old == null });
            return append;
        };
    }

    private void InstallPerturbation(string fn, int size, object forced)
    {
        var original = _dispatch[fn];
        _dispatch[fn] = (context, receiver, args) =>
        {
            var result = original(context, receiver, args);
            if (args.Length != size || result != null) return result;
            _trial.Add(new { fn, forced, originalNull = result == null, source = context.Self?.CardId,
                             duringPlay = ProbePlaying });
            return forced;
        };
    }

    private void InstallDamageResult()
    {
        const string fn = "DamageCard";
        var original = _dispatch[fn];
        _dispatch[fn] = (context, receiver, args) =>
        {
            // Only ordinary damage calls. Do not invent missing combat flags
            // or assume unsupported parameters share an output contract.
            if (args.Length != 7 || args[1] is not int || args[3] is not bool ||
                args[4] is not false || args[5] is not false)
            {
                NotifyUnimplemented("DamageCard<signature-or-combat>");
                return null;
            }
            var target = AsCardOrId(context, args[0]);
            if (target == null || !target.Location.IsBoard())
            {
                _trial.Add(new { fn, target = target?.CardId, onBoard = false, destroyed = false });
                return false;
            }
            if (TargetCard(context, receiver, args) != target)
            {
                NotifyUnimplemented("DamageCard<ambiguous-target>");
                return null;
            }
            int before = target.Defense;
            original(context, receiver, args);
            // Shared helper #51 PC311/352/386. The old getTotalDefense
            // dispatcher returns Defense. Read immediately after settlement.
            int after = target.Defense;
            bool destroyed = after <= 0;
            _trial.Add(new { fn, target = target.CardId, onBoard = true, before, after, destroyed });
            return destroyed;
        };
    }

    private void InstallSpawn(string fn, int flagIndex, int spawnerIndex)
    {
        var original = _dispatch[fn];
        _dispatch[fn] = (context, receiver, args) =>
        {
            if (args.Length != flagIndex + 1 || args[flagIndex] is not bool flag)
            {
                NotifyUnimplemented($"{fn}<missing-or-invalid-entry-flag>");
                return null;
            }
            // The old multi-spawn filters missing definitions silently. Capture
            // actual evaluated names before that filter, including mixed arrays.
            var names = fn == "SpawnMultipleCardsOnBattlefield"
                ? EvalList(receiver, args).Cast<object?>().Select(AsString).ToArray()
                : new[] { AsString(args[fn == "SpawnCardOnBattlefield" ? 2 : 0]) };
            int offset = _spawnRequests.Count;
            bool multiple = fn == "SpawnMultipleCardsOnBattlefield";
            Side side = multiple ? SideArg(receiver, args, 0, context.Controller) : context.Controller;
            int used = multiple ? context.State.Cards(side, side.HqOf()).Count : 0;
            foreach (string? name in names)
            {
                if (name == null || !name.StartsWith("card_", StringComparison.Ordinal))
                    NotifyUnimplemented($"{fn}<invalid-card-name>");
                else _spawnRequests.Add(name);
            }
            var previous = _pendingEntry;
            _pendingEntry = new SpawnRequest(fn, flag, args[spawnerIndex] as int?);
            try
            {
                object? result = original(context, receiver, args);
                if (multiple)
                    _trial.Add(new
                    {
                        fn, multiSummary = true, names, offset, used, side = (int)side,
                        remaining = context.State.Cards(side, side.HqOf()).Count,
                        frontline = TruthyArg(args, 1), makeVeteran = TruthyArg(args, 6),
                        bound = names.All(n => n != null && context.State.Database.Find(n) != null),
                        ids = result as List<int>
                    });
                // Direct VM outputs in this signature are IDs, not card objects.
                return result is CardInstance spawned ? spawned.CardId : result;
            }
            finally { _pendingEntry = previous; }
        };
    }

    // Called inside the temporary SpawnOnBattlefield copy, BEFORE Blitz, Alpine,
    // location refresh and movement callbacks. No second dispatch after return.
    private void ObserveTrialEntry(CardInstance card)
    {
        if (_pendingEntry is not { } pending) return;
        bool multiple = pending.Function == "SpawnMultipleCardsOnBattlefield";
        bool covert = !multiple && IsUnrevealedCovertCard(card);
        if (!ProbePlaying || covert)
        {
            NotifyUnimplemented(pending.Function + (covert ? "<unrevealed-covert>" : "<outside-play>"));
            return;
        }
        // #285 PC1924/1943, #286 PC2860/2879. Numeric branch evidence is
        // current; binding the recipient to this engine callback is inferred.
        int method = pending.Flag ? 6 : 3;
        _pendingEntry = null;
        try
        {
            int traceStart = Vm.StepTrace?.Count ?? 0;
            _engine.ExecuteOnEnterPlayEvents(card, method);
            _trial.Add(new
            {
                fn = pending.Function, pending.Flag, pending.Spawner, spawned = card.CardId, method,
                trace = Vm.StepTrace?.Skip(traceStart).Where(s => s.StartsWith("pc=") || s.Contains("set "))
                    .Take(32).Select(s => s.Trim()).ToArray()
            });
        }
        finally { _pendingEntry = pending; }
    }
}
