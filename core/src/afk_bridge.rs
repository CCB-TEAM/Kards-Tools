use std::io::{self, BufRead, Write};

use serde::Deserialize;
use serde_json::{json, Value};

use crate::ai::{Ai, Mirror};
use crate::models::{MatchAction, MatchCard, MatchData, MatchLocation, StartingData};

// The account API may send presentation metadata in different formats. The
// bridge only deserializes fields that the battle actually uses.
#[derive(Deserialize)]
struct OpeningMatch {
    match_id: i32,
    match_type: String,
    start_side: String,
    player_id_left: i32,
    player_id_right: i32,
}

#[derive(Deserialize)]
struct OpeningCards {
    is_ai_match: bool,
    ally_faction_left: String,
    ally_faction_right: String,
    location_card_left: MatchLocation,
    location_card_right: MatchLocation,
    starting_hand_left: Vec<MatchCard>,
    starting_hand_right: Vec<MatchCard>,
    deck_left: Vec<MatchCard>,
    deck_right: Vec<MatchCard>,
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
enum Request {
    Ready,
    Init { match_data: OpeningMatch, starting_data: Box<OpeningCards>, player_id: i32, creation_order: Vec<i32> },
    Decode { packet: String },
    Apply { action: MatchAction, #[serde(default)] observe: bool },
    Plan { action_id: i32 },
}

pub fn run() -> Result<(), String> {
    let library = crate::ClientData::from_env();
    let ai = Ai::load_training(&library)?;
    let mut game = None;
    let mut player = None;
    let mut insertion = None;
    let mut checkpoints = Vec::new();
    let mut stdout = io::stdout().lock();
    for line in io::stdin().lock().lines() {
        let line = line.map_err(|error| error.to_string())?;
        let mut trace = None;
        let reply = serde_json::from_str(&line).map_err(|error| error.to_string())
            .and_then(|request| {
                let Request::Apply { ref action, observe } = request else {
                    return handle(&ai, &mut game, &mut player, &mut insertion, &mut checkpoints, request);
                };
                let source = source_id(action);
                let definition = game.as_ref().and_then(|m| m.state.cards.iter()
                    .find(|c| Some(c.id) == source).map(|c| c.definition.clone()));
                let before = rng_position(&game);
                let (result, events) = headless_core::rng_log::capture(||
                    handle(&ai, &mut game, &mut player, &mut insertion, &mut checkpoints, request));
                let after = rng_position(&game);
                if !events.is_empty() || before != after || result.is_err() {
                    let recovered = result.as_ref().is_ok_and(|v| v.get("effect_replay").is_some()
                        || v.get("pams_replay").is_some());
                    trace = Some(json!({"source":source,"definition":definition,"before":before,"after":after,
                        "status":if result.is_err() {"rejected"} else if recovered {"replayed"} else {"applied"},
                        "initial_attempt":events}));
                }
                result.map(|mut value| {
                    if observe {
                        if let (Some(mirror), Some(viewer)) = (&game, player) {
                            if let Some(board) = mirror.spectator_board(&ai, viewer) {
                                value["board"] = board;
                            }
                        }
                    }
                    value
                })
            });
        let event = match reply {
            Ok(mut result) => {
                if let Some(t) = trace { result["rng_trace"] = t; }
                json!({"ok": true, "result": result})
            }
            Err(error) => json!({"ok": false, "error": error, "rng_trace":trace}),
        };
        writeln!(stdout, "{event}").and_then(|_| stdout.flush()).map_err(|error| error.to_string())?;
    }
    Ok(())
}

fn rng_position(game: &Option<Mirror>) -> Option<(u64, u32)> {
    let rng = game.as_ref()?.state.battle.as_ref()?.client_random.as_ref()?;
    Some((rng.draws, rng.seed))
}

fn handle(ai: &Ai, game: &mut Option<Mirror>, player: &mut Option<i32>, insertion: &mut Option<Insertion>, checkpoints: &mut Vec<Checkpoint>, request: Request) -> Result<Value, String> {
    match request {
        Request::Ready => Ok(json!(true)),
        Request::Init { match_data, starting_data, player_id, creation_order } => {
            let players = [match_data.player_id_left, match_data.player_id_right];
            if !starting_data.is_ai_match || !matches!(match_data.match_type.as_str(), "battle" | "training")
                || !players.contains(&player_id) {
                return Err("opening is not a supported single-player match for this account".into());
            }
            let match_data = MatchData {
                match_id: match_data.match_id,
                start_side: match_data.start_side,
                ..Default::default()
            };
            let starting_data = StartingData {
                player_id_left: players[0],
                player_id_right: players[1],
                is_ai_match: true,
                ally_faction_left: starting_data.ally_faction_left,
                ally_faction_right: starting_data.ally_faction_right,
                location_card_left: Some(starting_data.location_card_left),
                location_card_right: Some(starting_data.location_card_right),
                starting_hand_left: starting_data.starting_hand_left,
                starting_hand_right: starting_data.starting_hand_right,
                deck_left: starting_data.deck_left,
                deck_right: starting_data.deck_right,
                ..Default::default()
            };
            *game = Some(Mirror::new_training(ai, &match_data, &starting_data, Some(&creation_order))?);
            *player = Some(player_id);
            checkpoints.clear();
            *insertion = None;
            Ok(json!(null))
        }
        Request::Decode { packet } => {
            let (plain, send_id) = crate::codec::decode(&packet)?;
            let mut value: Value = serde_json::from_str(&plain).map_err(|error| error.to_string())?;
            if value.get("sub_actions").is_some_and(Value::is_object) {
                let data = std::mem::replace(&mut value["sub_actions"], json!([]));
                if value.get("action_data").is_none_or(Value::is_null) {
                    value["action_data"] = data;
                }
            }
            let mut action: MatchAction = serde_json::from_value(value).map_err(|error| error.to_string())?;
            action.send_action_id = send_id;
            Ok(json!(action))
        }
        Request::Apply { mut action, .. } => {
            let game = game.as_mut().ok_or("opening was not initialized")?;
            action.action_type = match action.action_type.as_str() {
                "PC" => "XActionPlayCardFromHand".into(),
                "ML" => "XActionMoveCardToLine".into(),
                "AC" => "XActionAttackCard".into(),
                other => other.into(),
            };
            let peer = action.player_id != *player;
            let side = game.state.active.index();
            let before = (peer && selection(&action) && game.state.cards.iter().any(|c|
                Some(c.id) == source_id(&action) && c.definition == "card_event_pams"))
                .then(|| game.state.players[side].deck.clone());
            let offer_difference = if peer && selection(&action) {
                disclosed_offer(ai, game, &action)
            } else { None };
            let capture = Checkpoint::capture(game, &action);
            let mut recovered = None;
            if let Err(error) = apply(ai, game, *player, &action) {
                headless_core::rng_log::pause();
                let retry = insertion.as_ref().filter(|_| peer && action.action_type == "XActionPlayCardFromHand")
                    .filter(|_| game.state.players[side].deck.iter().any(|id| Some(*id) == source_id(&action)))
                    .and_then(|saved| saved.retry(ai, *player, &action))
                    .or_else(|| if peer {
                        checkpoints.iter().rev().find_map(|saved| saved.retry(ai, game, *player, &action, &error))
                    } else { None });
                let Some((next, info)) = retry else {
                    return Err(format!("{}: {error}", game.describe(ai, &action)));
                };
                *game = next;
                recovered = Some(info);
            }
            if let Some(info) = recovered {
                *insertion = None;
                checkpoints.clear();
                let key = if info.get("effect").is_some() { "effect_replay" } else { "pams_replay" };
                return Ok(json!({"turn": game.turn(), "finished": game.finished(), (key): info}));
            }
            if let Some(saved) = capture {
                if checkpoints.len() == 6 { checkpoints.remove(0); }
                checkpoints.push(saved);
            }
            checkpoints.retain_mut(|saved| {
                saved.history.push(action.clone());
                saved.history.len() < 40
            });
            if let Some(old) = before {
                *insertion = Insertion::capture(game, side, old);
            } else if let Some(saved) = insertion {
                saved.history.push(action);
                if saved.history.len() >= 128 {
                    *insertion = None;
                }
            }
            let mut status = json!({"turn": game.turn(), "finished": game.finished()});
            if let Some(info) = offer_difference {
                status["offer_difference"] = info;
            }
            Ok(status)
        }
        Request::Plan { action_id } => {
            let game = game.as_ref().ok_or("opening was not initialized")?;
            if game.finished() || Some(game.active_player_id()) != *player {
                return Ok(json!({
                    "finished": game.finished(),
                    "turn": game.turn(),
                    "winner_side": game.outcome(),
                }));
            }
            let (kind, data, actor) = game.plan(ai)?.ok_or("no action from the engine")?;
            let kind_is_end_turn = kind == "XActionEndOfTurn";
            let action = MatchAction {
                action_id,
                turn_number: game.turn() + i32::from(kind_is_end_turn),
                action_type: kind,
                action_data: Some(data),
                player_id: Some(actor),
                send_action_id: action_id,
                ..Default::default()
            };
            let body = serde_json::to_string(&action).map_err(|error| error.to_string())?;
            let match_data = if kind_is_end_turn {
                Some(game.end_turn_match_data(ai))
            } else {
                None
            };
            Ok(json!({
                "finished": false,
                "turn": game.turn(),
                "action": action,
                "match_data": match_data,
                "packet": crate::codec::encode(&body, action_id),
            }))
        }
    }
}

fn source_id(action: &MatchAction) -> Option<i32> {
    let v = action.action_data.as_ref()?.get("0")?;
    v.as_str().map_or_else(|| v.as_i64()?.try_into().ok(), |s| s.parse().ok())
}

fn selection(action: &MatchAction) -> bool {
    matches!(action.action_type.as_str(), "CS" | "XActionCardToDrawSelected")
}

// Log the first observable RNG discrepancy even when the normal peer
// selection path can recover it. Never include private deck contents.
fn disclosed_offer(ai: &Ai, game: &Mirror, action: &MatchAction) -> Option<Value> {
    use headless_core::selection::Candidate;
    let b = game.state.battle.as_ref()?;
    let prompt = b.pending_selection.as_ref()?.pending.prompt.as_ref()?;
    let data = action.action_data.as_ref()?;
    let code = data.get("cardNameToSpawn").or_else(|| data.get("2"))?.as_str()?;
    if code == "-1" || prompt.candidates.iter().any(|c| match c {
        Candidate::Definition(name) => ai.matches_code(name, code),
        Candidate::Instance(_) => true,
    }) { return None; }
    Some(json!({"source":prompt.source, "code":code, "slot":data.get("1"),
        "local_candidates":prompt.candidates, "rng_draws":b.client_random.as_ref().map(|r| r.draws)}))
}

fn apply(ai: &Ai, game: &mut Mirror, player: Option<i32>, action: &MatchAction) -> Result<(), String> {
    if action.player_id != player && selection(action) {
        game.accept_peer_selection(ai, action)
    } else {
        game.accept_afk(ai, action)
    }
}

// The peer reveals PAMS' choice but not its insertion index. Keep only the
// latest unambiguous insertion and the packets needed to verify alternatives.
struct Insertion {
    base: Mirror,
    side: usize,
    at: usize,
    history: Vec<MatchAction>,
}

impl Insertion {
    fn capture(game: &Mirror, side: usize, old: Vec<i32>) -> Option<Self> {
        let deck = &game.state.players[side].deck;
        let at = deck.iter().position(|id| !old.contains(id))?;
        if deck.len() != old.len() + 1 || deck[..at] != old[..at] || deck[at+1..] != old[at..] {
            return None;
        }
        Some(Self { base: game.clone(), side, at, history: Vec::new() })
    }

    fn retry(&self, ai: &Ai, player: Option<i32>, action: &MatchAction) -> Option<(Mirror, Value)> {
        let len = self.base.state.players[self.side].deck.len();
        let mut positions: Vec<_> = (0..len).filter(|&i| i != self.at).collect();
        positions.sort_by_key(|i| i.abs_diff(self.at));
        for pos in positions {
            let mut game = self.base.clone();
            let deck = &mut game.state.players[self.side].deck;
            let id = deck.remove(self.at);
            deck.insert(pos, id);
            if self.history.iter().chain([action]).all(|a| apply(ai, &mut game, player, a).is_ok()) {
                return Some((game, json!({"card": id, "from": self.at, "to": pos, "actions": self.history.len()+1})));
            }
        }
        None
    }
}

// Keep bounded checkpoints only for effects with hidden outcomes. Evidence
// comes from a subsequent peer packet, never from our planner.
struct Checkpoint {
    base: Mirror,
    source: i32,
    effect: &'static str,
    history: Vec<MatchAction>,
}

impl Checkpoint {
    fn capture(game: &Mirror, a: &MatchAction) -> Option<Self> {
        let source = source_id(a)?;
        let card = game.state.cards.iter().find(|c| c.id == source)?;
        let effect = match (a.action_type.as_str(), card.definition.as_str()) {
            ("XActionPlayCardFromHand", "card_event_ural_factories" | "card_event_harass" | "card_unit_cyclone_division"
                | "card_event_red_banner" | "card_event_seaborne_invasion") => "pool",
            ("XActionPlayCardFromHand", "card_event_happy_time") => "hand_offer",
            ("XActionPlayCardFromHand", "card_event_colossus" | "card_event_storm3_tropical_storm") |
            ("HT", "card_unit_10th_recon") => "shuffle",
            ("XActionPlayCardFromHand", "card_event_death_from_above" | "card_unit_b_25_mitchell") => "target",
            ("XActionPlayCardFromHand", "card_unit_calliope") => "scatter",
            ("XActionPlayCardFromHand", _) if game.state.cards.iter().any(|c| c.board() && c.side == card.side && c.definition == "card_unit_77th_guards") => "keyword",
            ("XActionPlayCardFromHand", _) => {
                let weather = game.state.cards.iter().find(|c| c.side == card.side
                    && c.definition.starts_with("card_event_sunny2_heatwave")
                    && c.script.as_ref().and_then(|s| s.memory.get("weather_turn")) == Some(&game.turn()))?;
                return Some(Self { base: game.clone(), source: weather.id, effect: "heatwave", history: vec![] });
            }
            _ => return None,
        };
        Some(Self { base: game.clone(), source, effect, history: vec![] })
    }

    fn retry(&self, ai: &Ai, current: &Mirror, player: Option<i32>, a: &MatchAction, error: &str) -> Option<(Mirror, Value)> {
        use headless_core::ReplayHint::*;
        let side = current.state.active;
        if self.effect != "pool" && self.base.state.active != side {
            return None;
        }
        let mut hints = vec![];
        let pc = a.action_type == "XActionPlayCardFromHand";
        let ac = a.action_type == "XActionAttackCard";
        match self.effect {
            "pool" if error.contains("card code/id mismatch") && (pc || ac || a.action_type == "XActionMoveCardToLine") => {
                let id = source_id(a)?;
                if self.base.state.cards.iter().any(|c| c.id == id) { return None; }
                let code = a.action_data.as_ref()?.get(if pc { "4" } else { "2" })?.as_str()?;
                let name = ai.core.defs.keys().find(|k| ai.matches_code(k, code))?;
                hints.push(Pool(self.source, name.clone()));
            }
            "hand_offer" if selection(a) && source_id(a) == Some(self.source) && error.contains("unavailable selection candidate") => {
                let prompt = current.state.battle.as_ref()?.pending_selection.as_ref()?.pending.prompt.as_ref()?;
                let data = a.action_data.as_ref()?;
                let slot = data.get("1")?.as_str()?.parse::<usize>().ok()?;
                let code = data.get("2")?.as_str()?;
                if prompt.source != self.source || slot >= prompt.candidates.len() { return None; }
                let card = current.state.cards.iter().find(|c| c.side != side && c.zone == headless_core::Zone::Hand
                    && ai.matches_code(&c.definition, code))?;
                hints.push(HandOffer(self.source, slot, card.id));
            }
            "heatwave" if ac && error.contains("Illegal action") => {
                let target = a.action_data.as_ref()?.get("1")?.as_str()?.parse::<i32>().ok()?;
                if current.state.cards.iter().any(|c| c.id == target && c.board())
                    || !self.base.state.cards.iter().any(|c| c.id == target && c.board() && c.side != side) { return None; }
                hints.extend(self.base.state.cards.iter().filter(|c| c.board() && c.side != side && c.id != target)
                    .map(|c| Target(self.source, c.id)));
            }
            "shuffle" if pc && current.state.players[side.index()].deck.contains(&source_id(a)?) => {
                let id = source_id(a)?;
                hints.extend((0..10).map(|i| Shuffle(side, id, i)));
            }
            "keyword" if ac && source_id(a) == Some(self.source) && error.contains("Illegal action") => {
                hints.push(Blitz(self.source));
            }
            "target" if (pc || ac) && error.contains("Illegal action") => {
                hints.extend(self.base.state.cards.iter().filter(|c| c.board() && c.side != side)
                    .map(|c| Target(self.source, c.id)));
            }
            "scatter" if error.contains("HQ checksum") => {
                hints.extend(self.base.state.cards.iter().filter(|c| c.board() && c.side != side && c.definition.starts_with("card_location_"))
                    .map(|c| Scatter(self.source, c.id)));
            }
            _ => return None,
        }
        for hint in hints {
            let mut next = self.base.clone();
            next.state.battle.as_mut()?.replay_hint = Some(hint.clone());
            if self.history.iter().chain([a]).enumerate().all(|(i, packet)| {
                apply(ai, &mut next, player, packet).is_ok()
                    && (i != 0 || next.state.battle.as_ref().is_some_and(|b| b.replay_hint.is_none()))
            }) {
                return Some((next, json!({"effect": self.effect, "source": self.source, "choice": format!("{hint:?}"), "actions": self.history.len()+1})));
            }
        }
        None
    }
}
