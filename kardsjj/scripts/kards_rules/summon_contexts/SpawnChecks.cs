using KLink.Bot.Cards;
using KLink.Bot.Engine;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        // EXILE_METHOD
        internal void ProbeResults()
        {
            InstallArrayCounter("JSON_AddToIntArray", append:true);
            var run = _dispatch["FullyHealCard"];
            _dispatch["FullyHealCard"] = (ctx, receiver, args) =>
            {
                // Preserve the native value in WatchTurn. Only vary the outer return shape.
                var original = run(ctx,receiver,args);
                if (args.Length!=3 || original is not object?[] { Length:1 } tuple || tuple[0] is not int healed)
                    throw new InvalidDataException("heal result shape changed");
                return healed;
            };
        }
        internal void ObserveCreations(List<object> checks)
        {
            foreach (var fn in new[] {"SpawnCardInHandBySide", "SpawnCardOnBattlefield"})
            {
                var run = _dispatch[fn];
                _dispatch[fn] = (context, receiver, args) =>
                {
                    var previous=State.AllCards.ToDictionary(c=>c.CardId);
                    var position=VeteranProbe.Position;
                    var outcome=run(context,receiver,args);
                    var added=State.AllCards.Where(c=>!previous.ContainsKey(c.CardId)).ToArray();
                    checks.Add(new {
                        fn, start=position, end=VeteranProbe.Position, result=VeteranProbe.Value(outcome),
                        isObject=outcome is CardInstance, isInteger=outcome is int,
                        previousIntact=previous.All(pair=>ReferenceEquals(pair.Value,State.ById(pair.Key))),
                        added=added.Select(c=>new {
                            unit=VeteranProbe.Unit(this,c),
                            same=ReferenceEquals(c,State.ById(c.CardId)) &&
                                 ReferenceEquals(c.Definition,State.Database.Find(c.Name)),
                            returned=outcome is int id ? id==c.CardId : ReferenceEquals(outcome,c)
                        }).ToArray()
                    });
                    return outcome;
                };
            }
        }
    }
}

static partial class VeteranProbe
{
    internal static void Implicit(EffectContext ctx, KismetStep step, CardInstance card, object? value)
    {
        writes.Add(new { source=ctx.Self?.CardId, pc=step.Index, fn=step.Function, param=step.Args.Count-1,
                         slot=step.Args[^1].Var, result=card.CardId, value=Value(value),
                         isInteger=value is int, isObject=value is CardInstance });
    }
}
