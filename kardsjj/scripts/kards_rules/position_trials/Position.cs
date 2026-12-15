// Private KLink process. Each line is a fresh start plus an immutable action prefix.
// Only complete static unit profiles supplied on stdin are visible to this program.
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

record Piece(int Id,string Key,int Side,int Zone,int Slot,int Wound);
record Start(int Turn,int Active, int[] Credits,int[] Slots,int[] Hq,ulong Seed, Piece[] Units);
record Step(string Op,int Actor,int Target);
record PathInput(Start Start,Step[] Steps,bool LastOnly);
record PositionInput(Profile[] Profiles,PathInput[] Cases);

static class Position
{
    static readonly Side[] players = [Side.Left, Side.Right];
    static object Run(CardDatabase db, PathInput path)
    {
        Start first=path.Start;
        var game=new MatchEngine(db,[],[],first.Seed);
        var state=game.State;
        state.Turn=first.Turn;
        state.ActiveSide=(Side)first.Active;
        foreach (var side in players)
        {
            int i=(int)side-1;
            state.CreateWithId(ActionProbe.Hq, side, 1+40*i, side.HqOf(), 0);
            state.SetHqDefense(side, first.Hq[i]);
            state.SetMaxKredits(side,first.Slots[i]);
            state.SetKredits(side,first.Credits[i]);
        }
        var all=new List<CardInstance>();
        foreach(Piece initial in first.Units.OrderBy(p=>p.Id))
        {
            var c=state.CreateWithId(initial.Key,(Side)initial.Side,initial.Id,
                (CardLocation)initial.Zone,initial.Slot);
            if (c.Location.IsBoard()) c.EnteredPlayOnTurn=first.Turn-1;
            if (initial.Zone==7) state.FrontlineOwner=c.Owner;
            c.Defense-=initial.Wound;
            all.Add(c);
        }
        bool spawned=false;
        state.CardCreated+=_=>spawned=true;
        object Snapshot() => new {
            state.Turn,active=(int)state.ActiveSide,front=(int)state.FrontlineOwner,
            credits=players.Select(state.Kredits).ToArray(),slots=players.Select(state.MaxKredits).ToArray(),
            hq=players.Select(state.HqDefense).ToArray(),fatigue=players.Select(state.Fatigue).ToArray(),
            hands=players.Select(side=>state.Hand(side).Select(c=>c.CardId).ToArray()).ToArray(),
            decks=players.Select(side=>state.Deck(side).Select(c=>c.CardId).ToArray()).ToArray(),
            spent=state.OperationKreditsSpentThisTurn, seed=state.Random.Seed,cursor=state.Random.ConsumedCount,
            ended=state.IsFinished,winner=(int)state.Winner,
            units=all.Select(c=>new {
                id=c.CardId,key=c.Name,side=(int)c.Owner,zone=(int)c.Location,slot=c.LocationNumber,
                c.Attack,c.Defense,entered=c.EnteredPlayOnTurn,moved=c.HasMovedThisTurn,
                strikes=c.AttacksThisTurn,left=c.RemainingAttacks,hit=c.HasBeenAttackedThisTurn,
                words=c.Keywords.Order(StringComparer.Ordinal).ToArray()
            }).ToArray()
        };
        List<Step> Options()
        {
            var choices=new List<Step>();
            if (state.IsFinished) return choices;
            Side player=state.ActiveSide;
            foreach (var item in all.Where(c=>c.Owner==player))
            {
                if (item.Location==player.HandOf() && game.CanPlay(item,out _))
                    choices.Add(new("play",item.CardId,0));
                if (!item.Location.IsBoard() || item.TotalOperationCost>state.Kredits(player)) continue;
                if (item.Location==player.HqOf() && item.CanMoveThisTurn(state)
                    && (state.FrontlineOwner==player || state.FrontlineOwner==Side.NotAvailable)
                    && state.Cards(player,CardLocation.BoardFrontline).Count<state.FrontlineCapacity)
                    choices.Add(new("move",item.CardId,0));
                if (item.CanOperateThisTurn(state))
                    foreach(var target in game.LegalTargets(item).OrderBy(c=>c.CardId))
                        choices.Add(new("attack",item.CardId,target.CardId));
            }
            choices.Add(new("end",0,0));
            return choices;
        }
        var logs = new List<object>();
        var before=path.LastOnly ? null : Snapshot();
        var initialChoices=path.LastOnly ? null : Options();
        for(int i=0;i<path.Steps.Length;i++)
        {
            var step=path.Steps[i];
            var actor=state.ById(step.Actor);
            var target=state.ById(step.Target);
            var index=state.ActionLog.Count;
            bool accepted=false, dispatched=false;
            if (!state.IsFinished)
            {
                switch (step.Op)
                {
                    case "play":
                        if (actor != null && !actor.IsHq)
                        {
                            dispatched=true;
                            accepted=game.PlayCard(actor);
                        }
                        break;
                    case "move":
                        if (actor!=null && !actor.IsHq && actor.Location==actor.Owner.HqOf())
                        {
                            dispatched=true;
                            accepted=game.MoveUnit(actor,state.Cards(actor.Owner,CardLocation.BoardFrontline).Count,
                                                   out _);
                        }
                        break;
                    case "attack":
                        if (actor!=null && target!=null && !actor.IsHq && target.Owner!=actor.Owner)
                        {
                            dispatched=true;
                            accepted=game.Attack(actor,target,out _);
                        }
                        break;
                    case "end":
                        dispatched=true;
                        game.EndTurn(state.ActiveSide);
                        accepted=true;
                        break;
                    default: throw new InvalidDataException("unknown_step");
                }
            }
            var actions=state.ActionLog.Skip(index).ToArray();
            logs.Add(new {
                accepted,dispatched,
                actions=actions.Where(a=>a.ActionType.StartsWith("XAction")).Select(a=>a.ActionType).ToArray(),
                strikes=actions.SelectMany(a=>a.SubActions).Where(a=>a.Name=="ZActionAttackCard")
                    .Select(a=>a.Values.ToDictionary(v=>v.Name,v=>v.Value)).ToArray(),
                after=path.LastOnly ? null : Snapshot(), options=path.LastOnly ? null : Options()
            });
        }
        var vm=game.Api.Vm;
        return new {
            before, initialChoices,logs, final=path.LastOnly?Snapshot():null,
            lastChoices=path.LastOnly?Options():null,
            diagnostics=state.UnimplementedCalls, unsupported=vm.UnsupportedOps,missing=vm.UnimplementedCalls,
            counters=state.TriggerQueue.Count, pending=state.StopFurtherActions, spawned, vm.ProgramsExecuted,
            faults=vm.FaultedPrograms+vm.UnresolvedJumps+vm.StepLimitHits+vm.UnsupportedInstructions
        };
    }

    public static void Main()
    {
        var json = new JsonSerializerOptions { PropertyNamingPolicy=JsonNamingPolicy.SnakeCaseLower };
        KismetLibrary.Initialize("programs.json");
        if (KismetLibrary.Default?.CardCount!=0) throw new InvalidDataException("unexpected_programs");
        string? line;
        while ((line=Console.ReadLine())!=null)
        {
            var input=JsonSerializer.Deserialize<PositionInput>(line,json)!;
            var db=CardDatabase.FromProfiles(input.Profiles);
            if (input.Profiles.Any(p=>db.Find(p.Id)?.Name!=p.Id || CardEffectScripts.TryGet(p.Id,out _)))
                throw new InvalidDataException("unexpected_profile");
            var results=new List<object>();
            foreach (var path in input.Cases)
            {
                try { results.Add(Run(db,path)); }
                catch (Exception error) { results.Add(new { error=error.GetType().Name }); }
            }
            Console.WriteLine(JsonSerializer.Serialize(results,json));
        }
    }
}
