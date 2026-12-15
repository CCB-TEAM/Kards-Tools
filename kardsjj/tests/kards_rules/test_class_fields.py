"""Independent class fields, dataflow loops and whole-card label checks."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, class_fields, helper_evidence, inventory, more_helpers


class ShapeTests(unittest.TestCase):
    def test_identical_declarations_and_singletons_stay_open(self):
        method = dict(kind="event", inputs=["object"], outputs=[], order=[1, 0], local_name=[7, 0])
        key = class_fields._shape(method)
        record = {"anchors": []}
        samples = {key: {"A": {"a"}}}
        self.assertIsNone(class_fields._suggest(method, record, samples)["name"])
        samples[key]["A"].add("b")
        self.assertEqual(class_fields._suggest(method, record, samples)["name"], "A")
        samples[key]["B"] = {"c", "d"}
        self.assertIsNone(class_fields._suggest(method, record, samples)["name"])

    def test_loop_requires_increment_feedback_and_matching_counter(self):
        counter, index, length, cond, inc, out = [("var", (i, 0)) for i in range(6)]
        var = ("var", (8, 0))
        library = ("object", -25)
        steps = {
            0: ("set", counter, ("const", 0)),
            1: ("set", length, ("on", library, ("call", 0x1C, -10, [var]))),
            2: ("set", cond, ("call", 0x68, -12, [counter, length])),
            3: ("unless", 10, cond),
            4: ("set", index, counter),
            5: ("push", 7),
            6: ("on", library, ("call", 0x1C, -9, [var, index, out])),
            7: ("set", inc, ("call", 0x68, -11, [counter, ("const", 1)])),
            8: ("set", counter, inc),
            9: ("jump", 1),
            10: ("end",)
        }
        fn = SimpleNamespace(steps=steps, types={(i, 0): "bool" if i == 3 else "num" for i in range(6)})
        self.assertEqual({v[2] for v in class_fields._loops(fn)},
                         {"Array_Length", "Less_IntInt", "Add_IntInt", "Array_Get"})
        for key, value in ((9, ("jump", 2)), (4, ("set", index, length)),
                           (0, ("set", counter, ("const", False)))):
            altered = SimpleNamespace(steps={**steps, key: value}, types=fn.types)
            self.assertFalse(list(class_fields._loops(altered)))

    def test_corrupt_property_count_is_rejected(self):
        with self.assertRaises(ValueError):
            class_fields._properties(bytes([1, 0, 0, 0]), 0, 4)


@unittest.skipUnless(inventory.STEAM.is_file() and (alignment.HOME / "BotData/card-ir.json").is_file(),
                     "local reviewed client and KLink index required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if (inventory._build(inventory.STEAM) != helper_evidence.BUILD
                or alignment.load_index()[1] != more_helpers.IR_DIGEST):
            raise unittest.SkipTest("only the reviewed source pair has a fixture")
        cls.report = class_fields.inspect_fields()

    def test_class_scopes_all_present_without_implied_activation(self):
        report = self.report
        self.assertFalse(report["bindings_reusable"] or report["execution_verified"])
        self.assertFalse(report["issues"])
        summary = report["summary"]
        self.assertEqual(summary["cards"], 1801)
        self.assertEqual(summary["local_edges"], 445)
        self.assertEqual(summary["parameter_issues"], 0)
        self.assertEqual(summary["return_calls"], 5)
        self.assertEqual(summary["scopes"], {"class": 1133, "external": 22, "inherited": 5664})
        self.assertEqual(summary["variable_uses"].get("unknown", 0), 0)
        self.assertGreater(summary["declarations"]["unknown_collection"], 0)
        json.dumps(report, ensure_ascii=False, allow_nan=False)

    def test_common_labels_are_tested_on_disjoint_cards(self):
        validation = self.report["validation"]
        self.assertEqual(validation["folds"], 5)
        self.assertFalse(validation["errors"])
        self.assertGreaterEqual(validation["labels"]["OnPlayedFromHand"], 920)
        self.assertGreaterEqual(validation["summary"]["operations"]["inferred"], 2400)
        self.assertGreaterEqual(validation["summary"]["members"]["inferred"], 2900)

    def test_new_card_actions_are_kept_separate_from_inferred_names(self):
        summary = self.report["new_summary"]
        self.assertEqual((summary["cards"], summary["local_edges"]), (95, 106))
        self.assertEqual(summary["loop_symbols"], 132)
        self.assertEqual(summary["labels"]["OnPlayedFromHand"], 54)
        self.assertGreater(summary["method_status"]["unknown"], 0)
        report = self.report["cards"]["card_event_code_talkers"]
        self.assertEqual([(c["source"], c["target"]) for c in report["local_calls"] if c["return_types"]],
                         [(9, 4), (10, 5)])
        self.assertIn("OnPlayedFromHand", {m["name"] for m in report["methods"]})
        self.assertFalse(report["execution_verified"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
