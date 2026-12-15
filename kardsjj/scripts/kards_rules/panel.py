"""Native offline launcher. Tk lives on the main thread, with no local server."""
from contextlib import closing
import os
from pathlib import Path
from queue import Empty, Queue
import re
import sqlite3
import threading
import time
import tkinter as tk

from . import viewer, worker
from .jobs import BusyError
from .pipeline import get_run
from .storage import DATA, read


INK, SUB, NAVY = "#192e35", "#53686d", "#132f37"
SEA, WASH, LINE = "#06635d", "#e4f3ef", "#dce4e4"
RUN_ID = re.compile(r"[0-9]+-[a-f0-9]{20}")


def _latest(data):
    pointer = data / "latest.json"
    if not pointer.is_file() or pointer.is_symlink():
        return None
    run = read(pointer)["run_id"]
    if not isinstance(run, str) or not RUN_ID.fullmatch(run):
        return None
    path = data / run.partition("-")[0] / run / "report.json"
    return run if path.resolve() == path and path.is_file() else None


def open_latest(data):
    """Authenticate the local report and regenerate/check the exact HTML before opening."""
    run = _latest(data)
    if not run:
        raise ValueError("尚无完整的本机报告")
    path = viewer.export_report(data, get_run(data, run))
    if (path.resolve() != path or not path.is_relative_to(data)
            or not re.fullmatch(r"cards-[0-9a-f]{16}\.html", path.name)):
        raise ValueError("查看页路径不符合要求")
    if os.name == "nt":
        os.startfile(str(path))
    else:
        import webbrowser
        if not webbrowser.open_new_tab(path.as_uri()):
            raise OSError("无法打开本机查看页")


def _progress(data, info):
    """Take one read-only snapshot of the two-stage queue, without loading results."""
    active, db = data / "active.json", data / "tasks.sqlite3"
    if info["phase"] not in ("batch", "paused", "stopped") or not active.is_file() or not db.is_file():
        return {}
    if active.is_symlink() or db.is_symlink():
        return {}
    task = read(active)
    run, phase = task["run_id"], task["phase"]
    if (not RUN_ID.fullmatch(run) or phase == "complete"
            or run.partition("-")[0] != info.get("build")):
        return {}
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=.15)) as conn:
        counts = dict(conn.execute("SELECT status, COUNT(*) FROM jj_jobs WHERE run_id=? GROUP BY status", (run,)))
    failed = counts.get("failed", 0)
    return dict(stage=phase, total=sum(counts.values()), done=counts.get("done", 0)+failed, failed=failed)


class Session:
    """Background command relay. No Tk calls or forced cancellation in these threads."""

    def __init__(self, data, backend):
        self.data, self.backend = data, backend
        self.commands = Queue()
        self.stopping = threading.Event()
        self.external = False
        self.result = None
        self.error = ""
        self.info = dict(phase="starting", state="active")
        self.runner = threading.Thread(target=self._watch, name="KardsJJ-watch")
        self.monitor = threading.Thread(target=self._monitor, name="KardsJJ-monitor")
        self.monitor.start()

    def request(self, action):
        if action == "stop":
            self.stopping.set()
        self.commands.put(action)

    def _watch(self):
        try:
            self.result = self.backend.watch(data=self.data, online=False)
        except BusyError:
            self.external = True
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__

    def _show(self, info, *, finished=False, error=""):
        snapshot = dict(info, external=self.external, finished=finished, error=error)
        try:
            snapshot.update(available=bool(_latest(self.data)), progress=_progress(self.data, info))
        except (ValueError, OSError, sqlite3.Error, TypeError, KeyError):
            # Atomic pointers can change between polls. Never interrupt a good batch.
            snapshot.update(progress={}, available=False)
        self.info = snapshot

    def _monitor(self):
        try:
            info = self.backend.control(self.data, "status")
        except Exception as exc:
            self._show(self.info, error=str(exc), finished=True)
            return
        self.external = info["running"]
        if not self.external and not self.stopping.is_set():
            self.runner.start()
            self.runner.join(.12)  # Let the owner acquire its lock before probing status.
        action = None
        while True:
            if self.external:
                if self.stopping.is_set():
                    break
            elif not self.runner.is_alive():
                info = self.result or info
                break
            try:
                info = self.backend.control(self.data, "status")
                if self.external and not info["running"]:
                    break
                if not self.external and info["running"] and self.runner.is_alive():
                    if self.stopping.is_set():
                        action = "stop" if info["state"] != "stopped" else None
                    if action:
                        info = self.backend.control(self.data, action)
                self._show(info)
            except Exception as exc:
                self._show(info, error=str(exc))
            try:
                action = self.commands.get(timeout=.45)
            except Empty:
                action = None
        self._show(info, finished=True, error=self.error)


def _display(info, stopping):
    """A completed job count must never imply a card verification rate."""
    state, phase = info["state"], info["phase"]
    progress = info.get("progress", {})
    summary = info.get("last_summary") or {}
    tip = "首次检查可能需要一些时间。已完成的任务会自动保存。"
    title = "正在检查本机版本"
    done, total = progress.get("done", 0), progress.get("total", 0)
    label = f"已处理 {done:,} / {total:,} 项任务" if total else "正在准备任务"
    if progress.get("failed"):
        label += f"   ·   已隔离 {progress['failed']:,} 项"
    if info.get("error"):
        title, tip = "暂时无法读取进度", info["error"]
        if info.get("finished"):
            title = "任务未能继续"
    elif info.get("finished") or (state == "stopped" and not info.get("running")):
        title = "任务已停止"
        tip = "下次双击启动时会从已保存的进度继续。"
        if not total:
            label = "已保存进度"
    elif stopping or state == "stopped":
        title, tip = "正在保存进度", "待当前任务结束后安全停止。请保持窗口开启。"
    elif state == "paused":
        if phase == "batch":
            title, tip = "正在暂停", "完成当前任务后会自动保存进度。"
        else:
            title, tip = "已暂停", info.get("reason") or "随时可以继续。"
            if not total:
                label = "等待恢复"
    elif phase == "batch":
        title = {"inspect": "正在解析卡牌", "evaluate": "正在做离线测试",
                 "report": "正在生成报告"}.get(progress.get("stage"), "正在读取本机卡牌")
        tip = "解析后会加入离线测试。任务总数可能增加。"
    elif phase == "error":
        title, tip = "上次检查未完成", info.get("last_error") or "稍后自动重试。"
        label = "已保留上次结果"
    elif phase == "waiting":
        title, done, total = "本轮检查已完成", 1, 1
        label = "已生成报告" if info.get("available") else "本轮任务已完成"
        due = info.get("next_check")
        next_time = time.strftime("%H:%M", time.localtime(due)) if due else "稍后"
        tip = f"{next_time} 再次检查本机版本。没有变化时沿用已有结果。"
        if info.get("failed_tasks"):
            label += f"   ·   已隔离 {info['failed_tasks']:,} 项"
    if summary:
        details = f"最近报告    {summary['total']:,} 条记录"
        if "blue" in summary:
            details += f"    ·    离线通过 {summary['blue']:,} 条    ·    已验证 {summary['green']:,} 条"
    else:
        details = "报告生成后，可按卡名查看每张卡的依据和缺项。"
    return title, tip, label, done / total if total else None, details


class Panel:
    def __init__(self, root, *, data=DATA, backend=worker):
        self.root = root
        self.closing = False
        self.opening = None
        self.open_error = ""
        self.ratio = None
        root.title("KardsJJ  ·  离线规则检查")
        root.configure(bg="white")
        root.resizable(True, False)
        scale = root.winfo_fpixels("1i") / 96
        px = lambda n: round(scale * n)
        root.minsize(px(542), 1)
        font = "Microsoft YaHei UI"

        def label(parent, size, text="", color=INK, bold=False, **kw):
            return tk.Label(parent, text=text, font=(font, size, "bold" if bold else "normal"),
                            fg=color, bg=parent.cget("bg"), padx=0, pady=0, anchor="w", **kw)

        top = tk.Frame(root, bg=NAVY, padx=px(24), pady=px(15))
        top.pack(fill="x")
        mark = tk.Canvas(top, bg=NAVY, width=px(39), height=px(33), highlightthickness=0)
        mark.pack(side="left")
        for offset, color in ((0, "#69aca2"), (5, "#a9e1cf")):
            mark.create_rectangle(px(1+offset), px(7-offset), px(21+offset), px(32-offset),
                                  fill=NAVY, outline=color, width=px(2))
        mark.create_polygon([px(n) for n in (16, 9, 21, 14, 16, 19, 11, 14)], fill="#a9e1cf")
        label(top, 14, "KardsJJ   离线规则检查", "white", True).pack(side="left")
        self.mode = label(top, 10, "仅本机", "#a9e1cf")
        self.mode.pack(side="right")
        body = tk.Frame(root, bg="white", padx=px(24), pady=px(22))
        body.pack(fill="both")
        body.columnconfigure(0, weight=1)
        self.title = label(body, 17, bold=True)
        self.title.grid(row=0, column=0, sticky="w")
        self.build = label(body, 10, color=SUB)
        self.build.grid(row=0, column=1, sticky="e")
        self.tip = label(body, 10, color=SUB, wraplength=px(490), justify="left", height=2)
        self.tip.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(px(3), px(14)))
        self.count = label(body, 10, bold=True)
        self.count.grid(row=2, column=0, sticky="w")
        self.percent = label(body, 10, color=SEA, bold=True)
        self.percent.grid(row=2, column=1, sticky="e")
        self.bar = tk.Canvas(body, height=px(8), bg=LINE, width=px(492), highlightthickness=0)
        self.bar.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(px(9), px(15)))
        self.bar.bind("<Configure>", self._draw)
        self.summary = label(body, 10, color=SUB)
        self.summary.grid(row=4, column=0, columnspan=2, sticky="ew")
        commands = tk.Frame(body, bg="white")
        commands.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(px(24), 0))

        def button(text, fn, primary=False):
            return tk.Button(commands, text=text, command=fn, font=(font, 10, "bold"),
                             relief="flat", borderwidth=0, cursor="hand2", padx=px(18), pady=px(9),
                             fg="white" if primary else SEA, bg=SEA if primary else WASH,
                             activeforeground="white", activebackground="#07504c",
                             disabledforeground="#9aabaa", state="disabled")

        self.view = button("查看最新报告", self._open, True)
        self.view.pack(side="left")
        self.pause = button("暂停", self._toggle)
        self.pause.pack(side="left", padx=px(10))
        self.stop = button("停止并保存", self._stop)
        self.stop.pack(side="right")
        self.session = Session(Path(data).resolve(), backend)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self._poll()

    def _draw(self, event=None):
        self.bar.delete("all")
        if self.ratio:
            self.bar.create_rectangle(0, 0, self.bar.winfo_width() * self.ratio,
                                      self.bar.winfo_height(), fill=SEA, outline="")

    def _open(self):
        def show():
            try:
                open_latest(self.session.data)
            except Exception as exc:
                self.open_error = "报告未能打开。" + str(exc)
        self.view.configure(state="disabled")
        self.open_error = ""
        self.opening = threading.Thread(target=show, name="KardsJJ-local-view")
        self.opening.start()

    def _toggle(self):
        self.session.request("resume" if self.session.info["state"] == "paused" else "pause")
        self.pause.configure(state="disabled")

    def _stop(self):
        if self.session.external or self.session.info.get("finished"):
            self.close()
        else:
            self.session.request("stop")

    def close(self):
        self.closing = True
        self.session.request("stop")

    def _poll(self):
        info = self.session.info
        if self.closing and not self.session.monitor.is_alive():
            self.root.destroy()
            return
        finished, external = info.get("finished"), info.get("external")
        stopping = self.session.stopping.is_set()
        title, tip, label, self.ratio, details = _display(info, stopping)
        self.title.configure(text=title)
        self.mode.configure(text="已有任务  ·  仅查看" if external else "仅本机")
        self.build.configure(text=f"Steam  {info['build']}" if info.get("build") else "")
        self.tip.configure(text=" ".join((self.open_error or tip).split())[:96])
        self.count.configure(text=label)
        self.percent.configure(text=f"{int(self.ratio*100)}%" if self.ratio is not None else "")
        self._draw()
        self.summary.configure(text=details)
        can_open = info.get("available") and not (self.opening and self.opening.is_alive())
        self.view.configure(state="normal" if can_open and not self.closing else "disabled")
        enabled = not (finished or external or stopping) and info.get("running")
        self.pause.configure(text="恢复" if info["state"] == "paused" else "暂停",
                             state="normal" if enabled else "disabled")
        self.stop.configure(text="关闭窗口" if finished or external else "停止并保存",
                            state="disabled" if stopping and not finished else "normal")
        self.root.after(180, self._poll)


def main():
    if os.name == "nt":
        import ctypes
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except AttributeError:
            ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    panel = Panel(root)
    try:
        root.mainloop()
    finally:
        panel.close()
        panel.session.monitor.join()


if __name__ == "__main__":
    main()
