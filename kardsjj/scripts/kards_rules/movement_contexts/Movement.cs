// Appended to the observed hand probe's serializers only in scratch.
record Body(int Id, string Name, int Owner, int Zone, int Slot);
record Scene(string Name, string Event, string Case, int Subject, int Owner, int Active, string Action,
             int Actor, Body[] Layout, int Slot, int Budget, bool Muted, bool Suppressed, string? Opaque,
             string? Parent, bool AlreadyMoved, bool NewUnit, bool Revealed, bool Full,
             string? PriorList, string? PriorZero, int PriorCount);

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal void MovementTrials()
        {
            InstallArrayCounter("JSON_SetIntArray", append: false);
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
        state.ActiveSide = (Side)item.Active;
        state.Turn = 9;
        foreach (var team in new[] { owner, owner.Opposite() })
        {
            state.SetMaxKredits(team, 12);
            state.SetKredits(team, team == state.ActiveSide ? item.Budget : 12);
            state.CreateWithId("fixture_hq", team, team == owner ? 1 : 41, team.HqOf(), 0);
            state.SetHqDefense(team, 20);
        }
        foreach (var b in item.Layout)
        {
            var card = state.CreateWithId(b.Name, (Side)b.Owner, b.Id, (CardLocation)b.Zone, b.Slot);
            if (card.Location.IsBoard()) card.EnteredPlayOnTurn = 2;
            if (card.Location == CardLocation.BoardFrontline) state.FrontlineOwner = card.Owner;
        }
        var self = state.ById(item.Subject)!;
        var unit = state.ById(item.Actor)!;
        if (item.Suppressed) self.Keywords.Add(Keyword.Suppressed);
        if (item.AlreadyMoved) unit.HasMovedThisTurn = true;
        if (item.NewUnit) unit.EnteredPlayOnTurn = state.Turn;
        // Prior visibility is part of this negative fixture. Calling RevealCard
        // here would itself dispatch an extra location-change event.
        if (item.Revealed)
        {
            self.Keywords.Remove(Keyword.Covert);
            self.IsRevealed = true;
        }
        if (item.Opaque != null) api.JsonSetString(self, item.Opaque, "__probe_marker");
        api.RefreshLocationStatus([Side.Left.HqOf(), Side.Right.HqOf(), CardLocation.BoardFrontline]);
        if (item.PriorList != null)
            api.JsonSetIntArray(self, item.PriorList, state.AllCardsInBattleOrder
                .Where(x => x.Location == self.Location && Math.Abs(x.LocationNumber-self.LocationNumber) == 1)
                .Select(x => x.CardId).ToArray());
        if (item.PriorZero != null)
        {
            api.JsonSetInt(self, item.PriorZero, item.PriorCount);
            if (item.PriorCount != 0)
            {
                var setup = new EffectContext { Engine = engine, State = state, Self = self, Controller = owner };
                api.InvokeByName("ChangeAttack", self, [self, self.CardId, item.PriorCount, 0, false, null],
                                 setup, out var applied);
                if (!applied) throw new InvalidDataException("prior attack was not installed");
            }
        }
        List<object> effects = [], moves = [];
        List<string> requested = [];
        if (mode is "spawn0" or "spawn1")
        {
            api.InstallTrial(mode, effects, requested);
            api.MovementTrials();
        }
        state.CardMoved += (c, from, to, changeOwner, reason) =>
            moves.Add(new { id = c.CardId, from = (int)from, to = (int)to, slot = c.LocationNumber,
                            change_owner = changeOwner, reason = reason.ToString(), front = (int)state.FrontlineOwner,
                            spent = state.OperationKreditsSpentThisTurn });
        api.ProbePlaying = true;
        var before = State(state);
        string fn = item.Action;
        object? result = null;
        object?[] args;
        bool handled = true;
        bool declined = false;
        if (fn == "MoveUnit")
        {
            args = [unit.CardId, item.Slot];
            result = engine.MoveUnit(unit, item.Slot, out var reason);
            declined = !string.IsNullOrEmpty(reason);
        }
        else if (fn == "MakeCardRetreat")
        {
            var source = state.ById(1)!;
            var ctx = new EffectContext { Engine = engine, State = state, Self = source, Controller = owner };
            args = [new [] { unit }, source.CardId];
            result = api.InvokeByName(fn, source, args, ctx, out handled);
        }
        else if (fn == "PlayCard")
        {
            args = [unit.CardId];
            declined = !engine.CanPlay(unit, out _);
            result = !declined && engine.PlayCard(unit);
        }
        else throw new InvalidDataException("unknown movement");
        bool? retry = null;
        if (fn == "MoveUnit" && result is true)
        {
            string settled = JsonSerializer.Serialize(State(state), Json);
            int position = trace.Count, actions = moves.Count;
            retry = engine.MoveUnit(unit, unit.LocationNumber, out var reason);
            if (retry != false || string.IsNullOrEmpty(reason) || trace.Count != position || moves.Count != actions
                || settled != JsonSerializer.Serialize(State(state), Json))
                throw new InvalidDataException("unexpected second movement");
        }
        api.ProbePlaying = false;
        return new {
            scene, mode, fn, actor = unit.CardId, args = args.Select(Value).ToArray(), handled, declined, retry, custom,
            result = Value(result), before, after = State(state), events, trace, calls, stores, requested,
            effects, moves, pending = engine.Waiting,
            scripted = state.AllCards.Any(c => CardEffectScripts.TryGet(c.Name, out _)),
            db.VariantFallbacks,
            faults = vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
            diagnostics = state.UnimplementedCalls, vm.UnimplementedCalls, vm.UnsupportedOps,
            vm.ProgramsExecuted, vm.StepsExecuted
        };
    }
}
