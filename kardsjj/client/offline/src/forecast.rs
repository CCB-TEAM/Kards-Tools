//! Paired continuation trials. Only a terminal outcome counts as a result.
use super::game::{actions, play, Play};
use kards_match_core::rules::*;
use serde::Deserialize;
use serde_json::{json, Value};
use std::sync::atomic::{AtomicUsize, Ordering};

#[derive(Deserialize)]
struct Unknown {
    mine: Vec<String>,
    opponent: Vec<String>,
    hand: usize,
    remaining: usize,
    enemy_deck: usize,
}

#[derive(Deserialize)]
struct Request {
    forecast: usize,
    state: State,
    unknown: Option<Unknown>,
    candidates: Vec<Play>,
}

// Separate the choice policy, hidden-world sampling and game random streams.
// A trial number always produces the same world regardless of worker order.
struct Stream(u64);
impl Stream {
    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9e3779b97f4a7c15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94d049bb133111eb);
        z ^ (z >> 31)
    }
    fn range(&mut self, n: usize) -> usize {
        (self.next() % n as u64) as usize
    }
}

fn world(core: &Core, request: &Request, n: usize) -> Result<State> {
    let mut s = request.state.clone();
    let mut random = Stream(0xcb37da12a5631c7a ^ n as u64);
    let seed = (random.next() % 1_000_000_000) as i32 + 1;
    s.seed = seed;
    s.logic_random = Some(RandomState::new(seed));
    let battle = s.battle.as_mut().ok_or("missing battle")?;
    battle.client_random = Some(ClientRandom {
        initial_seed: seed,
        seed: seed as u32,
        draws: 0,
    });
    if let Some(u) = request.unknown.as_ref() {
        if s.cards
            .iter()
            .any(|c| c.zone == Zone::Deck || (c.side == Side::Right && c.zone == Zone::Hand))
            || s.players.iter().any(|p| !p.deck.is_empty())
        {
            return Err("unsanitized board".into());
        }
        let mut id = 500_000;
        // A sampled counter may already be armed. Use a neutral prior bounded by
        // visible spent kredits, never the opponent's actual activation state.
        let mut spent = (s.players[1].max_kredits - s.players[1].kredits).max(0);
        let mut order = 0;
        for (side, pool, hand, count) in [
            (Side::Left, &u.mine, 0, u.remaining),
            (Side::Right, &u.opponent, u.hand, u.enemy_deck),
        ] {
            if pool.len() < count + hand || count + hand > 200 {
                return Err("insufficient visible pool".into());
            }
            let mut definitions = pool.clone();
            for i in 0..hand + count {
                let j = random.range(definitions.len());
                let definition = definitions.swap_remove(j);
                let d = core.defs.get(&definition).ok_or("missing definition")?;
                let zone = if i < hand { Zone::Hand } else { Zone::Deck };
                if zone == Zone::Deck {
                    s.players[side.index()].deck.push(id);
                }
                battle
                    .positions
                    .insert(id, if i < hand { i } else { i - hand } as i32);
                let mut script = None;
                if zone == Zone::Hand
                    && s.turn > 1
                    && d.cost <= spent
                    && d.combat.as_ref().is_some_and(|m| m.countermeasure)
                    && random.range(2) == 1
                {
                    order += 1;
                    spent -= d.cost.max(0);
                    script = Some(CardScript {
                        gotcha_activated: order,
                        ..Default::default()
                    });
                }
                s.cards.push(Card {
                    id,
                    side,
                    zone,
                    definition,
                    attack: d.attack,
                    defense: d.defense,
                    moves: 0,
                    attacks: 0,
                    script,
                });
                id += 1;
            }
        }
    }
    Ok(s)
}

// Fast stochastic policy for *both* sides. Prefer finishing attacks, then add
// variation among pressure, trades, development and order timing.
fn priority(core: &Core, s: &State, a: &Command) -> i32 {
    let card = |id| s.cards.iter().find(|c| c.id == id);
    match a.kind {
        ActionKind::EndTurn => -30,
        ActionKind::Attack => {
            if let (Some(source), Some(target)) = (card(a.card_id), card(a.target_id)) {
                if core.defs[&target.definition].kind == Kind::Hq {
                    return if source.attack >= target.defense {
                        1000
                    } else {
                        45
                    };
                }
                if source.attack >= target.defense {
                    38
                } else {
                    13
                }
            } else {
                0
            }
        }
        ActionKind::Move => 25,
        ActionKind::Deploy => {
            if card(a.card_id)
                .and_then(|c| c.script.as_ref())
                .is_some_and(|script| script.gotcha_activated > 0)
            {
                return -100;
            }
            18
        }
        ActionKind::Select | ActionKind::HandTarget => 50,
    }
}

enum Finish {
    Win,
    Loss,
    Draw,
    Limit,
}

// Only observable immediate consequences in the sampled world. No private names
// or continuation event payloads leave the simulator.
fn metrics(core: &Core, s: &State, side: Side) -> [i64; 5] {
    let mut values = [0; 5];
    for c in &s.cards {
        let mine = c.side == side;
        if core.defs[&c.definition].kind == Kind::Hq {
            values[if mine { 0 } else { 1 }] = i64::from(c.defense.max(0));
        } else if matches!(c.zone, Zone::Support | Zone::Front) {
            values[if mine { 2 } else { 3 }] += 1;
        } else if mine && c.zone == Zone::Hand {
            values[4] += 1;
        }
    }
    values
}
fn trial(
    core: &Core,
    s: &State,
    first: &Play,
    n: usize,
    limit: usize,
) -> Result<(Finish, bool, [i64; 5])> {
    let mut random = Stream(0x719dbe62548acf03 ^ n as u64);
    let mut state = play(core, s, first, false)?;
    let before = metrics(core, s, first.cmd.side);
    let after = metrics(core, &state, first.cmd.side);
    let delta = std::array::from_fn(|i| after[i] - before[i]);
    let winner = if first.cmd.side == Side::Left {
        "left"
    } else {
        "right"
    };
    for step in 0..=limit {
        if let Some(result) = state.outcome.as_deref() {
            let finish = if result == winner {
                Finish::Win
            } else if result == "draw" {
                Finish::Draw
            } else if matches!(result, "left" | "right") {
                Finish::Loss
            } else {
                return Err("outcome".into());
            };
            return Ok((finish, step == 0, delta));
        }
        if step == limit {
            break;
        }
        let commands = core.legal(&state)?;
        let cmd = commands
            .into_iter()
            .max_by_key(|a| priority(core, &state, a) + random.range(44) as i32)
            .ok_or("empty legal list")?;
        let choices = if cmd.kind == ActionKind::Deploy {
            state
                .cards
                .iter()
                .find(|c| c.id == cmd.card_id)
                .map(|c| core.defs[&c.definition].choose_one_count.max(1))
                .unwrap_or(1)
        } else {
            1
        };
        let choice = random.range(choices) as i32;
        let next = core.apply_at_choice(
            &state,
            cmd.clone(),
            state.revision,
            false,
            None,
            Some(choice),
        );
        state = if next.is_err() && choices > 1 {
            // Target-dependent choices may have disjoint legal target sets.
            let valid: Vec<_> = actions(core, &state)?
                .into_iter()
                .filter(|p| p.cmd == cmd)
                .collect();
            if valid.is_empty() {
                return Err("no matching choice".into());
            }
            play(core, &state, &valid[random.range(valid.len())], false)?
        } else {
            next?
        };
    }
    Ok((Finish::Limit, false, delta))
}

pub fn run(core: &Core, input: Value) -> Result<Value> {
    let req: Request = serde_json::from_value(input).map_err(|e| e.to_string())?;
    let width = req.candidates.len();
    if width == 0 || width > 512 || !(1..=64).contains(&req.forecast) || width * req.forecast > 2048
    {
        return Err("invalid trial budget".into());
    }
    let mut starts = Vec::new();
    for n in 0..req.forecast {
        let state = world(core, &req, n)?;
        let legal = actions(core, &state)?;
        starts.push((state, legal));
    }
    let next = AtomicUsize::new(0);
    let jobs = width * req.forecast;
    let workers = std::thread::available_parallelism()
        .map_or(2, |v| v.get())
        .min(12)
        .min(jobs);
    let mut rows = vec![[0i64; 11]; width];
    std::thread::scope(|scope| {
        let mut handles = Vec::new();
        for _ in 0..workers {
            handles.push(scope.spawn(|| {
                let mut local = vec![[0i64; 11]; width];
                loop {
                    let i = next.fetch_add(1, Ordering::Relaxed);
                    if i >= jobs {
                        break;
                    }
                    let (n, k) = (i / width, i % width);
                    let (s, legal) = &starts[n];
                    let first = &req.candidates[k];
                    let result = if legal.contains(first) {
                        trial(core, s, first, n, 160)
                    } else {
                        Err("candidate unavailable".into())
                    };
                    if let Ok((finish, instant, delta)) = result {
                        let col = match finish {
                            Finish::Win => 0,
                            Finish::Loss => 1,
                            Finish::Draw => 2,
                            Finish::Limit => 3,
                        };
                        local[k][col] += 1;
                        local[k][5] += i64::from(instant && col == 0);
                        for (sum, d) in local[k][6..].iter_mut().zip(delta) {
                            *sum += d;
                        }
                    } else {
                        local[k][4] += 1;
                    }
                }
                local
            }));
        }
        for handle in handles {
            let local = handle.join().map_err(|_| "simulation worker failed")?;
            for (dest, src) in rows.iter_mut().zip(local) {
                for (a, b) in dest.iter_mut().zip(src) {
                    *a += b;
                }
            }
        }
        Ok::<(), String>(())
    })?;
    Ok(json!(rows))
}

#[cfg(test)]
mod tests {
    use super::*;
    use kards_match_core::{ai::Ai, ClientData};
    #[test]
    fn a_horizon_is_not_a_loss_and_finished_positions_count() {
        let ai = Ai::load_training(&ClientData::new("local-data")).unwrap();
        let core = &ai.core;
        let mut state = core
            .new_game(Setup {
                seed: 178,
                left_deck: Some(vec!["card_unit_1st_infantry_regiment".to_string(); 6]),
                right_deck: Some(vec!["card_unit_gladiator".to_string(); 6]),
                headquarters: None,
                rng_profile: None,
                campaign_strategy: None,
            })
            .unwrap();
        let pass = actions(core, &state)
            .unwrap()
            .into_iter()
            .find(|p| p.cmd.kind == ActionKind::EndTurn)
            .unwrap();
        assert!(matches!(
            trial(core, &state, &pass, 0, 0),
            Ok((Finish::Limit, false, _))
        ));
        let id = state
            .cards
            .iter()
            .find(|c| c.side == Side::Left && c.zone == Zone::Hand)
            .unwrap()
            .id;
        let c = state.cards.iter_mut().find(|c| c.id == id).unwrap();
        c.zone = Zone::Front;
        c.attacks = 1;
        state.battle.as_mut().unwrap().positions.insert(id, 0);
        state.players[0].kredits = 4;
        state.players[0].max_kredits = 4;
        state
            .cards
            .iter_mut()
            .find(|c| c.side == Side::Right && core.defs[&c.definition].kind == Kind::Hq)
            .unwrap()
            .defense = 1;
        let hit = actions(core, &state)
            .unwrap()
            .into_iter()
            .find(|p| p.cmd.kind == ActionKind::Attack)
            .unwrap();
        assert!(matches!(
            trial(core, &state, &hit, 0, 0),
            Ok((Finish::Win, true, [_, -1, _, _, _]))
        ));
    }
}
