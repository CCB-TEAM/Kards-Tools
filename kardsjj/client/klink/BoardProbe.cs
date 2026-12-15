using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Engine;

// A narrow cross-check of already-deployed real units. No model-generated
// damage, health changes, credits, or winner are accepted as input.
static class BoardProbe
{
    private sealed record Unit(string key, bool front);
    private sealed record Step(string type, string card, int? slot, string? target);
    private sealed record Board(int credits, int hq, Unit[] units, Step[]? steps);

    public static void Run(CardDatabase db, Func<MatchEngine, object> snapshot)
    {
        var boards = JsonSerializer.Deserialize<Board[]>(Console.In.ReadToEnd())!;
        Console.Write(JsonSerializer.Serialize(boards.Select(board => Resolve(db, snapshot, board))));
    }

    private static MatchEngine Create(CardDatabase db, Board board)
    {
        if (board.units.Length is < 1 or > 2 || board.credits is < 0 or > 6 || board.hq is < 1 or > 20)
            throw new InvalidDataException("超出基础局面范围");
        var engine = new MatchEngine(db, [], [], 177);
        var state = engine.State;
        state.SetupSidesInBattle(Side.Left);
        state.ActiveSide = Side.Left;
        state.Turn = 7;
        state.SetMaxKredits(Side.Left, 6);
        state.SetKredits(Side.Left, board.credits);
        state.CreateWithId("card_location_berlin", Side.Left, 1, CardLocation.BoardHqLeft, 0);
        state.CreateWithId("card_location_london", Side.Right, 41, CardLocation.BoardHqRight, 0);
        state.SetHqDefense(Side.Left, 20);
        state.SetHqDefense(Side.Right, board.hq);
        int id = 2, front = 0, support = 1;
        foreach (var unit in board.units)
        {
            var card = state.CreateWithId(unit.key, Side.Left, id++,
                unit.front ? CardLocation.BoardFrontline : CardLocation.BoardHqLeft,
                unit.front ? front++ : support++);
            if (card.Definition.Name != unit.key || !card.Definition.IsUnit)
                throw new InvalidDataException("交叉验证局面需要原始单位定义");
            card.EnteredPlayOnTurn = 5;
        }
        if (front > 0) state.FrontlineOwner = Side.Left;
        return engine;
    }

    private static bool Apply(MatchEngine engine, Step step)
    {
        var state = engine.State;
        var unit = state.RequireById(int.Parse(step.card));
        bool ok = !state.IsFinished && (step.type switch {
            "move" when unit.Location == CardLocation.BoardHqLeft
                && step.slot >= 0 && step.slot <= state.Cards(Side.Left, CardLocation.BoardFrontline).Count
                => engine.MoveUnit(unit, step.slot.Value),
            "attack" when step.target == "hq" && engine.LegalTargets(unit).Any(c => c.IsHq)
                => engine.Attack(unit, state.Hq(Side.Right)),
            _ => false
        });
        if (state.UnimplementedCalls.Count != 0 || state.Random.ConsumedCount != 0)
            throw new InvalidDataException("基础交叉验证遇到未实现调用或随机效果");
        return ok;
    }

    private static object Resolve(CardDatabase db, Func<MatchEngine, object> snapshot, Board board)
    {
        var engine = Create(db, board);
        if (board.steps is not null)
        {
            var state = engine.State;
            var steps = new List<object>();
            foreach (var step in board.steps)
            {
                bool ok = Apply(engine, step);
                steps.Add(new {ok, credits = state.Kredits(Side.Left), hq = state.HqDefense(Side.Right),
                    won = state.IsFinished && state.Winner == Side.Left});
                if (!ok) break;
            }
            return new {steps};
        }
        int best = 0, nodes = 0;
        // Reconstruct every branch from the same initial position. No dependency
        // on the Python searcher's action generator, scoring, pruning or cache.
        void Visit(Step[] path)
        {
            var branch = Create(db, board);
            if (!path.All(step => Apply(branch, step))) return;
            if (++nodes > 5000 || path.Length > 6)
                throw new InvalidDataException("交叉验证搜索未完成");
            var state = branch.State;
            int hp = Math.Max(0, state.HqDefense(Side.Right));
            best = Math.Max(best, board.hq - hp);
            if (state.IsFinished) return;
            foreach (var card in state.Board(Side.Left))
            {
                string id = card.CardId.ToString();
                Visit([..path, new Step("attack", id, null, "hq")]);
                if (card.Location == CardLocation.BoardHqLeft)
                    for (int slot = 0; slot <= state.Cards(Side.Left, CardLocation.BoardFrontline).Count; slot++)
                        Visit([..path, new Step("move", id, slot, null)]);
            }
        }
        Visit([]);
        return new {initial = snapshot(engine), best, nodes};
    }
}
