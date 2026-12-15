using System.Text;
using System.Text.Json;
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;
using KLink.Bot.Replay;

Console.OutputEncoding = new UTF8Encoding(false);
try
{
    string data = args[0];
    KismetLibrary.Initialize(Path.Combine(data, "card-ir.json"));
    if (KismetLibrary.Default == null) throw new InvalidDataException("缺少效果表");
    var db = CardDatabase.Load(data);
    var perspective = args.ElementAtOrDefault(3) == "right" ? Side.Right : Side.Left;
    string SideName(Side side) => side == perspective ? "my" :
        side == perspective.Opposite() ? "enemy" : throw new InvalidDataException("缺少阵营");

    object Snapshot(MatchEngine engine)
    {
        var state = engine.State;
        object Player(Side side) => new {
            name = side == perspective ? "我方" : "对方",
            nation = state.Hq(side).Definition.Faction,
            hq = state.HqDefense(side), hqSlot = state.Hq(side).LocationNumber,
            credits = state.Kredits(side), limit = state.MaxKredits(side)
        };
        var cards = state.AllCards.Where(c => !c.IsHq).Select(c => {
            string zone = c.Location switch {
                CardLocation.DeckLeft or CardLocation.DeckRight or CardLocation.Deck => "deck",
                CardLocation.HandLeft or CardLocation.HandRight => "hand",
                CardLocation.BoardFrontline => "front",
                CardLocation.BoardHqLeft or CardLocation.BoardHqRight => "support",
                CardLocation.Discard => "discard",
                CardLocation.NotAvailable => "removed",
                _ => throw new InvalidDataException($"未知区域 {c.Location}")
            };
            string kind = c.Definition.IsUnit ? "unit" : c.Definition.IsOrder ? "order" :
                c.Definition.Type == "gotcha" ? "counter" : throw new InvalidDataException($"未知牌型 {c.Name}");
            bool known = zone == "discard" ||
                (c.Location.IsBoard() && !CardApi.IsUnrevealedCovertCard(c));
            bool canOperate = !state.IsFinished && (!c.IsPinned || engine.Api.HasCustomAbility(c, "canOperateWhilePinned"));
            var tags = c.Snapshot().Keywords.ToList();
            if (c.IsPinned && !tags.Contains(Keyword.Pinned)) tags.Add(Keyword.Pinned);
            return new {
                id = c.CardId.ToString(), key = c.Name, name = c.Definition.Title ?? c.Name,
                role = c.Definition.Type == "infantry" ? "ground" : c.Definition.Type,
                side = SideName(c.Owner), owner = SideName(c.OriginalOwner),
                zone, kind, slot = c.LocationNumber, cost = c.KreditCost, op = c.OperationCost,
                attack = c.Attack, defense = c.Defense, moves = canOperate && c.CanMoveThisTurn(state) ? 1 : 0,
                attacks = canOperate && c.CanOperateThisTurn(state) ? Math.Max(0, c.RemainingAttacks) : 0,
                tags, armedOrder = c.GotchaActivated, enteredTurn = c.EnteredPlayOnTurn, pinnedTurns = c.PinnedTurns,
                armor = c.HeavyArmor, effectType = c.EffectType,
                armed = kind == "counter" && zone == "hand" && c.GotchaActivated > 0, known
            };
        }).ToArray(); // Freeze the callback state before KLink mutates the next frame.
        return new {
            turn = state.Turn, active = SideName(state.ActiveSide),
            winner = !state.IsFinished ? null :
                state.Winner == Side.NotAvailable ? "draw" : SideName(state.Winner),
            frontlineOwner = state.FrontlineOwner == Side.NotAvailable ? null : SideName(state.FrontlineOwner),
            my = Player(perspective), enemy = Player(perspective.Opposite()), cards
        };
    }

    if (args[1] == "--boards")
    {
        BoardProbe.Run(db, Snapshot);
        return 0;
    }

    var replay = ReplayData.Load(args[1], args[2]);
    foreach (var c in replay.Cards)
        if (db.Find(c.Name)?.Name != c.Name || db.Require(c.Name).IsLocationCard != c.Location.IsBoard())
            throw new InvalidDataException($"卡库无法精确匹配 {c.Name}");

    // Ask the runner to perform its normal setup with no actions. A first-step
    // snapshot would already include start-of-turn triggers and a possible draw.
    var opening = new ReplayData {
        MatchId = replay.MatchId, Turns = 0, WinnerSide = "",
        LeftPlayerId = replay.LeftPlayerId, RightPlayerId = replay.RightPlayerId,
        ClientSide = replay.ClientSide, Cards = replay.Cards, Actions = []
    };
    var initial = Snapshot(new ReplayRunner(db).Run(opening, false).Engine!);
    var frames = new List<object>();
    var runner = new ReplayRunner(db);
    int previousPlays = 0;
    var report = runner.Run(replay, false, (a, state) => {
        // StartTurn archives the previous turn before clearing its list. Append-only
        // history keeps a repeated play of a returned card even if the ID is unchanged.
        var history = state.CardsPlayedFromHandByTurn.OrderBy(p => p.Key)
            .SelectMany(p => p.Value).Concat(state.CardsPlayedThisTurn).ToArray();
        frames.Add(new {
            state = Snapshot(runner.Engine!), unimplemented = state.UnimplementedCalls.Keys.ToArray(),
            played = history.Skip(previousPlays).Select(c => c.CardId.ToString()).ToArray(),
            untrusted = state.AllCards.Where(c => !state.IsIdentityTrusted(c)).Select(c => c.CardId).ToArray()
        });
        previousPlays = history.Length;
    });
    Console.Write(JsonSerializer.Serialize(new {
        initial, frames, steps = report.Steps, report.TargetGateEvents, report.UnknownCodes,
        report.IdentityConflicts, report.Injected, report.HqChecked, report.RandomConsumed
    }));
    return 0;
}
catch (Exception ex)
{
    Console.Error.WriteLine($"KLink 离线回放停止。{ex.Message}");
    return 1;
}
