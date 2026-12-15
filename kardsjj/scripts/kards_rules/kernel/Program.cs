// In-memory, offline-only probe. Input programs contain no named card effects.
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

var json = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase };
var data = args[0];
var db = CardDatabase.Load(data);
KismetLibrary.Initialize(Path.Combine(data, "programs.json"));
if (KismetLibrary.Default is null) throw new InvalidDataException(KismetLibrary.LoadError);
if (args.Length == 2 && args[1] == "deployment")
{
    Deployment.Run(db, json);
    return;
}
if (args.Length != 1) throw new InvalidDataException("Unknown probe mode");
var batch = JsonSerializer.Deserialize<Case[]>(Console.OpenStandardInput(), json)!;
var results = batch.Select(item =>
{
    // No trial state is reused, even when a later effect fails after payment.
    try { return Execute(db, item); }
    catch (Exception ex) { return item.Reject(ex.Message); }
}).ToArray();
JsonSerializer.Serialize(Console.OpenStandardOutput(), results, json);

static Result Execute(CardDatabase db, Case item)
{
    var engine = new MatchEngine(db, [], [], item.Seed);
    var state = engine.State;
    var actor = (Side)item.Actor;
    state.ActiveSide = actor;
    state.SetMaxKredits(actor, item.Kredits);
    state.SetKredits(actor, item.Kredits);
    foreach (var (side, id) in new[] { (Side.Left, 1), (Side.Right, 41) })
    {
        state.CreateWithId("card_location_berlin", side, id, side.HqOf(), 0);
        state.SetHqDefense(side, MatchEngine.InitialHqDefense);
    }

    var cards = item.Units.Select((unit, i) => state.CreateWithId(
        "card_unit_30th_regiment", (Side)unit.Owner, i + 2, (CardLocation)unit.Location, unit.Slot)).ToArray();
    state.FrontlineOwner = cards.FirstOrDefault(c => c.Location == CardLocation.BoardFrontline)?.Owner
        ?? Side.NotAvailable;
    var order = state.CreateWithId(item.Program, actor, 31, actor.HandOf(), 0);
    if (order.TotalKreditCost != item.Cost || !order.Definition.IsOrder)
        throw new InvalidDataException("指令类型或费用与输入不符");

    Unit[] Snapshot() => cards.Select((c, i) => new Unit(
        item.Units[i].Id, (int)c.Owner, (int)c.Location, c.LocationNumber)).ToArray();
    var moves = new Queue<(CardInstance Card, Unit[] Units)>();
    state.CardMoved += (card, _, _, _, _) => moves.Enqueue((card, Snapshot()));
    if (!engine.PlayCard(order))
    {
        if (order.Location != actor.HandOf() || state.Kredits(actor) != item.Kredits ||
            !Snapshot().SequenceEqual(item.Units) || state.ActionLog.Count > 0)
            throw new InvalidDataException("拒绝行动时发生了状态变化");
        return item.Reject(item.Kredits < item.Cost ? null : "内核拒绝打出指令");
    }
    if (state.UnimplementedCalls.Count > 0)
        throw new InvalidDataException("内核缺少调用 " + string.Join(", ", state.UnimplementedCalls.Keys));
    int balance = state.Kredits(actor);
    if (order.Location != CardLocation.Discard || balance != item.Kredits - item.Cost ||
        !moves.TryDequeue(out var play) || play.Card != order || !play.Units.SequenceEqual(item.Units))
        throw new InvalidDataException("指令费用、手牌或弃牌记录不一致");

    var trace = new List<Step> { new("PlayCard", null, balance, "discard", play.Units) };
    var events = state.ActionLog.SelectMany(entry => entry.SubActions)
        .Where(e => e.Name == "ZActionChangeUnitOwnership")
        .Select(e => e.Values.ToDictionary(v => v.Name)).ToArray();
    if (events.Length != item.Actions.Length)
        throw new InvalidDataException($"转移未完成，收到 {events.Length}/{item.Actions.Length} 次转移事件");
    for (int i = 0; i < item.Actions.Length; ++i)
    {
        var action = item.Actions[i];
        int index = Array.FindIndex(item.Units, x => x.Id == action.Target);
        Unit[] prior = trace[^1].Units;
        Unit previous = prior[index];
        var values = events[i];
        var receiver = ((Side)previous.Owner).Opposite();
        int location = values["newLocation"].Value;
        if (values["instigatorID"].Value != order.CardId || values["oldLocation"].Value != previous.Location ||
            values["oldSide"].Text != ((Side)previous.Owner).ToWire() || values["newSide"].Text != receiver.ToWire())
            throw new InvalidDataException($"第 {i + 1} 次转移事件与目标不一致");
        Unit[] current;
        if (previous.Location == location)
        {
            // A lone frontline unit keeps its slot. KLink emits an ownership
            // event but no zone-change callback, so apply just that event.
            if (location != 7 || prior.Count(u => u.Location == 7) != 1)
                throw new InvalidDataException("未覆盖的同区转移");
            current = (Unit[])prior.Clone();
            current[index] = previous with { Owner = (int)receiver };
        }
        else
        {
            if (!moves.TryDequeue(out var moved) || moved.Card != cards[index])
                throw new InvalidDataException($"第 {i + 1} 次转移目标或顺序错误");
            current = moved.Units;
        }
        if (current[index].Owner != (int)receiver || current[index].Location != location)
            throw new InvalidDataException($"第 {i + 1} 次控制权和换区记录不一致");
        trace.Add(new Step(action.Fn, action.Target, balance, "discard", current));
    }
    var final = Snapshot();
    if (moves.Count != 0 || !final.SequenceEqual(trace[^1].Units))
        throw new InvalidDataException("事件和最终局面不同");
    return new Result(item.Id, true, balance, "discard", final, trace, null);
}

record Unit(string Id, int Owner, int Location, int Slot);
record Effect(string Fn, string Target);
record Step(string Fn, string? Target, int Kredits, string Zone, Unit[] Units);
record Case(string Id, string Program, int Actor, int Cost, int Kredits, Unit[] Units, Effect[] Actions, ulong Seed)
{
    public Result Reject(string? error) => new(Id, false, Kredits, "hand", Units, [], error);
}
record Result(string Id, bool Ok, int Kredits, string Zone, Unit[] Units, List<Step> Trace, string? Error);
