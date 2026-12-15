from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from client import tasks


class QueueTests(unittest.TestCase):
    def setUp(self):
        base = tasks.ROOT / "output"
        base.mkdir(exist_ok=True)
        scratch = TemporaryDirectory(prefix="queue-test-", dir=base)
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name)
        self.called = []
        self.enterContext(redirect_stdout(StringIO()))

    def ok(self, key, log):
        self.called.append(key)
        log.write_text("passed", encoding="utf-8")
        return 0

    def test_pause_between_tasks_then_resume_once(self):
        def stop_after_first(key, log):
            self.ok(key, log)
            tasks.run_queue(self.folder, "pause")
            return 0

        self.assertEqual(tasks.run_queue(self.folder, runner=stop_after_first), 2)
        self.assertEqual(self.called, ["python"])
        state = tasks.read_state(self.folder)
        self.assertEqual(state["status"], "paused")
        self.assertEqual(state["results"]["python"]["status"], "passed")
        self.assertEqual(tasks.run_queue(self.folder, runner=self.ok), 2)
        self.assertEqual(tasks.run_queue(self.folder, "resume", self.ok), 0)
        self.assertEqual(tasks.run_queue(self.folder, "resume", self.ok), 0)
        self.assertEqual(self.called, list(tasks.STEPS))
        self.assertFalse((self.folder / "PAUSE").exists())

    def test_failure_continues_and_resume_only_retries_failed(self):
        def failing(key, log):
            self.ok(key, log)
            if key == "types":
                raise FileNotFoundError("missing tsc")
            return int(key == "vitest")

        self.assertEqual(tasks.run_queue(self.folder, runner=failing), 1)
        self.assertEqual(self.called, list(tasks.STEPS))
        state = tasks.read_state(self.folder)
        self.assertEqual(state["status"], "failed")
        self.assertEqual(state["results"]["assets"]["status"], "passed")
        self.assertEqual(tasks.run_queue(self.folder, "resume", self.ok), 0)
        self.assertEqual(self.called[4:], ["types", "vitest"])
        self.assertEqual(tasks.run_queue(self.folder, "run", self.ok), 0)
        self.assertEqual(self.called[6:], list(tasks.STEPS))

    def test_skipped_integration_is_not_full_pass(self):
        def skipped(key, log):
            log.write_text("OK (skipped=6)\n", encoding="utf-8")
            return 0
        self.assertEqual(tasks.run_queue(self.folder, runner=skipped), 1)
        state = tasks.read_state(self.folder)
        self.assertEqual(state["results"]["python"]["status"], "incomplete")
        self.assertEqual(tasks.run_queue(self.folder, "resume", self.ok), 0)
        self.assertEqual(self.called, ["python"])

    def test_interrupt_restarts_only_unfinished_step(self):
        def interrupt(key, log):
            if key == "types":
                raise KeyboardInterrupt
            return self.ok(key, log)
        self.assertEqual(tasks.run_queue(self.folder, runner=interrupt), 2)
        self.assertEqual(tasks.run_queue(self.folder, "resume", self.ok), 0)
        self.assertEqual(self.called, list(tasks.STEPS))

    def test_exclusive_lock_allows_status_and_pause(self):
        with tasks.exclusive(self.folder):
            with self.assertRaises(RuntimeError):
                tasks.run_queue(self.folder, "resume", self.ok)
            self.assertEqual(tasks.run_queue(self.folder, "pause"), 0)
            self.assertEqual(tasks.run_queue(self.folder, "status"), 0)
        self.assertEqual(tasks.run_queue(self.folder, "resume", self.ok), 0)

    def test_state_corruption_requires_explicit_restart(self):
        (self.folder / "state.json").write_text('{"version":2}', encoding="utf-8")
        with self.assertRaises(ValueError):
            tasks.run_queue(self.folder, "resume", self.ok)
        self.assertEqual(tasks.run_queue(self.folder, "restart", self.ok), 0)
        self.assertEqual(self.called, list(tasks.STEPS))

    def test_frontend_commands_use_existing_offline_tools(self):
        with patch.object(tasks.subprocess, "run") as proc, patch.object(Path, "is_file", return_value=True):
            tasks.execute("types", self.folder / "types.log")
            tasks.execute("vitest", self.folder / "vitest.log")
        types, vitest = proc.call_args_list
        self.assertEqual(types.args[0][1:], ["-p", "tsconfig.app.json"])
        self.assertEqual(vitest.args[0][1:], ["run", "--config", "vite.tracker.config.ts"])
        for call in types, vitest:
            self.assertEqual(call.kwargs["cwd"], tasks.UI)
            self.assertEqual(call.kwargs["env"]["npm_config_offline"], "true")
            self.assertNotIn("shell", call.kwargs)

    def test_only_referenced_assets_count(self):
        page = self.folder / "tracker.html"
        page.write_text('__SESSION_KEY__ <script src="/assets/a.js"></script><link href="/assets/b.css">')
        assets = self.folder / "assets"
        assets.mkdir()
        (assets / "old.js").write_text("old")
        (assets / "b.css").write_text("style")
        with self.assertRaises(ValueError):
            tasks.inspect_dist(self.folder)
        (assets / "a.js").write_text("ok")
        self.assertEqual(tasks.inspect_dist(self.folder), ["tracker.html", "a.js", "b.css"])

    def test_table_and_headquarters_images_are_required_when_referenced(self):
        (self.folder / "tracker.html").write_text(
            '__SESSION_KEY__ <script src="/assets/a.js"></script><link href="/assets/b.css">')
        assets = self.folder / "assets"
        assets.mkdir()
        (assets / "a.js").write_text("ok")
        (assets / "b.css").write_text(
            '.mat{background:url(/assets/wood-1.svg)} .fort{background:url("/assets/map-1.svg")}')
        (assets / "wood-1.svg").write_text("<svg/>")
        with self.assertRaisesRegex(ValueError, "map-1"):
            tasks.inspect_dist(self.folder)
        (assets / "map-1.svg").write_text("<svg/>")
        self.assertEqual(tasks.inspect_dist(self.folder)[-2:], ["wood-1.svg", "map-1.svg"])


if __name__ == "__main__":
    unittest.main()
