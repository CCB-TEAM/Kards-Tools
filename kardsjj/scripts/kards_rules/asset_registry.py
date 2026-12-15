"""Independent read-only identity and inheritance evidence from AssetRegistry.bin.

The normal v21 archive is separate from the encrypted package name tables.
Match a registered package, generated class and primary ID before consulting its
structured localization key. Never infer an identity from entry order or prose.
"""
from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import struct

from . import inventory, relocation
from .bytecode import regions, require


MAGIC = bytes.fromhex("e79e7f713a49b0e93291b3880781381b")
ROOT = "/Game/Blueprints/Cards/"
MAX_ARCHIVE = 32 * 1024 * 1024
TITLE = re.compile(rb"[\0\x08]\0{4}(?:(?P<length>[\x01-\x40])\0{3}(?P<ns>card_[A-Za-z]+)\0|\x01?\0{4})"
                   rb"(?P<size>[\x01-\x7f])\0{3}(?P<key>[0-9A-F]{32}|card_[A-Za-z0-9_-]+[_-](?:title|text))\0")
INVARIANT = re.compile(rb"\x02\0\0\0\xff\x01\0\0\0")
PARENT_FIELDS = ("parent_verified", "native_parent_class", "is_data_only", "identity_kind", "title_digest")


class _Archive:
    """Bounded little-endian reader for the observed cooked registry layout."""
    def __init__(self, data):
        self.data = data
        self.at = 0

    def take(self, n):
        require(0 <= n <= len(self.data) - self.at, "注册表字段越界")
        self.at += n
        return self.data[self.at - n:self.at]

    def number(self):
        return int.from_bytes(self.take(4), "little")

    def count(self, limit=1_000_000):
        value = self.number()
        require(value <= limit, "注册表数量超出范围")
        return value

    def indices(self, n):
        return struct.unpack(f"<{n}I", self.take(4 * n))

    def name(self):
        token = self.number()
        name = self.names[token & 0x7FFFFFFF]
        if token >> 31:
            serial = self.number()
            require(serial > 0, "带数字后缀的名称无效")
            return name + "_" + str(serial - 1)
        return name

    def header(self):
        require(self.take(16) == MAGIC and self.indices(2) == (21, 1), "非已核实的 v21 注册表")
        count = self.count()
        size = self.number()
        self.take(8 + count * 8)  # format hash, then one hash per name
        lengths = struct.unpack(f">{count}H", self.take(count * 2))
        begin = self.at
        self.names = []
        for header in lengths:
            wide = bool(header & 0x8000)
            raw = self.take((header & 0x7FFF) * (2 if wide else 1))
            self.names.append(raw.decode("utf-16-le" if wide else "utf-8"))
        require(self.at == begin + size, "注册表名称总长度不符")
        require(self.number() == 0x12345679, "标签表头变化")
        counts = self.indices(11)
        require(not counts[10] and max(counts) <= len(self.data), "出现未支持的带编号标签表")
        text_size = self.number()
        begin = self.at
        texts = [self.take(self.count(MAX_ARCHIVE)).decode("utf-8") for _ in range(counts[4])]
        require(self.at == begin + text_size, "本地化块长度不符")
        plain = [self.names[i] for i in self.indices(counts[0])]
        numbered = [self.name() for _ in range(counts[1])]
        paths = [tuple(self.names[i] for i in self.indices(4)) for _ in range(counts[2])]
        numbered_paths = [tuple(self.name() for _ in range(4)) for _ in range(counts[3])]
        self.tables = {2: plain, 3: numbered, 4: paths, 5: numbered_paths, 6: texts}
        self.offsets = self.indices(counts[5])
        self.take(4 * counts[6])
        self.ansi = self.take(counts[7])
        self.take(2 * counts[8])
        self.pairs = self.take(8 * counts[9])
        require(self.number() == 0x87654321, "标签表尾变化")

    def value(self, encoded):
        category, index = encoded & 7, encoded >> 3
        if category == 0:
            start = self.offsets[index]
            return self.ansi[start:self.ansi.index(0, start)].decode("utf-8")
        require(category in self.tables, "需要的注册字段类型未知")
        return self.tables[category][index]

    def bundles(self):
        for _ in range(self.count(4096)):
            self.name()
            for _ in range(self.count()):
                self.name()
                self.name()
                length, = struct.unpack("<i", self.take(4))
                self.take(length if length >= 0 else -2 * length)
        self.take(self.count(1024) * 4 + 4)  # chunk IDs and package flags

    def records(self):
        self.header()
        total = self.count()
        records = {}
        for _ in range(total):
            folder, module, category, package, asset = [self.name() for _ in range(5)]
            first, info = self.indices(2)
            self.bundles()
            if not package.startswith(ROOT) or category not in ("Blueprint", "BlueprintGeneratedClass"):
                continue
            name = package.rsplit("/", 1)[-1]
            if not (name.startswith("card_") or name == "BP_CardFunctions"):
                continue
            expected = name if category == "Blueprint" else name + "_C"
            require(folder + "/" + name == package and asset == expected and module == "/Script/Engine",
                    "注册表包路径、资产名或类型不一致")
            count = info & 0xFFFF
            require(info >> 31 and (first + count) * 8 <= len(self.pairs), "资产标签范围异常")
            tags = {}
            for k, v in struct.iter_unpack("<II", self.pairs[8 * first:8 * (first + count)]):
                field = self.names[k]
                require(field not in tags, "注册属性重复")
                tags[field] = v
            require(asset not in records, "同名注册资产冲突")
            records[asset] = (package, category, tags)
        # This archive omits the dependency and package data sections. Never
        # infer a missing method link from the order of its 32-bit name tokens.
        length, = struct.unpack("<Q", self.take(8))
        self.take(length)
        require(self.number() == 0 and self.at == len(self.data), "尾部包信息布局尚未核实")
        return records, total


def _title(value):
    if value.startswith("NSLOCTEXT(") and value.endswith(")"):
        fields = json.loads("[" + value[10:-1].replace("\\'", "'") + "]")
        require(len(fields) == 3 and all(isinstance(v, str) for v in fields) and fields[1],
                "标题键结构异常")
        return tuple(fields)
    require(value.startswith("INVTEXT(") and value.endswith(")"), "标题本地化类别未知")
    text = json.loads(value[8:-1].replace("\\'", "'"))
    require(isinstance(text, str) and text, "独立标题无效")
    return "", None, text


def _class(path):
    require(isinstance(path, tuple) and len(path) == 4, "类路径不完整")
    return path[3] + "." + path[2]


def _blueprint(archive, records, name):
    package, category, raw = records[name]
    generated, other, info = records[name + "_C"]
    fields = lambda tags, key: archive.value(tags[key])
    expected = ("/Script/Engine", "BlueprintGeneratedClass", name + "_C", package)
    require(category == "Blueprint" and other == "BlueprintGeneratedClass"
            and generated == package and fields(raw, "GeneratedClass") == expected,
            "蓝图和生成类路径不一致")
    parent = fields(raw, "ParentClass")
    native = fields(raw, "NativeParentClass")
    require(parent == fields(info, "ParentClass") and native == fields(info, "NativeParentClass"),
            "两处父类声明不同")
    require(native.startswith("/Script/CoreUObject.Class'") and native.endswith("'"), "原生父类路径异常")
    native = native.split("'")[1]
    data_only = fields(raw, "IsDataOnly")
    require(data_only in ("True", "False"), "IsDataOnly 类型异常")
    row = dict(id=name, asset=package, class_name=category, generated_class=_class(expected),
               parent_class=_class(parent), native_parent_class=native, parent_verified=True,
               is_data_only=data_only == "True", native_direct_parent=_class(parent) == native)
    if name == "BP_CardFunctions":
        return row, None
    require(fields(raw, "name") == fields(raw, "BlueprintPath") == fields(info, "ModuleName") == name
            and fields(raw, "PrimaryAssetName") == fields(info, "PrimaryAssetName") == name
            and fields(raw, "PrimaryAssetType") == fields(info, "PrimaryAssetType") == "BaseCardObject",
            "卡牌名称、主资产编号或模块记录不一致")
    row.update(faction=fields(raw, "faction"), card_set=fields(raw, "cardSet"))
    return row, _title(fields(raw, "title"))


def _parse_registry(data, manifest_cards):
    archive = _Archive(data)
    records, total = archive.records()
    cards, keys = {}, {}
    for key, path in manifest_cards.items():
        row, title = _blueprint(archive, records, key)
        require(row["asset"] == path, "卡牌注册路径与安装清单不符")
        cards[key] = row
        keys[key] = title
    helper, _ = _blueprint(archive, records, "BP_CardFunctions")
    return cards, keys, dict(assets=total, names=len(archive.names), helper=helper)


def _source(manifest):
    acf, listing, pak = inventory._paths(manifest)
    raw = listing.read_bytes()
    names = Counter(line.split("\t", 1)[0].replace("\\", "/")
                    for line in raw.decode("utf-8-sig").splitlines())
    require(names["kards/AssetRegistry.bin"] == 1, "注册表不在安装清单中或存在重复")
    paths = {}
    for path, count in names.items():
        if path.startswith(inventory.PREFIX) and path.endswith(".uasset") and Path(path).name.startswith("card_"):
            key = Path(path).stem
            require(count == names[path[:-7] + ".uexp"] == 1 and key not in paths, "清单中卡牌不唯一")
            paths[key] = "/Game/" + path[len("kards/Content/"):-7]
    require(paths, "安装清单没有卡牌")
    stat = pak.stat()
    return pak, paths, dict(steam_build=inventory._build(acf), manifest_sha256=inventory._hash(raw),
                            pak_size=stat.st_size, mtime_ns=stat.st_mtime_ns)


def _locate(stream):
    """Follow public entry sizes. Encrypted payloads and the package index stay unread."""
    entries, candidates = [], []
    skipped = 0
    for offset, size, sha, flags in relocation._entries(stream, relocation._data_end(stream)):
        if flags:
            skipped += 1
            continue
        if 100 <= size <= MAX_ARCHIVE:
            stream.seek(offset)
            if stream.read(16) == MAGIC:
                candidates.append((offset, size, sha))
            elif size <= inventory.MAX_RECORD:
                entries.append((offset, size))
    require(len(candidates) == 1, "注册表候选不唯一")
    offset, size, digest = candidates[0]
    stream.seek(offset)
    data = stream.read(size)
    require(len(data) == size and hashlib.sha1(data).hexdigest() == digest, "注册表摘要不符")
    return data, entries, dict(offset=offset, size=size, sha256=inventory._hash(data), skipped_encrypted=skipped)


def _titles(body):
    """Yield each structured text identity and the start of its serialized title."""
    mark = body.index(inventory.MARKER) + len(inventory.MARKER)
    for match in TITLE.finditer(body, mark, mark + 1024):
        if match["length"] and match["length"][0] != len(match["ns"]) + 1:
            continue
        if match["size"][0] != len(match["key"]) + 1:
            continue
        try:
            text, _ = inventory._string(body, match.end())
        except (ValueError, struct.error):
            continue
        yield ((match["ns"] or b"").decode(), match["key"].decode(), text), match.end()
    for match in INVARIANT.finditer(body, mark, mark + 1024):
        try:
            text, _ = inventory._string(body, match.end())
        except (ValueError, struct.error):
            continue
        yield ("", None, text), match.end()


def _token(title):
    namespace, key, text = title
    # Invariant text has no authored key. A literal match is diagnostic only.
    return namespace, key, text if key is None else None


def _candidates(stream, entries, keys):
    wanted = {_token(title) for title in keys.values()}
    matched = defaultdict(list)
    invalid = 0
    for offset, size in entries:
        stream.seek(offset + size - 4)
        if stream.read(4) != inventory.TAG:
            continue
        stream.seek(offset)
        if inventory.MARKER not in stream.read(min(8192, size)):
            continue
        try:
            body = inventory._entry(stream, offset, size)
        except ValueError:
            invalid += 1
            continue
        hits = [(title, pos) for title, pos in _titles(body) if _token(title) in wanted]
        for title, pos in hits:
            _, at = inventory._string(body, pos)
            if at >= size - 4:
                continue
            row = dict(offset=offset, size=size, sha256=inventory._hash(body), kind_number=body[at],
                       has_local_functions=next(regions(body), None) is not None)
            matched[_token(title)].append((title, row, len(hits)))
    return matched, invalid


def _link(row, title, hits, unique):
    key = title[1]
    guid = bool(key and re.fullmatch("[0-9A-F]{32}", key))
    row.update(identity_kind="invariant" if key is None else "guid" if guid else "named",
               status="missing", has_local_functions=None, sha256=None, offset=None, size=None,
               candidate_count=len(hits), execution_verified=False)
    if not unique or len(hits) > 1 or (hits and hits[0][2] != 1):
        row.update(status="conflict", reason="non_unique_key_or_record")
        return
    if not hits:
        return
    seen, evidence, _ = hits[0]
    if key is None:
        row.update(status="invariant_only", reason="no_localization_key")
        return
    if title != seen:
        row.update(status="conflict", reason="localized_source_differs")
        return
    if not guid and re.sub(r"[_-](title|text)$", "", key) != row["id"]:
        row.update(status="conflict", reason="embedded_id_differs")
        return
    row.update(evidence, status="matched", title_digest=relocation._fingerprint((row["id"], title)))


def _summary(rows):
    named = [v for v in rows if v["identity_kind"] == "named"]
    no_local = [v for v in rows if v["has_local_functions"] is False]
    return dict(total=len(rows), status=dict(Counter(v["status"] for v in rows)),
                confirmed_by=dict(Counter(v["identity_kind"] for v in rows if v["status"] == "matched")),
                direct_parents=dict(Counter(v["parent_class"] for v in rows)),
                native_parents=dict(Counter(v["native_parent_class"] for v in rows)),
                data_only=sum(v["is_data_only"] for v in rows), no_local_functions=len(no_local),
                no_local_data_only=sum(v["is_data_only"] for v in no_local),
                named_no_local=sum(v["has_local_functions"] is False for v in named),
                named_no_local_data_only=sum(v["has_local_functions"] is False and v["is_data_only"] for v in named),
                named_no_local_nondata_ids=sorted(v["id"] for v in named
                                                  if v["has_local_functions"] is False and not v["is_data_only"]))


def inspect_registry(manifest=inventory.STEAM):
    """Independent ID and class evidence. No changes to the primary inventory."""
    pak, paths, source = _source(manifest)
    with pak.open("rb", buffering=0) as stream:
        data, entries, record = _locate(stream)
        try:
            cards, keys, metadata = _parse_registry(data, paths)
        except (KeyError, IndexError, TypeError, struct.error) as exc:
            raise ValueError("注册表字段缺失或引用越界") from exc
        hits, invalid = _candidates(stream, entries, keys)
    require(_source(manifest) == (pak, paths, source), "检查期间安装内容变化")
    key_counts = Counter(_token(value) for value in keys.values())
    for name, row in cards.items():
        row["steam_build"] = source["steam_build"]
        token = _token(keys[name])
        _link(row, keys[name], hits[token], key_counts[token] == 1)
    return dict(source=dict(source, **record), cards=cards, summary=_summary(list(cards.values())),
                registry=metadata, invalid_plaintext_candidates=invalid, bindings_reusable=False)


def read_record(row, manifest=inventory.STEAM):
    """Reopen one confirmed record and recheck both digests and its public title key."""
    acf, _, pak = inventory._paths(manifest)
    require(row["status"] == "matched" and row["steam_build"] == inventory._build(acf)
            and row["parent_verified"] and row["identity_kind"] in ("named", "guid"),
            "身份、父类或版本未确认")
    with pak.open("rb", buffering=0) as stream:
        require(row["offset"] + row["size"] <= relocation._data_end(stream), "卡牌范围越界")
        body = inventory._entry(stream, row["offset"], row["size"])
    require(inventory._hash(body) == row["sha256"] and inventory._build(acf) == row["steam_build"],
            "卡牌摘要或版本已变化")
    matches = [key for key, _ in _titles(body)
               if relocation._fingerprint((row["id"], key)) == row["title_digest"]]
    require(len(matches) == 1 and matches[0][1], "注册表键不唯一")
    if row["identity_kind"] == "named":
        require(re.sub(r"[_-](title|text)$", "", matches[0][1]) == row["id"], "编号与卡牌键不同")
    else:
        require(re.fullmatch("[0-9A-F]{32}", matches[0][1]), "定位键不是 GUID")
    package = row.get("registry_asset", row["asset"])
    if "registry_asset" in row:
        require(row["asset"] == _manifest_asset(package), "注册包名与清单路径不同")
    require(package.endswith("/" + row["id"]) and row["generated_class"] == package + "." + row["id"] + "_C",
            "注册卡号、包名或生成类不同")
    return body


def _manifest_asset(package):
    require(package.startswith(ROOT), "卡牌注册路径异常")
    return "kards/Content/" + package[len("/Game/"):] + ".uasset"


def _supplement(row, registered, manifest):
    """Only normal, independently keyed exports can fill an absent named record."""
    body = read_record(registered, manifest)
    title, pos = next((key, pos) for key, pos in _titles(body)
                      if relocation._fingerprint((registered["id"], key)) == registered["title_digest"])
    row.pop("reason", None)
    row.update(registered, asset=row["asset"], registry_asset=registered["asset"],
               title=title[2], record_source="registry", kind=inventory.KINDS.get(registered["kind_number"]))
    try:
        fields = inventory._fields(body, pos)
        require(fields["faction"] == row["faction"] and fields["title"] == row["title"],
                "字段与注册表不一致")
    except (ValueError, struct.error, IndexError):
        unknown = ["cost"]
        if row["kind"] is None:
            unknown.append("kind")
        elif row["kind"] == "location":
            unknown.append("defense")
        elif row["kind"] not in ("order", "countermeasure"):
            unknown.extend(("attack", "defense", "range", "operation_cost"))
        row.update(cost=None, base_fields_status="unknown_layout", uncertain_fields=unknown)
        return
    unknown = [key for key, value in fields.items() if value is None]
    row.update(fields, base_fields_status="partial" if unknown else "read", uncertain_fields=unknown)


def augment(inventory_result, manifest=inventory.STEAM):
    """Cross-check an inventory.scan result without changing its input or website totals.

    Read only the added rows (record_source == "registry") with this module's
    read_record. The original named records continue to use inventory.read_record.
    """
    require("inventory_summary" not in inventory_result, "不可重复补充同一份清单")
    evidence = inspect_registry(manifest)
    source, cards = evidence["source"], evidence["cards"]
    require(all(inventory_result["source"][k] == source[k]
                for k in ("steam_build", "manifest_sha256", "pak_size")), "注册表与清单来源不同")
    result = deepcopy(inventory_result)
    require(len(result["cards"]) == len(cards) and {v["id"] for v in result["cards"]} == cards.keys(),
            "注册表与清单卡号集合不同")
    counts, fields, unknown = Counter(), Counter(), Counter()
    for row in result["cards"]:
        item = cards[row["id"]]
        require(row["asset"] == _manifest_asset(item["asset"]), "清单卡号路径不同")
        if row["status"] == "conflict":
            continue
        if item["status"] == "conflict" or (row["status"] == "matched" and item["status"] == "matched"
                and any(row[k] != item[k] for k in ("offset", "size", "sha256", "steam_build"))):
            # Neither set of possibly swapped card fields is safe to expose.
            for key in ("attack", "defense", "range", "faction", "operation_cost", "steam_build"):
                row.pop(key, None)
            row.update(status="conflict", reason=item.get("reason", "registry_identity_differs"),
                       offset=None, size=None, sha256=None, title=None, kind=None, cost=None)
            counts["quarantined"] += 1
        elif row["status"] == "matched" and item["status"] == "matched":
            row.update({key: item[key] for key in PARENT_FIELDS})
        elif (row["status"] == "missing" and row.get("reason") == "no_named_plaintext_record"
              and item["status"] == "matched" and item["identity_kind"] == "guid"):
            _supplement(row, item, manifest)
            counts["added"] += 1
            counts["with_local_functions"] += int(row["has_local_functions"])
            fields[row["base_fields_status"]] += 1
            unknown.update(row["uncertain_fields"])
        elif row["status"] == "missing" and item["status"] == "invariant_only":
            row.update(reason=item["reason"])
    _, _, current = _source(manifest)
    require(all(source[k] == v for k, v in current.items()), "补充清单期间安装内容变化")
    totals = Counter(row["status"] for row in result["cards"])
    result["inventory_summary"] = result["summary"]
    result["summary"] = dict(result["summary"], matched=totals["matched"], missing=totals["missing"],
                             conflict=totals["conflict"], extracted=totals["matched"],
                             verified_candidates=result["summary"]["verified_candidates"] + counts["added"])
    result["registry"] = dict(source=source, summary=evidence["summary"], metadata=evidence["registry"],
                              invalid_plaintext_candidates=evidence["invalid_plaintext_candidates"],
                              supplemental=dict(counts, base_fields_status=dict(fields), uncertain_fields=dict(unknown)))
    return result


if __name__ == "__main__":
    report = inspect_registry()
    report.pop("cards")
    print(json.dumps(report, ensure_ascii=False, indent=2))
