"""Foreground watcher tests with real locks, queue, files and synthetic batch inputs."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import worker
from kards_rules.jobs import BusyError, JobQueue
from kards_rules.storage import digest, read, save


class WatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.manifest = root / "steamapps/appmanifest_544810.acf"
        self.home = root / "offline"
        self.data = root / "本地 进度"
        self.build = "111"
        self.results = []
        self.scan_start = threading.Event()
        self.scan_ready = threading.Event()
        self.scan_ready.set()
        self.sources = self.enterContext(patch.object(worker, "check_sources", side_effect=self.source))
        self.batch = self.enterContext(patch.object(worker, "run_batch", side_effect=self.simulate))
        self.guard = self.enterContext(patch.object(worker, "resource_check", return_value=None))
        self.code = self.enterContext(patch.object(worker, "code_identity", return_value={"test": "1"}))
        self.enterContext(patch.object(worker, "POLL", 0.03))

    def source(self, manifest, home, *, previous, online):
        changed = previous and previous["steam"]["build"] != self.build
        return dict(local_ok=True, steam={"build": self.build, "ok": True}, klink={"ok": True},
                    fingerprints={"steam.build": self.build}, changes=["steam.build"] if changed else [],
                    errors=["offline"] if online else [])

    def simulate(self, manifest, home, root, *, seed, log, refresh, online, force_tag):
        self.scan_start.set()
        if not self.scan_ready.wait(3):
            raise RuntimeError("test scan stalled")
        key = self.build + "-" + digest([self.build, seed])[:20]
        with JobQueue(root / "tasks.sqlite3", key) as q:
            q.enqueue({"a": 1, "b": 2})
            save(root / "active.json", dict(run_id=key, phase="inspect"))
            if getattr(self, "wait_for_pause", False):
                self.wait_for(lambda: q.status()["state"] == "paused")
                self.wait_for_pause = False
            def task(name, value):
                if getattr(self, "interrupt", False) and name == "b":
                    self.interrupt = False
                    raise KeyboardInterrupt()
                self.results.append((key, name))
                return {"id": name, "value": value}
            progress = q.run(task)
            if not progress["complete"]:
                return {"progress": progress}
        report = dict(run_id=key, build=self.build, cards=[{"id": "trial", "grade":"yellow"}],
                      summary={"total": 1}, failed_tasks={})
        save(root / self.build / key / "report.json", report, immutable=True)
        save(root / "active.json", dict(run_id=key, phase="complete"))
        return report

    def watch(self, *, cycles=1, interval=0, **kwargs):
        return worker.watch(self.manifest, self.home, self.data, cycles=cycles, interval=interval, **kwargs)

    def wait_for(self, condition):
        end = time.monotonic() + 5
        while not condition():
            if time.monotonic() > end:
                self.fail("wait timed out")
            time.sleep(.01)

    def test_unchanged_cycles_skip_batch_but_new_build_triggers_new_page(self):
        first = self.watch(cycles=2)
        self.assertEqual((first["checks"], first["batches"], first["phase"]), (2, 1, "finished"))
        self.assertFalse(first["running"])
        self.assertTrue(Path(first["viewer"]).is_file())
        self.assertTrue(all(not request.kwargs["online"] for request in self.sources.call_args_list))
        self.assertEqual(self.watch()["batches"], 1)
        self.build = "112"
        latest = self.watch(online=True)
        self.assertEqual((latest["checks"], latest["batches"]), (4, 2))
        self.assertTrue(self.batch.call_args.kwargs["refresh"])
        self.assertFalse(self.batch.call_args.kwargs["online"])
        self.assertEqual(latest["source_errors"], ["offline"])
        self.assertNotEqual(latest["viewer"], first["viewer"])
        self.assertTrue(Path(first["viewer"]).is_file())
        self.assertTrue(Path(latest["viewer"]).is_file())

    def test_stop_issued_during_resource_check_has_priority(self):
        def overheated(root):
            self.assertEqual(worker.control(root, "stop")["state"], "stopped")
            return "hot"
        self.guard.side_effect = overheated
        final = self.watch()
        self.assertEqual((final["state"], final["phase"]), ("stopped", "stopped"))
        self.assertNotEqual(final["reason"], "hot")
        self.batch.assert_not_called()

    def test_paused_foreground_batch_requires_original_seed_and_safe_resources(self):
        self.wait_for_pause = True
        with ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(self.watch, seed=781)
            self.wait_for(lambda: (self.data / "active.json").is_file())
            worker.control(self.data, "pause")
            result = running.result(timeout=4)
        self.assertEqual(result["state"], "paused")
        key = result["pending_run_id"]
        with JobQueue(self.data / "tasks.sqlite3", key) as queue:
            with self.assertRaisesRegex(ValueError, "781"):
                self.watch(seed=1)
            self.assertEqual(queue.status()["state"], "paused")
            self.guard.return_value = "hot"
            self.assertEqual(self.watch(seed=781)["reason"], "hot")
            self.assertEqual(queue.status()["state"], "paused")
            self.guard.return_value = None
            self.assertEqual(self.watch(seed=781)["last_run_id"], key)
            self.assertEqual(queue.status()["done"], 2)
        self.assertEqual([k for _, k in self.results], ["a", "b"])

    def test_unrelated_fresh_or_seeded_cli_queue_is_preserved_and_recoverable(self):
        self.watch()
        for n, (seed, tag) in enumerate(((worker.SEED, "fresh-tag"), (916, ""))):
            settings = self.data / "settings.json"
            save(settings, dict(seed=seed, tag=tag, manifest=str(self.manifest), home=str(self.home)))
            key = self.build + "-" + digest([seed, tag, n])[:20]
            pointer = self.data / "active.json"
            save(pointer, dict(run_id=key, phase="evaluate"))
            before = (settings.read_bytes(), pointer.read_bytes())
            with JobQueue(self.data / "tasks.sqlite3", key) as queue:
                queue.enqueue({"remaining": 1})
                queue.pause()
                with self.assertRaisesRegex(ValueError, "resume"):
                    self.watch()
                self.assertFalse(worker.is_running(self.data))
                self.assertEqual(queue.status()["state"], "paused")
                self.assertEqual(before, (settings.read_bytes(), pointer.read_bytes()))
                # The owning CLI can still resume with the exact settings and ID.
                self.assertEqual(read(settings)["seed"], seed)
                queue.resume()
                self.assertEqual(queue.run(lambda k, v: v)["done"], 1)
                save(pointer, dict(run_id=key, phase="complete"))
        self.assertEqual(self.batch.call_count, 1)

    def test_late_pause_relay_cannot_undo_newer_resume_or_stop(self):
        self.watch()
        key = self.build + "-" + "e"*20
        with JobQueue(self.data / "tasks.sqlite3", key) as queue:
            queue.enqueue({"remaining": 1})
            save(self.data / "active.json", dict(run_id=key, phase="evaluate"))
            worker._record(self.data, pending_run_id=key)
            for action, expected in (("resume", "active"), ("stop", "stopped")):
                worker.control(self.data, "pause")
                old = worker._record(self.data)["_command"]
                worker.control(self.data, action)
                self.assertIsNone(worker._forward(self.data, "pause", old))
                self.assertEqual(queue.status()["state"], expected)

    def test_cache_verifies_full_report_and_rebuilds_without_a_saved_digest(self):
        result = self.watch()
        report = Path(result["viewer"]).parent / "report.json"
        raw = report.read_bytes()
        self.assertEqual(worker._record(self.data)["_report_sha256"], hashlib.sha256(raw).hexdigest())
        original_read = Path.read_bytes
        def avoid_full_read(path):
            if path == report:
                raise AssertionError("cache used a non-streaming read")
            return original_read(path)
        with patch.object(Path, "read_bytes", avoid_full_read):
            self.assertIsNone(self.watch()["last_error"])
        self.assertEqual(self.batch.call_count, 1)
        worker._record(self.data, _report_sha256=None)
        self.assertIsNone(self.watch()["last_error"])
        self.assertEqual(self.batch.call_count, 2)
        stamp = report.stat()
        changed = raw.replace(b"trial", b"other")
        self.assertNotEqual(raw, changed)
        report.write_bytes(changed)
        os.utime(report, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        latest = self.watch()
        self.assertEqual(self.batch.call_count, 3)
        self.assertTrue(latest["last_error"])  # Our fake pipeline refuses to overwrite.
        self.assertEqual(report.read_bytes(), changed)

    def test_catalog_missing_only_explicit_online_attempts_once_then_runs_offline(self):
        missing = self.source(None, None, previous=None, online=False)
        missing["steam"].update(ok=False, catalog_available=False)
        missing.update(local_ok=False, errors=["Steam missing"], upstream={})
        self.sources.side_effect = lambda *a, **kw: missing
        failure = dict(ok=False, status="error", build=self.build, reason="network unavailable")
        with patch.object(worker, "ensure_catalog", return_value=failure) as ensure:
            result = self.watch(cycles=2)
            self.assertEqual(result["batches"], 1)
            ensure.assert_not_called()
            result = self.watch(cycles=3, online=True, seed=17)
            ensure.assert_called_once()
            self.assertTrue(ensure.call_args.kwargs["online"])
            self.assertEqual(result["catalog_update"], failure)
            self.assertEqual(result["batches"], 2)
            self.assertIsNone(result["last_error"])
            self.assertFalse(self.batch.call_args.kwargs["online"])
            self.assertTrue(Path(result["viewer"]).exists())
            missing["fingerprints"]["steam.pak"] = "changed"
            self.watch(online=True, seed=17)
            self.assertEqual(ensure.call_count, 2)

    def test_new_catalog_refreshes_local_identity_without_repeating_online_check(self):
        previous = self.watch()
        missing = self.source(None, None, previous=None, online=False)
        missing["steam"].update(ok=False, catalog_available=False)
        missing.update(local_ok=False, errors=["Steam missing", "public SHA unavailable"],
                       upstream={"a": {"status": "error"}}, changes=["upstream.a"])
        added = self.source(None, None, previous=None, online=False)
        added["steam"]["catalog_available"] = True
        added["fingerprints"]["steam.catalog"] = "hash"
        added["changes"] = ["steam.catalog"]
        self.sources.reset_mock()
        self.sources.side_effect = [missing, added]
        success = dict(ok=True, status="added", build=self.build, reason="catalog added")
        with patch.object(worker, "ensure_catalog", return_value=success) as ensure:
            result = self.watch(online=True)
        ensure.assert_called_once()
        self.assertEqual(result["batches"], previous["batches"] + 1)
        self.assertEqual([call.kwargs["online"] for call in self.sources.call_args_list], [True, False])
        self.assertEqual(result["catalog_update"], success)
        self.assertEqual(result["changes"], ["steam.catalog", "upstream.a"])
        self.assertEqual(result["source_errors"], ["public SHA unavailable"])
        self.assertTrue(self.batch.call_args.kwargs["refresh"])
        self.assertFalse(self.batch.call_args.kwargs["online"])

    def test_pause_before_batch_pointer_resume_and_stop_singleton(self):
        self.scan_ready.clear()
        self.wait_for_pause = True
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(self.watch, cycles=None, interval=30)
            try:
                self.assertTrue(self.scan_start.wait(3))
                self.assertTrue(worker.is_running(self.data))
                with self.assertRaises(BusyError):
                    self.watch()
                self.assertEqual(worker.control(self.data, "pause")["state"], "paused")
                self.scan_ready.set()
                self.wait_for(lambda: worker.control(self.data)["phase"] == "paused")
                self.assertEqual(self.results, [])
                worker.control(self.data, "resume")
                self.wait_for(lambda: worker.control(self.data)["last_run_id"])
            finally:
                self.scan_ready.set()
                if worker.is_running(self.data):
                    worker.control(self.data,"stop")
            result = job.result(timeout=3)
        self.assertEqual(result["phase"], "stopped")
        self.assertFalse(worker.is_running(self.data))
        self.assertEqual([k for _,k in self.results], ["a", "b"])
        self.assertEqual(self.watch()["phase"], "finished")
        self.assertEqual([k for _,k in self.results], ["a", "b"])

    def test_stop_when_waiting_is_prompt(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(self.watch, cycles=None, interval=300)
            try:
                self.wait_for(lambda: worker.control(self.data)["phase"] == "waiting")
            finally:
                if worker.is_running(self.data):
                    worker.control(self.data, "stop")
            self.assertEqual(job.result(timeout=2)["checks"], 1)

    def test_keyboard_interruption_then_restart_reuses_completed_jobs(self):
        self.interrupt = True
        with self.assertRaises(KeyboardInterrupt):
            self.watch()
        self.assertEqual([k for _, k in self.results], ["a"])
        status = worker.control(self.data)
        self.assertEqual(status["phase"], "interrupted")
        self.assertFalse(status["running"])
        self.assertIsNone(self.watch()["last_error"])
        self.assertEqual([k for _, k in self.results], ["a", "b"])

    def test_error_and_incompatible_engine_preserve_last_result(self):
        valid = self.watch()
        self.sources.side_effect = RuntimeError("transient")
        pending = self.watch()
        self.assertEqual(pending["last_run_id"], valid["last_run_id"])
        self.assertIn("transient",pending["last_error"])
        broken = self.source(None,None,previous=None,online=False)
        broken["klink"]["ok"] = False
        broken["errors"] = ["invalid lock"]
        self.sources.side_effect = [broken]
        invalid = self.watch()
        self.assertIn("invalid lock", invalid["last_error"])
        self.assertEqual(invalid["batches"],1)
        self.sources.side_effect = self.source
        self.build = "333"
        fixed = self.watch()
        self.assertEqual(fixed["batches"],2)
        self.assertIsNone(fixed["last_error"])

    def test_resource_pause_and_parser_change(self):
        self.guard.return_value = "系统温区过高"
        paused = self.watch()
        self.assertEqual(paused["state"],"paused")
        self.assertIn("温区",paused["reason"])
        self.guard.return_value = None
        self.code.side_effect = [{"test": "old"}, {"test": "changed"}]
        broken = self.watch()
        self.assertIn("代码发生变化",broken["last_error"])
        self.batch.assert_not_called()

    def test_does_not_create_files_for_status_or_unsafe_paths(self):
        self.assertEqual(worker.control(self.data)["phase"], "not_started")
        self.assertFalse(self.data.exists())
        for invalid in (self.home/"output", self.manifest.parent/"common/KARDS/out",
                        "https://forbidden.invalid/out", r"\\remote\share"):
            with self.assertRaises(ValueError):
                worker.watch(self.manifest, self.home, invalid, cycles=1)
        for kwargs in (dict(interval=-1), dict(interval=0,cycles=None), dict(cycles=0),
                       dict(seed=-1),dict(seed=True),dict(interval=float("inf"))):
            with self.assertRaises(ValueError):
                self.watch(**kwargs)
        self.assertFalse(self.data.exists())
        self.assertFalse(self.home.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
