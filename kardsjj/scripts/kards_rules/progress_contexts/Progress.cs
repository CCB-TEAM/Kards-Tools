// Compiled only in an isolated build containing the shared observation serializers.
record Body(int Id, string Name, int Owner, int Zone, int Slot);
record Scene(string Name, string Event, string Case, int Subject, int Owner, int Active,
             int Actor, int Target, int Team, Body[] Layout, bool Muted, bool Suppressed,
             string? Opaque, string? Parent, bool Full, string Action, int Amount, int Maximum,
             int[] Wounded, bool PriorBlitz, bool TargetSuppressed);

static partial class Draw
{
    static bool Preparing;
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
            state.SetMaxKredits(team, item.Maximum);
            state.SetKredits(team, 0);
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
        var issuer = state.ById(item.Actor)!;
        var target = state.ById(item.Target)!;
        if (item.Suppressed) self.Keywords.Add(Keyword.Suppressed);
        if (item.TargetSuppressed) target.Keywords.Add(Keyword.Suppressed);
        foreach (int id in item.Wounded) state.ById(id)!.Defense--;
        api.RefreshLocationStatus([Side.Left.HqOf(), Side.Right.HqOf(), CardLocation.BoardFrontline]);
        List<object> effects = [];
        List<string> requested = [];
        if (mode is "spawn0" or "spawn1") api.InstallTrial(mode, effects, requested);
        api.ProbePlaying = true;
        var before = State(state);
        if (item.PriorBlitz)
        {
            // Derive the extra ability from the same unmuted program in both arms.
            Preparing = true;
            try { api.ChangeAttack(target, 1, issuer); }
            finally { Preparing = false; }
        }
        var prepared = item.PriorBlitz ? State(state) : null;
        object[] args;
        switch (item.Action)
        {
            case "MakeVeteran":
                args = [target.CardId];
                api.MakeVeteran(target);
                break;
            case "GainKreditSlot":
                args = [item.Team, item.Amount, issuer.CardId];
                api.GainKreditSlot((Side)item.Team, item.Amount, issuer);
                break;
            case "ChangeDefense":
                args = [target.CardId, item.Amount, issuer.CardId];
                api.ChangeDefense(target, item.Amount, issuer);
                break;
            case "ChangeAttack":
                args = [target.CardId, item.Amount, issuer.CardId];
                api.ChangeAttack(target, item.Amount, issuer);
                break;
            default:
                throw new InvalidDataException("unknown stimulus");
        }
        api.ProbePlaying = false;
        return new {
            scene, mode, fn = item.Action, actor = item.Actor, args, result = (object?)null,
            custom, before, prepared, after = State(state), events, trace, calls, stores, requested, effects,
            pending = engine.Waiting,
            scripted = state.AllCards.Any(c => CardEffectScripts.TryGet(c.Name, out _)),
            db.VariantFallbacks,
            faults = vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
            diagnostics = state.UnimplementedCalls, vm.UnimplementedCalls, vm.UnsupportedOps,
            vm.ProgramsExecuted, vm.StepsExecuted
        };
    }
}
