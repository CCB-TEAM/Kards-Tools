using KLink.Bot.Cards;
using KLink.Bot.Engine;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal Func<EffectContext, string, IDisposable?>? ObserveWindow { get; set; }

        internal void WatchDamage(List<object> mutations)
        {
            foreach (string fn in new[] { "ChangeDefense", "ChangeKreditCost", "DestroyCard", "DamageCard",
                "JSON_SetInt", "SpawnCardInHandBySide", "SpawnCardInDeckBySide", "DiscardRandomCardFromHand" })
            {
                var native = _dispatch[fn];
                _dispatch[fn] = (ctx, receiver, args) =>
                {
                    int start = VeteranProbe.Position;
                    var values = args.Select(VeteranProbe.Value).ToArray();
                    var result = native(ctx,receiver,args);
                    mutations.Add(new { start, end=VeteranProbe.Position, source=ctx.Self?.CardId,
                                        fn, values, result=VeteranProbe.Value(result) });
                    return result;
                };
            }
        }
    }
}

static partial class VeteranProbe
{
    static Scene? skipped;
    static int skips;
    static bool readingMetadata;
    static readonly List<object> phases = [], applied = [], assigned = [];
    static readonly List<object> privateCalls = [];

    internal static bool Skip(string card, string function)
    {
        if (readingMetadata || skipped == null || skipped.Name != card || skipped.Event != function) return false;
        skips++;
        return true;
    }

    internal static void CaptureMulti(EffectContext ctx, KismetStep step, int index, object?[] values, object? stored)
    {
        var param = step.OutParams[index];
        writes.Add(new { source=ctx.Self?.CardId, pc=step.Index, fn=step.Function, param,
                         slot=step.Args[param].Var, result=index<values.Length ? Value(values[index]) : null,
                         value=Value(stored), count=values.Length, index, pos=Position });
    }

    internal static void LocalReceipt(EffectContext ctx, KismetStep step, KismetProgram local,
        IReadOnlyDictionary<string, object?> seed, IReadOnlyDictionary<string, object?> bag)
        => privateCalls.Add(new { source=ctx.Self?.CardId, pc=step.Index, fn=step.Function, pos=Position,
            inputs=(local.InputNames ?? []).ToDictionary(k=>k,k=>Value(seed.GetValueOrDefault(k))),
            outputs=(local.OutputNames ?? []).ToDictionary(k=>k,k=>Value(bag.GetValueOrDefault(k))) });

    internal static void Phase(string phase, CardInstance? source, CardInstance target, int input, int result,
                               bool first, bool second, bool third, int start)
        => phases.Add(new { phase, source=source?.CardId, target=target.CardId, input, result, start, end=Position,
                            flags=new[] { first, second, third } });

    internal static void Applied(CardInstance? source, CardInstance target, int amount, int value, int before,
                                 bool combat, bool counter, bool redirected, bool destroyed)
        => applied.Add(new { source=source?.CardId, target=target.CardId, amount, value, before, after=target.Defense,
                             combat, counter, redirected, destroyed, pos=Position });

    internal static object? Value(object? value) => value switch {
        int or byte or bool or string => value,
        CardInstance c => c.CardId,
        Side side => (int)side,
        System.Collections.IList values => values.Cast<object?>().Select(Value).ToArray(),
        _ => null
    };

    internal static void Assign(EffectContext ctx, KismetStep step, object? value, object? stored)
    {
        if (step.DestinationVar is "newDamage" or "damageToAdd" or "stopAdding" or "reRunAtEnd" or "qqq")
            assigned.Add(new { pc=step.Index, slot=step.DestinationVar, scope=step.DestinationScope,
                               source=ctx.Self?.CardId, pos=Position, result=Value(value), value=Value(stored) });
    }

    static object RunDamage(Input data, Scene scene)
    {
        trace = [];
        frames.Clear(); writes.Clear(); misses.Clear();
        phases.Clear(); applied.Clear(); assigned.Clear(); privateCalls.Clear();
        skipped = null; skips=0;
        var db = CardDatabase.Current(data.Profiles, scene);
        var engine = new MatchEngine(db, [], [], data.Seed);
        var state = engine.State;
        var api = engine.Api;
        var vm = api.Vm;
        var owner = (Side)scene.Owner;
        var other = owner.Opposite();
        Side SideOf(int value) => value == 1 ? owner : other;
        var active = SideOf(scene.Dealer);
        bool counter = scene.Mode == "counter";
        bool combat = counter || scene.Mode == "combat";
        bool fight = scene.Mode == "fight";
        state.ActiveSide = counter ? active.Opposite() : active;
        state.Turn = 7;
        foreach (var (side,id) in new[] { (owner, 1), (other, 41) })
        {
            state.SetMaxKredits(side, scene.Slots);
            state.SetKredits(side, scene.Slots);
            state.CreateWithId("fixture_hq", side, id, side.HqOf(), 0);
            state.SetHqDefense(side, 20);
        }
        bool order = db.Find(scene.Name)!.IsOrder;
        bool front = scene.Zone == "front";
        bool deploy = scene.Choice >= 0;
        if (front) state.FrontlineOwner=owner;
        bool hand = deploy || scene.Zone=="hand";
        bool salvaged = scene.Zone=="salvage";
        var source = state.CreateWithId(scene.Name, owner, 31, hand ? owner.HandOf() :
            order ? CardLocation.Discard : front ? CardLocation.BoardFrontline : owner.HqOf(),
            hand || order || front ? 0 : (scene.Adjacent == 2 ? 2 : 1),
            isSalvaged:salvaged, salvageFaction:salvaged ? "Soviet" : null);
        if (!hand) source.EnteredPlayOnTurn=scene.Zone=="current" ? 7 : scene.Zone=="old" ? 4 : 6;
        if (scene.Zone=="stock")
        {
            string[] stock=["fixture_tank","fixture_infantry","fixture_fighter"];
            for (int i=0;i<stock.Length;++i)
                state.CreateWithId(stock[i], other, 50+i, other.HandOf(), i);
        }
        if (scene.Adjacent>0)
        {
            for (int i=0; i<scene.Adjacent; ++i)
                state.CreateWithId("fixture_infantry", owner, 11+i, owner.HqOf(), scene.Adjacent==1?2:1+2*i)
                    .EnteredPlayOnTurn=6;
        }
        CardInstance Resolve(string name, int side, int id, bool frontline)
        {
            var targetOwner=SideOf(side);
            if (name=="self")
            {
                if (side!=1) throw new InvalidDataException("source_side");
                return source;
            }
            if (name=="hq") return state.Hq(targetOwner);
            if (frontline) state.FrontlineOwner=targetOwner;
            var location=db.Find(name)!.IsOrder ? CardLocation.Discard :
                frontline ? CardLocation.BoardFrontline : targetOwner.HqOf();
            int slot = location==CardLocation.Discard || frontline ? 0 :
                1+state.AllCards.Count(c=>!c.IsHq && c.Location==location);
            var card=state.CreateWithId(name, targetOwner, id, location, slot);
            card.EnteredPlayOnTurn=location==CardLocation.Discard ? 7 : 6;
            return card;
        }
        var dealer = Resolve(scene.Dealing, scene.Dealer, 32, false);
        var receiver = Resolve(scene.Receiving, scene.Receiver, 42, scene.Zone=="front_target");
        var related = new List<object>();
        var created = new List<object>();
        var moved = new List<object>();
        var evidence = new List<object>();
        var requested = new List<string>();
        var mutations = new List<object>();
        api.WatchDamage(mutations);
        var calls=vm.Trace=[];
        var steps=vm.StepTrace=[];
        if (data.Variant!="native") api.InstallTrial(data.Variant, evidence, requested);
        object? preparation = null;
        if (scene.Zone is "veteran_navy" or "veteran_plain" or "base_navy")
        {
            var beforePromotion=Unit(api,source);
            var top=state.CreateWithId("fixture_order",owner,55,owner.DeckOf(),0);
            if (scene.Zone!="veteran_plain") api.AddCustomGameplayTag(top, "subtype.navy");
            if (scene.Zone!="base_navy") api.MakeVeteran(source);
            preparation = new {
                before=beforePromotion, after=Unit(api,source), top=state.Deck(owner).First().CardId,
                navy=CardApi.HasInstanceGameplayTag(top, "subtype.navy"),
                actions=state.ActionLog.SelectMany(a=>a.SubActions).Select(a=>a.Name).ToArray()
            };
        }
        if (deploy)
        {
            if (scene.Choice>=source.Definition.ChooseOneOptionCount) throw new InvalidDataException("unbound_option");
            source.ChooseOne=scene.Choice;
            if (!engine.CanPlay(source,out string reason) || !engine.PlayCard(source))
                throw new InvalidDataException("invalid_setup_"+reason);
        }
        state.CardCreated += c=>created.Add(new { card=Unit(api,c), template=Template(c.Definition) });
        state.CardMoved += (card, old, _, _, reason) =>
            moved.Add(new { id=card.CardId, from=(int)old, to=(int)card.Location,
                            slot=card.LocationNumber, reason=reason.ToString() });
        api.RecordOut=(ctx,fn,inputs,outputs)=>related.Add(new {
            source=ctx.Self?.CardId, fn, pos=Position,
            inputs=inputs?.ToDictionary(p=>p.Key,p=>Value(p.Value)), outputs=outputs.ToDictionary(p=>p.Key,p=>Value(p.Value))
        });
        object Read() => new {
            active=(int)state.ActiveSide, front=(int)state.FrontlineOwner, turn=state.Turn,
            credits=state.Kredits(owner), opposing=state.Kredits(other),
            max=state.MaxKredits(owner), opponentMax=state.MaxKredits(other),
            hq=new[] { state.HqDefense(owner), state.HqDefense(other) },
            cursor=state.Random.ConsumedCount, seed=state.Random.Seed,
            units=state.AllCards.OrderBy(c=>c.CardId).Select(c=>Unit(api,c)).ToArray(),
            restrictions=state.GameplayRestrictions.Count, effects=state.GameplaySideEffects.Count,
            state.IsFinished, winner=(int)state.Winner, state.WinnerReason
        };
        var before = Read();
        int previous=state.ActionLog.Sum(a=>a.SubActions.Count);
        int setup=Position;
        bool acted=false;
        string? error=null;
        try
        {
            skipped=scene.Enabled ? null : scene;
            api.DealDamage(receiver, scene.Amount, dealer, combat, counter, false, fight);
            acted=true;
        }
        catch (Exception ex) { error=ex.GetType().Name+": "+ex.Message; }
        finally { skipped=null; }
        return new {
            scene, before, after=Read(), acted, error, setup, created, moved, evidence, requested, skips, mutations,
            preparation, privateCalls=privateCalls.ToArray(),
            dealer=dealer.CardId, target=receiver.CardId, template=Template(source.Definition),
            phases=phases.ToArray(), applied=applied.ToArray(), assigned=assigned.ToArray(), related,
            outputFrames=frames.ToArray(), outputs=writes.ToArray(), missing=misses.ToArray(), trace=trace.Take(2048).ToArray(),
            calls=calls.Take(2048).ToArray(), truncated=trace.Count>2048 || calls.Count>2048 || steps.Count>4096,
            diagnostics=steps.Where(s=>s.Contains("[!]") || s.Contains("[!!]")).Select(s=>s.Trim()).Take(128).ToArray(),
            db.VariantFallbacks, engine.Waiting, state.StopFurtherActions,
            faults=vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
            vm.UnimplementedCalls, vm.UnsupportedOps, vm.ProgramsExecuted, state_issues=state.UnimplementedCalls,
            actions=state.ActionLog.SelectMany(a=>a.SubActions).Skip(previous).Select(a=>a.Name).ToArray()
        };
    }
}
