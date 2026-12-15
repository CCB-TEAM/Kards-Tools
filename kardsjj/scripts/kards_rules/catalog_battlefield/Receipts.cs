using KLink.Bot.Cards;
using KLink.Bot.Engine;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        // Flip only a confirmed false native result after its target and giver
        // have been checked. A missing result never supplies a candidate value.
        internal void ContrastTag()
        {
            var previous=_dispatch["CustomAbilityAdd"];
            _dispatch["CustomAbilityAdd"]=(ctx,receiver,args)=>{
                var value=previous(ctx,receiver,args);
                if(value is not false || args.Length!=7 || args[0] is not string label ||
                   args[1] is not int id || args[2] is not int source || ctx.State.ById(id) is not {} target ||
                   !HasCustomAbilityFromCard(target,label,source))
                {
                    NotifyUnimplemented("CustomAbilityAdd<unconfirmed>");
                    return value;
                }
                return true;
            };
        }
    }
}

static partial class CatalogRun
{
    private static List<object> signals=[], tableRows=[], gaps=[], tagWrites=[], checks=[];
    private static object? opening,closing;

    internal static bool Open(EffectContext ctx,KismetProgram program,string name)
    {
        if(current==null) return true;
        signals.Add(new { source=ctx.Self?.CardId, name, target=ctx.Target?.CardId,
            args=ctx.EventArgs.Select(a=>a switch {CardInstance c=>(object)c.CardId,
                int or bool or string=>a, _=>null}).ToArray() });
        if(ctx.Self?.CardId!=31 || current.Event!=name) return true;
        ++events;
        opening=ChoiceRun.Snapshot(ctx.State);
        if(!current.Enabled) { closing=opening; return false; }
        ResetPhase(program);
        return true;
    }

    internal static void Close(EffectContext ctx,string name)
    {
        if(current!=null && ctx.Self?.CardId==31 && current.Event==name)
            closing=ChoiceRun.Snapshot(ctx.State);
    }

    internal static void Gap(EffectContext ctx,KismetStep step)
    {
        gaps.Add(new { source=ctx.Self?.CardId, step.Function, step.Index, count=step.OutParams.Count });
    }

    internal static void Row(EffectContext ctx,string slot,object? row,object? stored)
    {
        tableRows.Add(new { source=ctx.Self?.CardId,slot,row,readback=ReferenceEquals(row,stored) });
    }

    internal static void Tag(EffectContext ctx,KismetStep step,object?[] args,object? result)
    {
        if(step.Function=="CustomAbilityAdd")
        {
            var card=args[1] is int id ? ctx.State.ById(id) : null;
            tagWrites.Add(new {source=ctx.Self?.CardId,step.Index,args,result,
                grants=card?.ReceivedAbilitiesFromCards.ToDictionary(e=>e.Key,e=>e.Value.ToArray())});
        }
    }

    internal static void Confirm(EffectContext ctx, KismetStep step, object? result)
    {
        if(step.Function!="SpawnCardOnBattlefield") return;
        var entry=result is int id ? ctx.State.ById(id) : result as CardInstance;
        if(entry is null) { checks.Add(new { invalid=true });return; }
        checks.Add(new { source=ctx.Self?.CardId,step.Index,unit=ChoiceRun.Read(entry),entry.EnteredPlayOnTurn,
            same=ReferenceEquals(entry,ctx.State.ById(entry.CardId)),entry.Definition.UsedTriggers });
    }
}
