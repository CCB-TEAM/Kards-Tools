from copy import deepcopy
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import relationships as rel, updates
from kards_rules.storage import digest


def sample():
    return [dict(id=name, official_id=i+1, static=dict(related_ids=links), status="matched", executable=False)
            for i, (name, links) in enumerate([("card_one", ["card_two"]), ("card_two", ["card_three"]),
                                              ("card_three", [])])]


class CardRelationships(unittest.TestCase):
    def test_review_alias_affects_retest_without_binding_or_false_changes(self):
        core = dict(bindings={"Explicit": 1}, fingerprints={"routine/1": "x", "routine/2": "y",
                    "routine/3": "a", "routine/4": "b", "routine/5": "c"},
                    graph={"Explicit": ["routine/1"], "routine/2": ["routine/3"]})
        def entry(slot):
            return dict(routines=[slot], status="inferred", support=1, execution_verified=False)
        hints = dict(source=dict(reference_sha256="i", helper_sha256="h"),
                     shared={n: entry(i) for n, i in (("X", 1), ("Y", 2), ("Z", 4), ("W", 4), ("V", 5))},
                     validation={"errors": [dict(expected="V", predicted="Unknown")]},
                     bindings_reusable=False, execution_verified=False)
        augmented = deepcopy(core)
        updates.add_review_routes(augmented, hints, reference="i", shared="h")
        self.assertEqual(augmented["review"]["graph"], {"Y": ["routine/2"]})
        self.assertEqual(augmented["bindings"], core["bindings"])
        self.assertEqual(updates.changed_functions({"mechanisms": augmented}, core), [])
        core["fingerprints"]["routine/3"] = "changed"
        self.assertEqual(set(updates.changed_functions({"mechanisms": augmented}, core)),
                         {"Y", "routine/2", "routine/3"})
        with self.assertRaises(ValueError):
            updates.add_review_routes(core, hints, reference="bad", shared="h")

    def test_identifiers_and_transitive_retest_only(self):
        self.assertEqual(rel.local_names("card_z; card_b;card_z; "), ["card_b", "card_z"])
        for invalid in ["", "card_x;z", " card_a/../b", 22, None]:
            self.assertIsNone(rel.local_names(invalid))
        rows = sample()
        expected = {"card_one": ["card_two"], "card_two": ["card_three"]}
        catalog = dict(available=True, total=3, matched=3, related_sha256=digest(expected))
        rows[1]["literal_cards"] = ["card_three"]
        result = rel.bind(rows, catalog)
        self.assertTrue(result["matched"])
        self.assertEqual((result["links"], result["additional"]), (2, 1))
        self.assertEqual(set(updates.dependents(rows, ["card_three"])), {"card_one", "card_two", "card_three"})
        self.assertFalse(any(x["executable"] for x in rows) or result["execution_verified"])

    def test_unmatched_and_conflicting_targets_do_not_create_edges(self):
        for missing in [None, ["card_four"], ["card_two", "card_ghost"]]:
            rows = sample()
            rows[0]["static"]["related_ids"] = missing
            result = rel.bind(rows, dict(available=True, total=3, matched=3))
            self.assertFalse(result["matched"])
            self.assertIn("card_one", result["issues"])
            self.assertNotIn("declared_cards", rows[0])
        source = [dict(id="a", real_name="card_one", can_create=["b"], attributes=["BecomesVeteran:b"]),
                  dict(id="b", real_name="card_two")]
        self.assertEqual(rel.public_names(source), {"card_one": ["card_two"]})
        for bad in [dict(id="a"), dict(real_name="card_one"), dict(can_create=["c"])]:
            other = deepcopy(source)
            other[1].update(bad)
            with self.assertRaises(ValueError):
                rel.public_names(other)

    @unittest.skipUnless(os.environ.get("KARDS_OFFICIAL_SNAPSHOT"), "optional pinned offline source")
    def test_independent_card_identity_reference(self):
        evidence = rel.attest(os.environ["KARDS_OFFICIAL_SNAPSHOT"])
        self.assertEqual((evidence["cards"], evidence["links"]), (262, 382))
        self.assertEqual(evidence["sha256"], rel.EDGES)
