using KLink.Bot.Cards;
using KLink.Bot.Engine;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal static string[] AddedTags(CardInstance card) => GetCustomGameplayTags(card).ToArray();

        // Record the real return first. Only the explicit sensitivity trials
        // vary null results, and only for the statically identified tag writer.
        internal void WatchConversions(Func<object> read, List<object> conversions, List<object> other,
                                       string variant, List<object> forced)
        {
            foreach (string fn in new[] {
                "ConvertCard", "MakeCardRetreat", "GetAdjacentCards", "GetAllUnitsOnBoard",
                "GetCardsInHandBySide", "GetRandomCard", "GetDeckByside", "RandomIntFromRangeWithStream",
                "CustomAbilityAdd", "AddCustomGameplayTag", "GetCardFromID", "DrawCardsFromDeckBySide",
                "TriggerDestruction", "SetCardSeen", "selectCardToDraw" })
            {
                var native = _dispatch[fn];
                _dispatch[fn] = (ctx, receiver, args) =>
                {
                    int start = VeteranProbe.Position;
                    var values = args.Select(VeteranProbe.Pack).ToArray();
                    bool convert = fn == "ConvertCard";
                    var before = convert ? read() : null;
                    string[] tags = fn == "AddCustomGameplayTag" && values[0] is object[] parts ?
                        parts.OfType<string>().ToArray() : [];
                    var unit = tags.Length > 0 && args[1] is int id ? State.ById(id) : null;
                    bool[] Check() => tags.Select(t=>unit!=null && HasInstanceGameplayTag(unit,t)).ToArray();
                    var previous = Check();
                    var result = native(ctx, receiver, args);
                    var after = convert ? read() : null;
                    (convert ? conversions : other).Add(new {
                        fn, start, end=VeteranProbe.Position, source=ctx.Self?.CardId, values,
                        inputIds=convert && args[0] is System.Collections.IList list && list.Cast<object>().All(i=>i is int),
                        outputIds=convert && result is List<int>, result=VeteranProbe.Pack(result), before, after,
                        previous, changed=Check()
                    });
                    if (variant is "tag0" or "tag1" && fn=="AddCustomGameplayTag" && result is null &&
                        args.Length==4 && tags.Length==1 && unit!=null && args[2] is int cause)
                    {
                        int value = variant=="tag0" ? 0 : 1;
                        forced.Add(new { fn, source=ctx.Self?.CardId, target=unit.CardId, cause, value, originalNull=true });
                        return value;
                    }
                    return result;
                };
            }
        }
    }
}

static partial class VeteranProbe
{
    internal static object? Pack(object? value) => value switch {
        string or int or bool or byte or float or double => value,
        Side side => (int)side,
        CardInstance card => card.CardId,
        System.Collections.IList list => list.Cast<object?>().Select(Pack).ToArray(),
        _ => null
    };

    internal static void Entry(CardInstance card, int method)
        => trace.Add(new { kind="enter_play", source=card.CardId, method });

    static object RunConversion(Input data, Scene scene)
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
        string mode = scene.Mode, zone = scene.Zone;
        bool hand = mode is "target" or "order" or "return" or "choose" or "deck";
        bool ending = mode == "end";
        bool alternate = zone == "opposing";
        state.ActiveSide = alternate ? other : owner;
        state.Turn = 7;
        foreach (var (side, id) in new[] { (Side.Left, 1), (Side.Right, 41) })
        {
            state.SetMaxKredits(side, 12);
            state.SetKredits(side, 12);
            state.CreateWithId("fixture_hq", side, id, side.HqOf(), 0);
            state.SetHqDefense(side, 20);
        }
        var source = state.CreateWithId(scene.Name, owner, 31, hand ? owner.HandOf() : owner.HqOf(), hand ? 0 : 1);
        if (!hand) source.EnteredPlayOnTurn = 6;
        CardInstance Board(string name, Side side, int id, int slot, bool front=false)
        {
            if (front) state.FrontlineOwner = side;
            var unit = state.CreateWithId(name, side, id, front ? CardLocation.BoardFrontline : side.HqOf(), slot);
            unit.EnteredPlayOnTurn = 6;
            return unit;
        }
        void Deck(Side side, int count)
        {
            for (int i=0; i<count; i++)
                state.CreateWithId("fixture_infantry", side, 10+i, side.DeckOf(), i);
        }
        void Hand()
        {
            string[] names = data.Options;
            if (names.Length != 3 || names.Distinct().Count()!=3) throw new InvalidDataException("unbound_hand");
            for (int i=0; i<names.Length; i++)
                state.CreateWithId(names[i], other, 50+i, other.HandOf(), i);
        }
        CardInstance? focus=null, actor=null;
        if (mode is "target" or "order")
        {
            bool air = zone.Contains("air");
            var side = zone.StartsWith("ally") ? owner : other;
            bool front = zone.EndsWith("front");
            string name = air ? "fixture_fighter" : zone.EndsWith("high") ? "fixture_tank" : "fixture_infantry";
            Board("fixture_infantry", side, 42, front ? 0 : 1, front);
            focus = Board(name, side, 43, front ? 1 : 2, front);
            Board("fixture_tank", side, 44, front ? 2 : 3, front);
            Board("fixture_infantry", side.Opposite(), 45, 1);
            if (air && zone.EndsWith("hurt")) focus.Defense--;
            if (zone == "hq") focus=state.Hq(other);
            if (mode == "order") focus = null;
            Deck(owner, 3);
        }
        else if (mode == "deck") Deck(owner, int.Parse(zone));
        else if (mode == "choose") Hand();
        else if (mode == "return") Deck(owner, 3);
        else if (ending) Deck(state.ActiveSide.Opposite(), 3);
        else if (mode == "combat")
        {
            Hand();
            actor = Board("fixture_tank", owner, 32, 0, true);
            focus = Board("fixture_infantry", other, 42, 1);
        }
        else if (mode == "observe")
            actor = state.CreateWithId(scene.Witness!, state.ActiveSide, 32, state.ActiveSide.HandOf(), 0);
        else throw new InvalidDataException("invalid_context");

        var calls = vm.Trace = [];
        var steps = vm.StepTrace = [];
        var dispatch = new List<object>();
        var related = new List<object>();
        var created = new List<object>();
        var moved = new List<object>();
        var choices = new List<object>();
        state.CardCreated += c => created.Add(new { unit=Unit(api,c), template=Template(c.Definition) });
        state.CardMoved += (card, old, _, _, reason) =>
            moved.Add(new { id=card.CardId, from=(int)old, to=(int)card.Location,
                            slot=card.LocationNumber, reason=reason.ToString() });
        object Read() => new {
            active=(int)state.ActiveSide, front=(int)state.FrontlineOwner, turn=state.Turn,
            credits=state.Kredits(owner), opposing=state.Kredits(other),
            max=state.MaxKredits(owner), opponentMax=state.MaxKredits(other),
            hq=new[] { state.HqDefense(owner), state.HqDefense(other) },
            cursor=state.Random.ConsumedCount, seed=state.Random.Seed,
            units=state.AllCards.Where(c=>!c.IsHq).OrderBy(c=>c.CardId).Select(c=>Unit(api,c)).ToArray(),
            battle=state.AllCardsInBattleOrder.Where(c=>!c.IsHq).Select(c=>c.CardId).ToArray(),
            restrictions=state.GameplayRestrictions.Count, effects=state.GameplaySideEffects.Count
        };
        var forced = new List<object>();
        api.WatchConversions(Read, dispatch, related, data.Variant, forced);
        var before = Read();
        int previous = state.ActionLog.Sum(a=>a.SubActions.Count);
        var legal = new List<int>();
        bool acted=false, offered=false;
        string? error=null;
        string reason="";
        int setup=0;
        try
        {
            if (mode == "choose")
                engine.ChooseSpawnCard = (card, options) => {
                    int index = int.Parse(zone);
                    var option = options.ElementAtOrDefault(index);
                    choices.Add(new { source=card.CardId, index, picked=option?.CardId,
                                      options=options.Select(c=>Unit(api,c)).ToArray() });
                    return option;
                };
            if (mode == "target") legal.AddRange(engine.LegalPlayTargets(source).Select(c=>c.CardId));
            if (mode is "order" or "deck" or "target" or "choose" or "observe")
            {
                var played = mode=="observe" ? actor! : source;
                offered = engine.CanPlay(played, out reason, focus)
                    && (mode!="target" || legal.Contains(focus!.CardId));
                setup = Position;
                if (offered) acted=engine.PlayCard(played,focus);
            }
            else if (mode == "combat")
                acted = engine.Attack(actor!, focus!, out reason);
            else if (mode == "return")
            {
                var ctx = new EffectContext { Engine=engine, State=state, Controller=owner, Self=source };
                api.InvokeByName("MoveCardToTopOfOwnersDeck", source,
                                  [source.CardId, source.CardId, int.Parse(zone), null], ctx, out bool handled);
                acted=handled && source.Location is CardLocation.DeckLeft or CardLocation.DeckRight or CardLocation.Discard;
            }
            else if (ending)
            {
                var first = state.ActiveSide;
                engine.EndTurn(first);
                acted=state.ActiveSide==first.Opposite();
            }
        }
        catch (Exception ex) { error=ex.GetType().Name + ": " + ex.Message; }
        return new {
            scene, before, after=Read(), acted, error, setup, dispatch, created, moved, related, choices, legal, forced,
            focus=focus?.CardId, actor=actor?.CardId, offered, reason, template=Template(source.Definition),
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
