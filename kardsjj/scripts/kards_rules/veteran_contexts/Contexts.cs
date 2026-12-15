using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        // Observe the actual native call before any missing-scalar experiment.
        internal void ObserveUpgrade(Action<object> record)
        {
            const string fn = "MakeVeteran";
            var original = _dispatch[fn];
            _dispatch[fn] = (ctx, receiver, args) =>
            {
                var target = TargetArg(ctx, receiver, args);
                var declared = args.ElementAtOrDefault(0) as CardInstance;
                var template = target == null ? null : FindVeteranDefinition(State.Database, target);
                var before = target == null ? null : VeteranProbe.Unit(this, target);
                var source = ctx.Self?.CardId;
                int start = VeteranProbe.Position;
                var result = original(ctx, receiver, args);
                record(new {
                    source, start, end=VeteranProbe.Position,
                    signature=args.Length==2 && target != null && ReferenceEquals(declared, target),
                    originalNull=result == null, candidate=template?.Name, before,
                    after=target == null ? null : VeteranProbe.Unit(this, target)
                });
                return result;
            };
        }
    }
}

static partial class VeteranProbe
{
    internal static int Position => trace.Count;
    static readonly List<object> writes = [];
    static readonly List<object> misses = [];
    static readonly List<object> frames = [];

    sealed class Close(Action callback) : IDisposable
    {
        public void Dispose() => callback();
    }

    internal static IDisposable? Enter(EffectContext ctx, KismetProgram program)
    {
        var card = ctx.Self;
        var library = KismetLibrary.Default;
        if (card == null || library?.Find(card.Name) is not { } ir) return null;
        var events = ir.Entrypoints.Keys.Where(n=>ReferenceEquals(library.FindProgram(card.Name,n),program));
        var locals = ir.Locals.Keys.Where(n=>ReferenceEquals(library.FindLocalProgram(card.Name,n),program));
        string? body = events.Concat(locals).SingleOrDefault();
        int start = Position;
        return new Close(() => frames.Add(new {
            start, end=Position, name=card.Name, source=card.CardId, subject=ctx.Trigger?.CardId,
            body, local=body!=null && ir.Locals.ContainsKey(body), entry=program.Entry
        }));
    }

    internal static object Template(CardDefinition d) => new {
        id=d.Name, kind=d.Type, d.Faction, d.CardSet, d.Rarity, d.Range, cost=d.Kredits, d.Attack, d.Defense,
        d.OperationCost, d.HeavyArmor, d.EffectType, d.Cipher, d.TargetTax, d.Keywords, d.InnateAbilities
    };

    internal static void Echo(EffectContext ctx, KismetStep step, object result, object? stored)
    {
        if (step.OutParams.Count != 1) return;
        var param = step.OutParams[0];
        object? Value(object? o) => o is bool or int ? o : (o as CardInstance)?.CardId;
        writes.Add(new { source=ctx.Self?.CardId, pc=step.Index, fn=step.Function, param,
                         slot=step.Args[param].Var, result=Value(result), value=Value(stored) });
    }

    internal static void Miss(EffectContext ctx, KismetStep step)
    {
        var param = step.OutParams.Count == 1 ? step.OutParams[0] : -1;
        misses.Add(new { source=ctx.Self?.CardId, pc=step.Index, fn=step.Function, param,
                         slot=param >= 0 ? step.Args[param].Var : null });
    }

    static object RunAction(Input data, Scene scene)
    {
        trace = [];
        frames.Clear();
        writes.Clear();
        misses.Clear();
        var db = CardDatabase.Current(data.Profiles, scene);
        var engine = new MatchEngine(db, [], [], data.Seed);
        var state = engine.State;
        var api = engine.Api;
        var vm = api.Vm;
        var owner = (Side)scene.Owner;
        var other = owner.Opposite();
        var action = scene.Mode;
        bool hand = action is "order" or "play";
        bool ground = db.Find(scene.Name)?.Type is "infantry" or "tank";
        bool front = ground && (scene.Zone == "front" || action is "attack" or "attack_hq");
        bool ending = action == "start";
        state.ActiveSide = ending ? other : owner;
        state.Turn = 7;
        foreach (var (side,id) in new[] { (Side.Left,1), (Side.Right,41) })
        {
            state.SetMaxKredits(side, 12);
            state.SetKredits(side, 12);
            state.CreateWithId("fixture_hq", side, id, side.HqOf(), 0);
            state.SetHqDefense(side, 20);
            if (ending)
                for (int i = 0; i < 3; i++)
                    state.CreateWithId("fixture_infantry", side, id+3+i, side.DeckOf(), i);
        }
        if (front) state.FrontlineOwner = owner;
        var source = state.CreateWithId(scene.Name, owner, 31, hand ? owner.HandOf() :
            front ? CardLocation.BoardFrontline : owner.HqOf(), hand || front ? 0 : 1);
        if (!hand) source.EnteredPlayOnTurn = 6;
        if ((action == "heal" || scene.Zone == "wounded") && source.Defense > 1) source.Defense--;
        var enemy = state.CreateWithId(scene.Zone == "air" ? "fixture_fighter" : "fixture_infantry",
                                       other, 42, other.HqOf(), 1);
        enemy.EnteredPlayOnTurn = 6;
        CardInstance? witness = null;
        if (action == "order")
        {
            witness = state.CreateWithId(scene.Witness!, owner, 32, owner.HqOf(), 1);
            witness.EnteredPlayOnTurn = 6;
        }
        if (action == "observe")
        {
            bool tag = scene.Zone.StartsWith("subtype.", StringComparison.Ordinal);
            witness = state.CreateWithId("fixture_" + (tag ? "order" : scene.Zone), owner, 32, owner.HandOf(), 0);
            if (tag)
            {
                api.AddCustomGameplayTag(witness, scene.Zone);
                if (!CardApi.HasInstanceGameplayTag(witness, scene.Zone))
                    throw new InvalidDataException("fixture_tag");
            }
        }
        if (action == "destroy_enemy")
        {
            state.ActiveSide = other;
            if (scene.Zone == "enemy_front")
            {
                state.FrontlineOwner = other;
                enemy.Location = CardLocation.BoardFrontline;
                enemy.LocationNumber = 0;
            }
        }
        var calls = vm.Trace = [];
        var steps = vm.StepTrace = [];
        var dispatch = new List<object>();
        var evidence = new List<object>();
        var requested = new List<string>();
        var created = new List<object>();
        var moved = new List<object>();
        state.CardCreated += c => created.Add(Unit(api, c));
        state.CardMoved += (card, old, _, _, _) =>
            moved.Add(new { id=card.CardId, from=(int)old, to=(int)card.Location, slot=card.LocationNumber });
        api.ObserveUpgrade(dispatch.Add);
        api.InstallTrial(data.Variant, evidence, requested);
        object Read() => new {
            active=(int)state.ActiveSide, front=(int)state.FrontlineOwner, turn=state.Turn,
            credits=state.Kredits(owner), opposing=state.Kredits(other),
            max=state.MaxKredits(owner), opponentMax=state.MaxKredits(other),
            hq=new[] { state.HqDefense(owner), state.HqDefense(other) },
            cursor=state.Random.ConsumedCount, seed=state.Random.Seed,
            units=state.AllCards.Where(c=>!c.IsHq).OrderBy(c=>c.CardId).Select(c=>Unit(api,c)).ToArray(),
            restrictions=state.GameplayRestrictions.Count, effects=state.GameplaySideEffects.Count
        };
        var before = Read();
        int previous = state.ActionLog.Sum(a=>a.SubActions.Count);
        int setup = trace.Count;
        bool acted = false;
        string? error = null;
        api.ProbePlaying = true;
        try
        {
            switch (action)
            {
                case "order": acted=engine.PlayCard(source, witness); break;
                case "play": acted=engine.PlayCard(source, scene.Zone == "target" ? enemy : null); break;
                case "observe": acted=engine.PlayCard(witness!); break;
                case "attack": case "attack_hq":
                    var defender = action == "attack_hq" ? state.RequireById(other == Side.Left ? 1 : 41) : enemy;
                    acted=engine.Attack(source, defender, out string issue);
                    if (!acted) error=issue;
                    break;
                case "move": acted=engine.MoveUnit(source, 0); break;
                case "start": engine.EndTurn(other); acted=state.ActiveSide == owner; break;
                case "destroy": engine.Destroy(source, enemy); acted=source.Location == CardLocation.Discard; break;
                case "destroy_enemy": engine.Destroy(enemy, source); acted=enemy.Location == CardLocation.Discard; break;
                case "heal": api.HealCard(source, 1); acted=source.Defense == source.MaxDefense; break;
                default: throw new InvalidDataException("unknown_action");
            }
        }
        catch (Exception ex) { error=ex.GetType().Name + ": " + ex.Message; }
        finally { api.ProbePlaying = false; }
        return new {
            scene, before, after=Read(), acted, setup, error, dispatch, created, moved, requested, evidence,
            outputFrames=frames.ToArray(), outputs=writes.ToArray(), missing=misses.ToArray(), trace=trace.Take(2048).ToArray(),
            calls=calls.Take(2048).ToArray(), truncated=trace.Count>2048 || calls.Count>2048 || steps.Count>4096,
            diagnostics=steps.Where(s=>s.Contains("[!]") || s.Contains("[!!]")).Select(s=>s.Trim()).Take(128).ToArray(),
            db.VariantFallbacks, engine.Waiting,
            faults=vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
            vm.UnimplementedCalls, vm.UnsupportedOps, vm.ProgramsExecuted, state_issues=state.UnimplementedCalls,
            actions=state.ActionLog.SelectMany(a=>a.SubActions).Skip(previous).Select(a=>a.Name).ToArray()
        };
    }
}
