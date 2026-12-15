"""Hidden Tk tests. All work, files, and browser actions are isolated."""
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import panel
from kards_rules.storage import save, digest


RUN = "112-" + "a" * 20


class FakeWorker:
    def __init__(self, external=False):
        self.status = dict(running=external, state="active", phase="batch", build="112",
                           last_summary={"total": 12, "blue": 2, "green": 0})
        self.calls, self.commands, self.threads = [], [], []
        self.stop = threading.Event()
        self.boundary = threading.Event()
        self.boundary.set()
        self.started = threading.Event()

    def watch(self, *, data, online):
        self.threads.append(threading.current_thread())
        self.calls.append((data, online))
        self.status.update(running=True)
        self.started.set()
        if not self.stop.wait(6) or not self.boundary.wait(6):
            raise RuntimeError("fake task did not stop")
        self.status.update(running=False, phase="stopped")
        return self.status.copy()

    def control(self, data, action):
        self.threads.append(threading.current_thread())
        if action != "status":
            self.commands.append(action)
        if action == "pause":
            self.status.update(state="paused", phase="paused")
        if action == "resume":
            self.status.update(state="active", phase="batch")
        if action == "stop":
            self.status.update(state="stopped")
            self.stop.set()
        return self.status.copy()


class PanelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name).resolve() / "临时报告"
        self.data.mkdir()
        self.fake = FakeWorker()
        self.panel = None
        # Also fail closed if a test accidentally bypasses the fake backend.
        for method in ("watch", "control"):
            self.enterContext(patch.object(panel.worker, method, side_effect=AssertionError("real worker")))
        self.open = self.enterContext(patch.object(panel.os, "startfile", create=True))
        self.browser = self.enterContext(patch("webbrowser.open_new_tab", return_value=True))

    def start(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        self.root.withdraw()
        self.panel = panel.Panel(self.root, data=self.data, backend=self.fake)
        self.assertEqual(self.root.state(), "withdrawn")
        self.assertFalse(self.root.winfo_ismapped())
        return self.panel

    def wait(self, predicate):
        end = time.monotonic() + 4
        while not predicate():
            if time.monotonic() > end:
                self.fail("hidden window timed out")
            self.root.update()
            time.sleep(.01)

    def closed(self):
        try:
            return not self.root.winfo_exists()
        except tk.TclError:
            return True

    def tearDown(self):
        self.fake.boundary.set()
        if self.panel and not self.closed():
            self.panel.close()
            self.wait(self.closed)
        if self.panel:
            self.assertFalse(self.panel.session.monitor.is_alive())
            self.assertFalse(self.panel.session.runner.is_alive())
            self.assertNotIn(threading.current_thread(), self.fake.threads)

    def report(self):
        row = dict(id="card_event_test", grade="yellow")
        report = dict(build="112", run_id=RUN, cards=[row])
        report["report_digest"] = digest(report)
        path = self.data / "112" / RUN / "report.json"
        save(path, report)
        save(self.data / "latest.json", {"run_id": RUN})
        return path

    def test_hidden_launch_read_only_progress_pause_resume_and_save(self):
        save(self.data / "active.json", {"run_id": RUN, "phase": "evaluate"})
        db = sqlite3.connect(self.data / "tasks.sqlite3")
        db.execute("CREATE TABLE jj_jobs(run_id TEXT, status TEXT)")
        db.executemany("INSERT INTO jj_jobs VALUES(?,?)",
                       [(RUN, s) for s in ("done", "failed", "running", "pending")])
        db.commit()
        db.close()
        ui = self.start()
        self.wait(lambda: ui.percent.cget("text") == "50%")
        self.assertIn("2 / 4", ui.count.cget("text"))
        self.assertIn("已隔离 1", ui.count.cget("text"))
        self.assertIn("离线通过 2", ui.summary.cget("text"))
        self.assertEqual(self.fake.calls, [(self.data, False)])
        self.assertEqual(ui.view.cget("state"), "disabled")
        ui.pause.invoke()
        self.wait(lambda: ui.pause.cget("text") == "恢复")
        self.assertEqual(ui.title.cget("text"), "已暂停")
        ui.pause.invoke()
        self.wait(lambda: ui.title.cget("text") == "正在做离线测试")
        ui.stop.invoke()
        self.wait(lambda: ui.stop.cget("text") == "关闭窗口")
        self.assertEqual(self.fake.commands, ["pause", "resume", "stop"])
        self.assertFalse(ui.session.runner.is_alive())

    def test_window_close_waits_for_work_boundary(self):
        self.fake.boundary.clear()
        ui = self.start()
        self.wait(self.fake.started.is_set)
        ui.close()
        self.wait(lambda: self.fake.stop.is_set() and ui.title.cget("text") == "正在保存进度")
        self.assertFalse(self.closed())
        self.fake.boundary.set()
        self.wait(self.closed)
        self.assertEqual(self.fake.commands, ["stop"])

    def test_immediate_close_during_initialization_never_leaves_a_worker(self):
        with patch.object(self.fake, "control", wraps=self.fake.control):
            ui = self.start()
            ui.close()
            self.wait(self.closed)
            self.assertFalse(self.fake.status["running"])

    def test_existing_worker_is_read_only_even_on_close(self):
        self.fake = FakeWorker(external=True)
        ui = self.start()
        self.wait(lambda: "仅查看" in ui.mode.cget("text"))
        self.assertEqual(ui.pause.cget("state"), "disabled")
        ui.stop.invoke()
        self.wait(self.closed)
        self.assertEqual((self.fake.calls, self.fake.commands), ([], []))

    def test_report_button_opens_only_local_verified_page(self):
        report = self.report()
        ui = self.start()
        self.wait(lambda: ui.view.cget("state") == "normal")
        ui.view.invoke()
        self.wait(lambda: ui.opening and not ui.opening.is_alive())
        self.assertEqual(self.open.call_count + self.browser.call_count, 1)
        page, = report.parent.glob("cards-*.html")
        self.assertIn("card_event_test", page.read_text("utf-8"))
        page.write_text("unexpected page", encoding="utf-8")
        with self.assertRaises(ValueError):
            panel.open_latest(self.data)
        save(self.data / "latest.json", {"run_id": "../../outside"})
        self.assertFalse(panel._latest(self.data))
        self.assertEqual(self.open.call_count + self.browser.call_count, 1)

    def test_initial_failure_leaves_closable_status(self):
        with patch.object(self.fake, "watch", side_effect=RuntimeError("独立内核不可用")):
            ui = self.start()
            self.wait(lambda: ui.stop.cget("text") == "关闭窗口")
            self.assertIn("独立内核不可用", ui.tip.cget("text"))

    @unittest.skipUnless(sys.platform == "win32", "Windows launcher")
    def test_launcher_starts_only_a_hidden_stub_from_a_path_with_spaces(self):
        # Copy just the launcher. There is no production worker in this package.
        folder = self.data / "KardsJJ test"
        stub = folder / "scripts/kards_rules"
        stub.mkdir(parents=True)
        (stub / "__init__.py").write_bytes(b"")
        (stub / "panel.py").write_text(
            "import tkinter as tk\nfrom pathlib import Path\n"
            "if __name__ == '__main__':\n"
            "    root = tk.Tk()\n    root.withdraw()\n    root.update_idletasks()\n"
            "    hidden = root.state() == 'withdrawn' and not root.winfo_ismapped()\n"
            "    root.destroy()\n    Path('stub.txt').write_text(str(hidden))\n", encoding="utf-8")
        cmd = "Start-KardsJJ-Offline.cmd"
        shutil.copyfile(Path(__file__).resolve().parents[2] / cmd, folder / cmd)
        subprocess.run(["cmd.exe", "/D", "/C", cmd], cwd=folder, timeout=10, check=True,
                       stdin=subprocess.DEVNULL, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        output = folder / "scripts/stub.txt"
        end = time.monotonic() + 5
        while not (output.exists() and output.stat().st_size) and time.monotonic() < end:
            time.sleep(.03)
        self.assertEqual(output.read_text(), "True")


if __name__ == "__main__":
    unittest.main()
