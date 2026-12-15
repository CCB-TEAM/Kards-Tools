use kards_match_core::rules::*;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

// Use explicit insertions for both unit lines, including either side of HQ.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Play {
    pub cmd: Command,
    pub slot: Option<i32>,
    pub choice: i32,
    pub cost: i32,
}
pub fn actions(core: &Core, s: &State) -> Result<Vec<Play>> {
    if s.outcome.is_some() {
        return Ok(vec![]);
    }
    let mut out = vec![];
    for cmd in core.legal(s)? {
        let card = s.cards.iter().find(|c| c.id == cmd.card_id);
        let def = card.map(|c| core.def(c)).transpose()?;
        let line = match cmd.kind {
            ActionKind::Move => Some(Zone::Front),
            ActionKind::Deploy if def.is_some_and(|d| d.kind != Kind::Order) => Some(Zone::Support),
            _ => None,
        };
        let count = line.map_or(0, |z| {
            s.cards
                .iter()
                .filter(|c| c.zone == z && c.side == cmd.side)
                .count()
        });
        let cost = card.map_or(0, |c| core.action_cost(s, c, cmd.kind, cmd.target_id));
        let choices = if cmd.kind == ActionKind::Deploy {
            def.map_or(1, |d| d.choose_one_count.max(1))
        } else {
            1
        };
        for choice in 0..choices {
            for pos in 0..=count {
                let p = Play {
                    cmd: cmd.clone(),
                    slot: line.map(|_| pos as i32),
                    cost,
                    choice: choice as i32,
                };
                if choices == 1 || play(core, s, &p, false).is_ok() {
                    out.push(p);
                }
            }
        }
    }
    Ok(out)
}
pub fn play(core: &Core, s: &State, p: &Play, defer: bool) -> Result<State> {
    core.apply_at_choice(s, p.cmd.clone(), s.revision, defer, p.slot, Some(p.choice))
}
pub fn snapshot(core: &Core, s: State) -> Result<Value> {
    let legal = actions(core, &s)?;
    let best = if legal.is_empty() {
        None
    } else {
        core.think_with_choice(&s).ok().flatten().and_then(|(cmd, choice)| {
            legal.iter().rposition(|p| p.cmd == cmd && p.choice == choice)
        })
    };
    let mut defs = serde_json::Map::new();
    for c in &s.cards {
        let d = core.def(c)?;
        let combat = d.combat.as_ref();
        defs.insert(c.id.to_string(),json!({
            "role":d.kind,"title":d.title,"choices":d.choose_one_count,
            "armor":combat.map_or(0,|m|m.armor),
            "counter":combat.is_some_and(|m|m.countermeasure),
            "fury":combat.is_some_and(|m|m.fury),"blitz":d.blitz,
            "deployment":d.has_deployment || d.effects.as_ref().is_some_and(|bs|bs.iter().any(|b|b.on==kards_match_core::rules::ir::Trigger::Deploy)),
            "cost":core.action_cost(&s,c,ActionKind::Deploy,0),
            "op":core.action_cost(&s,c,ActionKind::Move,0)
        }));
    }
    let board = core.spectator_board(&s, Side::Left);
    // A generated offer may refer to a definition that has no instance yet.
    let mut offers = serde_json::Map::new();
    if let Some(prompt) = s.battle.as_ref().and_then(|b| b.pending_selection.as_ref())
        .and_then(|selection| selection.pending.prompt.as_ref())
    {
        for candidate in &prompt.candidates {
            let value = json!(candidate);
            if let Some(key) = value["id"].as_str() {
                if let Some(def) = core.defs.get(key) {
                    offers.insert(key.to_owned(), json!(def.title));
                }
            }
        }
    }
    // A failed search must not block manual play or corrupt the record.
    let analysis = crate::search::analyze(core, &s).unwrap_or(Value::Null);
    let best = analysis["steps"][0]
        .get("play")
        .and_then(|step| legal.iter().position(|p| json!(p) == *step))
        .or(best);
    Ok(
        json!({"state":s,"details":defs,"offers":offers,"visible":board["cards"],"legal":legal,"best":best,"search":analysis}),
    )
}
pub fn handle(core: &Core, input: Value) -> Result<Value> {
    let (state, random) = if let Some(deal) = input.get("setup") {
        let setup: Setup = serde_json::from_value(deal.clone()).map_err(|e| e.to_string())?;
        let (state, trace) = rng_log::capture(|| core.new_game(setup));
        let mut state = state?;
        if let Some(factions) = input.get("factions") {
            let battle = state.battle.as_mut().ok_or("missing battle")?;
            battle.main_factions = Some(serde_json::from_value(factions["main"].clone()).map_err(|e| e.to_string())?);
            battle.ally_factions = Some(serde_json::from_value(factions["ally"].clone()).map_err(|e| e.to_string())?);
        }
        (state, trace)
    } else {
        let s: State = serde_json::from_value(input["state"].clone()).map_err(|e| e.to_string())?;
        if s.catalog_hash != core.hash || s.rules_version != RULES {
            return Err("rules changed".into());
        }
        let p: Play = serde_json::from_value(input["play"].clone()).map_err(|e| e.to_string())?;
        if !actions(core, &s)?.contains(&p) {
            return Err("invalid command or position".into());
        }
        let (next, trace) = rng_log::capture(|| play(core, &s, &p, false));
        (next?, trace)
    };
    let mut frame = snapshot(core, state)?;
    frame["random"] = json!(random);
    Ok(frame)
}
