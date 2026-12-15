// Instruments a private build of the supplied offline kernel. All inputs are
// anonymous fixtures or the caller's local candidate, never an account/deck.
using KLink.Bot.Cards;
using KLink.Bot.Effects;
using KLink.Bot.Effects.Blueprint;
using KLink.Bot.Engine;

namespace KLink.Bot.Engine
{
    public sealed partial class MatchEngine
    {
        internal bool ChoiceOpen => _waitPlayContinuations.Count > 0 || _pendingSelections is { Count: > 0 };
    }
}

namespace KLink.Bot.Effects
{
    public sealed partial class CardApi
    {
        internal Action<EffectContext, string, IReadOnlyDictionary<string, object?>?,
                        IReadOnlyDictionary<string, object?>>? RecordOut { get; set; }

        // Keep the original VM invocation, inputs and returned dictionary intact.
        private IReadOnlyDictionary<string, object?> ObserveLocalResult(string function, KismetProgram program,
            EffectContext ctx, IReadOnlyDictionary<string, object?>? seed, string[] outputs)
        {
            using var window = ObserveWindow?.Invoke(ctx, function);
            var result = Vm.RunLocalProgramMulti(program, ctx, seed, outputs);
            RecordOut?.Invoke(ctx, function, seed, result);
            return result;
        }
    }
}

static partial class LegacyProbe
{
    static string Variant = "", FixtureName = "";
    static bool Opponent => Variant is "opponent" or "opponent_hq" or "opponent_order";
    static bool Headquarters => Variant is "hq" or "opponent_hq";
    static bool FromAttack => Variant is not ("effect" or "fight" or "opponent_order");
    static bool OwnAttack => Operation == "attack";
    static bool OwnDamage => Operation is "own_modifier" or "deal";
    static bool IsAttack => Operation is "attack" or "observe_attack";
    static bool IsCalculation => Operation is "own_modifier" or "add_modifier" or "after_modifier";
    sealed partial class Observation
    {
        public bool LocalEntry { get; set; }
        public int? InputAmount { get; set; }
        public int? SettledAmount { get; set; }
        public Dictionary<string, object?>? CallbackInputs { get; set; }
        public Dictionary<string, object?>? CallbackOutputs { get; set; }
        public string[] OutputAssignments { get; set; } = [];
        public bool ReturnedChange { get; set; }
        public bool CallbackChange { get; set; }
        public bool IsCalculation { get; set; }
        public int? DealerId { get; set; }
        public int? ReceiverId { get; set; }
        public int? ActiveSide { get; set; }
    }

    static CardInstance CreateSource(GameState state, string name, bool order)
    {
        state.Turn = 7;
        state.ActiveSide = Opponent ? Side.Right : Side.Left;
        var zone = Operation == "draw" ? CardLocation.DeckLeft :
            Variant == "hand" ? CardLocation.HandLeft : order ? CardLocation.Discard : CardLocation.BoardHqLeft;
        int pos = zone == CardLocation.DeckLeft ? 4 : zone == CardLocation.HandLeft ? 1 : order ? 0 : 2;
        var card = state.CreateWithId(name, Side.Left, Source, zone, pos);
        card.EnteredPlayOnTurn = state.Turn - 2;
        foreach (int id in new[] { 2, 42 }) state.RequireById(id).EnteredPlayOnTurn = state.Turn - 2;
        if (IsAttack && Variant != "support")
        {
            var actor = OwnAttack ? card : state.RequireById(Opponent ? 42 : 2);
            if (actor.Location.IsBoard() && (actor.IsTank || actor.Definition.Type == "infantry"))
            {
                state.Move(actor, CardLocation.BoardFrontline, 0);
                state.FrontlineOwner = actor.Owner;
            }
        }
        if (Operation == "slot")
        {
            state.SetKredits(state.ActiveSide, 6);
            state.SetMaxKredits(state.ActiveSide, 7);
        }
        if (Operation == "heal" && card.Defense > 1) card.Defense--;
        if (Operation == "heal_other") state.RequireById(2).Defense--;
        if (FixtureName.Length > 0)
        {
            var side = Opponent ? Side.Right : Side.Left;
            var owner = Operation is "observe_attack" or "add_modifier" or "after_modifier" ? side : side.Opposite();
            var fixture = state.CreateWithId(FixtureName, owner, 70, owner.HqOf(), owner == Side.Left ? 3 : 2);
            fixture.EnteredPlayOnTurn = state.Turn - 2;
        }
        return card;
    }

    static bool TraceFor(string line, CardInstance card, string eventName) =>
        (line.StartsWith(eventName + " → ", StringComparison.Ordinal) ||
         line.StartsWith(eventName + "(out ", StringComparison.Ordinal)) &&
        line.Contains($"→ {card.Name}#{card.CardId}（", StringComparison.Ordinal);

    static void TakeAction(MatchEngine engine, CardInstance card, Observation row)
    {
        var api = engine.Api;
        var state = engine.State;
        var side = state.ActiveSide;
        row.ActiveSide = (int)side;
        var ally = state.RequireById(Opponent ? 42 : 2);
        var enemy = state.RequireById(Opponent ? 2 : 42);
        var fixture = FixtureName.Length > 0 ? state.RequireById(70) : null;
        var dealer = OwnAttack || OwnDamage ? card : fixture ?? ally;
        var target = Headquarters ? state.RequireById(Opponent ? 1 : 41) :
            OwnDamage || OwnAttack ? fixture ?? enemy : enemy;
        if (Variant == "receive") target = card;
        row.Target = target.CardId;
        row.Stimulus = Operation;
        row.IsCalculation = IsCalculation;
        if (IsAttack || IsCalculation || Operation is "deal" or "observe_damage" or "receive_damage")
        {
            row.DealerId = dealer.CardId;
            row.ReceiverId = target.CardId;
        }
        row.StimulusAccepted = true;
        switch (Operation)
        {
            case "own_modifier":
            case "add_modifier":
            case "after_modifier":
                row.InputAmount = Variant == "low" ? 1 : Variant == "high" ? 7 : 3;
                row.SettledAmount = Operation == "after_modifier"
                    ? api.ExecuteOnDealDamageAddDamageAfterCalc(dealer, target, row.InputAmount.Value,
                        FromAttack, FromAttack, false)
                    : api.ExecuteOnDealDamageAddDamage(dealer, target, row.InputAmount.Value,
                        FromAttack, Variant == "fight", false);
                row.ReturnedChange = row.InputAmount != row.SettledAmount;
                row.ExtraChange |= row.ReturnedChange;
                if (row.ReturnedChange) row.CounterOnly = false;
                break;
            case "deal":
            case "observe_damage":
            case "receive_damage":
                if (Operation == "receive_damage")
                {
                    dealer = enemy;
                    target = card;
                    row.DealerId = dealer.CardId;
                    row.ReceiverId = row.Target = target.CardId;
                }
                api.DealDamage(target, 2, dealer, FromAttack);
                break;
            case "attack":
            case "observe_attack":
                row.StimulusAccepted = engine.Attack(dealer, target, out string attackIssue);
                if (!row.StimulusAccepted) row.Error = attackIssue;
                break;
            case "move":
            case "observe_move":
                var mover = Operation == "move" ? card : ally;
                row.StimulusAccepted = engine.MoveUnit(mover, 0, out string moveIssue);
                if (!row.StimulusAccepted) row.Error = moveIssue;
                break;
            case "draw":
                row.StimulusAccepted = engine.DrawSpecificCardFromDeck(Side.Left, card.CardId, 0, false) == card;
                break;
            case "draw_other":
                row.StimulusAccepted = engine.DrawCard(side, Variant == "turn_draw") != null;
                break;
            case "spawn_other":
                row.StimulusAccepted = api.SpawnCardInHand(side, UnitName).Name == UnitName;
                break;
            case "slot": api.GainKreditSlot(side, 1, ally); break;
            case "defense": api.ChangeDefense(card, 1, ally); break;
            case "defense_other": api.ChangeDefense(ally, 1, card); break;
            case "attack_other": api.ChangeAttack(ally, 1, card); break;
            case "cost_other": api.ChangeKreditCost(ally, -1); break;
            case "heal": api.HealCard(card, 1); break;
            case "heal_other": api.HealCard(ally, 1); break;
            case "pin_pair":
            case "unpair":
                if (Variant == "receiver") api.ApplyPincerEffects(ally, card);
                else api.ApplyPincerEffects(card, ally);
                if (Operation == "unpair") api.RemovePincerEffects(Variant == "receiver" ? ally : card);
                break;
            case "mobilize": api.GiveMobilize(card, ally.CardId); break;
            case "discard_other": api.DiscardCard(state.RequireById(Opponent ? 43 : 3), ally); break;
            case "veteran": api.MakeVeteran(card); break;
            default: throw new InvalidDataException("未确认的场景动作");
        }
    }
}
