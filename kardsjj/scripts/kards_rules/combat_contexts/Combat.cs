// Compiled only in an isolated build containing the shared observation serializers.
record Body(int Id, string Name, int Owner, int Zone, int Slot);
record Scene(string Name, string Event, string Case, int Subject, int Owner, int Active,
             int Actor, int Defender, int Trigger, Body[] Layout, int Budget, bool Muted, bool Suppressed,
             string? Opaque, string? Parent, bool Full, bool Exhausted, bool NewUnit,
             bool Pinned, bool DisabledTarget, int PriorAttack, string? PriorTag);

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal void CombatReplies(bool high)
        {
            InstallPerturbation("ResetUnitOperations", 3, high ? 1 : 0);
        }
    }
}

static partial class Draw
{
    static object Combat(GameState state) => new {
        all = state.DestroyedCardIdsAll.ToArray(), turn = state.DestroyedCardsIdsByTurn(state.Turn).ToArray(),
        teams = Sides.Select(x => state.DestroyedCardsIdsBySide(x).ToArray()).ToArray(),
        unit = state.UnitDestroyedThisTurn, aborted = state.StopAttack,
        expires = state.GetBuffsToRemoveEndOfTurn()
    };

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
        var a = state.ById(item.Actor)!;
        var t = state.ById(item.Defender)!;
        if (item.Suppressed) self.Keywords.Add(Keyword.Suppressed);
        if (item.Pinned) a.PinnedTurns = 1;
        if (item.DisabledTarget) t.PinnedTurns = 1;
        if (item.Exhausted)
        {
            a.AttacksThisTurn = a.MaxAttacksThisTurn;
            a.HasEverAttacked = a.HasAttackedThisTurn = true;
        }
        if (item.NewUnit) a.EnteredPlayOnTurn = state.Turn;
        if (item.PriorAttack != 0) api.AddAttackUntilEndOfTurn(t, state.Hq(t.Owner), item.PriorAttack);
        if (item.PriorTag != null) api.JsonSetString(a, "__customGameplayTags", item.PriorTag);
        if (item.Opaque != null) api.JsonSetString(self, item.Opaque, "__probe_marker");
        api.RefreshLocationStatus([Side.Left.HqOf(), Side.Right.HqOf(), CardLocation.BoardFrontline]);
        List<object> effects = [], moves = [];
        List<string> requested = [];
        if (mode is "spawn0" or "spawn1")
        {
            api.InstallTrial(mode, effects, requested);
            api.CombatReplies(mode == "spawn1");
        }
        state.CardMoved += (c, from, to, changeOwner, reason) =>
            moves.Add(new { id = c.CardId, from = (int)from, to = (int)to, slot = c.LocationNumber,
                            change_owner = changeOwner, reason = reason.ToString(), front = (int)state.FrontlineOwner,
                            spent = state.OperationKreditsSpentThisTurn });
        api.ProbePlaying = true;
        var before = State(state);
        var targets = engine.LegalTargets(a).Select(c => c.CardId).Order().ToArray();
        int offset = state.ActionLog.Count;
        bool result = engine.Attack(a, t, out string reason);
        api.ProbePlaying = false;
        var commands = state.ActionLog.Skip(offset).Where(x => x.ActionType == "XActionAttackCard")
            .Select(x => new { owner = (int)x.Player, turn = x.TurnNumber, attacker = x.ActionData["attackerCardID"],
                               defender = x.ActionData["defenderCardID"] }).ToArray();
        var strikes = state.ActionLog.Skip(offset).SelectMany(x => x.SubActions).Where(x => x.Name == "ZActionAttackCard")
            .Select(x => x.Values.Select(y => new { field = y.Name, amount = y.Value }).ToArray()).ToArray();
        return new {
            scene, mode, fn = "Attack", actor = item.Actor, args = new[] { item.Actor, item.Defender }, result,
            declined = !string.IsNullOrEmpty(reason), custom, targets, commands, strikes,
            rejected_by_range = engine.OutOfRangeAttacksRejected, before, after = State(state), events, trace, calls, stores, requested,
            effects, moves, pending = engine.Waiting,
            scripted = state.AllCards.Any(c => CardEffectScripts.TryGet(c.Name, out _)),
            db.VariantFallbacks,
            faults = vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
            diagnostics = state.UnimplementedCalls, vm.UnimplementedCalls, vm.UnsupportedOps,
            vm.ProgramsExecuted, vm.StepsExecuted
        };
    }
}
