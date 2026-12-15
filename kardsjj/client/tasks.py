"""Run the local regression checks once. Only a fixed list of commands may run."""
import argparse
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic


ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "replay-ui"
QUEUE = ROOT / "data/tracker/queue"
STEPS = {
    "python": "客户端、记牌、KLink 与离线分析测试",
    "types": "前端类型检查",
    "vitest": "前端离线测试",
    "assets": "客户端构建产物检查",
}
LABELS = {
    "idle": "尚未开始", "passed": "通过", "incomplete": "存在跳过项",
    "failed": "未通过", "running": "执行中或中断", "paused": "已暂停",
}


def inspect_dist(folder):
    page = (folder / "tracker.html").read_text(encoding="utf-8")
    assets = re.findall(r'''(?:src|href)=["']/assets/([^"']+)["']''', page)
    if "__SESSION_KEY__" not in page or not all(any(a.endswith(ext) for a in assets) for ext in (".js", ".css")):
        raise ValueError("tracker.html 缺少本机入口标记、脚本或样式")
    # Include the table and HQ backgrounds in the same check as the entry bundle.
    for name in assets:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
            raise ValueError("入口引用了不支持的构建文件名")
        path = folder / "assets" / name
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f"入口引用的资源不存在或为空 {name}")
        if name.endswith(".css"):
            css = path.read_text(encoding="utf-8")
            for svg in re.findall(r"""url\(['"]?/assets/([^)'"]+\.svg)['"]?\)""", css):
                if svg not in assets:
                    assets.append(svg)
    return ["tracker.html", *assets]


def execute(key, log):
    if key == "assets":
        log.write_text("\n".join(inspect_dist(ROOT / "client/dist")) + "\n", encoding="utf-8")
        return 0
    if key == "python":
        cwd = ROOT
        cmd = [sys.executable, "-X", "utf8", "-B", "-m", "unittest", "discover", "-s", "client", "-t", "."]
    else:
        cwd = UI
        tool, *args = {
            "types": ("tsc", "-p", "tsconfig.app.json"),
            "vitest": ("vitest", "run", "--config", "vite.tracker.config.ts"),
        }[key]
        exe = UI / "node_modules/.bin" / (tool + (".cmd" if os.name == "nt" else ""))
        if not exe.is_file():
            raise FileNotFoundError(f"缺少本地工具 {exe}")
        cmd = [str(exe), *args]
    env = dict(os.environ, CI="1", NO_COLOR="1", npm_config_offline="true",
               DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="1")
    with log.open("wb") as out:
        return subprocess.run(cmd, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, check=False).returncode


@contextmanager
def exclusive(folder):
    """The OS releases this lock on process exit, including a crash."""
    with (folder / "queue.lock").open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise RuntimeError("已有检查在运行，可用 status 查看或用 pause 暂停") from e
        yield


def checkpoint(folder, state, status, active=None):
    state.update(status=status, current=active, updated=datetime.now().astimezone().isoformat(timespec="seconds"))
    tmp = folder / "state.tmp"
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(folder / "state.json")


def read_state(folder):
    path = folder / "state.json"
    if not path.exists():
        return {"version": 1, "status": "idle", "results": {}}
    state = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(state, dict) or state.get("version") != 1 or
            state.get("status") not in ("running", "passed", "failed", "paused") or
            not isinstance(state.get("results"), dict) or
            not all(k in STEPS and isinstance(v, dict) for k, v in state["results"].items())):
        raise ValueError("进度文件格式不兼容，可用 restart 从头检查")
    return state


def summary(folder, state):
    print("进度目录", folder)
    print("最近状态", LABELS[state["status"]], state.get("updated", ""))
    for key, name in STEPS.items():
        result = state["results"].get(key, {})
        status = LABELS["running"] if key == state.get("current") else LABELS.get(result.get("status"), "待执行")
        print(f"  {name}  {status}  {result.get('log', '')}")
    if (folder / "PAUSE").exists():
        print("已请求暂停。继续请运行 Check-KardsJJ.cmd resume")


def run_queue(folder, command="run", runner=execute):
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / "PAUSE"
    if command == "pause":
        marker.touch()
        print("已请求在当前检查结束后暂停。进度保存在", folder)
        return 0
    if command == "status":
        summary(folder, read_state(folder))
        return 0
    with exclusive(folder):
        state = {} if command == "restart" else read_state(folder)
        if command == "resume":
            marker.unlink(missing_ok=True)
        if marker.exists():
            print("暂停标记仍在。继续请运行 Check-KardsJJ.cmd resume")
            return 2
        if not state or command == "run" and state["status"] in ("passed", "failed"):
            state = {"version": 1, "results": {}}
        results = state["results"]
        for n, (key, name) in enumerate(STEPS.items(), 1):
            if results.get(key, {}).get("status") == "passed":
                continue
            if marker.exists():
                checkpoint(folder, state, "paused")
                summary(folder, state)
                return 2
            print(f"[{n}/{len(STEPS)}] {name}", flush=True)
            log = folder / (datetime.now().strftime("%Y%m%d-%H%M%S-%f-") + key + ".log")
            results[key] = {"log": log.name}
            checkpoint(folder, state, "running", key)
            start = monotonic()
            try:
                code = runner(key, log)
            except (OSError, ValueError) as e:
                log.write_text(str(e) + "\n", encoding="utf-8")
                code = 1
            except KeyboardInterrupt:
                marker.touch()
                checkpoint(folder, state, "paused")
                print("已中断，恢复时将重新检查当前项")
                return 2
            status = "passed" if code == 0 else "failed"
            if key == "python" and not code and re.search(rb"skipped=[1-9]", log.read_bytes()):
                status = "incomplete"
            results[key].update(status=status, code=code, seconds=round(monotonic() - start, 3))
            checkpoint(folder, state, "running")
            print(f"  {LABELS[status]}  {log.name}", flush=True)
        passed = all(results[k]["status"] == "passed" for k in STEPS)
        checkpoint(folder, state, "passed" if passed else "failed")
        summary(folder, state)
        return 0 if passed else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="KardsJJ 本机离线回归检查")
    parser.add_argument("command", nargs="?", default="run", choices=["run", "resume", "pause", "status", "restart"])
    parser.add_argument("--test-dir", type=Path, help="可选测试目录，必须在项目 output 下")
    args = parser.parse_args(argv)
    folder = QUEUE
    if args.test_dir:
        folder = args.test_dir.resolve()
        if (ROOT / "output").resolve() not in folder.parents:
            parser.error("测试进度必须放在 output 的子目录")
    try:
        return run_queue(folder, args.command)
    except (OSError, ValueError, RuntimeError) as e:
        print("检查无法启动或保存", e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
