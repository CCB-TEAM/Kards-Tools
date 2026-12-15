using KLink.Bot.Engine;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;

namespace KLink.Bot.Effects.Blueprint
{
    public sealed partial class KismetVm
    {
        internal Action<object>? OnReadback;
        internal static object? Packed(object? v) => v switch {
            CardInstance c => c.CardId, bool or int or string or null => v,
            System.Collections.IList a => a.Cast<object?>().Select(Packed).ToArray(),
            _ => "other:" + v.GetType().Name
        };
    }
}

namespace KLink.Bot.Engine
{
    public sealed partial class MatchEngine
    {
        // The active-counter list can dispatch before an order even when
        // there is no ordinary registered observer in the definition.
        internal Action<object>? DirectCounterDispatch;
    }
}

// This file is compiled in the temporary offline fixture only. All hooks
// observe the native dispatcher. None returns a replacement game value.
namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal Action<object>? OnContextRoll;

        internal void ObserveContext(Action<object> append)
        {
            foreach (string name in new[] {
                "ConvertCard", "SpawnCardOnBattlefield", "GetCardFromID", "MoveCardToTopOfOwnersDeck",
                "GetAllCardsOnBoard", "GetRandomCard", "DiscardRandomCardFromHand",
                "DestroyCard", "SuppressUnit", "ChangeKreditCost", "ChangeAttack", "ChangeDefense",
                "DamageCard", "DrawCardsFromDeckBySide", "JSON_SetInt", "JSON_Clear"
            })
            {
                var original = _dispatch[name];
                _dispatch[name] = (ctx, receiver, args) =>
                {
                    // Do not use AsList here. It drops invalid elements.
                    object? Scalar(object? value) => value switch {
                        null => null, CardInstance c => c.CardId, bool or int or string => value,
                        Side x => (int)x, _ => "other:" + value.GetType().Name
                    };
                    object? Value(object? value) => value is System.Collections.IList list
                        ? list.Cast<object?>().Select(Scalar).ToArray() : Scalar(value);
                    var inputs = args.Select(Value).ToArray();
                    object[]? targets = null;
                    if (name == "ConvertCard" && args.ElementAtOrDefault(0) is System.Collections.IList ids)
                        targets = ids.Cast<object?>().Select(id => AsCardOrId(ctx, id)).Select(c =>
                            (object)new { id=c?.CardId, owner=(int?)c?.Owner, location=(int?)c?.Location,
                                           slot=c?.LocationNumber }).ToArray();
                    var target = name is "JSON_SetInt" or "JSON_Clear" ? AsCardOrId(ctx, args[0]) : null;
                    var key = args.ElementAtOrDefault(1) as string;
                    int? Check() => target != null && key != null && target.CustomJson.ContainsKey(key)
                        ? JsonGetInt(target, key) : null;
                    var before = Check();
                    var result = original(ctx, receiver, args);
                    append(new { fn=name, source=ctx.Self?.CardId, inputs, targets, result=Value(result),
                                 before, after=Check() });
                    return result;
                };
            }
        }
    }
}

static partial class LegacyProbe
{
    sealed partial class Observation
    {
        public List<object> Created { get; } = [];
        public List<object> NativeCalls { get; } = [];
        public List<object> Rolls { get; } = [];
        public List<object> Frames { get; } = [];
        public List<object> SetupLocals { get; } = [];
        public List<object> DirectDispatch { get; } = [];
        public List<object> Readbacks { get; } = [];
        public object? InitialContext { get; set; }
        public object? FinalContext { get; set; }
        public uint? SeedAfterAction { get; set; }
        public long? CursorAfterAction { get; set; }
    }

    static object ReadCreated(CardInstance card)
    {
        var def = card.Definition;
        return new {
            id=card.CardId, name=card.Name, owner=(int)card.Owner, location=(int)card.Location,
            fields=new {
                kind=def.Type, faction=def.Faction, cost=def.Kredits, def.Attack, def.Defense,
                operation_cost=def.OperationCost, card_set=def.CardSet, def.Rarity, def.Range,
                heavy_armor=def.HeavyArmor, target_tax=def.TargetTax, def.Cipher,
                keywords=def.Keywords.Order(StringComparer.Ordinal).ToArray(), effect_type=def.EffectType,
                innate=def.InnateAbilities, wait=def.WaitForHandTarget, select=def.SelectTargetOnPlayedFromHand,
                targets=def.ChooseOneSelectTargets, options=def.ChooseOneOptionCount,
                def.UsedTriggers, def.SuppressionExceptionTriggers, def.CustomName1, def.CustomName2
            }
        };
    }

    static object[] ReadContext(GameState state) => state.AllCardsInBattleOrder.Select(c =>
        (object)new { id=c.CardId, name=c.Name, location=(int)c.Location, slot=c.LocationNumber,
                       owner=(int)c.Owner, kind=c.Definition.Type, cost=c.TotalKreditCost,
                       attack=c.Attack, defense=c.Defense, suppressed=c.IsSuppressed }).ToArray();

    static void AddContext(GameState state, KismetCard ir, string scene)
    {
        // A cost change needs an actual eligible order. Add one per side,
        // preserving the other player's copy as a negative control.
        var methods = ir.Steps.Concat(ir.Locals.Values.SelectMany(x => x)).Select(x => x.Function).ToHashSet();
        if (scene == "unit" && methods.Contains("ChangeKreditCost"))
        {
            state.CreateWithId("card_order_kardsjj_reaction_6", Side.Left, 91, CardLocation.HandLeft, 2);
            state.CreateWithId("card_order_kardsjj_reaction_6", Side.Right, 92, CardLocation.HandRight, 2);
        }
        // A single remaining enemy cannot establish the order of a pool.
        if (methods.Contains("GetRandomCard"))
        {
            state.CreateWithId(UnitName, Side.Right, 51, CardLocation.BoardHqRight, 2);
            state.CreateWithId(UnitName, Side.Right, 52, CardLocation.BoardHqRight, 3);
        }
    }

    static void BeginContext(Observation row, GameState state, CardApi api)
    {
        row.InitialContext = ReadContext(state);
        api.ProbePlaying = true;
        api.OnContextRoll = row.Rolls.Add;
        api.Vm.OnReadback = row.Readbacks.Add;
    }
}
