"""Regenerate the minimal headless rule tables from a matching pair of local exports."""
import argparse
import json
from pathlib import Path


def select(row, keys):
    return {k: row[k] for k in keys if k in row}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("codes", type=Path)
    args = parser.parse_args()
    properties = []
    for row in json.loads(args.catalog.read_bytes()):
        card = select(row, ("id", "cardSet", "gameplayTags"))
        card["flags"] = select(row["flags"], ("hasFury", "hasSmokescreen", "hasDeployment"))
        card["raw"] = select(row["raw"], ("attack", "defense", "kredits", "operationCost",
                                         "cipher", "heavyArmor", "exileNation"))
        properties.append(card)
    codes = [select(row, ("ID", "card", "deck_code_id")) for row in json.loads(args.codes.read_bytes())]
    out = Path(__file__).resolve().parents[1] / "rules"
    out.mkdir(exist_ok=True)
    for name, table in (("properties", properties), ("codes", codes)):
        lines = [json.dumps(row, ensure_ascii=False, separators=(",", ":")) for row in table]
        (out / f"{name}.json").write_text("[\n" + ",\n".join(lines) + "\n]\n", encoding="utf8", newline="\n")


if __name__ == "__main__":
    main()
