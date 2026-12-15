"""Stage only the current entry projections in a disposable .NET process."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as kernel
from ..bytecode import require


def _write(path, obj):
    path.write_text(json.dumps(obj, allow_nan=False), encoding="utf8")


def run(home, programs, cases):
    source = Path(__file__).resolve().parent
    info = kernel.kernel_info(home)
    del info["driver_sha256"]
    with TemporaryDirectory(prefix="KardsJJ-NovelTrials-") as scratch:
        root = Path(scratch)
        for name in ("NovelTrials.csproj", "Program.cs"):
            raw = (source / name).read_bytes()
            info[name + "_sha256"] = hashlib.sha256(raw).hexdigest()
            (root / name).write_bytes(raw)
        dll = root / "KLink.Bot.dll"
        dll.write_bytes(kernel._library(home).read_bytes())
        require(kernel._sha(dll) == info["dll_sha256"], "kernel_changed")
        env = {**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"}
        build = kernel.quiet_process(["dotnet", "build", "-c", "Release", "--nologo", "-v:q"],
                                     cwd=root, capture_output=True, timeout=120, env=env)
        if build.returncode:
            raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-2000:])
        pinned = (home / "BotData/cards.live.json").read_bytes()
        require(hashlib.sha256(pinned).hexdigest() == info["cards_sha256"], "fixtures_changed")
        definitions = json.loads(pinned)
        cards = {key: definitions[key] for key in kernel.INERT}
        # Anonymous keys also prevent old card-specific handling in the DLL.
        cards.update({key: dict(row["definition"], name=key) for key, row in programs.items()})
        _write(root / "cards.json", cards)
        _write(root / "card-effects.json", {})
        _write(root / "deck_code_ids.json", {})
        _write(root / "entry.json", {key: {k: v for k, v in row.items()
                                          if k in ("entrypoints", "steps", "locals", "local_inputs", "local_outputs")}
                                     for key, row in programs.items()})
        proc = kernel.quiet_process(["dotnet", "bin/Release/net10.0/NovelTrials.dll"],
                                    cwd=root, input=json.dumps(cases, allow_nan=False).encode(),
                                    capture_output=True, timeout=90, env=env)
        if proc.returncode:
            raise RuntimeError(proc.stderr.decode("utf8", "replace")[-2000:])
        observations = [json.loads(line) for line in proc.stdout.splitlines()]
        require([x["index"] for x in observations] == list(range(len(cases))), "observation_order")
        return observations, info
