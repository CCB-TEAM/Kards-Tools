"""Materialize the pinned upstream inputs locally without using a game account."""
from io import BytesIO
from pathlib import Path
import shutil
import json
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parent
PIN = "5d47571cb8055ec32ba1a6d43094b5a59a369c45"
BASE = ROOT / "data"
CORE = BASE / "offline-core"
TOOLS = BASE / "kardstool-local"


def prepare():
    # Git blobs preserve the bytes expected by the pinned source manifests on Windows.
    web = json.loads((ROOT / "client/admin/upstream.json").read_text("utf8"))
    archive = subprocess.check_output(
        ["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf", "archive", "--format=tar",
         PIN, "core", "kards_tools", "scripts", "README.md", "pyproject.toml", "uv.lock", *web], cwd=ROOT.parent)
    count = 0
    with tarfile.open(fileobj=BytesIO(archive)) as files:
        for item in files:
            if not item.isfile():
                continue
            name = item.name
            destinations = []
            if name.startswith("core/") or name in ("LICENSE", "README.md"):
                destinations.append(CORE / "source")
            if name.startswith("web/") or name=="LICENSE":
                destinations.append(TOOLS / ("web-" + PIN[:7]))
            if not name.startswith(("web/", "core/")):
                destinations.append(TOOLS / "console-v2")
            content = files.extractfile(item).read()
            for folder in destinations:
                out = folder / name
                if not out.resolve().is_relative_to(folder.resolve()):
                    raise ValueError(name)
                if out.exists():
                    if out.read_bytes() != content:
                        raise RuntimeError(f"本地文件已修改，保留原文件。请先核对 {out}")
                    continue
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(content)
                count += 1
    strategies = CORE / "strategies"
    strategies.mkdir(parents=True, exist_ok=True)
    for p in (ROOT/"models").glob("*.json"):
        # Training checkpoints are bound to the exact engine binary.
        if p.name.endswith((".progress.json", ".tuning.json")):
            continue
        if not (strategies/p.name).exists():
            shutil.copyfile(p, strategies/p.name)
    print("Prepared", PIN, "new source files:",count)


if __name__=="__main__":
    prepare()
