"""A resumed job has inventory items, not the earlier card-analysis dicts."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import revision, static_checks


class ResumedUnitTask(unittest.TestCase):
    def setUp(self):
        self.catalog = dict(sha256="catalog")
        self.pool = dict(build=revision.BASE, catalog_sha256="catalog")
        self.item = dict(id="sample", kind="tank", static=dict(has_local_functions=False, stats={}))
        self.early = dict(self.pool, seed=31, source=dict(driver_sha256="driver", catalog_sha256="catalog"))

    def run_one(self, inspection):
        task = deepcopy(self.item)
        with (patch.object(static_checks.diagnostics, "roster_for_task", return_value=(self.pool, [task])),
              patch.object(static_checks.analysis, "inspect_card", return_value=inspection) as inspect,
              patch.object(static_checks.static_actions, "observe", return_value=self.early) as observe,
              patch.object(static_checks.static_actions._driver, "signature", return_value="driver")):
            result = static_checks.run({}, {}, self.catalog, "input", "isolated", 31, {})
            self.assertEqual(result, self.early)
            inspect.assert_called_once()
            return observe.call_args.args[0][0]

    def test_recreates_empty_program_evidence(self):
        row = self.run_one(dict(self.item, segments=0, compiled=False))
        self.assertIs(row["compiled"], False)
        self.assertEqual(row["segments"], 0)

    def test_cannot_assume_empty_program(self):
        for invalid in (dict(self.item, segments=1, compiled=False), dict(self.item, segments=0, compiled=True),
                        dict(self.item, segments=0, compiled=False, static=dict(has_local_functions=True)), self.item):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.run_one(invalid)


if __name__ == "__main__":
    unittest.main()
