"""Build and verify the standalone Rust bridge before installing it in bin/."""
import filecmp
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    suffix = ".exe" if os.name == "nt" else ""
    target = ROOT / "core" / "target"
    subprocess.run(["cargo", "build", "--release", "--locked", "--bin", "kards-core",
                    "--target-dir", str(target)], cwd=ROOT / "core", check=True)
    dest = ROOT / "bin" / ("kards-afk-engine" + suffix)
    dest.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        staged = Path(tmp) / dest.name
        shutil.copy2(target / "release" / ("kards-core" + suffix), staged)
        env = os.environ.copy()
        env.pop("KARDS_CORE_ASSET_DIR", None)
        reply = subprocess.run([str(staged), "--afk-bridge"], cwd=tmp, env=env,
                               input='{"op":"ready"}\n', text=True, stdout=subprocess.PIPE,
                               check=True, timeout=30)
        if json.loads(reply.stdout).get("ok") is not True:
            raise RuntimeError("Engine startup check failed")
        if not dest.is_file() or not filecmp.cmp(staged, dest, shallow=False):
            try:
                staged.replace(dest)
            except PermissionError as exc:
                raise SystemExit(f"Cannot update {dest}. Stop active matches before installing a new engine.") from exc
    print(dest)


if __name__ == "__main__":
    main()
