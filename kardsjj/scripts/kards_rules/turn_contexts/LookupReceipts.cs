using KLink.Bot.Engine;

// Bound only inside the temporary copy of KismetVm. No default for missing or stored nulls.
internal static class LookupReceipts
{
    [ThreadStatic] static Func<int>? cursor;
    [ThreadStatic] static List<object>? reads;
    [ThreadStatic] static bool enabled;

    internal static List<object> Begin(bool trial, Func<int> position)
    {
        cursor=position;
        enabled=trial;
        return reads=[];
    }

    internal static object? Reveal(CardInstance card, object? original)
    {
        if (reads==null || cursor==null) throw new InvalidOperationException("unbound_reveal_probe");
        bool repaired=original==null && enabled;
        object? result=repaired ? card.IsRevealed : original;
        reads.Add(new { source=card.CardId, pos=cursor(), flag=card.IsRevealed, repaired,
            wasNull=original==null, raw=original, value=result });
        return result;
    }
}
