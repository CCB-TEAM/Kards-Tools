"""Separate local token equality, legacy alignment and candidate spellings."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, analysis, inventory, pipeline, static_evidence as static, storage
from kards_rules import name_evidence as names
from kards_rules.name_evidence import _branch, _hypotheses, _scope, _sites, _tags


class NegativeExamples(unittest.TestCase):
    def test_candidate_requires_unique_compatible_record_and_closed_vocabulary(self):
        def row():
            return dict(custom={"119": 3}, attributes=[], blueprint_index=4, asset_index=6,
                        has_local_functions=False, kind="infantry", sha256="x", category="reserved")
        anchors = {4: "blueprinttype", 6: "card_unit"}
        groups = {"x": row()}
        markers = {"query_literals": {_branch.PRIORITY: 1}, "mutation_literals": {}, "routine": 1, "query_pc": 3}
        r, summary = _hypotheses.classify(groups, {"x": anchors}, {}, markers)
        self.assertEqual((r["id"], r["reference_agrees"], r["label_verified"]), ("x", False, False))
        self.assertEqual(summary["leave_card_out"]["no_reference"], 1)
        # A second possible spelling or a second compatible record defeats uniqueness.
        extra = dict(markers, mutation_literals={"AnotherMarker": 1})
        self.assertIsNone(_hypotheses.classify(groups, {"x": anchors}, {}, extra)[0]["id"])
        groups["y"] = row()
        self.assertIsNone(_hypotheses.classify(groups, {"x": anchors, "y": anchors}, {}, markers)[0]["id"])
        with self.assertRaisesRegex(ValueError, "unusable_record_anchors"):
            _hypotheses.matching(anchors, 4, {"ignored"})

    def test_no_alias_from_same_number_other_scope_or_suffix(self):
        fn = SimpleNamespace(steps={13: ("call", 0x46, 3, [("name", 3, 1)]),
                                    61: ("call", 0x1c, -8, [("name", 3, 0)])})
        candidates, ignored = _scope.joins([3], {"119": 5}, {7: fn})
        self.assertEqual(ignored, {"export_call": 1, "different_suffix": 1})
        self.assertEqual(candidates, [dict(routine=7, pc=61, index=3, tag=True, custom=[])])
        self.assertEqual(_scope.joins([7], {}, {7: fn}), ([], {}))

    def test_lexical_pairing_does_not_zip_arrays(self):
        anchors = {4: "blueprinttype", 9: "card_unit"}
        self.assertEqual(_tags._ordered([21, 1], ["ability.x", "subtype.y"], anchors),
                         {"1": "ability.x", "21": "subtype.y"})
        for labels in (["ability.x"], ["ability.x", "ability.X"], ["subtype.x", "subtype.y"]):
            self.assertEqual(_tags._ordered([21, 1], labels, anchors), {})

    def test_chooser_only_accepts_direct_object_bool_and_real_list(self):
        fn = SimpleNamespace(types={(1, 0): "list", (2, 0): "object", (3, 0): "num"})
        pool, receiver, out = ("var", (1, 0)), ("member", 6), ("var", (2, 0))
        direct = ("call", 0x45, 12, [pool, ("const", False), out])
        self.assertTrue(_sites._shape(fn, direct, receiver, None))
        self.assertFalse(_sites._shape(fn, direct, receiver, 3))
        self.assertFalse(_sites._shape(fn, direct, None, None))
        for args in ([pool, ("const", 0), out], [pool, ("const", True), ("var", (3, 0))],
                     [out, ("const", False), pool]):
            self.assertFalse(_sites._shape(fn, (*direct[:3], args), receiver, None))
        fields = [dict(index=6, suffix=0, scope="class")]
        self.assertIsNone(_sites.chooser(3, 70, direct, receiver, fields, {}))
        fields[0]["scope"] = "inherited"
        self.assertIsNotNone(_sites.chooser(3, 70, direct, receiver, fields, {}))
        self.assertIsNone(_sites.chooser(3, 70, direct, receiver, fields, {10: "t"}))

    def test_out_slot_and_skip_need_an_exact_match(self):
        step = dict(op="call", fn="GetRandomCard", bo=22, i=22, recv={"var": "cardFunction", "scope": "instance"},
                    args=[{}, {"bool": True}, {"var": "out", "scope": "local"}], outs=[dict(param=2, slot="out")])
        _sites._check_step(step, 22, True, "out")
        for wrong in (dict(step, outs=[]), dict(step, outs=[dict(param=1, slot="out")]),
                      dict(step, recv={"var": "cardFunction", "scope": "local"}), dict(step, bo=21)):
            with self.assertRaisesRegex(ValueError, "chooser_output_or_skip_changed"):
                _sites._check_step(wrong, 22, True, "out")
        with self.assertRaisesRegex(ValueError, "chooser_output_or_skip_changed"):
            _sites._check_step(step, 22, False, "out")

    def test_tag_boolean_guard_and_struct_extent(self):
        fn = SimpleNamespace(types={(1, 0): "bool"})
        def sample(width, suffix, method=-8):
            return ("call", 0x1c, method, [("struct", -5, width, [("name", 13, suffix)]), ("var", (1, 0))])
        self.assertTrue(_sites._tag_shape(fn, sample(12, 0)))
        for call in (sample(16, 0), sample(12, 1), sample(12, 0, 8)):
            self.assertFalse(_sites._tag_shape(fn, call))
        with self.assertRaisesRegex(ValueError, "unconfirmed_tag_query_owner"):
            _sites._query(3, 0, sample(12, 0), ("member", 8), [], fn, [13])


@unittest.skipUnless(inventory.STEAM.is_file() and (alignment.HOME / "BotData/card-ir.json").is_file(),
                     "requires a reviewed local installation")
class LocalEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if inventory._build(inventory.STEAM) != static.BUILD or not (storage.DATA / "latest.json").is_file():
            raise unittest.SkipTest("unreviewed build or no completed local report")
        run = storage.read(storage.DATA / "latest.json")["run_id"]
        report = storage.read(storage.DATA / static.BUILD / run / "report.json")
        cls.helpers = pipeline.helper_status(inventory.STEAM)
        cls.index, _ = alignment.load_index()
        cls.result = names.inspect_report(report, helpers=cls.helpers, index=cls.index)
        # This is the shape of the existing conversion task's reconstructed rows.
        rows = [{**analysis._base(r), **{k: r[k] for k in ("extracted", "static", "compiled", "entries",
                "local_events", "dependencies", "program_sha256", "literal_cards") if k in r}}
                for r in report["cards"] if r.get("official_id")]
        cls.small = dict(cards=rows, catalog=report["catalog"], seed=report["seed"])

    def test_local_sites_are_bound_to_exact_programs_and_scopes(self):
        r = self.result
        self.assertEqual(json.loads(json.dumps(r)), r)
        self.assertFalse(r["default_enabled"] or r["label_verified"] or r["eligible"] or r["execution_verified"])
        self.assertEqual((r["summary"]["cards"], r["unparsed"]), (1745, []))
        self.assertFalse(r["random_sites"].keys() & r["tentative_sites"].keys())
        hits = [s for g in r["random_sites"].values() for s in g]
        raw = hits + [s for g in r["tentative_sites"].values() for s in g]
        self.assertEqual((len(raw), sum(s["skip_custom_always"] for s in raw)), (154, 24))
        self.assertGreaterEqual(len(hits), 139)
        self.assertGreaterEqual(sum(s["graph"] for s in hits), 127)
        for k, group in r["random_sites"].items():
            self.assertEqual(len({(s["routine"], s["pc"]) for s in group}), len(group))
            for s in group:
                self.assertEqual(s["output_param"], 2)
                self.assertEqual(s["program_sha256"], r["groups"][k]["program_sha256"])
                self.assertEqual(s["graph"], s["local"] is None)
                self.assertFalse(s["eligible"] or s["method_verified"])
        self.assertEqual(names._summary(r["random_sites"]), r["summary"]["chooser"])

    def test_raw_attributes_do_not_confirm_an_opaque_name(self):
        result = self.result
        stats = result["summary"]
        self.assertEqual((stats["custom_cards"], stats["native_custom"]), (65, 12))
        naive, held = (stats["controls"][k] for k in ("queries_only", "leave_card_out"))
        self.assertGreater(naive["disagreement"], 0)
        self.assertEqual((held["single"], held["agreement"], held["disagreement"]), (1, 1, 0))
        self.assertEqual(stats["controls"]["maximum_different_references"], 4)
        pick = result["candidate"]
        self.assertEqual((pick["id"], pick["label"], pick["category"]),
                         ("card_unit_royal_scots", "AlwaysSelectedAsRandom", "reserved"))
        self.assertTrue(pick["held_out_card"] and pick["ambiguous_if_vocabulary_grows"])
        self.assertFalse(pick["default_enabled"] or pick["label_verified"])
        self.assertEqual([pick["index"], pick["blueprint_index"], pick["asset_index"]], [3, 4, 6])
        for key in result["native_custom_ids"]:
            row = result["groups"][key]
            self.assertFalse(row["has_local_functions"] or row["eligible"] or row["label_verified"])

    def test_static_token_matches_are_separate_from_label_guesses(self):
        tags = self.result["summary"]["tags"]
        self.assertEqual((tags["records"], tags["names"], tags["unknown_set"]), (160, 172, 10))
        self.assertEqual((tags["public_bond_units"], tags["bond_single_slot"],
                          tags["bond_unique_before_anchor"]), (26, 25, 26))
        self.assertEqual(tags["legacy_array_order_disagrees"], 10)
        self.assertEqual(tags["aligned_queries"] + tags["tentative_queries"], 85)
        self.assertGreaterEqual(tags["aligned_queries"], 76)
        self.assertEqual(tags["candidate_counts"], {"13": 85})
        scopes = self.result["summary"]["scopes"]
        self.assertEqual((scopes["same_token_cards"], scopes["same_token_references"],
                          scopes["matching_custom_tokens"], scopes["exclusions"]), (5, 8, 0, 47))
        self.assertGreaterEqual(tags["matching_aliases"], 6)
        self.assertFalse(tags["label_verified"])

    def test_shared_routine_rejects_direction_or_predicate_changes(self):
        raw = _branch.helper.reviewed_export(inventory.STEAM)[0]
        routines = _branch.bytecode.decode(raw)
        mapping = _branch.field_evidence.function_map(raw, routines)
        f = routines[self.result["branch"]["routine"]]
        self.assertEqual(self.result["branch"]["stream_routine"], 233)
        changed = deepcopy(f)
        changed.steps[112] = ("unless", 126, f.steps[112][2])
        with self.assertRaisesRegex(ValueError, "chooser_gate_changed"):
            _branch._branch(changed, routines, mapping)
        changed = deepcopy(f)
        changed.steps[676] = ("pop_unless", ("const", True))
        with self.assertRaisesRegex(ValueError, "chooser_object_or_priority_guard_changed"):
            _branch._branch(changed, routines, mapping)

    def test_reduced_row_interface_keeps_exact_same_sites(self):
        fast = names.priority(self.small["cards"], self.small["catalog"], self.helpers, index=self.index)
        for k in ("candidate", "random_sites", "tentative_sites", "site_sha256", "source", "branch"):
            self.assertEqual(fast[k], self.result[k])

    @unittest.skipUnless(shutil.which("dotnet"), "requires the offline kernel")
    def test_skip_and_mask_against_the_isolated_kernel(self):
        out = names.contrast(self.small, self.result)
        self.assertEqual(out["driver_sha256"], names.driver_sha256())
        self.assertEqual((out["pairs"], out["runs"], out["changed"], out["bypass_changed"]), (128, 512, 32, 0))
        self.assertEqual(out["summary"]["changed"], out["changed"])
        self.assertFalse(out["label_verified"] or out["eligible"] or out["default_enabled"])
        self.assertEqual(out["scope"], "legacy_only")


if __name__ == "__main__":
    unittest.main()
