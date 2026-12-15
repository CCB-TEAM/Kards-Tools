"""Versioned official identities and card-face fields used only for comparison."""
from collections import Counter
import hashlib
import json
from pathlib import Path


CATALOG_DIR = Path(__file__).resolve().parents[2] / "data/kards-rules/catalog"


def snapshot(nodes, steam_build, *, observed):
    """Condense the project's official GraphQL response. Never include media or raw text."""
    rows, related = [], []
    for node in nodes:
        card = node["json"]
        if isinstance(card, str):
            card = json.loads(card)
        if (not card.get("real_name") or not card.get("import_id")
                or card["id"] != node["cardId"] or card["import_id"] != node["importId"]):
            raise ValueError("官网卡牌身份字段缺失或不一致")
        row = dict(id=card["real_name"], official_id=card["id"], import_id=card["import_id"],
                   edition=card["set"], reserved=card["reserved"], exile=card.get("exile", False),
                   title=card["title"]["en-EN"].replace('\\"', '"'), title_zh=card["title"]["zh-Hans"],
                   kind=card["type"], faction=card["faction"], cost=card["kredits"])
        if "attack" in card:
            row.update(attack=card["attack"], defense=card["defense"], operation_cost=card["operationCost"])
        if isinstance(card.get("rarity"), str):
            row["rarity"] = card["rarity"]
        related.append({k: card[k] for k in ("id", "real_name", "attributes", "can_create") if k in card})
        rows.append(row)
    if not rows:
        raise ValueError("空官网卡库不能用于验证")
    rows.sort(key=lambda row: row["id"])
    for key in ("id", "official_id", "import_id"):
        if len({row[key] for row in rows}) != len(rows):
            raise ValueError(f"官网卡库编号重复 {key}")
    result = dict(steam_build=str(steam_build), observed=observed,
                  source="https://herokuapi.kards.com/graphql", cards=rows)
    if any("can_create" in r or "attributes" in r for r in related):
        from .relationships import public_names
        from .storage import digest
        try:
            result["related_sha256"] = digest(public_names(related))
        except (ValueError, TypeError, KeyError):
            result["related_status"] = "unresolved"
    return result


def save_snapshot(data, path):
    """Only create a new snapshot, leaving existing releases intact."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    metadata = {k: v for k, v in data.items() if k != "cards"}
    lines = [json.dumps(row, ensure_ascii=False, separators=(",", ":")) for row in data["cards"]]
    text = json.dumps(metadata, ensure_ascii=False)[:-1] + ', "cards": [\n'
    with path.open("x", encoding="utf-8", newline="\n") as output:
        output.write(text + ",\n".join(lines) + "\n]}\n")


def load_snapshot(build, path=None):
    path = Path(path) if path else CATALOG_DIR / f"{build}.json"
    if not path.exists():
        return {"available": False, "steam_build": build, "cards": []}
    raw = path.read_bytes()
    data = json.loads(raw)
    if data.get("steam_build") != build or not data.get("cards"):
        raise ValueError("官网卡库快照缺失或构建号不匹配")
    return dict(data, sha256=hashlib.sha256(raw).hexdigest(), available=True)


def reconcile(snapshot_data, cards):
    """Count the website pool separately from client-only variants and utilities."""
    rows = snapshot_data["cards"]
    source = {k: v for k, v in snapshot_data.items() if k != "cards"}
    counts = {key: Counter(row[key] for row in rows) for key in ("id", "official_id", "import_id")}
    records = {c["id"]: c for c in cards}
    results = Counter()
    categories = Counter()
    checked = Counter()
    issues = []
    for row in rows:
        category = ("spawnable" if row["edition"] == "OnlySpawnable"
                    else "reserved" if row["reserved"] else "active")
        categories[category] += 1
        item = records.get(row["id"])
        status = item["status"] if item else "missing"
        mismatches = [k for k in counts if counts[k][row[k]] != 1]
        if item and status == "matched":
            for key in ("kind", "cost", "faction", "attack", "defense", "operation_cost", "title"):
                if key in row and row[key] != item.get(key):
                    mismatches.append(key)
                elif key in row:
                    checked[key] += 1
        if mismatches:
            status = "conflict"
        if status != "matched":
            issues.append(dict(id=row["id"], status=status, fields=mismatches))
        if item:
            item.update(official_id=row["official_id"], import_id=row["import_id"],
                        title_zh=row["title_zh"], category=category, edition=row["edition"],
                        official_status=status)
            if row.get("exile", False) is not False:
                item["catalog_exile"] = row["exile"]
            if "operation_cost" in row:
                item["catalog_operation_cost"] = row["operation_cost"]
            if mismatches:
                item.update(status="conflict", reason="catalog:" + ",".join(mismatches))
        results[status] += 1
    return dict(source, total=len(rows), matched=results["matched"], missing=results["missing"],
                conflict=results["conflict"], categories=dict(categories), issues=issues,
                matched_fields=dict(checked))
