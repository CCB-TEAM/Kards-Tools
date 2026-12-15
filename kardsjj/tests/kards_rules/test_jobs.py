"""Offline integration checks. All test databases and locks stay in temp folders."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from kards_rules import jobs
from kards_rules.jobs import JobQueue, RetryableError
from kards_rules.versions import VersionStore, affected


class LocalDatabase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "进度" / "tasks.sqlite"

    def queue(self, run_id="trial"):
        return JobQueue(self.db, run_id)

    def child(self, source):
        code = ("import sys, os\nsys.path.insert(0, sys.argv[1])\n"
                "from kards_rules.jobs import JobQueue, BusyError\n"
                "q=JobQueue(sys.argv[2], 'trial')\n" + source)
        return subprocess.run([sys.executable, "-X", "utf8", "-B", "-c", code,
                               str(SCRIPTS), str(self.db)], capture_output=True, timeout=20)


class QueueTests(LocalDatabase):
    def test_failed_first_pause_restart_resume_without_duplicates(self):
        batch = {"first": {"id": 1}, "second": {"id": 2}}
        with self.queue() as q:
            self.assertFalse(q.status()["complete"])
            self.assertEqual(q.enqueue(batch), 2)
            self.assertEqual(q.enqueue(batch), 0)
            def first(key, payload):
                q.pause()
                raise ValueError("unknown call")
            self.assertEqual(q.run(first)["failed"], 1)
        with self.queue() as reopened:
            before = reopened.run(lambda *_: self.fail("paused"))
            self.assertEqual((before["state"], before["pending"]), ("paused", 1))
            reopened.resume()
            status = reopened.run(lambda key, p: {"id": p["id"]})
            self.assertTrue(status["complete"])
            self.assertEqual((status["total"], status["done"], status["failed"]), (2, 1, 1))
            a, b = reopened.rows()
            self.assertIn("unknown call", a["error"])
            self.assertEqual(b["result"], {"id": 2})
            self.assertEqual(reopened.retry_failed(), 1)
            reopened.run(lambda key, p: p)
            self.assertEqual([j["attempts"] for j in reopened.rows()], [2, 1])
            self.assertEqual([e["key"] for e in reopened.errors()], ["first"])
        with self.queue("other") as another:
            self.assertEqual(another.status()["total"], 0)
            self.assertEqual(another.enqueue(batch), 2)

    def test_rejection_does_not_leave_half_batch(self):
        with self.queue() as q:
            q.enqueue({"A": {"a": 1, "b": 2}})
            self.assertEqual(q.enqueue({"A": {"b": 2, "a": 1}}), 0)
            with self.assertRaises(ValueError):
                q.enqueue({"B": {}, "A": {"a": 3}})
            self.assertEqual([x["key"] for x in q.rows()], ["A"])

    def test_other_process_can_pause_but_cannot_claim_in_flight_work(self):
        with self.queue() as q:
            q.enqueue({"first": 1, "second": 2})
            child_results = []
            def work(key, data):
                child_results.append(self.child("""
try:
    q.run(lambda key,payload: {})
except BusyError:
    assert q.status()['running'] == 1
    q.pause()
else:
    sys.exit(12)
q.close()
"""))
                return data
            status = q.run(work)
            self.assertEqual(len(child_results), 1)
            self.assertEqual(child_results[0].returncode, 0, child_results[0].stderr)
            self.assertEqual((status["state"], status["done"], status["pending"]), ("paused", 1, 1))
            q.stop()
            self.assertEqual(q.run(work)["state"], "stopped")
            q.resume()
            self.assertEqual(q.run(lambda *args: 2)["done"], 2)

    def test_abrupt_exit_during_second_callback(self):
        with self.queue() as q:
            q.enqueue({"first": 1, "second": 2, "third": 3})
        process = self.child("""
def crash(key, value):
    if value == 2:
        os._exit(17)
    return value
q.run(crash)
""")
        self.assertEqual(process.returncode, 17, process.stderr)
        with self.queue() as q:
            self.assertEqual(q.status()["running"], 1)
            self.assertEqual(q.run(lambda k, p: p)["done"], 3)
            self.assertEqual([a["attempts"] for a in q.rows()], [1, 2, 1])
            self.assertEqual([a["result"] for a in q.rows()], [1, 2, 3])

    def test_simultaneous_submitters_neither_skip_nor_duplicate_work(self):
        source = """
import time
from pathlib import Path
folder = Path(sys.argv[2]).parent
(folder / f'ready-{os.getpid()}').touch()
until = time.monotonic() + 10
while len(list(folder.glob('ready-*'))) < 4:
    if time.monotonic() > until:
        sys.exit(24)
    time.sleep(.01)
q.enqueue({str(i): i for i in range(40)})
try:
    q.run(lambda key, payload: payload * 2)
except BusyError:
    pass
q.close()
"""
        with ThreadPoolExecutor(max_workers=4) as pool:
            for process in pool.map(self.child, [source] * 4):
                self.assertEqual(process.returncode, 0, process.stderr)
        with self.queue() as q:
            self.assertEqual(q.status()["done"], 40)
            self.assertEqual({j["key"]: (j["attempts"], j["result"]) for j in q.rows()},
                             {str(i): (1, i * 2) for i in range(40)})

    def test_nonrecoverable_and_transient_errors_are_isolated(self):
        order = []
        def work(key, value):
            order.append(key)
            if key == "recover" and order.count(key) == 1:
                raise RetryableError("pending")
            if key == "persistent":
                raise OSError("gone")
            if key == "invalid":
                return float("nan")
            return value
        with self.queue() as q:
            q.enqueue({"recover": 1, "persistent": 2, "invalid": 3, "other": 4})
            self.assertEqual(q.run(work, limit=1, retries=1)["pending"], 4)
            self.assertEqual(q.run(work, retries=1)["done"], 2)
            self.assertEqual(order[:4], ["recover", "persistent", "invalid", "other"])
            self.assertEqual([a["attempts"] for a in q.rows()], [2, 2, 1, 1])
            self.assertEqual([a["status"] for a in q.rows()], ["done", "failed", "failed", "done"])
            self.assertEqual(len(q.errors()), 4)

    def test_resource_pause_and_interrupt(self):
        with self.queue() as q:
            q.enqueue({"A": "unchanged"})
            progress = q.run(lambda *_: 1, guard=lambda: "hot")
            self.assertEqual((progress["reason"], progress["pending"]), ("hot", 1))
            q.resume()
            def interrupt(*args):
                raise KeyboardInterrupt
            with self.assertRaises(KeyboardInterrupt):
                q.run(interrupt)
            self.assertEqual(q.status()["pending"], 1)
            self.assertTrue(q.run(lambda *_: True)["complete"])

    def test_stop_beats_simultaneous_resource_pause(self):
        def stop_during_probe():
            with self.queue() as controller:
                controller.stop()
            return "warm"
        with self.queue() as q:
            q.enqueue({"one": 1})
            status = q.run(lambda *_: 0, guard=stop_during_probe)
            self.assertEqual(status["state"], "stopped")
            self.assertEqual(status["pending"], 1)

    @unittest.skipUnless(os.name == "nt", "Windows thermal zone")
    def test_sensor_reporting_overheat(self):
        with self.queue() as q, patch.object(jobs, "_thermal_zone", return_value=91.0):
            q.enqueue({"A": 0})
            status = q.run(lambda *_: 0)
            self.assertIn("91.0", status["reason"])
            self.assertEqual(status["state"], "paused")
            self.assertEqual(q.rows()[0]["attempts"], 0)


class ConcurrentQueueTests(LocalDatabase):
    def setUp(self):
        super().setUp()
        self.check = self.enterContext(patch.object(jobs, "resource_check", return_value=None))

    def test_bounds_serial_compatibility_and_zero_limit(self):
        with self.queue() as q:
            q.enqueue({"only": 0})
            for value in (False, 0, -1, 9, 1.5, "3"):
                with self.assertRaises(ValueError):
                    q.run(lambda *_: 0, workers=value)
            with self.assertRaises(ValueError):
                q.run(lambda *_: 0, workers=2, limit=1.5)
            self.assertEqual(q.run(lambda *_: 0, workers=8, limit=0)["attempts_this_run"], 0)
            self.assertEqual(q.rows()[0]["attempts"], 0)
            q.run(lambda *_: threading.get_ident())
            self.assertEqual(q.rows()[0]["result"], threading.get_ident())

    def test_parallel_handlers_but_only_one_database_thread(self):
        ready = threading.Barrier(3, timeout=4)
        owner = threading.get_ident()
        sql_threads = set()
        def work(key, value):
            ready.wait()
            return {"value": value, "thread": threading.get_ident()}
        with self.queue() as q:
            q.enqueue({str(n): n for n in range(12)})
            q.db.set_trace_callback(lambda sql: sql_threads.add(threading.get_ident()))
            status = q.run(work, workers=3)
            self.assertEqual((status["done"], status["attempts_this_run"]), (12, 12))
            rows = q.rows()
            handlers = {item["result"]["thread"] for item in rows}
            self.assertNotIn(owner, handlers)
            self.assertEqual(len(handlers), 3)
            self.assertEqual(sql_threads, {owner})
            self.assertEqual([item["result"]["value"] for item in rows], list(range(12)))

    def test_limit_counts_every_claim_including_retries_and_failures(self):
        tried = threading.Event()
        def work(key, value):
            if value == 0 and not tried.is_set():
                tried.set()
                raise RetryableError("transient")
            if value == 1:
                raise OSError("persistent")
            if value == 2:
                raise ValueError("invalid")
            if value == 3:
                return float("nan")
            return value
        with self.queue() as q:
            q.enqueue({str(n): n for n in range(5)})
            for limit in (2, 4, 1):
                before = sum(item["attempts"] for item in q.rows())
                result = q.run(work, workers=5, retries=1, limit=limit)
                self.assertEqual(result["attempts_this_run"], limit)
                self.assertEqual(sum(item["attempts"] for item in q.rows()), before + limit)
                self.assertEqual(result["running"], 0)
            self.assertTrue(result["complete"])
            self.assertEqual([r["attempts"] for r in q.rows()], [2, 2, 1, 1, 1])
            self.assertEqual([r["status"] for r in q.rows()], ["done", "failed", "failed", "failed", "done"])
            self.assertEqual(len(q.errors()), 5)

    def test_delayed_retry_runs_while_other_callback_is_still_busy(self):
        first, released = threading.Event(), threading.Event()
        def work(key, payload):
            if key == "slow":
                if not released.wait(3):
                    raise ValueError("starved retry")
            elif not first.is_set():
                first.set()
                raise RetryableError("try later")
            else:
                released.set()
            return payload
        with self.queue() as q:
            q.enqueue({"slow": 0, "retry": 1})
            result = q.run(work, workers=2)
            self.assertEqual((result["done"], result["attempts_this_run"]), (2, 3))

    def test_other_process_can_pause_and_stop_with_three_in_flight(self):
        with self.queue() as q:
            q.enqueue({str(n): n for n in range(10)})
            for action, expected, count in (("pause", "paused", 3), ("stop", "stopped", 6)):
                entered = threading.Barrier(3, timeout=5)
                released = threading.Event()
                def work(key, value):
                    if entered.wait() == 0:
                        try:
                            child = self.child(f"assert q.status()['running'] == 3\nq.{action}()\nq.close()")
                            if child.returncode:
                                raise ValueError(child.stderr)
                        finally:
                            released.set()
                    elif not released.wait(5):
                        raise ValueError("control timeout")
                    return value
                result = q.run(work, workers=3)
                self.assertEqual((result["state"], result["done"], result["running"]), (expected, count, 0))
                self.assertEqual(result["attempts_this_run"], 3)
                q.resume()
            self.assertEqual(q.run(lambda k, v: v, workers=3)["done"], 10)
            self.assertEqual([item["attempts"] for item in q.rows()], [1] * 10)

    def test_resource_pause_drains_started_callbacks_only(self):
        self.check.side_effect = [None, None, "low memory"]
        with self.queue() as q:
            q.enqueue({str(n): n for n in range(10)})
            result = q.run(lambda k, v: v, workers=8)
            self.assertEqual((result["state"], result["reason"]), ("paused", "low memory"))
            self.assertEqual((result["done"], result["pending"], result["running"]), (2, 8, 0))
            self.assertEqual(result["attempts_this_run"], 2)

    def test_keyboard_interrupt_preserves_other_in_flight_results(self):
        entered = threading.Barrier(3, timeout=5)
        def work(key, value):
            entered.wait()
            if value == 0:
                raise KeyboardInterrupt()
            return value
        with self.queue() as q:
            q.enqueue({str(n): n for n in range(4)})
            with self.assertRaises(KeyboardInterrupt):
                q.run(work, workers=3, limit=3)
            self.assertEqual([r["status"] for r in q.rows()], ["pending", "done", "done", "pending"])
        with self.queue() as q:
            self.assertEqual(q.run(lambda k, v: v, workers=3)["done"], 4)
            self.assertEqual([r["attempts"] for r in q.rows()], [2, 1, 1, 1])

    def test_process_death_recovers_every_claim_and_no_completed_task(self):
        with self.queue() as q:
            q.enqueue({str(n): n for n in range(6)})
            q.run(lambda k, v: v, workers=3, limit=1)
        child = self.child("""
import threading
entered = threading.Barrier(3, timeout=5)
def crash(key, value):
    if entered.wait() == 0:
        os._exit(18)
    threading.Event().wait(5)
q.run(crash, workers=3)
""")
        self.assertEqual(child.returncode, 18, child.stderr)
        with self.queue() as q:
            self.assertEqual(q.status()["running"], 3)
            result = q.run(lambda k, v: v, workers=3)
            self.assertEqual((result["done"], result["attempts_this_run"]), (6, 5))
            self.assertEqual([r["attempts"] for r in q.rows()], [1, 2, 2, 2, 1, 1])


class VersionTests(LocalDatabase):
    @staticmethod
    def candidate():
        return dict(build="27198077", grades={"A": "blue", "B": "blue"},
                    rules={"A": {"seed": 1}, "B": {"seed": 2}},
                    fingerprints={"A": "a1", "B": "b1", "helper": "h1", "move": "m1", "X": "x1"},
                    dependencies={"A": ["helper"], "helper": ["move"], "B": ["move"]},
                    required={"A": ["valid", "invalid"], "B": ["valid"]},
                    checks={"valid": True, "invalid": True})

    def test_candidate_survives_interruption_before_and_during_selection(self):
        args = self.candidate()
        with VersionStore(self.db) as v:
            first = v.publish("v1", **args)
            args["fingerprints"]["move"] = "m2"
            staged = v.publish("v2", **args, activate=False)
            self.assertEqual(v.current(), first)
            self.assertTrue(staged["accepted"])
            self.assertEqual(staged, v.publish("v2", **args))
            self.assertEqual(v.current(), first)
            with self.assertRaises(ValueError):
                v.rollback("v2")
        with VersionStore(self.db) as v:
            self.assertEqual(v.get("v2"), staged)
            original_choose = v._choose
            def crash(*args):
                original_choose(*args)
                raise KeyboardInterrupt()
            with patch.object(v, "_choose", side_effect=crash), self.assertRaises(KeyboardInterrupt):
                v.activate("v2")
            self.assertEqual(v.current(), first)
        with VersionStore(self.db) as v:
            self.assertTrue(v.activate("v2"))
            self.assertTrue(v.activate("v2"))
            self.assertEqual(v.current(), staged)
            self.assertEqual([x["version_id"] for x in v.history()], ["v1", "v2"])

    def test_new_selection_and_manual_rollback_beat_late_activation(self):
        args = self.candidate()
        with VersionStore(self.db) as v:
            v.publish("v1", **args)
            v.publish("later", **args, activate=False)
            v.publish("v2", **args, activate=False)
            self.assertTrue(v.activate("v2"))
            self.assertFalse(v.activate("later"))
            v.rollback("v1")
            self.assertFalse(v.activate("v2"))
            self.assertFalse(v.activate("later"))
            self.assertEqual(v.current()["version_id"], "v1")
            self.assertEqual(len(v.history()), 3)

    def test_no_current_until_one_candidate_wins_concurrent_activation(self):
        with VersionStore(self.db) as v:
            for key in ("first", "second"):
                v.publish(key, **self.candidate(), activate=False)
            self.assertIsNone(v.current())
        barrier = threading.Barrier(2, timeout=4)
        def activate(name):
            with VersionStore(self.db) as v:
                barrier.wait()
                return v.activate(name)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(activate, ["first", "second"]))
        with VersionStore(self.db) as v:
            self.assertEqual(sum(results), 1)
            self.assertEqual(len(v.history()), 1)
            self.assertEqual(v.current()["version_id"], "first" if results[0] else "second")

    def test_failed_untrusted_or_changed_inputs_cannot_be_selected(self):
        args = self.candidate()
        with VersionStore(self.db) as v:
            first = v.publish("v1", **args)
            failed = self.candidate()
            failed["checks"]["valid"] = False
            v.publish("bad", **failed, activate=False)
            for version in ("unknown", "bad"):
                with self.assertRaises(ValueError):
                    v.activate(version)
            v.publish("next", **args, activate=False)
            args["build"] = "27198078"
            with self.assertRaises(ValueError):
                v.publish("next", **args, activate=False)
            v.db.execute("UPDATE jj_versions SET report='{}' WHERE version_id='next'")
            with self.assertRaisesRegex(ValueError, "校验失败"):
                v.activate("next")
            self.assertEqual(v.current(), first)

    def test_indirect_change_retest_failed_candidate_and_rollback(self):
        args = self.candidate()
        with self.queue() as queue, VersionStore(self.db) as v:
            self.assertEqual(v.plan(args["fingerprints"], args["dependencies"]), set(args["fingerprints"]))
            self.assertIsNone(v.current())
            first = v.publish("v1", **args)
            self.assertTrue(first["accepted"])
            self.assertEqual(v.plan(args["fingerprints"], args["dependencies"]), set())
            args["fingerprints"]["move"] = "m2"
            changed = {"move", "helper", "A", "B"}
            self.assertEqual(v.plan(args["fingerprints"], args["dependencies"]), changed)
            args["checks"]["invalid"] = False
            args["rules"]["A"]["seed"] = 7
            failed = v.publish("fail", **args)
            self.assertFalse(failed["accepted"])
            self.assertEqual(set(failed["invalidated"]), changed)
            self.assertEqual(v.current(), first)
            self.assertEqual(v.get("fail"), failed)
            with self.assertRaises(ValueError):
                v.rollback("fail")
            with self.assertRaises(ValueError):
                v.publish("v1", **args)
            args["checks"]["invalid"] = True
            v.publish("v2", **args)
            self.assertEqual(v.current()["version_id"], "v2")
            self.assertEqual(v.get("v1")["rules"]["A"]["seed"], 1)
            self.assertEqual(v.get("v2")["rules"]["A"]["seed"], 7)
            v.rollback("v1")
            v.publish("v2", **args)  # Retry after an interrupted caller must not undo rollback.
            self.assertEqual(queue.status()["total"], 0)
        with VersionStore(self.db) as v:
            self.assertEqual(v.current()["version_id"], "v1")
            self.assertEqual([r["action"] for r in v.history()], ["publish", "publish", "rollback"])

    def test_removed_edges_and_cycles(self):
        self.assertEqual(affected(["X"], {"A": ["B"], "B": ["A", "X"], "C": ["D"]}), {"A", "B", "X"})
        args = self.candidate()
        with VersionStore(self.db) as v:
            v.publish("v1", **args)
            args["dependencies"]["helper"] = []
            self.assertEqual(v.plan(args["fingerprints"], args["dependencies"]), {"helper", "A"})
            self.assertEqual(v.plan(args["fingerprints"], args["dependencies"], build="2"),
                             set(args["fingerprints"]))

    def test_rule_changed_without_sources_and_corruption_is_not_hidden(self):
        args = self.candidate()
        with VersionStore(self.db) as v:
            v.publish("v1", **args)
            args["rules"]["A"]["seed"] = 3
            self.assertEqual(v.publish("v2", **args)["invalidated"], ["A"])
            v.db.execute("UPDATE jj_versions SET report='{}' WHERE version_id='v2'")
            with self.assertRaisesRegex(ValueError, "校验失败"):
                v.current()
            v.rollback("v1")
            self.assertEqual(v.current()["version_id"], "v1")

    def test_interruption_between_insert_and_activation_is_atomic(self):
        with VersionStore(self.db) as v:
            original = v.publish("v1", **self.candidate())
            with patch.object(v, "_choose", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                v.publish("v2", **self.candidate())
        with VersionStore(self.db) as v:
            self.assertIsNone(v.get("v2"))
            self.assertEqual(v.current(), original)

    def test_empty_unknown_or_inferred_inputs_never_activate(self):
        with VersionStore(self.db) as v:
            for i, change in enumerate([
                {"build": None}, {"rules": {}}, {"required": {}}, {"checks": {"valid": True}},
                {"checks": {"valid": True, "invalid": 1}}, {"fingerprints": {"A": "a", "B": "b"}},
                {"grades": {"A": "yellow", "B": "blue"}}, {"grades": {"A": "green", "B": "blue"}},
                {"grades": {"A": "blue", "B": "blue", "move": "red"}},
            ]):
                with self.subTest(change=change):
                    outcome = v.publish(str(i), **(self.candidate() | change))
                    self.assertFalse(outcome["accepted"])
                    self.assertTrue(outcome["reasons"])
                    self.assertIsNone(v.current())

    def test_independent_evidence_is_per_scope_and_build(self):
        args = self.candidate()
        args["grades"]["A"] = "green"
        proof = dict(build="27198076", independent=True, matched=True, record_sha256="a" * 64)
        with VersionStore(self.db) as v:
            self.assertFalse(v.publish("old", **args, live_evidence={"A": proof})["accepted"])
            proof["build"] = args["build"]
            self.assertFalse(v.publish("mismatch", **args, live_evidence={"B": proof})["accepted"])
            self.assertTrue(v.publish("match", **args, live_evidence={"A": proof})["accepted"])
            self.assertEqual(v.current()["grades"], {"A": "green", "B": "blue"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
