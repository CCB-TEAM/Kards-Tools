using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

// Direct event inputs. There is no client process, network endpoint or matchmaking.
static class LegacyProbe
{
    record Case(int Index, string Alias, string Key, string Name, string Family, string[] Inputs,
                string[] Types, int? SubjectIndex, string? Flag, string? Ability, string Layout, int Entered,
                bool Mirror, bool Other, bool Alternate, ulong Seed);

    static List<object> Calls = [];
    static bool Alternate;

    static object? Typed(object? value) => value switch
    {
        CardInstance c => new {card=c.CardId},
        null or int or bool or string or double or float or byte => value,
        System.Collections.IEnumerable seq => seq.Cast<object?>().Select(Typed).ToArray(),
        _ => throw new InvalidDataException("unrecognized slot type")
    };

    public static object? Invoke(CardApi api, KismetStep step, string fn, object? recv,
                                 object?[] args, EffectContext ctx, out bool handled)
    {
        var before = args.Select(Typed).ToArray();
        var raw = api.InvokeByName(fn, recv, args, ctx, out handled);
        object? result = raw;
        if (Alternate && fn == "GetOppositeSide" && step.Receiver != null && recv is CardInstance target)
            result = (int)target.Owner.Opposite();
        Calls.Add(new {pc=step.Index, fn, handled, recv=Typed(recv), args=before,
                       raw=Typed(raw), result=Typed(result)});
        return result;
    }

    public static void Main()
    {
        var opt = new JsonSerializerOptions { PropertyNamingPolicy=JsonNamingPolicy.SnakeCaseLower };
        var db = CardDatabase.Load(".");
        KismetLibrary.Initialize("events.json");
        var library = KismetLibrary.Default ?? throw new InvalidDataException(KismetLibrary.LoadError);
        foreach (var s in JsonSerializer.Deserialize<Case[]>(Console.In.ReadToEnd(), opt)!)
        {
            try
            {
                var part = library.Find(s.Alias) ?? throw new InvalidDataException("unknown program");
                Console.WriteLine(JsonSerializer.Serialize(Run(s, db, part), opt));
            }
            catch (Exception e)
            {
                Console.WriteLine(JsonSerializer.Serialize(new {s.Index, error=e.GetType().Name}, opt));
            }
        }
    }

    static object Run(Case s, CardDatabase db, KismetCard part)
    {
        var engine = new MatchEngine(db, [], [], s.Seed);
        var g = engine.State;
        g.Turn = 5;
        const string inert = "card_unit_30th_regiment";
        var own = s.Mirror ? Side.Right : Side.Left;
        var other = s.Mirror ? Side.Left : Side.Right;
        var acting = s.Other ? other : own;
        g.ActiveSide = acting;
        foreach (var (side, id) in new[] {(own, 1), (other, 41)})
        {
            g.CreateWithId("card_location_berlin", side, id, side.HqOf(), 0);
            g.SetHqDefense(side, MatchEngine.InitialHqDefense);
        }
        var sourceZone = s.Family == "cost" ? CardLocation.BoardFrontline :
            db.Find(s.Key)!.IsOrder ? CardLocation.Discard : own.HqOf();
        if (sourceZone == CardLocation.BoardFrontline) g.FrontlineOwner = own;
        var self = g.CreateWithId(s.Key, own, 31, sourceZone, sourceZone == own.HqOf() ? 1 : 0);
        self.EnteredPlayOnTurn = s.Entered;
        if (s.Flag != null) self.BlueprintVariables[s.Flag] = s.Layout != "cleared";
        CardInstance? subject = null, attacker = null;
        if (s.Family == "cost")
        {
            if (s.Layout == "same" || s.Layout == "foreign")
            {
                var giver = s.Layout == "same" ? 31 : 41;
                if (!engine.Api.CustomAbilityAdd(self, "trial_marker", giver, skipSubActions:true))
                    throw new InvalidDataException("cannot set up buff");
            }
        }
        else if (s.Family == "identity" || s.Family == "discard")
        {
            attacker = g.CreateWithId(inert, other, 43, other.HqOf(), 1);
            if (s.Layout == "same") subject = self;
            else if (s.Layout != "null")
                subject = g.CreateWithId(inert, acting, 42, acting.HqOf(), acting == other || sourceZone == own.HqOf() ? 2 : 1);
            if (s.Family == "discard")
            {
                g.CreateWithId(inert, own, 71, own.HandOf(), 0);
                g.CreateWithId(inert, other, 81, other.HandOf(), 0);
            }
        }
        else if (s.Family == "draw")
        {
            subject = g.CreateWithId(inert, acting, 42, CardLocation.Discard, 0);
            for (var i=0; i<3; i++)
            {
                g.CreateWithId(inert, own, 71+i, own.DeckOf(), i);
                g.CreateWithId(inert, other, 81+i, other.DeckOf(), i);
            }
        }
        else if (s.Family == "turn")
        {
            g.FrontlineOwner = acting;
            subject = g.CreateWithId(inert, acting, 42, CardLocation.BoardFrontline, 0);
        }
        else throw new InvalidDataException("unknown control");
        // A synthetic ledger entry isolates reading the correct giver. This does not
        // assert that a normal game has granted or retained an ability at this point.
        if (s.Ability != null && subject != null && s.Layout != "absent" && s.Layout != "cleared")
            subject.ReceivedAbilitiesFromCards[s.Ability] = [s.Layout == "foreign" ? 41 : 31];
        var ctx = new EffectContext {Engine=engine, State=g, Controller=own, Self=self};
        Dictionary<string,object?> bindings = [];
        for (int j=0; j<s.Inputs.Length; j++)
        {
            object? value = s.Types[j] switch
            {
                "bool" => false, "num" or "byte" => 0, "object" => j==0 ? attacker : null,
                _ => throw new InvalidDataException("untyped event parameter")
            };
            bindings[s.Inputs[j]] = s.SubjectIndex == j ? subject : value;
        }
        object Snapshot() => new
        {
            own=g.HqDefense(own), other=g.HqDefense(other), g.Turn, entered=self.EnteredPlayOnTurn,
            flag=s.Flag == null ? null : self.BlueprintVariables[s.Flag], self.OperationCost, self.TotalOperationCost,
            buffs=self.BuffsBySource.OrderBy(p => p.Key.SourceCardId).ThenBy(p => p.Key.Temporary)
                .Select(p => new {id=p.Key.SourceCardId, temp=p.Key.Temporary, delta=p.Value.OperationCost}).ToArray(),
            cards=g.AllCards.OrderBy(c => c.CardId).Select(c => new
            {
                id=c.CardId, owner=(int)c.Owner, zone=(int)c.Location, slot=c.LocationNumber, hp=c.Defense,
                ability=s.Ability != null && c.ReceivedAbilitiesFromCards.TryGetValue(s.Ability, out var ids)
                    ? ids.ToArray() : Array.Empty<int>()
            }).ToArray()
        };
        var before = Snapshot();
        var vm = engine.Api.Vm;
        var logs = vm.StepTrace = [];
        Calls = [];
        Alternate = s.Alternate;
        var pcs = new List<int>();
        var conditions = new List<object>();
        var steps = part.Steps.ToList();
        var start = part.Entrypoints[s.Name];
        if (steps[0].Op=="pushFlow" && start != steps[0].Index)
        {
            steps.Insert(1, new KismetStep(-1, "jump", null, [], [], null, null, start, null, null));
            start = steps[0].Index;
        }
        var entry = new KismetProgram(steps, start);
        vm.OperandObserver = (program, step, condition) =>
        {
            if (!ReferenceEquals(program, entry)) throw new InvalidDataException("unexpected nested program");
            pcs.Add(step.Index);
            if (step.Condition != null) conditions.Add(new {pc=step.Index, value=Typed(condition)});
        };
        var capture = steps.Where(x => x.DestinationVar != null && x.DestinationScope != "instance")
            .Select(x => x.DestinationVar!).Concat(steps.SelectMany(x=>x.OutParams.Select(i=>x.Args[i].Var!)))
            .Concat(bindings.Keys).Distinct().ToArray();
        var values = vm.RunLocalProgramMulti(entry, ctx, bindings, capture);
        var warnings = logs.Where(x => x.Contains("[!")).ToArray();
        return new
        {
            s.Index, before, after=Snapshot(), pcs, conditions, calls=Calls,
            values=values.ToDictionary(k=>k.Key, k=>Typed(k.Value)),
            warnings=warnings.Length, damageWarnings=warnings.Count(x => x.Contains("[!] DamageCard ")),
            vm.ProgramsExecuted, vm.StepsExecuted, vm.UnresolvedJumps, vm.StepLimitHits, vm.FaultedPrograms,
            vm.UnsupportedInstructions, vm.UnsupportedOps, vm.UnimplementedCalls, engineGaps=g.UnimplementedCalls
        };
    }
}
