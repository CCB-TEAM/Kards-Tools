"""Acquire a missing build's public card identities, never rules or game assets."""
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import tempfile
import urllib.request

from . import catalog, inventory
from .sources import KLINK, _NoRedirect


# Same public list as scripts/update-card-database.py, with the media fields
# omitted. The only variable sent is an offset into the public list.
URL = "https://herokuapi.kards.com/graphql"
QUERY = """query getCards($offset: Int!) {
 cards(language: "zh", first: 100, offset: $offset, showSpawnables: true, showExiles: true, showReserved: true) {
  pageInfo { count hasNextPage }
  edges { node { cardId importId json } }
 }
}"""
MAX_PAGE = 8 * 1024 * 1024


class _Rejected(ValueError):
    """A diagnostic from our own checks, never text from an HTTP response."""


def _fetch(offset, timeout):
    body = json.dumps({"query": QUERY, "variables": {"offset": offset}}).encode()
    request = urllib.request.Request(URL, data=body, headers={
        "Content-Type": "application/json", "User-Agent": "KardsEXE-Catalog/1.0",
        "Referer": "https://www.kards.com/"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with opener.open(request, timeout=timeout) as response:
        raw = response.read(MAX_PAGE + 1)
    if len(raw) > MAX_PAGE:
        raise _Rejected("官网响应过大")
    result = json.loads(raw)
    if result.get("errors"):
        raise _Rejected("官网查询返回错误，未接收部分结果")
    return result["data"]["cards"]


def _nodes(timeout, check):
    offset, total = 0, None
    while total is None or offset < total:
        for attempt in range(2):
            check()
            try:
                page = _fetch(offset, timeout)
                break
            except (OSError, HTTPException):
                if attempt:
                    raise
        info, edges = page["pageInfo"], page["edges"]
        count = info["count"]
        if type(count) is not int or not 0 < count <= 10000 or (total is not None and count != total):
            raise _Rejected("官网清单总数无效或分页期间有变化")
        total = count
        if not isinstance(edges, list) or len(edges) != min(100, total - offset):
            raise _Rejected("官网清单缺页或条数不符")
        offset += len(edges)
        if info["hasNextPage"] is not (offset < total):
            raise _Rejected("官网分页结束标志与总数不符")
        for edge in edges:
            yield edge["node"]


def _validate(rows):
    # Avoid accepting True == 1, and do not let a unit pass without its stats.
    for key in ("id", "official_id", "import_id"):
        if len({row[key] for row in rows}) != len(rows):
            raise _Rejected(f"快照中存在重复的编号 {key}")
    text = ("id", "official_id", "import_id", "edition", "title", "title_zh", "kind", "faction")
    for row in rows:
        exile = row["exile"]
        if (not all(isinstance(row[k], str) and row[k].strip() and len(row[k]) <= 512 for k in text)
                or not re.fullmatch(r"card_[a-zA-Z0-9_]+", row["id"])
                or type(row["reserved"]) is not bool
                or (type(exile) is not bool and exile not in inventory.FACTIONS.values())):
            raise _Rejected("官网卡牌身份或分类字段无效")
        numeric = ["cost"]
        if row["kind"] in {"tank", "fighter", "bomber", "infantry", "artillery"}:
            numeric.extend(("attack", "defense", "operation_cost"))
        elif row["kind"] not in {"order", "countermeasure"}:
            raise _Rejected("新卡牌类型尚无完整的静态属性校验")
        if not all(type(row.get(k)) is int for k in numeric):
            raise _Rejected("官网卡牌缺少完整的数值属性")


def _local(path):
    raw = os.fspath(path).replace("\\", "/")
    if not raw.strip() or raw.startswith("//") or "://" in raw:
        raise _Rejected("卡库更新只接受本机路径")
    return Path(path)


def _identity(paths):
    return tuple((s.st_size, s.st_mtime_ns, s.st_ino) for s in (path.stat() for path in paths))


def ensure_catalog(manifest=inventory.STEAM, *, online=False, directory=catalog.CATALOG_DIR,
                   timeout=15, cancelled=None):
    """Return a compact diagnostic. Only a fully matched, new build can be added.

    No network access for an existing snapshot, an unknown/incomplete local
    installation, or without explicit opt-in. A match is static evidence only.
    """
    build, total, matched, issues = None, 0, 0, []

    def result(status, reason):
        return dict(status=status, build=build, ok=status in ("present", "added"),
                    added=status == "added", reason=reason, total=total, matched=matched, issues=issues)

    def check():
        if cancelled and cancelled():
            raise _Rejected("已暂停或停止卡库检查")
        if target.exists() or target.is_symlink():
            raise _Rejected("已有其他任务写入此版本，保留原文件")

    step = "读取本机清单"
    try:
        paths = inventory._paths(_local(manifest))
        acf, listing, _ = paths
        build = inventory._build(acf)
        target = _local(directory) / f"{build}.json"
        protected = (listing.parent, inventory._paths(inventory.STEAM)[1].parent, KLINK)
        parent = target.parent.resolve()
        if any(parent.is_relative_to(p.resolve()) for p in protected) or target.is_symlink():
            raise _Rejected("快照不能指向游戏、内核目录或符号链接")
        if target.exists():
            saved = catalog.load_snapshot(build, target)
            _validate(saved["cards"])
            total = len(saved["cards"])
            return result("present", "保留已有快照，未联网")
        if online is not True:
            return result("offline", "缺少对应快照，默认离线")
        if type(timeout) not in (int, float) or not 0 < timeout <= 60:
            raise _Rejected("查询超时设置无效")
        check()
        before = _identity(paths)
        local = inventory.scan(acf, refresh=True, catalog=target)
        if local["source"]["steam_build"] != build or _identity(paths) != before:
            raise _Rejected("扫描期间客户端发生变化")
        step = "读取官网公开清单"
        today = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
        candidate = catalog.snapshot(_nodes(timeout, check), build, observed=today)
        total = len(candidate["cards"])
        _validate(candidate["cards"])
        comparison = catalog.reconcile(candidate, local["cards"])
        matched, issues = comparison["matched"], comparison["issues"][:20]
        if matched != total or issues:
            return result("rejected", f"官网清单仅有 {matched}/{total} 张与本机静态属性匹配")
        check()
        step = "保存新快照"
        target.parent.mkdir(parents=True, exist_ok=True)
        # Stage on the same volume. Hard-link publication cannot overwrite a
        # concurrent writer or expose a half-written JSON file to readers.
        with tempfile.TemporaryDirectory(dir=target.parent) as scratch:
            staged = Path(scratch) / "candidate.json"
            catalog.save_snapshot(candidate, staged)
            check()
            if inventory._build(acf) != build or _identity(paths) != before:
                raise _Rejected("核对期间客户端发生变化")
            os.link(staged, target)
        return result("added", f"{matched} 张官网卡牌均与本机静态属性匹配，已新增快照")
    except _Rejected as exc:
        return result("rejected", str(exc))
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
        return result("rejected", f"{step}时发现身份重复、缺失、数据损坏或格式不符")
    except (OSError, HTTPException, RuntimeError) as exc:
        return result("error", f"{step}失败（{type(exc).__name__}），保留原有快照")
