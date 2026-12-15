from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_batch import _impact_rows


class ImpactProjection(unittest.TestCase):
    def test_primitive_alias_walks_through_verified_graph_without_claiming_dynamic_call(self):
        row = dict(id="a", executable=True, dependencies=["Apply"], trial={"ok": True, "calls": ["Apply()"]})
        caller = dict(id="b", executable=False, dependencies=["a"])
        ignore = dict(id="c", executable=False, dependencies=["Other"])
        graph = {"Base": ["routine/1"], "Apply": ["routine/2"], "routine/2": ["routine/1"],
                 "routine/1": ["routine/2"], "Other": ["routine/3"]}
        report = dict(cards=[row, caller, ignore], mechanisms={"graph": graph})
        for key in ("Base", "routine/1"):
            rows = _impact_rows(report, key)
            self.assertEqual([r["id"] for r in rows], ["a", "b"])
            self.assertTrue(all(r["scope"] == "indirect" and not r["call_seen"] for r in rows))
        self.assertEqual(_impact_rows(report, "Apply")[0]["scope"], "direct")

    def test_retest_and_direct_evidence_are_different(self):
        def row(key, deps, calls, official=True):
            return dict(id=key, official_id=official, grade="yellow", executable=True, dependencies=deps,
                        trial=dict(ok=True, calls=calls))
        first = row("first", ["Method"], ["Other(first#31)"])
        second = row("second", ["Method", "caller"], ["Method(second#31)"])
        new = dict(cards=[first, second, row("caller", ["first"], []), row("new", ["second"], [], False)],
                   delta=dict(previous="older", added=["caller"], lost=["old"]),
                   dependencies=dict(Method=["first", "second"]), blockers={"执行/Method": ["first"]})
        old = dict(cards=[row("old", ["Method"], [])], dependencies=dict(Method=["old"]))
        rows = {x["id"]: x for x in _impact_rows(new, "Method", old, official=True)}
        self.assertEqual(set(rows), {"first", "second", "caller", "old"})
        self.assertTrue(rows["first"]["observed"] and rows["first"]["tested"])
        self.assertFalse(rows["first"]["call_seen"])
        self.assertTrue(rows["second"]["call_seen"])
        self.assertEqual(rows["caller"]["scope"], "indirect")
        self.assertTrue(rows["caller"]["gained"])
        self.assertTrue(rows["old"]["lost"] and rows["old"]["removed"])
        self.assertEqual(rows["old"]["scope"], "previous")
        with self.assertRaises(ValueError):
            _impact_rows(new, "Unknown", old)

    def test_trace_triple_from_control_demo(self):
        row = dict(id="unit", grade="yellow", executable=True, control=dict(normal=dict(calls=[[3, 10, "M"]])))
        report = dict(cards=[row], dependencies={"M": ["unit"]})
        self.assertTrue(_impact_rows(report, "M")[0]["call_seen"])
