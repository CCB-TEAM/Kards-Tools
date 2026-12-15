//! Private, per-game memory of the viewer's own opening cards after mulligan.
//! Only unordered counts and viewer-visible movements leave this module.
use headless_core::{Side, State, Zone};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

pub struct Roster {
    side: Side,
    original: BTreeSet<i32>,
    known: BTreeMap<i32, String>,
    last: BTreeMap<i32, (Side, Zone)>,
    labels: BTreeMap<i32, usize>,
    observed: BTreeSet<i32>,
}

impl Roster {
    pub fn new(s: &State, side: Side) -> Self {
        let original = s.cards.iter().map(|c| c.id).collect();
        let known = s
            .cards
            .iter()
            .filter(|c| c.side == side && matches!(c.zone, Zone::Deck | Zone::Hand))
            .map(|c| (c.id, c.definition.clone()))
            .collect();
        let last = s
            .cards
            .iter()
            .filter(|c| c.side == side)
            .map(|c| (c.id, (side, c.zone)))
            .collect();
        Self {
            side,
            original,
            known,
            last,
            labels: BTreeMap::new(),
            observed: BTreeSet::new(),
        }
    }

    pub fn observe(&mut self, s: &State, board: &mut Value) -> Value {
        let mut remaining = BTreeMap::new();
        let deck = &s.players[self.side.index()].deck;
        let mut changes = vec![];
        let mut positions = BTreeMap::new();
        let mut extras = vec![];
        let mut shown = BTreeSet::new();
        // Learn new faces only from cards already disclosed by the spectator projection.
        if let Some(visible) = board["cards"].as_array_mut() {
            for c in visible {
                if c["hidden"] == true {
                    continue;
                }
                if let (Some(id), Some(key)) = (c["id"].as_i64(), c["key"].as_str()) {
                    let id = id as i32;
                    shown.insert(id);
                    self.known.insert(id, key.to_owned());
                    if !self.original.contains(&id) {
                        let n = self.labels.len() + 1;
                        c["derived"] = json!(*self.labels.entry(id).or_insert(n));
                    }
                }
            }
        }
        for c in &s.cards {
            let id = c.id;
            let own = c.side == self.side;
            let before = self.last.get(&id).copied();
            let disclosed = self.known.get(&id) == Some(&c.definition);
            // Never track an opponent's hand, deck, or unexposed units.
            if !own && !(c.board() && shown.contains(&id) && disclosed) {
                continue;
            }
            let extra = !self.original.contains(&id);
            let tag = if extra {
                let n = self.labels.len() + 1;
                Some(*self.labels.entry(id).or_insert(n))
            } else {
                None
            };
            let key = disclosed.then_some(&c.definition);
            if own && c.zone == Zone::Deck && deck.contains(&id) && disclosed {
                *remaining.entry(&c.definition).or_insert(0u32) += 1;
            }
            if own && c.zone == Zone::Deck && extra {
                extras.push(json!({"key":key,"derived":tag}));
            }
            positions.insert(id, (c.side, c.zone));
            let new = extra && self.observed.insert(id);
            if new || before.is_some_and(|prev| prev != (c.side, c.zone)) {
                let from = before.map(|(_, z)| z);
                if extra
                    || c.zone == Zone::Deck
                    || from == Some(Zone::Deck)
                    || from == Some(Zone::Discard)
                {
                    changes.push(json!({"key":key,"derived":tag,"from":from,"to":c.zone,
                        "side":c.side,"created":new}));
                }
            }
        }
        for (&id, &(owner, zone)) in &self.last {
            if owner == self.side
                && !positions.contains_key(&id)
                && !s.cards.iter().any(|c| c.id == id)
            {
                changes.push(
                    json!({"key":self.known.get(&id),"derived":self.labels.get(&id),
                    "from":zone,"to":"removed","side":owner}),
                );
            }
        }
        self.last = positions;
        json!({"viewer":self.side, "counts":remaining, "changes":changes, "extras":extras})
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{ai::Ai, rules::Setup, ClientData};

    #[test]
    fn a_visible_copy_and_its_original_survive_shuffle_without_exposing_the_next_card() {
        let ai = Ai::load_training(&ClientData::new("local-data")).unwrap();
        let key = "card_unit_1st_infantry_regiment";
        let mut s = ai
            .core
            .new_game(Setup {
                seed: 178,
                left_deck: Some(vec![key.to_string(); 10]),
                right_deck: Some(vec!["card_unit_gladiator".to_string(); 10]),
                headquarters: None,
                rng_profile: None,
                campaign_strategy: None,
            })
            .unwrap();
        let mut book = Roster::new(&s, Side::Left);
        let mut read = |s: &State| book.observe(s, &mut ai.core.spectator_board(s, Side::Left));
        let base = s.players[0].deck.len();
        assert_eq!(read(&s)["counts"][key], base);
        let orig = s
            .cards
            .iter()
            .position(|c| c.side == Side::Left && c.zone == Zone::Hand)
            .unwrap();
        let mut copy = s.cards[orig].clone();
        copy.id = 9051;
        let idx = s.cards.len();
        s.cards.push(copy);
        let made = read(&s);
        assert_eq!(made["changes"][0]["created"], true);
        assert_eq!(made["changes"][0]["derived"], 1);
        for i in [orig, idx] {
            s.cards[i].zone = Zone::Deck;
            s.players[0].deck.push(s.cards[i].id);
        }
        let washed = read(&s);
        assert_eq!(washed["counts"][key], base + 2);
        assert_eq!(washed["extras"].as_array().unwrap().len(), 1);
        assert_eq!(washed["changes"].as_array().unwrap().len(), 2);
        assert!(!washed.to_string().contains("9051"));
        s.players[0].deck.reverse();
        assert_eq!(read(&s)["changes"], json!([]));
        s.players[0].deck.retain(|&id| id != 9051);
        s.cards[idx].zone = Zone::Hand;
        let drawn = read(&s);
        assert_eq!(drawn["counts"][key], base + 1);
        assert_eq!(drawn["changes"][0]["derived"], 1);
        assert_eq!(drawn["changes"][0]["from"], "deck");
        s.cards[idx].zone = Zone::Support;
        assert_eq!(read(&s)["changes"][0]["to"], "support");
        let mut hidden = s.cards[idx].clone();
        hidden.id = 9052;
        hidden.zone = Zone::Deck;
        hidden.definition = "card_unit_gladiator".to_string();
        s.cards.push(hidden);
        s.players[0].deck.push(9052);
        let unknown = read(&s);
        assert_eq!(unknown["changes"][0]["derived"], 2);
        assert!(unknown["changes"][0]["key"].is_null());
        assert!(!unknown.to_string().contains("gladiator"));
    }
}
