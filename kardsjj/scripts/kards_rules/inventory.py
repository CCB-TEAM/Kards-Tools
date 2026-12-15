"""Offline, read-only inventory of named plaintext card exports in a Steam installation."""
from collections import Counter, defaultdict
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import struct
import tempfile

from .catalog import CATALOG_DIR, load_snapshot, reconcile


STEAM = Path(os.environ.get("KARDS_STEAM_MANIFEST", "steamapps/appmanifest_544810.acf"))
PREFIX = "kards/Content/Blueprints/Cards/"
HEADER = struct.Struct("<QQQI20sBI")
TAG = b"\xc1\x83\x2a\x9e"
MAX_RECORD = 2 * 1024 * 1024
MARKER = b"BPTYPE_Normal\0"
# Only ordinary, uncompressed, unencrypted entries. Full header and digest
# checks follow this inexpensive search over a small window before each marker.
PLAIN = re.compile(rb"\0{8}(.{3})\0{5}\1\0{9}.{20}\0{5}", re.S)
KEY = re.compile(rb"(card_[a-zA-Z]+)\0.{4}(card_[a-zA-Z0-9_]+)[_-](title|text)\0", re.S)
EXTRA_TEXT = re.compile(rb"card_[a-z]+\0.{4}[a-zA-Z0-9_-]+[_-](text|history)\0", re.S)
KINDS = {1: "location", 2: "order", 3: "tank", 4: "fighter", 5: "bomber",
         6: "infantry", 7: "artillery", 11: "countermeasure"}
FACTIONS = {1: "Germany", 2: "Britain", 3: "Japan", 4: "Soviet", 5: "USA", 6: "France",
            7: "Italy", 8: "Poland", 9: "Finland", 10: "Anzac", 12: "Neutral"}
CACHE_TYPE = "kardsjj-plaintext-offsets-v1"


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _build(manifest):
    values = dict(re.findall(r'"([^"]+)"\s+"([^"]*)"', manifest.read_text("utf-8-sig")))
    if values.get("appid") != "544810" or values.get("installdir") != "KARDS":
        raise ValueError("清单与 Steam KARDS 不匹配")
    build = values.get("buildid", "")
    if not re.fullmatch(r"[1-9][0-9]*", build) or values.get("TargetBuildID") != build \
            or values.get("StateFlags") != "4":
        raise ValueError("Steam 版本不明或安装更新尚未完成")
    return build


def _paths(manifest):
    manifest = Path(manifest)
    game = manifest.parent / "common/KARDS"
    return manifest, game / "Manifest_UFSFiles_Win64.txt", game / "kards/Content/Paks/kards-Windows.pak"


def _entry(source, offset, size):
    if offset < HEADER.size or not 0 < size <= MAX_RECORD:
        raise ValueError("记录范围无效")
    source.seek(offset - HEADER.size)
    header = source.read(HEADER.size)
    if len(header) != HEADER.size:
        raise ValueError("记录头不完整")
    zero, stored, raw, method, digest, flags, block = HEADER.unpack(header)
    if zero or method or flags or block or stored != raw or size != stored:
        raise ValueError("记录不是可直接读取的明文条目")
    body = source.read(size)
    if len(body) != size or not body.endswith(TAG) or hashlib.sha1(body).digest() != digest:
        raise ValueError("记录摘要或尾标记不一致")
    return body


def _string(data, pos):
    count, = struct.unpack_from("<i", data, pos)
    width = 2 if count < 0 else 1
    begin = pos + 4
    end = begin + abs(count) * width
    if not count or end > len(data) or data[end - width:end] != bytes(width):
        raise ValueError("字符串长度或结束标记不符")
    return data[begin:end - width].decode("utf-16-le" if width == 2 else "utf-8"), end


def _identity(body):
    fields = list(KEY.finditer(body))
    titles = {m[2] for m in fields if m[3] == b"title"}
    if len(titles) != 1 or fields[0][2] not in titles or MARKER not in body[:fields[0].start()]:
        raise ValueError("标题编号不唯一或记录结构不符")
    first = fields[0]
    for index in (1, 2):
        pos = first.start(index)
        value, end = _string(body, pos - 4)
        expected_end = first.end() if index == 2 else first.end(1) + 1
        if not value or end != expected_end:
            raise ValueError("本地化键长度不符")
    return first[2].decode(), first.end()


def _operation_cost(body, nation_at, cost):
    # Text fields are skipped by length, never by wording. A history key may
    # refer to a related unit. Without either field the numeric tail follows
    # the base cost, whose default zero is omitted from the serialization.
    at = nation_at + 1 + (4 if cost else 0)
    for field in EXTRA_TEXT.finditer(body, at):
        _, at = _string(body, field.end())
        if field[1] == b"history":
            break
    value, = struct.unpack_from("<I", body, at)
    if 0 < value <= 99 and 1 <= body[at + 4] <= 4:
        return value
    # If operation cost was omitted, the two following one-byte properties
    # (rarity and edition marker) must occupy its place. Never default an
    # unknown layout to a free operation.
    if 1 <= body[at] <= 4 and 1 <= body[at + 1] <= 99:
        return 0
    return None


def _fields(body, pos):
    title, at = _string(body, pos)
    kind = body[at]
    values = {}
    if kind in (2, 11):
        nation_at = at + 1
    elif kind == 1:
        nation_at = at + 5
        values["defense"], = struct.unpack_from("<i", body, at + 1)
    elif kind in (3, 4, 5, 6, 7):
        # Zero attack is omitted by the serializer. The normal range int
        # overlaps the short layout's nation byte, so test both layouts.
        layouts = [at + n for n in (9, 13) if body[at + n] in FACTIONS
                   and 0 <= struct.unpack_from("<i", body, at + n + 1)[0] <= 99]
        if len(layouts) != 1:
            raise ValueError("单位属性布局有歧义")
        nation_at = layouts[0]
        if nation_at == at + 9:
            attack = 0
            defense, = struct.unpack_from("<i", body, at + 1)
        else:
            attack, defense = struct.unpack_from("<ii", body, at + 1)
        if not (0 <= attack <= 999 and 0 <= defense <= 999):
            raise ValueError("攻防字段超出支持范围")
        unit_range, = struct.unpack_from("<i", body, nation_at - 4)
        values.update(attack=attack, defense=defense, range=unit_range)
    else:
        raise ValueError("未识别的卡牌类别")
    nation, cost = struct.unpack_from("<Bi", body, nation_at)
    if nation not in FACTIONS or not 0 <= cost <= 99 or not title:
        raise ValueError("卡牌费用、阵营或标题不完整")
    if "attack" in values:
        values["operation_cost"] = _operation_cost(body, nation_at, cost)
    return dict(values, title=title, cost=cost, kind=KINDS[kind], faction=FACTIONS[nation])


def _discover(data):
    seen = set()
    marker = data.find(MARKER)
    while marker != -1:
        for header in PLAIN.finditer(data, max(0, marker - 8192), marker):
            offset, size = header.end(), int.from_bytes(header[1], "little")
            if offset in seen or not marker < offset + size <= len(data) or size > MAX_RECORD:
                continue
            if not data[offset + size - 4:offset + size] == TAG:
                continue
            body = data[offset:offset + size]
            try:
                name, _ = _identity(body)
            except (ValueError, struct.error):
                continue
            seen.add(offset)
            yield [name, offset, size, _hash(body)]
        marker = data.find(MARKER, marker + len(MARKER))


def _cache_hash(rows):
    return _hash(json.dumps(rows, separators=(",", ":")).encode())


def _cached(path, key):
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_bytes())
        if data["format"] != CACHE_TYPE or data["key"] != key:
            return None
        rows = data["offsets"]
        if not isinstance(rows, list) or not rows or data["digest"] != _cache_hash(rows):
            return None
        if not all(isinstance(row, list) and len(row) == 4 and isinstance(row[0], str)
                   and isinstance(row[1], int) and 0 <= row[1] < key["pak_size"]
                   and isinstance(row[2], int) and isinstance(row[3], str) for row in rows):
            return None
        return rows
    except (KeyError, ValueError, TypeError):
        return None


def _save(path, key, rows):
    if path.exists():
        try:
            old = json.loads(path.read_bytes())
        except ValueError:
            return  # Never overwrite an unrelated or malformed file.
        if not isinstance(old, dict) or old.get("format") != CACHE_TYPE:
            return
    path.parent.mkdir(parents=True, exist_ok=True)
    obj = dict(format=CACHE_TYPE, key=key, digest=_cache_hash(rows), offsets=rows)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        temp = Path(directory) / "offsets.json"
        temp.write_text(json.dumps(obj, separators=(",", ":")), encoding="utf-8")
        os.replace(temp, path)


def _load_record(source, ref, build):
    name, offset, size, digest = ref
    body = _entry(source, offset, size)
    real_name, position = _identity(body)
    if real_name != name or _hash(body) != digest:
        raise ValueError("记录指纹或卡牌编号不同")
    return dict(id=name, steam_build=build, offset=offset, size=size, sha256=digest,
                status="matched", **_fields(body, position))


def read_record(item, manifest=STEAM):
    """Recheck identity and both digests; never expose an ambiguous or stale record."""
    acf, _, pak = _paths(manifest)
    if item.get("status") != "matched" or item.get("steam_build") != _build(acf):
        raise ValueError("卡牌未匹配或构建号已变化")
    with pak.open("rb") as source:
        body = _entry(source, item["offset"], item["size"])
    name, position = _identity(body)
    if _hash(body) != item["sha256"] or name != item["id"]:
        raise ValueError("卡牌身份或内容指纹变化")
    if any(item[k] != value for k, value in _fields(body, position).items() if k in item):
        raise ValueError("候选卡牌属性与客户端不一致")
    return body


def scan(manifest=STEAM, *, cache=None, refresh=False, catalog=None):
    """One scan of all named normal exports. Cache only positions, never asset bodies."""
    acf, listing, pak = _paths(manifest)
    build = _build(acf)
    raw = listing.read_bytes()
    files = [line.split("\t", 1)[0].replace("\\", "/") for line in raw.decode("utf-8-sig").splitlines()]
    assets = [s for s in files if s.startswith(PREFIX) and s.endswith(".uasset")
              and s.rsplit("/", 1)[-1].startswith("card_")]
    if not assets:
        raise ValueError("Steam 版本清单没有卡牌条目")
    before = pak.stat()
    source = dict(steam_build=build, manifest_sha256=_hash(raw), pak=pak.name, pak_size=before.st_size)
    key = dict(source, mtime_ns=before.st_mtime_ns)
    refs = None
    if cache and Path(cache).resolve().is_relative_to(listing.parent.resolve()):
        raise ValueError("缓存不得写入游戏目录")
    if not refresh:
        if cache:
            refs = _cached(Path(cache), key)
        if not refs:
            refs = _cached(CATALOG_DIR / f"{build}.offsets.json", key)
    found = defaultdict(list)
    issues = []
    with pak.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if not refs:
            refs = list(_discover(data))
        for ref in refs:
            try:
                found[ref[0]].append(_load_record(data, ref, build))
            except (ValueError, struct.error, IndexError) as exc:
                found[ref[0]].append(dict(status="conflict", reason=str(exc)))
                issues.append(ref[0])
    after = pak.stat()
    if ((before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)
            or listing.read_bytes() != raw or _build(acf) != build):
        raise ValueError("读取期间客户端有变更，本轮停止")
    if not refs:
        raise ValueError("没有识别到可用的明文候选记录")
    stems = Counter(Path(s).stem for s in assets)
    paths = Counter(files)
    cards = []
    for asset in sorted(assets):
        name = Path(asset).stem
        row = dict(id=name, asset=asset, status="missing", offset=None, size=None,
                   sha256=None, cost=None, kind=None, title=None, category="client_only")
        candidates = found.get(name, [])
        exp_count = paths[asset[:-7] + ".uexp"]
        if stems[name] != 1 or len(candidates) > 1 or exp_count > 1:
            row.update(status="conflict", reason="duplicate_identity")
        elif not exp_count:
            row["reason"] = "no_export_in_manifest"
        elif not candidates:
            row["reason"] = "no_named_plaintext_record"
        else:
            row.update(candidates[0])
        cards.append(row)
    catalog_result = reconcile(load_snapshot(build, catalog), cards)
    totals = Counter(row["status"] for row in cards)
    summary = dict(total=len(cards), matched=totals["matched"], missing=totals["missing"],
                   conflict=totals["conflict"], extracted=sum(row["sha256"] is not None for row in cards),
                   verified_candidates=len(refs) - len(issues))
    if not summary["extracted"]:
        raise ValueError("没有与清单匹配且可校验的明文记录")
    if cache and not issues:
        _save(Path(cache), key, refs)
    return dict(source=source, cards=cards, summary=summary, catalog=catalog_result)
