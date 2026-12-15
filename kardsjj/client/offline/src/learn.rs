//! Local policy-gradient training. No account, replay, hidden opponent hand or draw order as features.
use crate::game::{actions, play, Play};
use kards_match_core::rules::*;
use serde::Deserialize;
use serde_json::{json, Value};

const N: usize = 18;
type Weights = [f64; N];
// Interpretable initial preferences. Evaluation freezes this exact prior as the opponent.
const PRIOR: Weights = [
    0.8, 0.2, 0.2, 0.2, 0.1, 0.1, 1.0, 0.3, 2.0, 0.4, 0.5, 1.0, 0.2, -0.3, 0.0, -2.0, -0.4, 0.0,
];

#[derive(Deserialize)]
struct Batch {
    setup: Setup,
    games: usize,
    seed: i32,
    evaluate: bool,
    weights: Option<Weights>,
    updates: usize,
}

#[derive(Deserialize)]
struct Factions {
    main: [String; 2],
    ally: [String; 2],
}

fn features(core: &Core, s: &State, p: &Play) -> (Weights, bool) {
    let mut x = [0.; N];
    let cmd = &p.cmd;
    let actor = cmd.side;
    let card = |id| s.cards.iter().find(|c| c.id == id);
    let hq = |side| {
        s.cards
            .iter()
            .find(|c| c.side == side && c.board() && core.defs[&c.definition].kind == Kind::Hq)
            .map_or(20, |c| c.defense)
    };
    let mine = hq(actor);
    let mut finish = false;
    match cmd.kind {
        ActionKind::Deploy => {
            x[0] = 1.;
            if let Some(c) = card(cmd.card_id) {
                x[1] = c.attack as f64 / 5.;
                x[2] = c.defense as f64 / 5.;
                x[3] = p.cost as f64 / 5.;
                x[4] = (core.defs[&c.definition].kind == Kind::Order) as u8 as f64;
                x[5] = (mine <= 8) as u8 as f64 * x[2];
            }
        }
        ActionKind::Move => {
            x[6] = 1.;
            x[7] = card(cmd.card_id).map_or(0., |c| c.attack as f64 / 5.);
        }
        ActionKind::Attack => {
            if let (Some(a), Some(b)) = (card(cmd.card_id), card(cmd.target_id)) {
                if core.defs[&b.definition].kind == Kind::Hq {
                    x[8] = 1.;
                    x[9] = a.attack as f64 / 5.;
                    x[10] = (b.defense <= 8) as u8 as f64;
                    finish = b.side != actor && a.attack >= b.defense;
                } else {
                    x[11] = (a.attack >= b.defense) as u8 as f64;
                    x[12] = b.attack as f64 / 5.;
                    x[13] = (b.attack >= a.defense) as u8 as f64;
                    x[14] = (mine <= 8) as u8 as f64 * x[12];
                }
            }
        }
        ActionKind::EndTurn => {
            x[15] = 1.;
            x[16] = s.players[actor.index()].kredits as f64 / 6.;
        }
        ActionKind::HandTarget | ActionKind::Select => {
            x[17] = card(cmd.target_id)
                .filter(|c| c.side == actor || c.board())
                .map_or(0., |c| (c.attack + c.defense) as f64 / 10.);
        }
    }
    (x, finish)
}

fn choose(
    core: &Core,
    s: &State,
    legal: &[Play],
    w: &Weights,
    sample: Option<f64>,
) -> (usize, Weights) {
    let mut scores = Vec::new();
    let mut best = 0;
    let mut top = f64::NEG_INFINITY;
    for (i, p) in legal.iter().enumerate() {
        // A second deploy on an armed countermeasure refunds it. A memoryless
        // policy can alternate forever. Keep this command legal for humans.
        if p.cmd.kind == ActionKind::Deploy
            && s.cards
                .iter()
                .find(|c| c.id == p.cmd.card_id)
                .and_then(|c| c.script.as_ref())
                .is_some_and(|script| script.gotcha_activated > 0)
        {
            scores.push((f64::NEG_INFINITY, [0.; N]));
            continue;
        }
        let (x, finish) = features(core, s, p);
        if finish {
            return (i, [0.; N]);
        }
        let score = x.iter().zip(w).map(|(a, b)| a * b).sum::<f64>();
        if score > top {
            top = score;
            best = i;
        }
        scores.push((score, x));
    }
    let Some(draw) = sample.filter(|_| top.is_finite()) else {
        return (best, [0.; N]);
    };
    let mut total = 0.;
    let mut mean = [0.; N];
    for (i, (value, x)) in scores.iter_mut().enumerate() {
        // Equivalent insertion slots shouldn't multiply a card's sampling weight.
        let copies = legal
            .iter()
            .filter(|p| p.cmd == legal[i].cmd && p.choice == legal[i].choice)
            .count();
        *value = (*value - top).exp() / copies as f64;
        total += *value;
        for k in 0..N {
            mean[k] += *value * x[k];
        }
    }
    let mut pick = draw * total;
    for (i, (value, x)) in scores.iter().enumerate() {
        pick -= value;
        if pick <= 0. && *value > 0. {
            let mut grad = *x;
            for k in 0..N {
                grad[k] -= mean[k] / total;
            }
            return (i, grad);
        }
    }
    (best, [0.; N])
}

pub fn advise(core: &Core, frame: &mut Value, model: &Value) -> Result<()> {
    if model.is_null() || frame["search"]["win"] == true {
        return Ok(());
    }
    let parse = |e: serde_json::Error| e.to_string();
    let w: Weights = serde_json::from_value(model.clone()).map_err(parse)?;
    let s: State = serde_json::from_value(frame["state"].clone()).map_err(parse)?;
    let legal: Vec<Play> = serde_json::from_value(frame["legal"].clone()).map_err(parse)?;
    if !legal.is_empty() && legal[0].cmd.side == Side::Left {
        frame["best"] = json!(choose(core, &s, &legal, &w, None).0);
        frame["policy_used"] = json!(true);
    }
    Ok(())
}

fn game(
    core: &Core,
    setup: Setup,
    factions: Option<&Factions>,
    w: &Weights,
    seat: usize,
    eval: bool,
) -> Result<(i32, usize, Weights)> {
    let mut rng = setup.seed as u64 ^ 0x7ced873242fe121a;
    let mut s = core.new_game(setup)?;
    if let Some(f) = factions {
        let battle = s.battle.as_mut().ok_or("missing battle")?;
        battle.main_factions = Some(f.main.clone());
        battle.ally_factions = Some(f.ally.clone());
    }
    let mut gradient = [0.; N];
    for i in 0..=220 {
        if let Some(outcome) = s.outcome.as_deref() {
            let result = match outcome {
                "draw" => 0,
                "left" | "right" => {
                    if usize::from(outcome == "right") == seat {
                        1
                    } else {
                        -1
                    }
                }
                _ => return Err("invalid outcome".into()),
            };
            return Ok((result, i, gradient));
        }
        if i == 220 {
            break;
        }
        let legal = actions(core, &s)?;
        let actor = legal.first().ok_or("no legal action")?.cmd.side.index();
        rng ^= rng << 13;
        rng ^= rng >> 7;
        rng ^= rng << 17;
        let random = (!eval).then_some((rng >> 11) as f64 / 9007199254740992.);
        let (k, grad) = choose(
            core,
            &s,
            &legal,
            if eval && actor != seat { &PRIOR } else { w },
            random,
        );
        let sign = if actor == seat { 1. } else { -1. };
        for j in 0..N {
            gradient[j] += sign * grad[j];
        }
        s = play(core, &s, &legal[k], false)?;
    }
    Ok((2, 220, [0.; N]))
}

pub fn batch(core: &Core, mut input: Value) -> Result<Value> {
    let factions: Option<Factions> = input["setup"]
        .as_object_mut()
        .and_then(|m| m.remove("factions"))
        .map(serde_json::from_value)
        .transpose()
        .map_err(|e| e.to_string())?;
    let req: Batch = serde_json::from_value(input).map_err(|e| e.to_string())?;
    if !(1..=128).contains(&req.games)
        || req.seed < 1
        || req.seed > 1000000000
        || req.updates > 10000000
    {
        return Err("invalid training batch".into());
    }
    let mut w = req.weights.unwrap_or(PRIOR);
    let (mut wins, mut losses, mut draws, mut unfinished, mut failed, mut steps, mut updates) =
        (0, 0, 0, 0, 0, 0, req.updates);
    let mut first_error = None;
    let (mut left_wins, mut left_losses, mut left_draws) = (0, 0, 0);
    for i in 0..req.games {
        let mut setup = req.setup.clone();
        setup.seed = req.seed + if req.evaluate { i as i32 / 2 } else { i as i32 };
        let (outcome, n, grad) = match game(core, setup, factions.as_ref(), &w, i % 2, req.evaluate)
        {
            Ok(row) => row,
            Err(err) => {
                failed += 1;
                if first_error.is_none() {
                    first_error = Some(err);
                }
                continue;
            }
        };
        steps += n;
        if req.evaluate && i % 2 == 0 {
            match outcome {
                1 => left_wins += 1,
                -1 => left_losses += 1,
                0 => left_draws += 1,
                _ => {}
            }
        }
        match outcome {
            1 => wins += 1,
            -1 => losses += 1,
            0 => draws += 1,
            _ => {
                unfinished += 1;
                continue;
            }
        }
        if !req.evaluate && outcome != 0 {
            let rate = 0.05 / (1. + updates as f64 / 400.).sqrt();
            let scale = grad.iter().map(|x| x * x).sum::<f64>().sqrt().max(3.);
            for j in 0..N {
                w[j] = (w[j] + rate * outcome as f64 * grad[j] / scale).clamp(-6., 6.);
            }
            updates += 1;
        }
    }
    Ok(
        json!({"wins":wins,"losses":losses,"draws":draws,"unfinished":unfinished,"failed":failed,
              "steps":steps,"weights":w,"updates":updates,"first_error":first_error,
              "left_wins":left_wins,"left_losses":left_losses,"left_draws":left_draws}),
    )
}
