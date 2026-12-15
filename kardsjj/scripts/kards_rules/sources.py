"""Read-only identity checks. No downloads, compilation, activation or client launch."""
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import urllib.request

from .catalog import CATALOG_DIR, load_snapshot
from .inventory import STEAM, PREFIX, _build, _paths


KLINK = Path(os.environ.get("KARDS_KLINK_HOME") or
             Path.home() / "Documents/KardsTest/KLink-offline-27198077")
PINS = {"KLink-dotnet": "2aeb1fa7d02656b5e1b2a62a97087410b4f79b9d",
        "KLink-bot": "89515569c036b295e14aeaa4d759d50891192b20"}
# These identify the checked independent build, including the local edits.
# A new combination remains observable, but cannot silently certify itself.
REVIEWED = {
    "klink.lock": "b7130fd07d656112b0519c6b3fc68a887231473e0dc764ce3ec2980f88c15bee",
    "klink.dll": "609443a911414695c234a7f6cb41a9500cdccb4f4dcf56d8e6e07458fab5ea0c",
    "klink.core": "b1c4543c23bbec2d439c653dc8cc3fb976fb2ade26ba3ce91bf670e7eb8c882a",
}
DATA = ("cards.live.json", "card-effects.json", "card-ir.json", "card-vectors.json",
        "event-contracts.json", "deck_code_ids.live.json")
DRIVER = Path(__file__).resolve().parent


def _digest(values):
    data = json.dumps(values, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def _stat(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def _hash(path):
    before = _stat(path)
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if _stat(path) != before:
        raise ValueError(f"读取期间文件发生变化 {path.name}")
    return digest


def _pak_identity(path):
    # Three small samples, file size and mtime detect changes between scans.
    # Only inventory.scan/read_record can establish per-record integrity.
    size, modified = _stat(path)
    if size <= 0:
        raise ValueError("客户端资源包为空")
    step = 65536
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for start in sorted({0, max(0, size // 2 - step // 2), max(0, size - step)}):
            stream.seek(start)
            digest.update(stream.read(step))
    if (size, modified) != _stat(path):
        raise ValueError("读取期间 Steam 资源包发生变化")
    return {"size": size, "mtime_ns": modified, "sample_sha256": digest.hexdigest()}


def _steam(path, state, fingerprints):
    manifest, listing, pak = _paths(path)
    build = _build(manifest)
    fingerprints["steam.build"] = state["build"] = build
    before = _stat(listing)
    raw = listing.read_bytes()
    if PREFIX.encode() not in raw.replace(b"\\", b"/"):
        raise ValueError("安装清单缺少卡牌目录")
    fingerprints["steam.manifest"] = state["manifest_sha256"] = hashlib.sha256(raw).hexdigest()
    state["pak"] = _pak_identity(pak)
    fingerprints["steam.pak"] = _digest(state["pak"])
    if _build(manifest) != build or _stat(listing) != before:
        raise ValueError("读取期间 Steam 构建发生变化")
    catalog = load_snapshot(build)
    state["catalog_available"] = catalog["available"]
    if not catalog["available"]:
        raise ValueError(f"构建 {build} 缺少本地身份清单，须先验证新候选")
    fingerprints["steam.catalog"] = catalog["sha256"]
    offsets = CATALOG_DIR / f"{build}.offsets.json"
    if offsets.is_file():
        key = json.loads(offsets.read_bytes())["key"]
        if (key["steam_build"], key["manifest_sha256"], key["pak_size"]) != (
                build, state["manifest_sha256"], state["pak"]["size"]):
            raise ValueError("客户端安装标识与同版本清单不符，须重新扫描")
    state["ok"] = True


def _sources(home, subdirectory):
    files = {}
    directory = home / subdirectory
    if not directory.is_dir() or not directory.resolve().is_relative_to(home.resolve()):
        raise ValueError(f"缺少本地源代码目录 {subdirectory}")
    for current, dirs, names in directory.walk():
        dirs[:] = [d for d in dirs if d not in ("bin", "obj") and not (current / d).is_junction()]
        for name in names:
            path = current / name
            if path.suffix.lower() in {".cs", ".csproj", ".props", ".targets"} and not path.is_symlink():
                files[path.relative_to(home).as_posix()] = _hash(path)
    if not files:
        raise ValueError(f"源代码目录为空 {subdirectory}")
    return files


def _kernel(home, state, fingerprints):
    data = home / "BotData"
    lock_path = data / "upstream.lock.json"
    dll = home / "Trial/bin/Release/net10.0/KLink.Bot.dll"
    props = home / "Directory.Build.props"
    root = home.resolve()
    for path in (lock_path, dll, props, *(data / name for name in DATA)):
        if not path.resolve().is_relative_to(root):
            raise ValueError("本地依赖路径超出独立 KLink 目录")
    lock = json.loads(lock_path.read_bytes())
    fingerprints["klink.lock"] = _digest(lock)
    state["data_commit"] = lock["commit"]
    if (lock["repository"] != "https://github.com/Xuewu-awa/KLink-bot.git"
            or not isinstance(lock["data"], dict) or set(lock["data"]) != set(DATA)):
        raise ValueError("KLink 数据锁来源或文件名不匹配")
    mismatches = []
    for name in DATA:  # Never take a local path or remote URL from a lock file.
        digest = _hash(data / name)
        fingerprints["klink.data." + name] = digest
        if digest != lock["data"][name]:
            mismatches.append(name)
    state["data_verified"] = len(DATA) - len(mismatches)
    state["mismatches"] = mismatches
    fingerprints["klink.dll"] = state["dll_sha256"] = _hash(dll)
    files = _sources(home, "KLink.Bot")
    state["source_files"] = len(files)
    fingerprints["klink.core"] = _digest(files)
    extensions = _sources(home, "Trial")
    extensions["Directory.Build.props"] = _hash(props)
    extensions.update({k: v for k, v in files.items() if k.startswith(("KLink.Bot/Cards/", "KLink.Bot/Engine/"))})
    fingerprints["klink.extensions"] = _digest(extensions)
    bridge = _sources(DRIVER, "kernel")
    bridge["kernel_bridge.py"] = _hash(DRIVER / "kernel_bridge.py")
    fingerprints["klink.bridge"] = _digest(bridge)
    if _digest(json.loads(lock_path.read_bytes())) != fingerprints["klink.lock"]:
        raise ValueError("读取期间 KLink 锁定清单发生变化")
    state["unreviewed"] = [key for key, expected in REVIEWED.items() if fingerprints[key] != expected]
    if mismatches:
        raise ValueError("KLink 数据摘要不匹配 " + ", ".join(mismatches))
    if state["unreviewed"]:
        raise ValueError("本机内核或数据锁已变更，须验证候选 " + ", ".join(state["unreviewed"]))
    state["ok"] = True


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _head(repo, timeout):
    # Only these two public reference names ever leave the machine.
    if repo not in PINS or not 0 < timeout <= 60:
        raise ValueError("无效的上游名称或查询超时")
    request = urllib.request.Request(
        f"https://api.github.com/repos/Xuewu-awa/{repo}/commits/HEAD",
        headers={"Accept": "application/vnd.github.sha", "User-Agent": "LocalVersionCheck/1.0"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with opener.open(request, timeout=timeout) as response:
        value = response.read(42).strip()
    if not re.fullmatch(b"[0-9a-f]{40}", value):
        raise ValueError("上游没有返回有效提交标识")
    return value.decode("ascii")


def check_sources(manifest=STEAM, home=KLINK, *, previous=None, online=False, timeout=6):
    """Compare to a prior result, without writing it or selecting a new version.

    Online failures are isolated. Last observed public SHAs are retained for
    future comparison only. A changed public SHA says nothing about ancestry.
    """
    fingerprints, upstream, errors = {}, {}, []
    steam, klink = {"build": None, "ok": False}, {"ok": False}
    for label, reader, path, state in [("Steam", _steam, STEAM if manifest is None else manifest, steam),
                                       ("KLink", _kernel, KLINK if home is None else home, klink)]:
        try:
            raw = os.fspath(path).replace("\\", "/")
            if not raw.strip() or raw.startswith("//") or "://" in raw:
                raise ValueError("版本检查只接受本机路径")
            reader(Path(path), state, fingerprints)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError) as exc:
            state["error"] = str(exc)
            errors.append(f"{label} {exc}")
    if previous is not None and not (isinstance(previous, dict)
            and isinstance(previous.get("fingerprints"), dict)
            and isinstance(previous.get("upstream", {}), dict)):
        errors.append("先前版本检查记录损坏，未作为变化依据")
        previous = None
    old = (previous or {}).get("fingerprints", {})
    changes = {key for key in old.keys() | fingerprints.keys() if old.get(key) != fingerprints.get(key)}
    for name, pin in PINS.items():
        record = (previous or {}).get("upstream", {}).get(name)
        last = record.get("last_seen") if isinstance(record, dict) else None
        if not isinstance(last, str) or not re.fullmatch("[a-f0-9]{40}", last):
            last = None
        info = upstream[name] = dict(status="offline", sha=None, pinned=pin, last_seen=last)
        if online is not True:
            continue
        try:
            sha = _head(name, timeout)
            info.update(status="ok", sha=sha, last_seen=sha, different_from_pin=sha != pin)
            if sha != (last or pin):
                changes.add("upstream." + name)
        except (TypeError, ValueError, OSError, HTTPException) as exc:
            info.update(status="error", error=type(exc).__name__)
            errors.append(f"{name} 公开版本查询失败 {type(exc).__name__}")
    return dict(local_ok=steam["ok"] and klink["ok"], steam=steam, klink=klink,
                fingerprints=fingerprints, upstream=upstream,
                changes=sorted(changes) if previous is not None else [], errors=errors)
