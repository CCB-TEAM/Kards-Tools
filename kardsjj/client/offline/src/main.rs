//! Process-local simulation only. One JSON request per invocation, no network or accounts.
use kards_match_core::{
    ai::{Ai, Mirror},
    models::{MatchData, StartingData},
    rules::*,
    ClientData,
};
use serde_json::{json, Value};
mod game;
mod forecast;
mod learn;
mod search;

fn probe(ai: &Ai, input: &Value) -> Result<Value> {
    let mut deal = json!(StartingData::default());
    deal.as_object_mut()
        .unwrap()
        .extend(input["opening"].as_object().ok_or("opening")?.clone());
    let mut sd: StartingData = serde_json::from_value(deal).map_err(|e| e.to_string())?;
    sd.player_id_left = 1;
    sd.player_id_right = 2;
    let md = MatchData {
        match_id: 177,
        start_side: "left".into(),
        ..Default::default()
    };
    let mut s = Mirror::new_training(ai, &md, &sd, None)?.state;
    let mut frames = vec![json!(s)];
    for a in input["actions"].as_array().ok_or("actions")? {
        let kind = a["action_type"].as_str().ok_or("action")?;
        let num = |k: &str| {
            a["action_data"][k]
                .as_str()
                .and_then(|n| n.parse::<i32>().ok())
                .unwrap_or(0)
        };
        if kind == "XActionStartOfTurn" {
            // KLink has already drawn for the next player on EndTurn.
            if frames.len() == 1 {
                s = ai.core.begin(&s, s.revision, false)?;
            }
        } else {
            let cmd = Command {
                side: s.active,
                kind: match kind {
                    "XActionEndOfTurn" => ActionKind::EndTurn,
                    "PC" => ActionKind::Deploy,
                    "AC" => ActionKind::Attack,
                    "ML" => ActionKind::Move,
                    _ => return Err(kind.into()),
                },
                card_id: num("0"),
                target_id: if kind == "AC" { num("1") } else { num("2") },
                second_target_id: 0,
            };
            let slot = if kind == "ML" || kind == "PC" {
                Some(num("1"))
            } else {
                None
            };
            s = ai
                .core
                .apply_at(&s, cmd, s.revision, false, slot)
                .map_err(|e| format!("step {}: {}", frames.len(), e))?;
        }
        frames.push(json!(s));
    }
    Ok(json!(frames))
}

fn run(input: Value) -> Result<Value> {
    let ai = Ai::load_training(&ClientData::new("local-data"))?;
    if input.get("train").is_some() {
        return learn::batch(&ai.core,input["train"].clone());
    }
    if input.get("forecast").is_some() {
        return forecast::run(&ai.core, input);
    }
    if input.get("opening").is_some() {
        return probe(&ai, &input);
    }
    let weights=input["policy"].clone();
    let mut frame=game::handle(&ai.core, input)?;
    learn::advise(&ai.core,&mut frame,&weights)?;
    Ok(frame)
}
fn main() {
    let input = serde_json::from_reader(std::io::stdin().lock()).expect("JSON request");
    match run(input) {
        Ok(response) => serde_json::to_writer(std::io::stdout().lock(), &response).unwrap(),
        Err(e) => {
            eprintln!("{e}");
            std::process::exit(1)
        }
    }
}
