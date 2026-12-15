//! Bounded own-turn enumeration. A truncated branch is never a negative proof.
use super::game::{actions, play, Play};
use kards_match_core::rules::*;
use serde_json::{json, Value};
use std::{
    collections::HashSet,
    time::{Duration, Instant},
};

fn health(core: &Core, s: &State) -> i32 {
    s.cards
        .iter()
        .find(|c| c.side == Side::Right && core.defs[&c.definition].kind == Kind::Hq)
        .expect("headquarters")
        .defense
}

#[cfg(test)]
mod tests {
    use super::*;
    use kards_match_core::{ai::Ai, ClientData};

    #[test]
    fn compare_bound_to_exhaustive_small_boards() {
        let ai = Ai::load_training(&ClientData::new("local-data")).unwrap();
        let core = &ai.core;
        let mut tested = 0;
        let mut wins = 0;
        for nation in ["德国", "英国"] {
            let hand = if nation == "德国" {
                vec![
                    "panzer_ii_a",
                    "panzer_iii_j",
                    "1st_infantry_regiment",
                    "4_pioneer",
                ]
            } else {
                vec!["hurricane", "gladiator", "5th_brigade", "2_pounder"]
            };
            let setup = Setup {
                seed: 177,
                left_deck: Some(hand.iter().map(|k| format!("card_unit_{k}")).collect()),
                right_deck: Some(vec!["card_unit_swordfish".into(); 6]),
                headquarters: None,
                rng_profile: None,
                campaign_strategy: None,
            };
            let deal = core.new_game(setup).unwrap();
            assert!(training_lists(&deal));
            for credits in [1, 2, 3, 4] {
                for hp in [1, 3, 6] {
                    let mut s = deal.clone();
                    s.players[0].kredits = credits;
                    s.players[0].max_kredits = credits;
                    s.cards
                        .iter_mut()
                        .find(|c| {
                            c.side == Side::Right && core.defs[&c.definition].kind == Kind::Hq
                        })
                        .unwrap()
                        .defense = hp;
                    let mut reference = Search {
                        core,
                        start: Instant::now(),
                        seen: HashSet::new(),
                        nodes: 0,
                        truncated: false,
                        use_bound: false,
                        cuts: 0,
                        min_hp: hp,
                        line: vec![],
                    };
                    let win = reference.dfs(&s).unwrap();
                    assert!(!reference.truncated);
                    let result = analyze(core, &s).unwrap();
                    assert_eq!(result["win"], win);
                    if win {
                        wins += 1;
                    } else {
                        assert_eq!(result["complete"], true);
                    }
                    tested += 1;
                }
            }
        }
        assert_eq!(tested, 24);
        assert!(wins > 0 && wins < tested);
    }
}
fn random_used(a: &State, b: &State) -> bool {
    let draws = |s: &State| {
        s.battle
            .as_ref()
            .and_then(|v| v.client_random.as_ref())
            .map(|v| v.draws)
    };
    a.logic_random != b.logic_random || draws(a) != draws(b)
}
// Valid only for the two audited, unmixed lists shipped with this build.
// No direct HQ damage, steal, new attacks, hand draws or end-turn damage.
// Overestimate by ignoring guard, movement costs, counters, intercepts and slots.
// The British list can turn defense into attack; the German defense buff
// cannot be combined with that order. No units in these lists gain blitz.
fn training_lists(s: &State) -> bool {
    let Ok(lists) = serde_json::from_str::<Value>(include_str!("../decks.json")) else {
        return false;
    };
    [Side::Left, Side::Right].iter().all(|side| {
        ["英国", "德国"].iter().any(|name| {
            s.cards.iter().filter(|c| c.side == *side).all(|c| {
                matches!(
                    c.definition.as_str(),
                    "card_location_berlin" | "card_location_london"
                ) || lists[*name].get(&c.definition).is_some()
            })
        })
    })
}
fn ceiling(core: &Core, s: &State) -> i32 {
    let naval = s.cards.iter().any(|c| {
        c.side == Side::Left && c.zone == Zone::Hand && c.definition == "card_event_naval_support"
    });
    s.cards
        .iter()
        .filter(|c| c.side == Side::Left)
        .map(|c| {
            let d = &core.defs[&c.definition];
            if matches!(d.kind, Kind::Hq | Kind::Order) {
                return 0;
            }
            let hits = match c.zone {
                Zone::Front | Zone::Support => c.attacks.max(0),
                Zone::Hand if d.blitz && d.cost <= s.players[0].kredits => {
                    if d.combat.as_ref().is_some_and(|m| m.fury) {
                        2
                    } else {
                        1
                    }
                }
                _ => 0,
            };
            hits * c.attack.max(if naval { c.defense } else { 0 }).max(0)
        })
        .sum()
}
struct Search<'a> {
    core: &'a Core,
    start: Instant,
    seen: HashSet<Vec<u8>>,
    nodes: u32,
    truncated: bool,
    use_bound: bool,
    cuts: u32,
    min_hp: i32,
    line: Vec<Play>,
}
impl Search<'_> {
    fn capped(&self) -> bool {
        self.nodes >= 3500 || self.start.elapsed() >= Duration::from_millis(75)
    }
    fn dfs(&mut self, s: &State) -> Result<bool> {
        self.nodes += 1;
        self.min_hp = self.min_hp.min(health(self.core, s));
        if s.outcome.is_some() {
            return Ok(s.outcome.as_deref() == Some("left"));
        }
        if s.active != Side::Left {
            return Ok(false);
        }
        if self.use_bound && ceiling(self.core, s) < health(self.core, s) {
            self.cuts += 1;
            return Ok(false);
        }
        if self.line.len() >= 24 || self.capped() {
            self.truncated = true;
            return Ok(false);
        }
        if !self
            .seen
            .insert(serde_json::to_vec(s).map_err(|e| e.to_string())?)
        {
            return Ok(false);
        }
        let mut choices = actions(self.core, s)?;
        choices.sort_by_key(|p| {
            let target = s.cards.iter().find(|c| c.id == p.cmd.target_id);
            if target.is_some_and(|c| {
                c.side == Side::Right && self.core.defs[&c.definition].kind == Kind::Hq
            }) {
                return 0;
            }
            match p.cmd.kind {
                ActionKind::Attack => 1,
                ActionKind::Move => 2,
                ActionKind::EndTurn => 5,
                ActionKind::Deploy if p.slot.is_some() => 4,
                _ => 3,
            }
        });
        for p in choices {
            if self.capped() {
                self.truncated = true;
                break;
            }
            // Include the end-of-turn effects but never draw for the opponent.
            let Ok(after) = play(self.core, s, &p, true) else {
                self.truncated = true;
                continue;
            };
            if random_used(s, &after) {
                self.truncated = true;
                continue;
            }
            self.line.push(p);
            if self.dfs(&after)? {
                return Ok(true);
            }
            self.line.pop();
        }
        Ok(false)
    }
}
pub fn analyze(core: &Core, s: &State) -> Result<Value> {
    if s.outcome.is_some() || s.active != Side::Left {
        return Ok(Value::Null);
    }
    let mut q = Search {
        core,
        start: Instant::now(),
        seen: HashSet::new(),
        nodes: 0,
        truncated: false,
        use_bound: training_lists(s),
        cuts: 0,
        min_hp: health(core, s),
        line: vec![],
    };
    let win = q.dfs(s)?;
    let mut steps = vec![];
    if win {
        let mut state = s.clone();
        for p in &q.line {
            if !actions(core, &state)?.contains(p) {
                return Err("invalid proof step".into());
            }
            let after = play(core, &state, p, false)?;
            if random_used(&state, &after)
                || after.turn != s.turn && p.cmd.kind != ActionKind::EndTurn
            {
                return Ok(Value::Null);
            }
            steps.push(
                json!({"play":p,"before":state.players[0].kredits,"after":after.players[0].kredits,
                "hq":health(core,&after),"damage":health(core,&state)-health(core,&after)}),
            );
            state = after;
        }
        if state.outcome.as_deref() != Some("left") {
            return Ok(Value::Null);
        }
    }
    Ok(
        json!({"win":win,"complete":!q.truncated&&!win,"nodes":q.nodes,"cuts":q.cuts,"ms":q.start.elapsed().as_millis(),
              "damage":health(core,s)-q.min_hp,"steps":steps}),
    )
}
