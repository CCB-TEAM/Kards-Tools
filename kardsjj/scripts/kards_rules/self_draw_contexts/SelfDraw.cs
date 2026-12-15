// This fragment joins the hand probe's serializers in a fresh scratch project.
record Scene(string Name, string Event, string Case, int Owner, int Actor, int Active, int Zone, int Subject,
             string? Parent, string? Opaque, string? Witness, int Team, int Entered, string? Tag, int Count,
             bool Prime, bool Marked, bool Full, bool Opening, bool Muted, string? CopyKey, string[] Deck);

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal void ProbeTagReturns(bool high)
        {
            InstallPerturbation("AddCustomGameplayTag", 4, high ? 1 : 0);
            InstallPerturbation("RemoveCustomGameplayTag", 5, high ? 1 : 0);
        }
    }
}

static partial class Draw
{
    static object Run(CardDatabase db, Scene item, ulong seed, string mode, Dictionary<string, Profile> profiles)
    {
        scene = item;
        EmptyLiteral = false;
        events = []; calls = []; trace = []; stores = []; custom = [];
        var engine = new MatchEngine(db, [], [], seed);
        var api = engine.Api;
        var vm = api.Vm;
        var state = engine.State;
        var owner = (Side)item.Owner;
        var actorSide = (Side)item.Actor;
        var team = (Side)item.Team;
        bool draw = item.Event == "OnCardDrawnFromDeck";
        bool deck = item.Event == "OnAfterDeckChanged";
        state.ActiveSide = (Side)item.Active;
        state.Turn = 9;
        foreach (var side in new[] { owner, owner.Opposite() })
        {
            int i = side == owner ? 0 : 40;
            state.SetMaxKredits(side, 12);
            state.SetKredits(side, 12);
            state.CreateWithId("fixture_hq", side, i + 1, side.HqOf(), 0);
            state.SetHqDefense(side, 20);
            state.CreateWithId("fixture_unit", side, i + 2, side.HqOf(), 1);
            for (int j = 0; j < 3; ++j)
            {
                var hand = state.CreateWithId("fixture_unit", side, i + 3 + j, side.HandOf(), j);
                hand.CardSeen = j == 2;
                var key = deck ? item.Deck[j] : draw && i + 6 + j == item.Subject ? item.Name : "fixture_unit";
                state.CreateWithId(key, side, i + 6 + j, side.DeckOf(), j);
            }
        }

        if (deck)
        {
            var zone = (CardLocation)item.Zone;
            var observer = state.CreateWithId(item.Name, owner, 31, zone,
                          zone == owner.HqOf() ? 2 : zone == owner.HandOf() ? 3 : 0);
            observer.EnteredPlayOnTurn = item.Entered;
            if (item.Opaque != null) api.JsonSetString(observer, item.Opaque, "__probe_marker");
            if (item.Prime)
            {
                observer.BlueprintVariables["affectedCardID"] = 6;
                if (observer.Definition.IsUnit) api.JsonSetInt(observer, "affectedCardID", 6);
                api.AddCustomGameplayTag(state.ById(6)!, item.Tag!);
            }
        }
        if (item.Witness != null)
        {
            var witness = state.CreateWithId(item.Witness, team, 51,
                item.Parent != null ? team.HandOf() : item.CopyKey != null ? CardLocation.Discard : team.HqOf(),
                item.Parent != null ? item.Full ? 8 : 3 : item.CopyKey != null ? 0 : 2);
            if (witness.Location.IsBoard()) witness.EnteredPlayOnTurn = 2;
            if (item.Marked) api.JsonSetBool(witness, item.CopyKey!, true);
        }
        if (item.Full)
            for (int j = state.AllCards.Count(c => c.Location == actorSide.HandOf()); j < GameState.HandCapacity; ++j)
                state.CreateWithId("fixture_unit", actorSide, 100 + j, actorSide.HandOf(), item.Parent == null ? j : j-1);
        api.RefreshLocationStatus([Side.Left.HqOf(), Side.Right.HqOf(), CardLocation.BoardFrontline]);
        if (item.Witness != null && item.Parent == null && item.CopyKey == null)
            state.SetKredits(owner, 4);
        var actor = state.ById(owner == actorSide ? 2 : 42)!;
        var context = new EffectContext { Engine = engine, State = state, Self = actor, Controller = actorSide };
        List<object> effects = [];
        List<string> requested = [];
        if (mode is "spawn0" or "spawn1")
        {
            api.InstallTrial(mode, effects, requested);
            api.ProbeTagReturns(mode == "spawn1");
        }
        var before = State(state);
        bool handled = true;
        object? result;
        string fn;
        object?[] args;
        api.ProbePlaying = true;
        if (item.Parent != null)
        {
            var placed = state.ById(51)!;
            if (!engine.CanPlay(placed, out _) || !engine.PlayCard(placed))
                throw new InvalidDataException("preceding play rejected");
        }
        var ready = State(state);
        List<object> readings = [];
        if (draw || deck)
        {
            fn = "DrawCard";
            args = [item.Actor, item.Opening, actor.CardId];
            List<int?> received = [];
            for (int i = 0; i < item.Count; ++i)
            {
                received.Add(engine.DrawCard(actorSide, item.Opening, actor.CardId)?.CardId);
                if (deck)
                    readings.Add(new { top = state.Deck(owner).First().CardId,
                        tagged = state.AllCardsInBattleOrder.Where(c => api.HasCustomGameplayTag(c, item.Tag!))
                                      .Select(c => c.CardId).ToArray() });
            }
            result = received;
        }
        else if (item.Event == "OnOtherCardCreatedAlterCard")
        {
            // A deck spawn fires the same creation modifier but no hand arrival callback.
            fn = "SpawnCardInDeckBySide";
            args = [item.Owner, item.Name, actor.CardId, 1, 0, false, true, false, false, false, null];
            result = api.InvokeByName(fn, actor, args, context, out handled);
        }
        else
        {
            fn = "SpawnCardInHandBySide";
            args = [item.Owner, item.Name, actor.CardId, true, false, false, "", null, 0, null];
            result = api.InvokeByName(fn, actor, args, context, out handled);
        }
        object? legality = null;
        var subject = state.ById(item.Subject);
        if (!deck && subject?.Location == owner.HandOf())
        {
            bool canPlay = engine.CanPlay(subject, out var reason);
            legality = new { id = subject.CardId, cost = subject.TotalKreditCost, canPlay, reason };
        }
        api.ProbePlaying = false;
        return new {
            scene, mode, fn, actor = actor.CardId, args = args.Select(Value).ToArray(), handled, custom,
            result = Value(result), before, ready, after = State(state), events, trace, calls, stores, requested,
            effects, legality, readings,
            pending = engine.Waiting, scripted = state.AllCards.Any(c => CardEffectScripts.TryGet(c.Name, out _)),
            db.VariantFallbacks,
            faults = vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
            diagnostics = state.UnimplementedCalls, vm.UnimplementedCalls, vm.UnsupportedOps,
            vm.ProgramsExecuted, vm.StepsExecuted
        };
    }
}
