import sys
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import pipeline, updates
from kards_rules.analysis import summarize
from kards_rules.storage import read


class SourceGate(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.inputs = dict(source={"pak": "A"}, code=pipeline.LOADED_CODE)
        self.sources = self.enterContext(patch.object(pipeline, "check_sources"))
        self.sources.return_value = dict(fingerprints=self.inputs["source"])

    def test_no_resume_after_a_changed_to_b_and_back_to_a(self):
        run, signature = pipeline._batch_id(self.root, "12", self.inputs)
        path = self.root / "12" / run
        pipeline._guard_inputs(path, None, None, signature, {})
        self.sources.return_value = dict(fingerprints={"pak": "B"})
        with self.assertRaisesRegex(ValueError, "隔离"):
            pipeline._guard_inputs(path, None, None, signature, {})
        self.assertEqual(read(path / "quarantined.json")["run_id"], run)
        self.sources.return_value = dict(fingerprints=self.inputs["source"])
        new, new_signature = pipeline._batch_id(self.root, "12", self.inputs)
        self.assertNotEqual(run, new)
        self.assertEqual(new_signature["generation"], 1)
        self.assertEqual((new, new_signature), pipeline._batch_id(self.root, "12", self.inputs))

    def test_changed_interpreter_never_reuses_snapshot(self):
        with patch.object(pipeline, "code_identity", return_value={"other": "v2"}):
            with self.assertRaisesRegex(ValueError, "重新启动"):
                pipeline.run_batch(data=self.root)
        self.sources.assert_not_called()

    def test_archive_failure_leaves_selected_version_and_latest_pointer_alone(self):
        report = dict(run_id="12-" + "b"*20, build="12", primitive_version=dict(accepted=True))
        with patch("kards_rules.checkpoints.create_checkpoint", side_effect=OSError("disk full")), \
                patch.object(pipeline, "VersionStore") as db, self.assertRaises(OSError):
            pipeline._finish(self.root, report, None, None, {})
        db.assert_not_called()
        self.assertFalse((self.root / "latest.json").exists())

    def test_no_empty_success(self):
        with self.assertRaises(ValueError):
            summarize([])
        self.assertEqual(summarize([], strict=False)["summary"]["executable"], 0)

    def test_impacts_include_both_snapshots_and_runtime_fixture(self):
        old = [{"id": "a", "sha256": "1", "dependencies": ["F"]},
               {"id": "b", "sha256": "1", "literal_cards": ["a"]},
               {"id": "c", "sha256": "1"}]
        new = [{"id": "a", "sha256": "1"}, {"id": "b", "sha256": "1"},
               {"id": "c", "sha256": "1", "dependencies": ["F"]}]
        self.assertEqual(pipeline.impact(new, {"cards": old}, ["F"]), {"a", "b", "c"})
        new[0]["actions"] = {"event": {"upgrade": "other_vet"}}
        new[1]["histories"] = {"turn": {"setupDependencies": ["a"]}}
        self.assertEqual(updates.dependents(new, ["other_vet"]), {"a", "b"})

    def test_official_snapshot_cannot_drop_missing_ids(self):
        report = dict(catalog=dict(available=True, total=2, matched=0, missing=1, conflict=1,
                                  issues=[dict(id="a", status="missing"), dict(id="b", status="conflict")]),
                      cards=[], official=summarize([], strict=False)["official"])
        updates.official_counts(report)
        self.assertEqual(report["official"]["red"], 2)
        self.assertEqual(report["official"]["total"], 2)
