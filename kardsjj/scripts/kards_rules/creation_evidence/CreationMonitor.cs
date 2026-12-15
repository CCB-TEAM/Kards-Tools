// Compiled only into the isolated catalog runner. All baseline registrations
// remain unchanged. Counterfactual lists are supplied per fresh invocation.
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

static class CreationMonitor
{
    record Spec(string Id, Dictionary<string, string[]> Targets);
    sealed class Lifetime(string key)
    {
        public string Name => key;
        public List<object> Writes { get; } = [];
        public List<object> Lifecycle { get; } = [];
        public List<object> Registration { get; } = [];
        public List<object> Lookups { get; } = [];
        public Dictionary<string, int> Reads { get; } = new();
        public int VmSteps { get; set; }
        public int Invocations { get; set; }
        public bool Manual { get; set; }
        public string[] Assigned { get; init; } = [];
        public string Phase { get; set; } = "before";
    }

    static Queue<Spec> pending = new();
    static Dictionary<string, Lifetime> tracked = new();
    static readonly Dictionary<int, Lifetime> seen = new();

    internal static void Load(string path)
    {
        var json = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        pending = new(JsonSerializer.Deserialize<Spec[]>(File.ReadAllText(path), json)
                      ?? throw new InvalidDataException("absent monitor inputs"));
    }

    internal static void Begin(string name)
    {
        var spec = pending.Dequeue();
        if (spec.Id != name || spec.Targets.ContainsKey(name)) throw new InvalidDataException("ambiguous sources");
        seen.Clear();
        tracked = spec.Targets.ToDictionary(x => x.Key,
            x => new Lifetime(x.Key) { Assigned = x.Value, Manual = CardEffectScripts.TryGet(x.Key, out _) },
            StringComparer.Ordinal);
    }

    internal static string[] Triggers(string name)
        => tracked.TryGetValue(name, out var row) ? row.Assigned : [];

    internal static void Read(string name, string field)
    {
        if (!tracked.TryGetValue(name, out var row)) return;
        string label = $"{row.Phase}.{field}";
        row.Reads[label] = row.Reads.GetValueOrDefault(label) + 1;
    }

    internal static bool Registered(string name, string trigger, bool matched)
    {
        if (tracked.TryGetValue(name, out var row))
            row.Registration.Add(new {
                row.Phase, trigger, registered = CardDefinition.RegisteredTriggerName(trigger), matched
            });
        return matched;
    }

    internal static void Lookup(string name, string function, bool local)
    {
        if (tracked.TryGetValue(name, out var row)) row.Lookups.Add(new { row.Phase, function, local });
    }

    internal static void Write(CardInstance card, string property, object? value)
    {
        if (card.CardId <= 0) return; // Choice templates have no match identity.
        if (!seen.TryGetValue(card.CardId, out var row))
        {
            if (card.Name == null || !tracked.TryGetValue(card.Name, out row)) return;
            seen.Add(card.CardId, row);
        }
        row.Writes.Add(new { id = card.CardId, row.Phase, property, value });
    }

    internal static void Stage(CardInstance card, string phase)
    {
        if (!tracked.TryGetValue(card.Name, out var row)) return;
        row.Phase = phase;
        row.Lifecycle.Add(new {
            phase, id = card.CardId, card.Name, owner = (int)card.Owner,
            location = card.Location.ToString(), slot = card.LocationNumber
        });
    }

    internal static void VmStep(EffectContext context)
    {
        if (context.Self is { } card && tracked.TryGetValue(card.Name, out var row)) row.VmSteps++;
    }

    internal static void Invocation(EffectContext context)
    {
        if (context.Self is { } card && tracked.TryGetValue(card.Name, out var row)) row.Invocations++;
    }

    internal static object Finish(GameState state)
    {
        foreach (var card in state.AllCards) Stage(card, "settled");
        var result = tracked;
        tracked = new();
        seen.Clear();
        return result;
    }
}
