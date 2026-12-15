"""Read default properties in verified plaintext KARDS records.

The property numbers and enum labels are inferred for one build. Local names
are opaque indices, not global identifiers. This module never supplies an
effect implementation or claims that an inherited function cannot exist.
"""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import struct

from . import alignment, inventory
from .bytecode import regions, require


BUILD = "27198077"
LIVE_HASH = "46027344d9637a0bb143fcb56c5eac23e7849b9d157fe7c76413b2b31d4f470b"
TABLE_HASH = "6bca24b647c0dfebfa78c2d0e9e085c5325fc2d06268b5d20d79b96a986f8860"
RARITIES = {1: "Common", 2: "Uncommon", 3: "Rare", 4: "Unique"}
SETS = {
    1: "Basic", 2: "Special", 3: "OnlySpawnable", 8: "Expansion2019", 9: "Campaign2020",
    10: "Breakthrough", 12: "Legions", 13: "WorldAtWar", 15: "BrothersInArms", 16: "WinterWar",
    17: "CurrentExpansion", 18: "BloodAndIron", 19: "NavalWarfare", 20: "Homefront",
    21: "OceaniaStorm", 22: "CallToArms",
}
KEYWORDS = {
    38: "Deployment", 39: "Destruction", 40: "Blitz", 41: "Ambush", 44: "Smokescreen",
    45: "Mobilize", 46: "Alpine", 47: "Fury", 48: "Guard", 49: "Shock", 50: "Covert",
    52: "Scrying", 54: "Pincer", 58: "Salvage",
}
OFFICIAL_KEYWORDS = set(KEYWORDS.values()) - {"Deployment", "Destruction", "Scrying"}


def _header(body):
    """Read runs of serialized properties. Never equate an unknown mask with zero."""
    require(body.count(inventory.MARKER) == 1, "属性入口不唯一")
    at = body.index(inventory.MARKER) + len(inventory.MARKER)
    slots = []
    start = 0
    for _ in range(128):
        fragment, = struct.unpack_from("<H", body, at)
        at += 2
        start += fragment & 127
        count = fragment >> 9
        require(count and start + count <= 256, "属性范围异常")
        if fragment & 128:
            # Five records end in a single zero-masked field. No value follows
            # for that field. Other masks have not been reviewed.
            require(fragment & 256 and count == 1 and body[at] == 1, "未核实的零值掩码")
            at += 1
        else:
            slots.extend(range(start, start + count))
        start += count
        if fragment & 256:
            return slots, at
    raise ValueError("属性头未终止")


def _normalize(slots, item):
    """Align the base properties independently of subclass field counts."""
    anchors = {1, 2, 3, 8, 19, 24}
    expected = {4: bool(item.get("attack")), 6: bool(item.get("defense")),
                7: bool(item.get("range")), 9: bool(item["cost"]), 112: bool(item.get("defense"))}
    if item.get("operation_cost") is not None:
        expected[14] = bool(item["operation_cost"])
    matches = []
    for origin in slots:
        if origin < 1:
            continue
        relative = [x - origin + 1 for x in slots]
        fields = set(relative)
        if fields >= anchors and all((i in fields) == value for i, value in expected.items()):
            matches.append(relative)
    require(len(matches) == 1, "基础属性布局不唯一")
    return matches[0]


class _Fields:
    """Bounded cursor. Skip localized strings and media references by format only."""
    def __init__(self, body, at):
        self.body = body
        self.at = at

    def skip(self, length):
        self.at += length
        require(self.at <= len(self.body) - 4, "属性越界")

    def integer(self, width=4):
        value = int.from_bytes(self.body[self.at:self.at + width], "little", signed=width == 4)
        self.skip(width)
        return value

    def count(self, maximum):
        size = self.integer()
        require(0 <= size <= maximum, "属性数量异常")
        return size

    def string(self):
        if self.body[self.at:self.at + 4] == bytes(4):
            self.skip(4)
            return ""
        value, self.at = inventory._string(self.body, self.at)
        return value

    def text(self):
        self.skip(4)
        kind = self.integer(1)
        if kind == 0:
            for _ in range(3):
                self.string()
        elif kind == 255:
            if self.count(1):
                self.string()
        else:
            raise ValueError("无法跳过本地化字段")

    def name(self):
        index, suffix = self.integer(), self.integer()
        require(index >= 0 and suffix == 0, "未知的局部名称格式")
        return index

    def options(self):
        targets, extra = [], False
        for _ in range(self.count(8)):
            prefix = self.integer(2)
            require(prefix in (0x780, 0x700), "选项属性布局未知")
            mask = self.integer(1) if prefix == 0x780 else 0
            require(mask in (0, 4, 6), "选项字段掩码未知")
            self.text()
            if not mask & 2:
                require(self.integer(1) == 1, "选项目标标记异常")
            if not mask & 4:
                require(self.integer(1) == 1, "选项附加标记异常")
                extra = True
            targets.append(not mask & 2)
        return targets, extra

    def abilities(self):
        require(self.integer() == 0, "天生能力表结构未知")
        values = {}
        for _ in range(self.count(32)):
            key = self.string()
            require(key not in values and self.integer(2) == 0x300, "能力声明不完整")
            values[key] = [self.integer() for _ in range(self.count(32))]
        return values

    def properties(self, slots):
        values = {}
        for slot in slots:
            if slot < 3:
                continue
            if slot in KEYWORDS or slot in (20, 21, 22, 26, 27, 28, 33):
                require(self.integer(1) == 1, f"布尔属性 {slot} 值异常")
                values[slot] = True
            elif slot in (3, 8, 19, 24, 25, 29, 57):
                values[slot] = self.integer(1)
            elif slot in (4, 6, 7, 9, 11, 14, 18, 42, 55):
                values[slot] = self.integer()
                require(0 < values[slot] <= 999, f"数值属性 {slot} 超出范围")
            elif slot in (12, 13, 23, 108, 109):
                self.text()
            elif slot == 30:
                values[slot] = self.options()
            elif slot in (31, 32, 37):
                if slot == 32:
                    require(self.integer() == 0, "未知的名称集合布局")
                values[slot] = [self.name() for _ in range(self.count(128))]
            elif slot == 51:
                from .relationships import local_names
                value = self.string()
                require(value, "附加引用为空")
                values[slot] = local_names(value)
            elif slot == 53:
                values[slot] = self.abilities()
            elif slot in (119, 120):
                values[slot] = self.name()
            elif slot in (35, 36, 92, 93, 94, 95, 96, 97, 101, 110, 111, 112, 117, 133):
                self.skip(4)
            elif slot in (98, 103, 113, 114, 115):
                self.skip(20)
            elif slot == 104:
                self.skip(16)
            elif slot in (100, 118) or 123 <= slot <= 132:
                self.skip(1)
            elif slot in (85, 102, 105, 106, 107, 122):
                self.string()
            else:
                raise ValueError(f"未知属性 {slot}")
        return values


def _boundary(reader, slots, header_gap):
    body = reader.body
    require(reader.integer() == 0, "默认属性缺少尾标记")
    has_local = reader.at < len(body) - 4
    if has_local:
        require(body[reader.at:reader.at + 4] == b"\x00\x01\x00\x00"
                and next(regions(body), None) is not None, "静态属性之后的函数段未知")
    else:
        require(reader.at == len(body) - 4 and next(regions(body), None) is None,
                "函数区和条目尾部不一致")
        require(slots[0] in (0, 1) and header_gap == (12 if slots[0] == 0 else 0),
                "无本地函数记录的前置属性未识别")
    return has_local


def parse_record(item, body):
    """Read one verified body. Labels remain inferred, even for a matching reference."""
    from .revision import proof
    require(item.get("status") == "matched" and (item.get("steam_build") == BUILD or proof(item)),
            "未核实的卡牌或版本")
    require(len(body) == item.get("size") and hashlib.sha256(body).hexdigest() == item.get("sha256")
            and body.endswith(inventory.TAG), "卡牌内容摘要不符")
    if item.get("record_source") == "registry":
        from . import asset_registry as registry
        name = item["id"]
        require(item.get("identity_kind") == "guid" and item.get("parent_verified")
                and item.get("base_fields_status") in ("read", "partial"), "补充记录的属性布局未核实")
        titles = [pos for key, pos in registry._titles(body)
                  if key[1] and registry.relocation._fingerprint((name, key)) == item["title_digest"]]
        require(len(titles) == 1, "注册表标题对应关系不唯一")
        title_at = titles[0]
        positions = [m.start() for m in registry.TITLE.finditer(body, body.index(inventory.MARKER)
                                                               + len(inventory.MARKER)) if m.end() == title_at]
        require(len(positions) == 1, "标题属性入口不唯一")
        first = positions[0] + 5
    else:
        name, title_at = inventory._identity(body)
        require(name == item["id"], "卡牌编号不同")
        first = inventory.KEY.search(body).start() - 4
    declared = inventory._fields(body, title_at)
    require(all(item.get(k) == v for k, v in declared.items()), "库存字段与卡牌声明不符")
    raw, start = _header(body)
    slots = _normalize(raw, item)
    gap = first - start - 13  # FName, text flags, history discriminator
    require(gap >= 0 and body[first - 5:first] == bytes(5), "标题字段前缀未知")
    _, at = inventory._string(body, title_at)
    reader = _Fields(body, at)
    values = reader.properties(slots)
    has_local = _boundary(reader, slots, gap)
    stats = dict(kind=inventory.KINDS[values[3]], faction=inventory.FACTIONS[values[8]],
                 rarity=RARITIES[values[19]], card_set=SETS[values[24]], cost=values.get(9, 0),
                 attack=values.get(4, 0), defense=values.get(6, 0), range=values.get(7, 0),
                 operation_cost=values.get(14, 0))
    require(all(k not in declared or declared[k] is None or declared[k] == v for k, v in stats.items()),
            "属性槽与库存数值不符")
    require(values.get(29, 0) in (0, 9, 13), "效果枚举未识别")
    require(0 <= values.get(42, 0) <= 3 and 0 <= values.get(55, 0) <= 3, "重甲或情报数值未核实")
    targets, extra = values.get(30, ([], False))
    custom = {str(slot): values[slot] for slot in (119, 120) if slot in values}
    triggers, suppression = values.get(31, []), values.get(37, [])
    issues = {
        "local_function": has_local, "not_unit": "attack" not in declared,
        "variant_parent": name.endswith("_vet"), "extra_names": 0 in slots,
        "custom_name": bool(custom), "trigger_names": bool(triggers or suppression),
        "event_keyword": 38 in slots or 39 in slots, "related_cards": 51 in slots,
        "special_ability": 53 in slots, "effect_type": 29 in slots,
        "choice": 30 in slots, "extra_choice_flag": extra,
        "additional_parameters": bool(set(slots) & {11, 18, 20, 21, 22, 23, 28, 33, 55, 57, 85}),
    }
    return dict(id=name, steam_build=item["steam_build"], sha256=item["sha256"], has_local_functions=has_local,
                stats=stats, keywords=sorted(label for i, label in KEYWORDS.items() if i in values),
                heavy_armor=values.get(42, 0), has_deployment=38 in values, has_destruction=39 in values,
                trigger_count=len(triggers), suppression_trigger_count=len(suppression),
                trigger_indices=triggers, suppression_trigger_indices=suppression,
                custom_name_indices=custom, innate_abilities=values.get(53, {}),
                **(dict(exile_code=values[57], exile_faction=inventory.FACTIONS.get(values[57]))
                   if 57 in values else {}),
                target_tax=values.get(11, 0), cipher=values.get(55, 0), effect_type=values.get(29, 0),
                select_target=20 in values, wait_for_hand_target=22 in values, choice_targets=targets,
                unknowns=[key for key, reason in issues.items() if reason],
                numeric_slots=slots, related_ids=values.get(51, []), static_end=reader.at, inheritance_verified=False,
                eligible_for_probe=False, status="inferred", reference_match=False,
                base_match=False, keyword_match=False, execution_verified=False)


def load_reference(home=alignment.HOME):
    """Read only the old catalog and keyword table, without inheriting variant rows."""
    root = Path(home)
    source = (root / "BotData/cards.live.json").read_bytes()
    table = (root / "KLink.Bot/Cards/CardInnateTable.cs").read_bytes()
    hashes = {"live": hashlib.sha256(source).hexdigest(), "keywords": hashlib.sha256(table).hexdigest()}
    live = json.loads(source.decode("utf-8-sig"))
    text = table.decode("utf-8-sig")
    pattern = r'\["(card_\w+)"\]\s*=\s*\(\[([^\]]*)\],\s*(\d+)\)'
    innate = {}
    for name, words, level in re.findall(pattern, text):
        labels = re.findall(r'"([A-Za-z]+)"', words)
        require(name not in innate and len(labels) == len(set(labels)), "旧关键词表不唯一")
        innate[name] = (sorted(labels), int(level))
    require(innate and len(innate) == text.count('["card_'), "旧关键词表结构变化")
    return dict(live=live, innate=innate, hashes=hashes,
                pinned=hashes["live"] == LIVE_HASH and hashes["keywords"] == TABLE_HASH)


def _legacy_fields(row, old, words, armor):
    stats = row["stats"]
    kind = "gotcha" if stats["kind"] == "countermeasure" else stats["kind"]
    base = {
        "kind": (kind, old["type"]), "faction": (stats["faction"], old["faction"]),
        "cost": (stats["cost"], old["kredits"]), "operation_cost": (stats["operation_cost"], old["operationcost"]),
        "attack": (stats["attack"], old["attack"]), "defense": (stats["defense"], old["defense"]),
        "range": (stats["range"], old["range"]), "rarity": (stats["rarity"], old["rarity"]),
        "card_set": (stats["card_set"], old["cardSet"]),
    }
    keywords = {
        "keywords": (row["keywords"], words), "guard": ("Guard" in row["keywords"], old["hasGuard"]),
        "heavy_armor": (row["heavy_armor"], old["heavyArmor"]), "table_armor": (row["heavy_armor"], armor),
    }
    effect = "UASSETAPI_INVALID_ENUM_IDX_" + str(row["effect_type"]) if row["effect_type"] else "NotAvailable"
    other = {
        "effect_type": (effect, old["effectType"]), "cipher": (row["cipher"], old["cipher"]),
        "target_tax": (row["target_tax"], old["targetTax"]),
        "select_target": (row["select_target"], old.get("selectTargetOnPlayedFromHand", False)),
        "wait_for_hand_target": (row["wait_for_hand_target"], old["waitForHandTarget"]),
        "innate_abilities": (row["innate_abilities"], old["innateAbilities"]),
        "choice_count": (len(row["choice_targets"]), old.get("chooseOneOptionCount", 0)),
        "choice_targets": (row["choice_targets"], old.get("chooseOneSelectTargets", [])),
        "trigger_count": (row["trigger_count"], len(old["usedTriggers"])),
        "suppression_trigger_count": (row["suppression_trigger_count"], len(old["suppressionExceptionTriggers"])),
        "custom1_present": ("119" in row["custom_name_indices"], bool(old.get("customName1"))),
        "custom2_present": ("120" in row["custom_name_indices"], bool(old.get("customName2"))),
    }
    matches = {key: type(current) is type(previous) and current == previous
               for key, (current, previous) in {**base, **keywords, **other}.items()}
    return matches, all(matches[k] for k in base), all(matches[k] for k in keywords)


def compare_record(item, body, reference):
    """Compare local declarations with the same exact old ID. Never synthesize a match."""
    row = parse_record(item, body)
    name = row["id"]
    old = reference["live"].get(name)
    row.update(compared_fields={}, differing_fields=[], keyword_table_entry=name in reference["innate"],
               reference_pinned=reference["pinned"])
    if old is None:
        row["status"] = "no_reference"
        row["unknowns"].append("no_reference")
        return row
    require(old.get("name") == name, "旧库卡牌标识不一致")
    words, armor = reference["innate"].get(name, ([], 0))
    matches, base, keyword = _legacy_fields(row, old, words, armor)
    row.update(base_match=base, keyword_match=keyword, reference_match=all(matches.values()),
               compared_fields=matches, differing_fields=[k for k, v in matches.items() if not v])
    row["status"] = "matched" if row["reference_match"] else "different"
    if not row["reference_match"]:
        row["unknowns"].append("reference_differs")
    if not reference["pinned"]:
        row["unknowns"].append("reference_changed")
    row["eligible_for_probe"] = not row["unknowns"]
    return row


def _summarize(rows):
    counts = Counter()
    matched = Counter()
    for row in rows:
        for field, ok in row.get("compared_fields", {}).items():
            counts[field] += 1
            matched[field] += int(ok)
    return dict(records=len(rows), official=sum(row["official"] for row in rows),
                status=dict(Counter(row["status"] for row in rows)),
                matched_fields={k: dict(matches=matched[k], compared=n) for k, n in counts.items()},
                unknowns=dict(Counter(reason for row in rows for reason in row.get("unknowns", ()))),
                keyword_cards=sum(bool(row.get("keywords") or row.get("heavy_armor")) for row in rows),
                trigger_cards=sum(bool(row.get("trigger_count")) for row in rows),
                deployment_cards=sum(bool(row.get("has_deployment")) for row in rows),
                destruction_cards=sum(bool(row.get("has_destruction")) for row in rows),
                eligible_for_probe=sum(row["eligible_for_probe"] for row in rows),
                eligible_official=sum(row["eligible_for_probe"] and row["official"] for row in rows))


def _check_official(cards, path):
    """Compare machine-readable tags only. No title or card text is interpreted."""
    source = Path(path).read_bytes()
    nodes = json.loads(source.decode("utf-8-sig"))
    tags = {}
    for node in nodes.values():
        obj = node["json"]
        key = obj["real_name"]
        require(key not in tags, "官网参考中存在重复卡牌")
        tags[key] = set(obj.get("attributes") or [])
    require(set(tags) == {k for k, row in cards.items() if row["official"]}, "官网参考与本版本清单不匹配")
    fields = {label: label.lower() for label in sorted(OFFICIAL_KEYWORDS)}
    fields.update(HeavyArmor="heavyArmor", Cipher="intel")
    counts = {}
    for label, tag in fields.items():
        if label in ("HeavyArmor", "Cipher"):
            field = "heavy_armor" if label == "HeavyArmor" else "cipher"
            current = {k: cards[k][field] for k in tags if cards[k][field]}
            previous = {k: int(v[len(tag):]) for k in tags for v in tags[k] if v.startswith(tag)}
        else:
            current = {k: True for k in tags if label in cards[k]["keywords"]}
            previous = {k: True for k in tags if tag in tags[k]}
        diff = sorted(k for k in set(current) | set(previous) if current.get(k) != previous.get(k))
        counts[label] = dict(local=len(current), reference=len(previous), differing=diff)
        for key in diff:
            cards[key]["unknowns"].append("official_differs")
            cards[key]["eligible_for_probe"] = False
    veterans = {k for k in tags if any(t.startswith("VeteranOf:") for t in tags[k])}
    bond = {k for k in tags if "bond" in tags[k]}
    for key in bond | veterans:
        # These optional external hints cannot prove inheritance or resolve
        # an opaque property index. They can only prevent an offline promotion.
        if cards[key]["eligible_for_probe"]:
            cards[key]["unknowns"].append("external_attribute")
            cards[key]["eligible_for_probe"] = False
    return dict(sha256=hashlib.sha256(source).hexdigest(), records=len(tags), fields=counts,
                veteran_static=sum(not cards[k]["has_local_functions"] for k in veterans),
                bond_static=sum(not cards[k]["has_local_functions"] for k in bond))


def inspect_static(manifest=inventory.STEAM, home=alignment.HOME, *, official=None):
    """Return an ID-indexed audit; no live play, package or game data writes."""
    require(inventory._build(Path(manifest)) == BUILD, "该构建尚未验证属性布局")
    reference = load_reference(home)
    data = inventory.scan(manifest)
    require(data["source"]["steam_build"] == BUILD, "读取时客户端版本发生变化")
    cards = {}
    for item in data["cards"]:
        if item["status"] != "matched":
            continue
        try:
            row = compare_record(item, inventory.read_record(item, manifest), reference)
        except (KeyError, IndexError, TypeError, ValueError, struct.error) as exc:
            row = dict(id=item["id"], steam_build=BUILD, sha256=item["sha256"], status="unreadable",
                       unknowns=["unreadable"], issue=str(exc), has_local_functions=None,
                       base_match=False, keyword_match=False, reference_match=False,
                       eligible_for_probe=False, execution_verified=False)
        row["official"] = bool(item.get("official_id"))
        cards[row["id"]] = row
    require(inventory._build(Path(manifest)) == BUILD, "读取时客户端版本发生变化")
    checked = None
    if official is not None:
        require(all(row["status"] != "unreadable" for row in cards.values() if row["official"]),
                "官方清单中有未读取的卡，跳过整体标签核验")
        checked = _check_official(cards, official)
    static = [row for row in cards.values() if row["has_local_functions"] is False]
    return dict(source=dict(steam_build=BUILD, reference=reference["hashes"], pinned=reference["pinned"]),
                summary=_summarize(list(cards.values())), no_local_functions=_summarize(static),
                official_tags=checked, cards=cards, execution_verified=False)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="复核本机 KARDS 静态字段")
    parser.add_argument("--official", type=Path, help="可选的官网结构快照 official.json")
    parser.add_argument("--manifest", type=Path, default=inventory.STEAM)
    parser.add_argument("--home", type=Path, default=alignment.HOME)
    result = inspect_static(**vars(parser.parse_args()))
    result.pop("cards")
    print(json.dumps(result, ensure_ascii=False, indent=2))
