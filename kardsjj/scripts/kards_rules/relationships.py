"""Declared card-to-card relationships, separate from runtime creation or upgrades."""
import hashlib
import json
from pathlib import Path
import re

from . import rarity
from .bytecode import require
from .storage import digest


EDGES = "e42f769f93ae74d0c83241e7c64913687df0e2e9b4720f1e08800e85094bd320"
CARD = re.compile(r"card_[a-zA-Z0-9_]{1,190}")


def local_names(value):
    if not isinstance(value, str) or len(value) > 8192:
        return None
    names = [token.strip() for token in value.split(";") if token.strip()]
    if not names or any(not CARD.fullmatch(name) for name in names):
        return None
    return sorted(set(names))


def public_names(cards):
    """Only use complete, collision-free identity joins, never suffix guessing."""
    by_id = {c["id"]: c["real_name"] for c in cards}
    require(len(by_id) == len(cards) == len(set(by_id.values())), "官网关联卡编号重复")
    result = {}
    for c in cards:
        options, tags = c.get("can_create", []), c.get("attributes", [])
        require(isinstance(options, list) and isinstance(tags, list) and
                all(type(s) is str for s in (*options, *tags)), "官网关联字段类型异常")
        related = options + [s.partition(":")[2] for s in tags if s.startswith("BecomesVeteran:")]
        if related:
            require(all(i in by_id for i in related), "官网列出了未匹配的关联对象")
            result[c["real_name"]] = sorted({by_id[i] for i in related})
    return result


def attest(path):
    raw = Path(path).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == rarity.PUBLIC_SOURCE, "缺少相同的官网关系快照")
    nodes = json.loads(raw).values()
    source = [json.loads(n["json"]) if isinstance(n["json"], str) else n["json"] for n in nodes]
    edges = public_names(source)
    require(digest(edges) == EDGES, "官网关系指纹不一致")
    return dict(cards=len(edges), links=sum(map(len, edges.values())), sha256=EDGES, source=rarity.PUBLIC_SOURCE)


def bind(rows, catalog):
    """Use locally declared IDs for scheduling only. Never trigger a spawn from this list."""
    known = {c["id"] for c in rows if c.get("official_id") and c["status"] == "matched"}
    actual, issues = {}, {}
    for row in rows:
        if row["id"] not in known:
            continue
        refs = row.get("static", {}).get("related_ids", [])
        if refs is None:
            issues[row["id"]] = "unrecognized_reference"
            continue
        if not refs:
            continue
        if not isinstance(refs, list) or not all(isinstance(k, str) and k in known for k in refs):
            issues[row["id"]] = "unknown_identity"
            continue
        actual[row["id"]] = sorted(set(refs))
    fingerprint = digest(actual)
    complete = bool(catalog.get("available") and not catalog.get("issues")
                    and len(known) == catalog.get("total") == catalog.get("matched") and not issues)
    source = catalog.get("sha256")
    if source == rarity.SNAPSHOT and catalog.get("steam_build") == "27198077":
        expected, source = EDGES, rarity.PUBLIC_SOURCE
    else:
        expected = catalog.get("related_sha256")
    confirmed = bool(complete and expected and fingerprint == expected)
    literals, added = 0, 0
    for row in rows:
        related = actual.get(row["id"])
        if not related:
            continue
        row["declared_cards"] = related
        row["relations_corroborated"] = confirmed
        prior = set(row.get("literal_cards", []))
        literals += len(set(related) & prior)
        added += len(set(related) - prior)
    return dict(cards=len(actual), links=sum(map(len, actual.values())), matched=confirmed, issues=issues,
                source=source, fingerprint=fingerprint, present_in_program=literals, additional=added,
                execution_verified=False)
