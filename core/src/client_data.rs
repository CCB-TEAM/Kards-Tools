use serde::Deserialize;
use std::{collections::HashMap, path::PathBuf};

/// Path to locally supplied data for a particular client version.
pub struct ClientData(PathBuf);

#[derive(Deserialize)]
pub(crate) struct DeckCode {
    #[serde(default)]
    pub card: String,
    #[serde(default)]
    pub deck_code_id: String,
    #[serde(default, rename = "ID")]
    pub id: i32,
}

impl ClientData {
    pub fn new(directory: impl Into<PathBuf>) -> Self {
        Self(directory.into())
    }

    pub fn from_env() -> Self {
        if let Some(dir) = std::env::var_os("KARDS_CORE_ASSET_DIR") {
            return Self::new(dir);
        }
        Self::new("local-data")
    }

    pub(crate) fn read(&self, file: &str) -> Result<String, String> {
        let path = self.0.join(file);
        std::fs::read_to_string(&path).map_err(|error| {
            format!(
                "{}: {error} (see README for local client data setup)",
                path.display()
            )
        })
    }

    // Keep both tables on the same revision. Explicit overrides must be complete.
    pub(crate) fn rule_table(&self, file: &str) -> Result<String, String> {
        if self.0 == std::path::Path::new("local-data")
            && std::env::var_os("KARDS_CORE_ASSET_DIR").is_none()
            && !self.0.join("training_cards.json").exists()
            && !self.0.join("deckCodeIDsTable2.json").exists()
        {
            match file {
                "training_cards.json" => return Ok(include_str!("../rules/properties.json").into()),
                "deckCodeIDsTable2.json" => return Ok(include_str!("../rules/codes.json").into()),
                _ => {}
            }
        }
        self.read(file)
    }

    pub(crate) fn deck_codes(&self) -> Result<HashMap<String, DeckCode>, String> {
        let entries: Vec<DeckCode> = serde_json::from_str(&self.rule_table("deckCodeIDsTable2.json")?)
            .map_err(|error| format!("deckCodeIDsTable2.json: {error}"))?;
        let mut table = HashMap::new();
        for entry in entries {
            table.entry(entry.deck_code_id.clone()).or_insert(entry);
        }
        Ok(table)
    }
}
