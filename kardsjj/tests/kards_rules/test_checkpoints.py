"""No game, KLink, or real queue is required. Fixtures only exist in temporary folders."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import checkpoints as cp, pipeline
from kards_rules.storage import ROOT, digest, fingerprint, read, save
from kards_rules.versions import VersionStore


def case(name, cost, swap):
    def state(points, units, zone="discard"):
        return dict(actor=1, kredits=points, zone=zone, units=[
            dict(id=key, owner=side, location=side+4, slot=i+1)
            for side, labels in enumerate(units, 1) for i, key in enumerate(labels)])
    left = 10 - cost
    trace = [dict(fn="PlayCard", target=None, site=None, state=state(left, ["A", "B"]))]
    if swap:
        trace += [dict(fn=cp.TAKE, target="A", site=[8, 83], state=state(left, ["", "BA"]))]
    after = state(left, ["B", "A"] if swap else ["AB", ""])
    trace += [dict(fn=cp.TAKE, target="B", site=[8, 137], state=deepcopy(after))]
    normal = dict(before=state(10, ["A", "B"], "hand"), trace=trace, after=after,
                  path=["not-for-archive"])
    return dict(id=name, cost=cost, sha256=digest(name), grade="yellow", normal=normal)


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project, self.data = self.root / "project", self.root / "reports"
        self.enterContext(patch.object(cp, "ROOT", self.project))
        self.code = {}
        for key in ("runtime", "demo", "pipeline", "deployment", "kernel/Deployment.cs",
                    "kernel/Program.cs", "experimental/Probe.csproj",
                    "event_scenes/probe.py", "selection_scenes/TestProbe.cs", "actions/Actions.cs",
                    "random_trials/RandomProbe.cs"):
            name = cp._source_path(key)
            content = (ROOT / cp.RUNTIME).read_bytes() if key == "runtime" else b"# local source\n"
            self.write(name, content)
            self.code[key] = fingerprint(content)
        self.write("tests/kards_rules/test_demo.py", b"# local fixture\n")
        self.write("tests/kards_rules/test_deployment.py", b"# no case-insensitive duplicate\n")
        for name in ("scripts/private.py", "scripts/kards_rules/secret.py",
                     "scripts/kards_rules/kernel/obj/source.cs", "scripts/kards_rules/kernel/SDK.dll",
                     "scripts/kards_rules/choices/bin/release.so", "game/game.pak", "BotData/cards.live.json",
                     "session.log", "tests/kards_rules/test_accounts.py"):
            self.write(name, b"not-for-archive")
        self.enterContext(patch.object(pipeline, "code_identity", return_value=self.code))
        self.sources = {key: digest(key) for key in cp.SOURCES}
        self.sources.update({"steam.build": "100", "account": "not-for-archive"})
        self.control = dict(
            build="100", seed=11, passed=True, live_games=0, common_primitive=cp.TAKE, grade="yellow",
            source=dict(steam_build="100", manifest_sha256=self.sources["steam.manifest"]),
            index_sha256=self.sources["klink.data.card-ir.json"],
            kernel=dict(dll_sha256=self.sources["klink.dll"], data_commit="a"*40,
                        cards_sha256=self.sources["klink.data.cards.live.json"],
                        driver_sha256=self.code["kernel/Program.cs"]),
            trace_sha256=digest("matrix"), cards={"card_event_first": case("card_event_first", 8, True),
                                                  "card_event_second": case("card_event_second", 10, False)})
        self.report = self.prepare()
        self.run_id = self.report["run_id"]

    def write(self, name, content):
        path = self.project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def prepare(self, accept=True):
        original = self.control
        inputs = dict(source=self.sources, code=self.code, seed=11, rerun="not-for-archive")
        run = "100-" + digest(inputs)[:20]
        rules = {cp.SCOPE: dict(action=cp.TAKE, ordinary_units_only=True, support_capacity=4,
                                preserve_lone_front=True, existing_cards_first=True)}
        checks = dict(boards=True, attempts=True, atomic=True, trace=True,
                      parity=True, source=True, complete=accept)
        fingerprints = {cp.SCOPE: digest(rules[cp.SCOPE]), "primitive": self.code["runtime"],
                        "contract": self.code["demo"], "fixtures": original["trace_sha256"],
                        "engine": digest(original["kernel"])}
        with VersionStore(self.data / "tasks.sqlite3") as db:
            db.publish(run, "100", rules=rules, grades={cp.SCOPE:"blue"}, fingerprints=fingerprints,
                       dependencies={}, required={cp.SCOPE:list(checks)}, checks=checks)
        report = dict(run_id=run, build="100", seed=11, control=original, inputs=inputs, live_games=0,
                      local_verified=True, failed_tasks={}, code=self.code,
                      primitive_version=dict(accepted=True, version_id=run), log="not-for-archive")
        report["report_digest"] = digest(report)
        save(self.data / "100" / run / "report.json", report, immutable=True, compact=True)
        return report

    def checkpoint(self):
        return cp.create_checkpoint(self.data, self.report)

    def test_content_addressed_no_raw_data_or_overwrites(self):
        first = self.checkpoint()
        self.assertEqual(first, self.checkpoint())
        path = self.data / "checkpoints" / (first["checkpoint_id"] + ".json")
        self.assertNotIn(b"not-for-archive", path.read_bytes())
        verified = cp.verify_checkpoint(self.data, self.run_id)
        self.assertTrue(verified["ok"] and verified["replayable"])
        self.assertFalse(verified["changed_files"])
        self.assertEqual(verified["sources"]["klink.dll"], self.sources["klink.dll"])
        path.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            cp.verify_checkpoint(self.data, first["checkpoint_id"])
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertEqual(path.read_text("utf-8"), "{}")

    def test_restore_into_empty_directory_without_current_code_or_database(self):
        info = self.checkpoint()
        identifier = info["checkpoint_id"]
        original = self.data / "checkpoints" / f"{identifier}.json"
        other = self.root / "portable"
        save(other / "checkpoints" / original.name, read(original), immutable=True, compact=True)
        with patch.object(cp, "ROOT", self.root / "missing"):
            target = self.root / "旧版本"
            target.mkdir()
            result = cp.restore_checkpoint(other, identifier, target)
            self.assertTrue(result["ok"])
            self.assertEqual((target / cp.RUNTIME).read_bytes(), (ROOT / cp.RUNTIME).read_bytes())
            self.assertEqual(len(list(target.rglob("*.*"))), info["files"])
            self.assertTrue((target / "tests/kards_rules/test_demo.py").is_file())
            self.assertTrue(cp.replay_control(other, identifier)["ok"])
            with self.assertRaisesRegex(ValueError, "空目录"):
                cp.restore_checkpoint(other, identifier, target)

    def test_old_algorithm_remains_independent_and_identifies_changed_source(self):
        self.checkpoint()
        self.write(cp.RUNTIME, b"raise RuntimeError('do not load me')\n")
        self.write("tests/kards_rules/test_pipeline.py", b"# a later test\n")
        old = cp.replay_control(self.data, self.run_id)
        self.assertTrue(old["ok"])
        self.assertEqual((old["steps"], old["matched"], old["total"]), (5, 2, 2))
        self.assertEqual((old["grade"], old["card_grade"]), ("blue", "yellow"))
        self.assertEqual(old["changed_files"], {cp.RUNTIME: dict(status="changed", first_line=1)})
        self.assertEqual(old["cards"]["card_event_first"]["after"]["kredits"], 2)
        self.assertEqual(old["cards"]["card_event_second"]["after"]["units"][1]["slot"], 2)

    def test_historical_record_probe_difference_and_first_mismatched_step(self):
        self.checkpoint()
        old = deepcopy(self.control)
        old["kernel"]["driver_sha256"] = "f" * 64
        path = self.data / "100" / f"control-{digest(old)[:16]}.json"
        save(path, old, immutable=True)
        replay = cp.replay_control(self.data, self.run_id, path)
        self.assertTrue(replay["ok"])
        self.assertEqual(replay["source_differences"], ["driver_sha256"])
        old["cards"]["card_event_first"]["normal"]["trace"][1]["state"]["units"][0]["slot"] += 1
        changed = cp.replay_control(self.data, self.run_id, old)
        self.assertFalse(changed["ok"])
        self.assertEqual(changed["first_difference"], dict(card="card_event_first", step=2, field="units"))
        self.assertTrue(changed["cards"]["card_event_second"]["matched"])
        old["cards"]["card_event_first"]["normal"]["trace"][1]["fn"] = "unknown_call"
        changed = cp.replay_control(self.data, self.run_id, old)
        self.assertEqual(changed["first_difference"]["field"], "fn")
        self.assertEqual(changed["matched"], 1)
        old["build"] = "101"
        with self.assertRaisesRegex(ValueError, "构建号不同"):
            cp.replay_control(self.data, self.run_id, old)

    def test_unknown_runtime_can_be_archived_but_never_loaded(self):
        bad = b"raise RuntimeError('unknown code must never run')\n"
        self.write(cp.RUNTIME, bad)
        self.code["runtime"] = fingerprint(bad)
        result = cp.create_checkpoint(self.data, self.prepare())
        self.assertFalse(result["replayable"])
        with patch.object(cp.ast, "parse", side_effect=AssertionError("unverified source parsed")):
            with self.assertRaisesRegex(ValueError, "尚未独立审定"):
                cp.replay_control(self.data, result["checkpoint_id"])

    def test_denies_failed_version_changed_source_and_bad_paths(self):
        self.code["demo"] = fingerprint(b"# newer\n")
        self.write(cp._source_path("demo"), b"# newer\n")
        rejected = self.prepare(accept=False)
        with self.assertRaisesRegex(ValueError, "蓝级证据"):
            cp.create_checkpoint(self.data, rejected)
        self.code["demo"] = fingerprint(b"# local source\n")
        with self.assertRaisesRegex(ValueError, "源码指纹"):
            self.checkpoint()
        self.assertFalse((self.data / "checkpoints").exists())
        for key in ("../outside", "kernel/obj/test.cs", "arbitrary/test.py", "actions/secret.dll"):
            with self.assertRaises(ValueError):
                cp._source_path(key)
        with self.assertRaises(ValueError):
            cp.verify_checkpoint(self.data, "../../outside")


if __name__ == "__main__":
    unittest.main()
