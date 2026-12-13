"""National level XP thresholds and reward lookup from extracted game data."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

NATION_NAMES_ZH: dict[str, str] = {
    "germany": "德国",
    "britain": "英国",
    "japan": "日本",
    "soviet": "苏联",
    "usa": "美国",
}

_REWARD_LABELS_ZH: dict[str, str] = {
    "national_pack": "国家卡包",
    "core_pack": "基础卡包",
    "standard_wildcard": "普通万能牌",
    "limited_wildcard": "限定万能牌",
    "special_wildcard": "特殊万能牌",
    "elite_wildcard": "精英万能牌",
    "standard_goldcard": "闪卡(普通)",
    "limited_goldcard": "闪卡(限定)",
    "special_goldcard": "闪卡(特殊)",
    "elite_goldcard": "闪卡(精英)",
    "specific_card": "指定卡牌",
    "card_back": "卡背",
    "gold": "金币",
    "draft_ticket": "竞技场门票",
}


@lru_cache(maxsize=1)
def _load_levels() -> dict[str, dict[str, Any]]:
    data_path = Path(__file__).resolve().parent / "data" / "national_levels.json"
    return json.loads(data_path.read_text(encoding="utf-8"))


def translate_reward(reward_str: str, specific_map: dict[str, str] | None, faction: str) -> str:
    """Translate a UE5 national level reward string into concise Chinese."""
    raw = (reward_str or "").strip()
    if not raw:
        return "无"

    if raw == "specific_card:1" or raw.startswith("specific_card"):
        spec = (specific_map or {}).get(faction.lower(), "")
        if spec:
            card_part = spec.split(":")[0]
            return f"指定卡牌 ({card_part})"
        return "指定卡牌"

    if ":" in raw:
        kind, count_str = raw.split(":", 1)
        label = _REWARD_LABELS_ZH.get(kind, kind)
        return f"{label} ×{count_str}"

    return _REWARD_LABELS_ZH.get(raw, raw)


def get_xp_required(level: int) -> int:
    """Return XP required to advance from `level` to `level + 1` (0 at max level)."""
    levels = _load_levels()
    row = levels.get(str(max(0, level)))
    if not row:
        return 0
    return int(row.get("xp", 0))


def get_level_progress(
    faction: str,
    level: int,
    current_xp: int,
    claimed_level: int = 0,
) -> dict[str, Any]:
    """Compute level, XP progress percentage, next-level reward, and unclaimed count."""
    levels = _load_levels()
    norm_faction = faction.lower()
    lvl = max(0, int(level))
    xp = max(0, int(current_xp))
    claimed = max(0, int(claimed_level))

    row = levels.get(str(lvl), {})
    xp_required = int(row.get("xp", 0))
    next_lvl = lvl + 1 if str(lvl + 1) in levels else lvl
    next_row = levels.get(str(next_lvl), {}) if next_lvl > lvl else {}

    if xp_required > 0:
        xp_percent = round(min(100.0, (xp / xp_required) * 100.0), 1)
    else:
        xp_percent = 100.0 if lvl >= 500 else 0.0

    next_reward = (
        translate_reward(
            str(next_row.get("reward", "")),
            next_row.get("specific") if isinstance(next_row.get("specific"), dict) else None,
            norm_faction,
        )
        if next_row
        else "已满级"
    )

    return {
        "faction": norm_faction,
        "factionName": NATION_NAMES_ZH.get(norm_faction, norm_faction),
        "level": lvl,
        "claimedLevel": claimed,
        "unclaimedCount": max(0, lvl - claimed),
        "currentXp": xp,
        "xpRequired": xp_required,
        "xpPercent": xp_percent,
        "nextLevel": next_lvl,
        "nextReward": next_reward,
    }
