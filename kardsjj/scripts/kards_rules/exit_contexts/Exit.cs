// Joined only to the shared observation harness in a disposable build.
record Scene(string Name, string Event, string Case, int Owner, int Active, int Zone, int Subject,
             string? Parent, string? Opaque, string[] Deck, string[] Hand, string Witness,
             int Team, int Victim, int Killer, int Loss, bool Seen, bool Muted, bool Full,
             bool Suppressed, bool Revealed, string Action, bool Combat, bool Direct, bool Cohort, string? Enemy,
             string? Field, bool Array, bool Boolean, int Value, string? Ally, bool Reapply);

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal void ProbeUnused(bool high)
        {
            InstallArrayCounter("JSON_AddToIntArray", append: true);
            InstallPerturbation("ChangeFrontlineLimiter", 3, high ? 1 : 0);
            InstallPerturbation("AddCustomGameplayTag", 4, high ? 1 : 0);
            InstallPerturbation("RemoveCustomGameplayTag", 5, high ? 1 : 0);
            InstallPerturbation("AddIntelToCard", 4, high ? 1 : 0);
            InstallPerturbation("GiveAlpine", 3, high ? 1 : 0);
        }
    }
}

static partial class Draw
{
    static object Exits(GameState s) => new {
        all = s.DestroyedCardIdsAll.ToArray(), turn = s.DestroyedCardsIdsByTurn(s.Turn).ToArray(),
        teams = Sides.Select(x => s.DestroyedCardsIdsBySide(x).ToArray()).ToArray(),
        unit = s.UnitDestroyedThisTurn, lost = Sides.Select(s.KreditSlotsLost).ToArray(),
        limiters = s.FrontlineLimiters.Order().ToArray(), capacity = s.FrontlineCapacity,
        restrictions = s.GameplayRestrictions.Select(r => new { owner = (int)r.Side, kind = (int)r.Type,
            source = r.SourceCardId, turns = r.TurnsRemaining }).ToArray(),
        restricted = Sides.Select(x => s.HasGameplayRestriction(x, GameplayRestrictionType.CannotDiscardAnyCardFromHand)).ToArray()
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
        var team = (Side)item.Team;
        state.ActiveSide = (Side)item.Active;
        state.Turn = 9;
        foreach (var side in new[] { owner, owner.Opposite() })
        {
            int i = side == owner ? 0 : 40;
            state.SetMaxKredits(side, 12);
            state.SetKredits(side, 12);
            state.CreateWithId("fixture_hq", side, i + 1, side.HqOf(), 0);
            state.SetHqDefense(side, 20);
            state.CreateWithId((side == owner ? item.Ally : item.Enemy) ?? "fixture_unit", side, i + 2, side.HqOf(), 1);
            for (int j = 0; j < 3; ++j)
            {
                var hand = state.CreateWithId(item.Hand[j], side, i + 3 + j, side.HandOf(), j);
                hand.CardSeen = side != owner && j == 2 && item.Seen;
                state.CreateWithId(item.Deck[j], side, i + 6 + j, side.DeckOf(), j);
            }
        }
        if (item.Full)
            for (int i = 3; i < GameState.HandCapacity; i++)
                state.CreateWithId("fixture_unit", owner, 100 + i, owner.HandOf(), i);
        if (item.Reapply)
            state.CreateWithId(item.Witness, team, 51, team.HandOf(), 3);
        else if (item.Victim == 51 || item.Cohort)
            state.CreateWithId(item.Witness, team, 51, team.HqOf(), 2).EnteredPlayOnTurn = 2;
        var zone = (CardLocation)item.Zone;
        var self = state.CreateWithId(item.Name, owner, 31, zone, state.AllCards.Count(c => c.Location == zone));
        if (zone.IsBoard()) self.EnteredPlayOnTurn = 2;
        if (item.Suppressed) self.Keywords.Add(Keyword.Suppressed);
        if (item.Revealed) api.RevealCard(self, 2);
        if (item.Opaque != null) api.JsonSetString(self, item.Opaque, "__probe_marker");
        if (item.Field != null)
        {
            if (item.Array) api.JsonSetIntArray(self, item.Field, [2]);
            else if (item.Boolean) api.JsonSetBool(self, item.Field, true);
            else api.JsonSetInt(self, item.Field, item.Value);
            if (item.Ally != null && item.Case != "unrelated")
            {
                var entry = new EffectContext { Engine = engine, State = state, Self = self, Controller = owner };
                api.InvokeByName("ChangeAttack", self, [state.ById(2)!, 31, 2, 0, false, null], entry, out var buffed);
                if (!buffed) throw new InvalidDataException("missing attack setup");
            }
        }
        api.RefreshLocationStatus([Side.Left.HqOf(), Side.Right.HqOf(), CardLocation.BoardFrontline]);
        List<object> effects = [], moves = [];
        List<string> requested = [];
        if (mode is "spawn0" or "spawn1")
        {
            api.InstallTrial(mode, effects, requested);
            api.ProbeUnused(mode == "spawn1");
        }
        var killer = state.ById(item.Killer)!;
        var context = new EffectContext { Engine = engine, State = state, Self = killer, Controller = killer.Owner };
        var before = State(state);
        api.ProbePlaying = true;
        if (item.Direct)
        {
            if (!engine.PlayCardDirectlyFromHand(self, false, killer.CardId, -1))
                throw new InvalidDataException("failed direct placement");
        }
        else if (item.Parent != null)
        {
            if (item.Parent != item.Name || !engine.CanPlay(self, out _) || !engine.PlayCard(self))
                throw new InvalidDataException("preceding play rejected");
        }
        for (int i = 0; i < item.Loss; ++i)
        {
            api.InvokeByName("LoseKreditSlot", killer, [item.Owner, killer.CardId], context, out var charged);
            if (!charged) throw new InvalidDataException("missing slot operation");
        }
        var ready = State(state);
        var victim = state.ById(item.Victim)!;
        state.CardMoved += (c, from, to, changeOwner, reason) =>
            moves.Add(new { id = c.CardId, from = (int)from, to = (int)to, slot = c.LocationNumber,
                            changeOwner, reason = reason.ToString() });
        bool handled = true;
        object? result = null;
        object?[] args;
        string fn = item.Action;
        if (fn == "Destroy")
        {
            args = [victim.CardId, killer.CardId, item.Combat];
            engine.Destroy(victim, killer, item.Combat);
        }
        else if (fn == "MoveCardToTopOfOwnersDeck")
        {
            args = [victim.CardId, killer.CardId, 0, null];
            result = api.InvokeByName(fn, killer, args, context, out handled);
        }
        else if (fn == "SuppressUnit")
        {
            args = [victim.CardId];
            api.SuppressUnit(victim);
        }
        else if (fn == "ResetCardInBattle")
        {
            args = [victim.CardId];
            api.ResetCardInBattle(victim);
        }
        else throw new InvalidDataException("unbound exit operation");
        api.ProbePlaying = false;
        return new {
            scene, mode, fn, actor = killer.CardId, args = args.Select(Value).ToArray(), handled, custom,
            result = Value(result), before, ready, after = State(state), events, trace, calls, stores, requested,
            effects, moves, pending = engine.Waiting,
            scripted = state.AllCards.Any(c => CardEffectScripts.TryGet(c.Name, out _)),
            db.VariantFallbacks,
            faults = vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
            diagnostics = state.UnimplementedCalls, vm.UnimplementedCalls, vm.UnsupportedOps,
            vm.ProgramsExecuted, vm.StepsExecuted
        };
    }
}
