"""Task inputs, independent receipts and invalidation for engine imports."""
import unittest
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"))
from kards_rules import revision,signature_checks as sc,updates
from kards_rules.storage import digest


class NativeImports(unittest.TestCase):
    def test_aligned_inputs_scheduled_on_distinct_keys(self):
        rows = [dict(id="first",official_id=1,parsed=True), dict(id="old",official_id=2,parsed=True,generated=True)]
        src = dict(steam_build=revision.BASE)
        with patch.object(sc.shared,"input_summary",return_value={"targets":["first"]}) as summary:
            self.assertEqual(sc.plan(rows,{},src),{})
            jobs = sc.plan(rows,{"veteran-actions":{"programs":{}}},src)
            summary.assert_called_once_with(rows,src,targets=["first"])
        self.assertEqual(set(jobs),{sc.NATIVE,sc.KEY})
        self.assertEqual(jobs[sc.NATIVE],jobs[sc.KEY])
        self.assertNotEqual(sc.NATIVE,sc.KEY)

    def test_candidate_labels_invalidate_without_changing_grade(self):
        row = dict(grade="red",executable=False,native_signatures=dict(methods={
            "-1":dict(compiler_candidate=True,name="Count"),
            "-2":dict(compiler_candidate=False,name="Lookalike")}),
            forecast_contexts=dict(dependencies=["issuer","temporary"]))
        self.assertEqual(updates.dependencies(row),{"Count","issuer","temporary"})
        self.assertFalse(row["executable"])
        self.assertEqual(row["grade"],"red")

    def test_native_receipt_checked_before_attach(self):
        item = dict(id="card",sha256="one",official_id=1,parsed=True,static=dict(select_target=False))
        catalog = dict(sha256="pool")
        report = {"cards":[item]}
        result = dict(proof=dict(inputs={},groups={"card":{"select_target":False}},
            binding_scope="native_imports_only",eligible=False,execution_verified=False,default_enabled=False,
            validation=dict(grouping="one_complete_card",execution_verified=False,held_cards=1,
                            consensus=dict(calls=1),same_structure=dict(consensus=dict(calls=1))),
            source=dict(steam_build=revision.BASE,catalog_sha256="pool",targets_sha256=digest([("card","one")])),
            summary={}),receipts={"card":"changed"})
        result["proof"]["proof_sha256"]=digest(result["proof"])
        with (patch.object(sc.native,"input_summary",return_value={}),
              patch.object(sc.native,"totals",return_value={}),
              patch.object(sc.native,"reconstruct",return_value={(28,-5):{"name":"Count"}})):
            with self.assertRaisesRegex(ValueError,"native_signature_receipt"):
                sc.attach_native(report,result,catalog,dict(source={}))
            self.assertNotIn("native_signatures",item)
            result["receipts"]["card"]=digest({"-5":{"name":"Count"}})
            sc.attach_native(report,result,catalog,dict(source={}))
            self.assertEqual(report["native_signature_checks"]["consumers"],{"Count":["card"]})
            result["proof"]["default_enabled"]=True
            with self.assertRaisesRegex(ValueError,"native_signature_provenance"):
                sc.attach_native(report,result,catalog,dict(source={}))
