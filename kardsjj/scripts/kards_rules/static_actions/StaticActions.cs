// One disposable MatchEngine per scene. There are no card programs, decks
// from a player, or network inputs. The unit records are current local data.
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

record Combat(string Id, int Owner, string Test, string? Omit, string? Foe, string Draw,
              int Foes, bool Front, int Friends, int Away, int Fill, int Wound,
              int Credits, int? Budget, string[] Steps, ulong Seed, bool LegacyBond,
              int Occupied, int OpposingHand, int Seen);

static class StaticActions
{
    static object Unit(CardInstance c) => new {
        id=c.CardId, c.Name, side=(int)c.Owner, at=(int)c.Location, slot=c.LocationNumber,
        attack=c.Attack, defense=c.Defense, max=c.MaxDefense, operation=c.TotalOperationCost,
        cost=c.TotalKreditCost, armor=c.HeavyArmor, c.Cipher, tax=c.KreditsTaxAsEnemyTarget, c.Range,
        abilities=c.ReceivedAbilitiesFromCards.ToDictionary(p => p.Key, p => p.Value.ToArray()),
        words=c.Keywords.Order(StringComparer.Ordinal).ToArray(),
        entered=c.EnteredPlayOnTurn, moved=c.HasMovedThisTurn, strikes=c.AttacksThisTurn,
        left=c.RemainingAttacks, hit=c.HasBeenAttackedThisTurn, c.PinnedTurns,
        salvage=c.IsSalvaged, original=c.SalvagedCardId, c.SalvageFaction
    };

    static void Mask(CardInstance source, string key)
    {
        if (key == "HeavyArmor" && source.HeavyArmor > 0)
        {
            source.Keywords.Remove(key);
            source.HeavyArmorZeroedBySuppress = true;
        }
        else if (key == "target_tax" && source.KreditsTaxAsEnemyTarget > 0)
            source.KreditsTaxAsEnemyTarget = 0;
        else if (key == "cipher" && source.Cipher > 0)
            source.Cipher = 0;
        else if (key == "legacy_bond" && CardApi.HasBond(source))
            source.ReceivedAbilitiesFromCards.Add("bond_removed", [source.CardId]);
        else if (!source.Keywords.Remove(key) && !source.ReceivedAbilitiesFromCards.Remove(key))
            throw new InvalidDataException("missing_control");
    }

    static object Observe(CardDatabase db, Combat scene)
    {
        var engine = new MatchEngine(db, [], [], scene.Seed);
        var state = engine.State;
        var api = engine.Api;
        var vm = api.Vm;
        var owner = (Side)scene.Owner;
        var enemy = owner.Opposite();
        state.Turn=7;
        state.ActiveSide=owner;
        var active = new List<CardInstance>();
        foreach (var (side, number) in new[] { (Side.Left, 1), (Side.Right, 41) })
        {
            state.CreateWithId(ActionProbe.Hq, side, number, side.HqOf(), 0);
            state.SetHqDefense(side, MatchEngine.InitialHqDefense);
            state.SetMaxKredits(side, 12);
            state.SetKredits(side, side == owner ? scene.Credits : 0);
        }
        var source = state.CreateWithId(scene.Id, owner, 31, owner.HandOf(), 0);
        active.Add(source);
        var declared = Unit(source);
        var definition = new { source.EffectType, kind=source.Definition.Type, source.Definition.Faction,
                               source.Definition.CardSet, source.Definition.Rarity };
        var legacyBond = CardApi.HasBond(source);
        if (scene.Omit != null) Mask(source, scene.Omit);
        void Place(string name, int num, Side side, CardLocation at, int slot, int wound=0)
        {
            var who = state.CreateWithId(name, side, num, at, slot);
            who.EnteredPlayOnTurn = 6;
            // A damaged target is a controlled starting state, never a changed definition.
            if (wound != 0)
            {
                if (wound < 0 || wound >= who.Defense) throw new InvalidDataException("invalid injury");
                who.Defense -= wound;
            }
            active.Add(who);
        }
        for (int n=0; n<scene.Friends; n++) Place(scene.Id, 11+n, owner, owner.HqOf(), 1+n);
        for (int n=0; n<scene.Occupied; n++) Place(scene.Draw, 11+n, owner, owner.HqOf(), 1+n);
        for (int n=0; n<scene.Away; n++) Place(scene.Id, 21+n, enemy, enemy.HqOf(), 1+n);
        if (scene.Front && scene.Foes > 0) state.FrontlineOwner=enemy;
        for (int n=0; n<scene.Foes; n++)
            Place(scene.Foe!, 51+n, enemy, scene.Front ? CardLocation.BoardFrontline : enemy.HqOf(),
                  scene.Front ? n : scene.Away+1+n, scene.Wound);
        for (int n=0; n<scene.Fill; n++)
            state.CreateWithId(scene.Draw, owner, 61+n, owner.HandOf(), n+1);
        for (int n=0; n<scene.OpposingHand; n++)
            state.CreateWithId(scene.Draw, enemy, 71+n, enemy.HandOf(), n).CardSeen = n<scene.Seen;
        for (int n=0; n<2; n++)
        {
            state.CreateWithId(scene.Draw, owner, 81+n, owner.DeckOf(), n);
            state.CreateWithId(scene.Draw, enemy, 85+n, enemy.DeckOf(), n);
        }
        var spawned = new List<object>();
        state.CardCreated += item => { active.Add(item); spawned.Add(Unit(item)); };
        object Snapshot() => new {
            turn=state.Turn, active=(int)state.ActiveSide, front=(int)state.FrontlineOwner,
            credits=new[] {state.Kredits(owner), state.Kredits(enemy)},
            hq=new[] {state.HqDefense(owner), state.HqDefense(enemy)},
            fatigue=new[] {state.Fatigue(owner), state.Fatigue(enemy)},
            has_bond=CardApi.HasBond(source),
            factions=state.ActiveBondFactions.Order(StringComparer.Ordinal).ToArray(),
            spent=state.OperationKreditsSpentThisTurn,
            units=active.Select(Unit).ToArray(), hands=new[] {owner, enemy}.Select(side =>
                state.Hand(side).Select(c => c.CardId).ToArray()).ToArray(),
            seen=state.Hand(enemy).Where(c => c.CardSeen).Select(c => c.CardId).ToArray(),
            decks=new[] {owner, enemy}.Select(side => state.Deck(side).Select(c => c.CardId).ToArray()).ToArray(),
            seed=state.Random.Seed, cursor=state.Random.ConsumedCount
        };
        var before=Snapshot();
        var log=new List<object>();
        foreach (string op in scene.Steps)
        {
            int position=state.ActionLog.Count;
            CardInstance actor=source;
            CardInstance? target=null;
            bool? legal=null, guarded=null;
            bool accepted;
            switch (op)
            {
                case "play":
                    legal=engine.CanPlay(source, out _);
                    accepted=engine.PlayCard(source);
                    break;
                case "pass":
                    engine.EndTurn(state.ActiveSide);
                    accepted=true;
                    break;
                case "budget":
                    state.SetKredits(state.ActiveSide, scene.Budget!.Value);
                    accepted=true;
                    break;
                case "advance":
                    accepted=engine.MoveUnit(source, 0, out _);
                    break;
                case "pin":
                    api.PinUnit(source, 51);
                    accepted=source.IsPinned;
                    break;
                case "suppress":
                    api.SuppressUnit(source);
                    accepted=source.IsSuppressed;
                    break;
                case "retreat":
                    var ctx = new EffectContext {
                        Engine=engine, State=state, Controller=enemy, Self=state.ById(51)
                    };
                    api.InvokeByName("MakeCardRetreat", null, [new List<int>{31}, 51], ctx, out var handled);
                    if (!handled) throw new InvalidDataException("unrecognized_retreat");
                    accepted=source.Location == owner.HandOf();
                    break;
                case "replay":
                    if (source.Location != owner.HandOf()) continue;
                    legal=engine.CanPlay(source, out _);
                    accepted=engine.PlayCard(source);
                    break;
                case "copy":
                    var copy=active.SingleOrDefault(c => c.IsSalvaged);
                    if (copy == null) continue;
                    actor=copy;
                    legal=engine.CanPlay(copy, out _);
                    accepted=engine.PlayCard(copy);
                    break;
                case "off1": case "off2": case "off3": case "def1": case "def2": case "guard":
                    if (!source.Location.IsBoard()) continue;
                    var opponent = state.ById(50 + (op == "guard" ? 1 : op[^1]-'0'))!;
                    actor=op.StartsWith("off") ? source : opponent;
                    target=op == "guard" ? state.Hq(owner) : actor == opponent ? source : opponent;
                    guarded=engine.IsBeingGuarded(target);
                    legal=engine.LegalTargets(actor).Contains(target);
                    accepted=engine.Attack(actor, target, out _);
                    break;
                default:
                    throw new InvalidDataException("unknown_action");
            }
            var receipts=state.ActionLog.Skip(position).ToArray();
            var strikes=receipts.SelectMany(a => a.SubActions).Where(a => a.Name == "ZActionAttackCard")
                .Select(a => a.Values.ToDictionary(v => v.Name, v => v.Value)).ToArray();
            log.Add(new {op, actor=actor.CardId, target=target?.CardId, legal, guarded, accepted,
                actions=receipts.Where(a => a.ActionType.StartsWith("XAction")).Select(a => a.ActionType).ToArray(),
                effects=receipts.SelectMany(a => a.SubActions).Select(a => a.Name).ToArray(),
                strikes, after=Snapshot()});
        }
        return new { scene, declared, definition, legacy_bond=legacyBond, before, log, spawned,
            unresolved=state.UnimplementedCalls, vm_missing=vm.UnimplementedCalls, vm.UnsupportedOps,
            faults=vm.FaultedPrograms+vm.UnresolvedJumps+vm.StepLimitHits+vm.UnsupportedInstructions,
            vm.ProgramsExecuted, pending=state.StopFurtherActions, remaining=state.TriggerQueue.Count,
            state.IsFinished, error=(string?)null };
    }

    public static void Main()
    {
        var json = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        var profiles=JsonSerializer.Deserialize<Profile[]>(File.ReadAllBytes("profiles.json"), json)!;
        var db=CardDatabase.FromProfiles(profiles);
        KismetLibrary.Initialize("programs.json");
        if (KismetLibrary.Default?.CardCount != 0 || profiles.Any(p =>
                db.Find(p.Id)?.Name != p.Id || CardEffectScripts.TryGet(p.Id, out _)))
            throw new InvalidDataException("unbound_unit_or_script");
        var cases = JsonSerializer.Deserialize<Combat[]>(Console.OpenStandardInput(), json)!;
        var rows=new List<object>();
        foreach (var scene in cases)
        {
            try { rows.Add(Observe(db, scene)); }
            catch (Exception e) { rows.Add(new {scene, error=e.GetType().Name}); }
        }
        JsonSerializer.Serialize(Console.OpenStandardOutput(), rows, json);
    }
}
