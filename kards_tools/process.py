from __future__ import annotations

from pathlib import Path
import shlex
import subprocess

import psutil

from .models import ProcessInfo, ProcessStatus

KARDS_PROCESS_NAMES = {
    "kards.exe",
    "kards-win64-shipping.exe",
    "kardslauncher.exe",
}

COMMON_KARDS_PATHS = [
    r"C:\Program Files (x86)\Steam\steamapps\common\KARDS\kards.exe",
    r"C:\Program Files (x86)\Steam\steamapps\common\KARDS\kards\Binaries\Win64\kards-Win64-Shipping.exe",
    r"D:\SteamLibrary\steamapps\common\KARDS\kards.exe",
    r"D:\SteamLibrary\steamapps\common\KARDS\kards\Binaries\Win64\kards-Win64-Shipping.exe",
    r"E:\SteamLibrary\steamapps\common\KARDS\kards.exe",
    r"E:\SteamLibrary\steamapps\common\KARDS\kards\Binaries\Win64\kards-Win64-Shipping.exe",
    r"F:\SteamLibrary\steamapps\common\KARDS\kards.exe",
    r"C:\Program Files\KARDS\kards.exe",
    r"C:\Program Files\KARDS\KardsLauncher.exe",
    r"D:\KARDS\kards.exe",
    r"D:\KARDS\KardsLauncher.exe",
]


def _is_kards_process(name: str | None) -> bool:
    if not name:
        return False
    return name.lower() in KARDS_PROCESS_NAMES


def get_kards_process_status() -> ProcessStatus:
    processes: list[ProcessInfo] = []
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            name = proc.info.get("name")
            if _is_kards_process(name):
                processes.append(
                    ProcessInfo(
                        pid=int(proc.info["pid"]),
                        name=str(name),
                        exe=proc.info.get("exe"),
                    )
                )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return ProcessStatus(running=len(processes) > 0, processes=processes)


def stop_kards_processes() -> int:
    stopped = 0
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            name = proc.info.get("name")
            if _is_kards_process(name):
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except psutil.TimeoutExpired:
                    proc.kill()
                stopped += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return stopped


def detect_kards_exe_candidates() -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()

    for proc in get_kards_process_status().processes:
        if proc.exe and Path(proc.exe).is_file():
            norm = str(Path(proc.exe).resolve())
            if norm.lower() not in seen:
                seen.add(norm.lower())
                candidates.append(norm)

    for raw_path in COMMON_KARDS_PATHS:
        p = Path(raw_path)
        if p.is_file():
            norm = str(p.resolve())
            if norm.lower() not in seen:
                seen.add(norm.lower())
                candidates.append(norm)

    return candidates


def launch_kards_game(exe_path: str, launch_args: str = "") -> int:
    trimmed = exe_path.strip().strip('"')
    if not trimmed:
        raise ValueError("尚未配置 KARDS 客户端路径，请先在「设置」中配置")

    target = Path(trimmed)
    if not target.is_file():
        raise FileNotFoundError(f"找不到 KARDS 可执行文件: {target}")

    args = [str(target)]
    if launch_args.strip():
        args.extend(shlex.split(launch_args.strip(), posix=False))

    creation_flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
        subprocess, "DETACHED_PROCESS", 0
    )
    proc = subprocess.Popen(
        args,
        cwd=str(target.parent),
        creationflags=creation_flags,
        close_fds=True,
    )
    return proc.pid
