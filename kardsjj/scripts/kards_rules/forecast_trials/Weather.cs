// Executed only in the scratch project. Player inputs are the only decisions supplied.
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Engine;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;

record WeatherCase(string Id, string Event, string Unit, int Owner, int? Option, int Index,
                   ulong Seed, bool Short, bool Target, bool UnitTarget, string? Observer, bool Foreign, bool Muted, string Variant);
record WeatherInput(Entry[] Entries, WeatherCase[] Trials);

static partial class CatalogRun
{
    static List<object> picks = [], completions = [];
    static List<int> watchSteps = [];

    internal static void Completed(CardInstance source, CardInstance created, string? evt) =>
        completions.Add(new { source = source.CardId, created = created.CardId, name = evt });

    internal static void Picked(CardInstance source, CardInstance choice) =>
        picks.Add(new { source = source.CardId, choice.Name, owner = (int)choice.Owner });

    static object Simulate(WeatherInput input, KismetLibrary library, WeatherCase trial)
    {
        var program = library.FindProgram(trial.Id, trial.Event) ?? throw new InvalidDataException("entry");
        var sourceRows = !trial.Muted ? input.Entries : input.Entries.Select(e =>
            e.Id == (trial.Observer ?? trial.Id)
            ? e with { Events = e.Events?.Where(name => name != "OnOtherCardForecasted").ToArray() }
            : e).ToArray();
        var db = CardDatabase.FromPool(sourceRows);
        var engine = new MatchEngine(db, [], [], trial.Seed);
        var s = engine.State;
        var team = (Side)trial.Owner;
        var enemy = (Side)(3-trial.Owner);
        s.ActiveSide = team;
        s.Turn = 7;
        db.PlaceHeadquarters(s);
        s.SetMaxKredits(team, 8);
        s.SetMaxKredits(enemy, 8);
        bool attack = trial.Event == "OnAfterAttack";
        var source = s.CreateWithId(trial.Id, team, 31, attack ? team.HqOf() : team.HandOf(), attack ? 1 : 0);
        if (attack) source.EnteredPlayOnTurn = 2;
        if (trial.Option is int option)
        {
            source.ChooseOne = option;
            source.SelectTargetOnPlayedFromHand = source.Definition.ChooseOneSelectTargets[option];
        }
        if (trial.Observer != null)
        {
            var side = trial.Foreign ? enemy : team;
            int slot = side == team && attack ? 2 : 1;
            s.CreateWithId(trial.Observer, side, 32, side.HqOf(), slot).EnteredPlayOnTurn = 2;
            s.CreateWithId(trial.Unit, side, 33, side.HqOf(), slot + 1).EnteredPlayOnTurn = 2;
            var otherSide = trial.Foreign ? team : enemy;
            s.CreateWithId(trial.Unit, otherSide, 34, otherSide.HqOf(),
                otherSide == team && attack ? 2 : 1).EnteredPlayOnTurn = 2;
        }
        foreach (Side side in new[] { team, enemy })
            for (int i=0; i<2; i++)
                s.CreateWithId(trial.Unit, side, (int)side*10+i+5, side.DeckOf(), i);
        CardInstance? target = null;
        if (trial.Target)
        {
            target = trial.UnitTarget ? s.CreateWithId(trial.Unit, enemy, 52, enemy.HqOf(), 1)
                                      : s.RequireById(enemy == Side.Left ? 1 : 41);
            if (trial.UnitTarget) target.EnteredPlayOnTurn = 1;
        }
        int cost = attack ? source.TotalOperationCost : source.TotalKreditCost;
        s.SetKredits(team, trial.Short ? cost-1 : cost);
        var vm = engine.Api.Vm;
        vm.StepTrace = [];
        engine.Api.TriggerTrace = [];
        var offers = new List<object>();
        var creations = new List<object>();
        var moves = new List<object>();
        if (trial.Variant == "no_forecast_tag") source.RemovedGameplayTags.Add("ability.forecast");
        s.CardCreated += c =>
        {
            if (trial.Variant=="no_autoplay") c.RemovedGameplayTags.Add("autoplay");
            creations.Add(ChoiceRun.Read(c));
        };
        s.CardMoved += (c, old, _, _, _) =>
            moves.Add(new { id = c.CardId, from = old.ToString(), to = c.Location.ToString() });
        engine.ChooseSpawnCard = (selecting, cards) =>
        {
            var chosen = selecting == source && offers.Count == 0 && trial.Index >= 0 && trial.Index < cards.Count
                ? cards[trial.Index] : null;
            offers.Add(new { source = selecting.CardId, options = cards.Select(ChoiceRun.Read).ToArray(),
                             selected = chosen?.Name, trial.Index });
            return chosen;
        };
        var before = ChoiceRun.Snapshot(s);
        picks = []; completions = []; watchSteps = [];
        bool? can = null, allowed = null;
        bool played = false;
        string? error = null, reason = null;
        try
        {
            if (CardEffectScripts.TryGet(trial.Id, out _)) throw new InvalidDataException("manual_override");
            Begin(null);
            PoolProbe.Bind(input.Entries, trial.Id, library);
            if (!attack)
            {
                if (source.SelectTargetOnPlayedFromHand) allowed = engine.Api.CanTarget(source, target).Can;
                can = engine.CanPlay(source, out reason, target);
            }
            PoolProbe.Bind(input.Entries, trial.Id, library);
            PoolProbe.ObserveEntry(program);
            Begin(program);
            if (attack) played = engine.Attack(source, target!, out reason);
            else if (can == true && allowed != false) played = engine.PlayCard(source, target);
        }
        catch (Exception exc) { error = $"{exc.GetType().Name}: {exc.Message}"; }
        return new {
            trial, before, after = ChoiceRun.Snapshot(s), cost, can, allowed, played, error, reason,
            db.Count, engine.Waiting, engine.LastPick, offers, picks, completions, creations, moves,
            queue = s.GetAutoPlayCards(),
            capacity = engine.Api.CountCardsForHandCapacity(team.HandOf()),
            excluded = s.Hand(team).Where(c => CardApi.HasInstanceGameplayTag(c, "autoplay"))
                         .Select(c => c.CardId).ToArray(),
            entries, executed, prelude, other, watchSteps, ranges, writes, triggers = engine.Api.TriggerTrace,
            faults = vm.FaultedPrograms + vm.UnsupportedInstructions + vm.UnresolvedJumps + vm.StepLimitHits,
            warnings = vm.StepTrace.Where(line => line.Contains("[!]") || line.Contains("[!!]"))
                .Select(line => line.Split('\n')[0]).Distinct().Take(16).ToArray(),
            diagnostics = s.UnimplementedCalls, unsupported = vm.UnsupportedOps, unresolved = vm.UnimplementedCalls
        };
    }

    public static void Main(string[] args)
    {
        var json = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        var input = JsonSerializer.Deserialize<WeatherInput>(Console.OpenStandardInput(), json)!;
        KismetLibrary.Initialize(args[0]);
        var library = KismetLibrary.Default ?? throw new InvalidDataException("ir");
        var restores = new Dictionary<string, Dictionary<string, int>>();
        foreach (var name in input.Trials.Select(t => t.Id)
                     .Concat(input.Trials.Select(t => t.Observer).OfType<string>()).Distinct())
        {
            var ir = library.Find(name);
            if (ir is null || ir.Name != name) throw new InvalidDataException("unbound_subject");
            restores[name] = LegacyProbe.RestoreDispatchReturns(library, ir);
        }
        var results = input.Trials.Select(t => Simulate(input, library, t)).ToArray();
        JsonSerializer.Serialize(Console.OpenStandardOutput(), new { restores, results }, json);
    }
}
