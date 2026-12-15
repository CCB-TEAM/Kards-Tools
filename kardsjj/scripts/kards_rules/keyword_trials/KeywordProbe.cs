using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

// Separate engine per observation. Never load a historical card program or
// synthesize a replacement for a card with no local blueprint.
static class KeywordProbe
{
    const string Unit = "card_unit_30th_regiment";
    const string Hq = "card_location_berlin";
    record Scene(string Name, int Owner, string Skill, string Variant, bool Enabled, ulong Seed);

    static void Main(string[] args)
    {
        var json = new JsonSerializerOptions(JsonSerializerDefaults.Web);
        var db = CardDatabase.Load(args[0]);
        KismetLibrary.Initialize(Path.Combine(args[0], "programs.json"));
        if (KismetLibrary.Default?.CardCount != 0) throw new InvalidDataException("应使用空程序库");
        var scenes = JsonSerializer.Deserialize<Scene[]>(Console.OpenStandardInput(), json)!;
        var rows = new List<object>(scenes.Length);
        foreach (var scene in scenes)
        {
            try { rows.Add(Inspect(db, scene)); }
            catch (Exception error) { rows.Add(new { scene, error = $"{error.GetType().Name}: {error.Message}" }); }
        }
        JsonSerializer.Serialize(Console.OpenStandardOutput(), rows, json);
    }

    static object Inspect(CardDatabase db, Scene scene)
    {
        if (db.Find(scene.Name) is not { IsUnit: true } definition || definition.Name != scene.Name ||
            CardEffectScripts.TryGet(scene.Name, out _)) throw new InvalidDataException("没有同名普通单位定义");
        var engine = new MatchEngine(db, [], [], scene.Seed);
        var state = engine.State;
        var api = engine.Api;
        var vm = api.Vm;
        var calls = vm.Trace = [];
        var trace = vm.StepTrace = [];
        var owner = (Side)scene.Owner;
        var other = owner.Opposite();
        state.ActiveSide = owner;
        state.Turn = 7;
        foreach (var (side, id) in new[] { (Side.Left, 1), (Side.Right, 41) })
        {
            state.SetMaxKredits(side, 12);
            state.SetKredits(side, 12);
            state.CreateWithId(Hq, side, id, side.HqOf(), 0);
            state.SetHqDefense(side, MatchEngine.InitialHqDefense);
        }

        string skill = scene.Skill, variant = scene.Variant;
        bool deploy = skill == "Deployment";
        var source = state.CreateWithId(scene.Name, owner, 31, deploy ? owner.HandOf() : owner.HqOf(),
                                        deploy ? 0 : 1);
        if (!deploy) source.EnteredPlayOnTurn = state.Turn - (variant == "new" ? 0 : 1);
        var innate = source.Keywords.Order(StringComparer.Ordinal).ToArray();
        int armor = source.HeavyArmor;
        if (!scene.Enabled)
        {
            if (!source.Keywords.Remove(skill)) throw new InvalidDataException("对照单位缺少待移除的固有词条");
            // Suppression's armor-only mask leaves every other attribute intact.
            if (skill == Keyword.HeavyArmor) source.HeavyArmorZeroedBySuppress = true;
        }

        CardInstance? mover = null, target = null;
        CardInstance FrontUnit(int attack, int defense)
        {
            state.FrontlineOwner = other;
            var unit = state.CreateWithId(Unit, other, 51, CardLocation.BoardFrontline, 0);
            unit.Attack = attack;
            unit.Defense = unit.MaxDefense = defense;
            unit.EnteredPlayOnTurn = 6;
            return unit;
        }
        switch (skill)
        {
            case "Deployment":
                break;
            case "Readiness": case Keyword.Blitz: case Keyword.Fury:
                mover = source;
                target = FrontUnit(0, 20);
                if (variant == "short") state.SetKredits(owner, source.TotalOperationCost - 1);
                if (variant == "exhausted") source.SetRemainingAttacks(0);
                break;
            case Keyword.Guard:
                state.ActiveSide = other;
                mover = FrontUnit(1, 20);
                var near = state.CreateWithId(Unit, owner, 11, owner.HqOf(), 2);
                var far = state.CreateWithId(Unit, owner, 12, owner.HqOf(), 3);
                target = variant == "near" ? near : far;
                break;
            case Keyword.Smokescreen:
                if (variant == "defend")
                {
                    state.ActiveSide = other;
                    mover = FrontUnit(1, 20);
                    target = source;
                }
                else { mover = source; target = FrontUnit(0, 20); }
                break;
            case Keyword.Ambush:
                state.ActiveSide = other;
                mover = FrontUnit(1, source.Attack + (variant == "survivor" ? 1 : 0));
                target = source;
                source.HasBeenAttackedThisTurn = variant == "spent";
                break;
            case Keyword.Shock:
                mover = source;
                if (variant == "hq")
                {
                    source.Location = CardLocation.BoardFrontline;
                    source.LocationNumber = 0;
                    state.FrontlineOwner = owner;
                    target = state.Hq(other);
                }
                else target = FrontUnit(1, 20);
                break;
            case Keyword.HeavyArmor:
                state.ActiveSide = other;
                mover = FrontUnit(variant == "minimum" ? 1 : 2, 20);
                target = source;
                break;
            case Keyword.Alpine:
                if (variant is "one" or "two") state.CreateWithId(scene.Name, owner, 11, owner.HqOf(), 2);
                if (variant == "two") state.CreateWithId(scene.Name, owner, 12, owner.HqOf(), 3);
                if (variant == "enemy") state.CreateWithId(scene.Name, other, 51, other.HqOf(), 1);
                break;
            case Keyword.Mobilize:
                if (variant == "opponent") state.ActiveSide = other;
                break;
            case Keyword.Salvage:
                target = FrontUnit(1, 1);
                if (variant == "opponent") state.ActiveSide = other;
                if (variant == "full")
                    for (int i = 0; i < GameState.HandCapacity; ++i)
                        state.CreateWithId(Unit, owner, 60 + i, owner.HandOf(), i);
                break;
            default: throw new InvalidDataException("未核对的基础操作");
        }

        object View(CardInstance c) => new {
            id=c.CardId, c.Name, owner=(int)c.Owner, at=(int)c.Location, slot=c.LocationNumber,
            c.Attack, c.Defense, c.MaxDefense, cost=c.TotalKreditCost, operation=c.TotalOperationCost,
            armor=c.HeavyArmor, words=c.Keywords.Order(StringComparer.Ordinal).ToArray(),
            c.EnteredPlayOnTurn, c.AttacksThisTurn, c.RemainingAttacks, c.HasBeenAttackedThisTurn,
            ready=c.CanOperateThisTurn(state), sick=c.HasDeploymentSickness(state)
        };
        object Snap() => new {
            active=(int)state.ActiveSide, source=View(source),
            mover=mover == null ? null : View(mover), target=target == null ? null : View(target),
            credits=state.Kredits(state.ActiveSide), ownerCredits=state.Kredits(owner), hq=state.HqDefense(other),
            hand=state.Hand(owner).Select(c => new { id=c.CardId, c.Name, c.IsSalvaged, c.SalvagedCardId }).ToArray(),
            alpinePeers=state.AllCards.Where(c => c != source && c.Location.IsBoard() &&
                c.Defense > 0 && c.Keywords.Contains(Keyword.Alpine)).Select(c => (int)c.Owner).ToArray(),
            actions=state.ActionLog.Count
        };
        var before = Snap();
        bool? legal = null, guarded = null, selfGuarded = null, allowed = null;
        var decisions = new List<bool>();
        var reasons = new List<string>();
        switch (skill)
        {
            case "Deployment":
                allowed = engine.CanPlay(source, out string reason);
                reasons.Add(reason);
                decisions.Add(engine.PlayCard(source));
                break;
            // KLink applies armor during the attack calculation. Calling
            // DealDamage with a combat flag alone bypasses that calculation.
            case Keyword.HeavyArmor when variant == "effect":
                api.DealDamage(source, 2, mover, isCombatDamage: false);
                break;
            case Keyword.Alpine:
                api.GiveAlpineBonus(source);
                break;
            case Keyword.Mobilize:
                engine.StartTurn(state.ActiveSide, draw: false);
                break;
            case Keyword.Salvage:
                engine.Destroy(target!, source);
                break;
            default:
                legal = engine.LegalTargets(mover!).Contains(target!);
                guarded = engine.IsBeingGuarded(target!);
                selfGuarded = engine.IsBeingGuarded(source);
                for (int i = 0; i < (skill == Keyword.Fury ? 3 : 1); i++)
                {
                    decisions.Add(engine.Attack(mover!, target!, out string rejection));
                    reasons.Add(rejection);
                }
                break;
        }
        return new {
            scene, innate, armor, before, after=Snap(), legal, guarded, selfGuarded,
            allowed, decisions, reasons, pending=state.StopFurtherActions,
            unresolved=state.UnimplementedCalls, vmMissing=vm.UnimplementedCalls, vm.UnsupportedOps,
            faults=vm.FaultedPrograms + vm.UnresolvedJumps + vm.StepLimitHits + vm.UnsupportedInstructions,
            calls, warnings=trace.Where(line => line.Contains("[!")).ToArray(),
            effects=state.ActionLog.SelectMany(a => a.SubActions).Select(a => a.Name).ToArray()
        };
    }
}
