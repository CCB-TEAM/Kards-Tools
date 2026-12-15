"""Offline whole-card exclusions, shape counterexamples and real local query receipts."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import (alignment, bytecode, class_fields, compiler, entry_guards as api,
                         field_evidence, inventory, native_signatures as native,
                         novel_candidates as novel, pipeline, shared_signatures as shared,
                         static_evidence, storage)
from kards_rules.entry_guards import _layout, _pairs, _projection
from kards_rules.passive_events.scenes import PLAY


def sample(delta=0, literal="a"):
    keys = [(delta+i, 0) for i in (3, 6, 7, 8, 9)]
    types = dict(zip(keys, _layout.OUTPUTS))
    temporary = (1+delta, 0)
    types[temporary] = "bool"
    fn = SimpleNamespace(index=2, parent=-3, wrapper=False, graph=False, issue="", inputs=(),
                         types=types, outputs=tuple(keys))
    method = dict(index=2, kind="override", inputs=[], outputs=list(_layout.OUTPUTS),
                  order=[1, 0, 2, 3, 4, 5], local_name=[4+delta, 0])
    fn.steps = {0: ("call", 0x1c, -17-delta, [("var", temporary)]),
                10: ("unless", 40, ("var", temporary)),
                20: ("set", ("var", keys[0]), ("const", True)),
                30: ("jump", 50),
                40: ("set", ("var", keys[0]), ("const", False)),
                50: ("set", ("var", keys[1]), ("const", literal)),
                60: ("set", ("var", keys[2]), ("const", "")),
                70: ("set", ("var", keys[3]), ("const", "")),
                80: ("set", ("var", keys[4]), ("const", None)),
                90: ("return", ("const", None)), 100: ("end",)}
    return {"anchors": [], "members": []}, fn, method


class EvidenceTests(unittest.TestCase):
    def test_relative_identity_does_not_bind_raw_indices(self):
        a, b = _layout.Layout(*sample()), _layout.Layout(*sample(27))
        self.assertEqual(a.exact, b.exact)
        fields, fn, method = sample(27)
        fn.steps[10] = ("unless", 40, ("var", fn.outputs[0]))
        self.assertNotEqual(a.exact, _layout.Layout(fields, fn, method).exact)

    def test_opaque_literals_disambiguate_same_shape(self):
        a, b = _layout.Layout(*sample()), _layout.Layout(*sample(literal="b"))
        self.assertEqual(a.bare, b.bare)
        self.assertNotEqual(a.exact, b.exact)
        c = _layout.Corpus()
        for k in ("a", "b", "c"):
            c.add(k, a, "one", "hash")
        c.add("d", b, "other", "hash")
        self.assertIsNone(c.predict(c.bare[a.bare]))
        self.assertEqual(c.predict(c.exact[a.exact], "a"), ("one", {"b", "c"}))
        self.assertIsNone(c.predict(c.exact[b.exact], "d"))
        c.add("e", a, "other", "hash")
        with self.assertRaisesRegex(ValueError, "query_not_unique_or_unvalidated"):
            c.find(a)

    def test_swapped_slots_and_lost_returns_fail(self):
        fields, fn, method = sample()
        labels = _layout.Labels(PLAY, ("canIt", "reason", "reasonParam1", "reasonParam2",
                                      "targetedCard", "CallFunc_probe"), (), (("probe", (0,)),))
        layout = _layout.Layout(fields, fn, method)
        self.assertEqual(_projection.steps(layout, labels)[2], [90])
        fn.steps[40] = ("set", ("var", fn.outputs[1]), ("const", ""))
        with self.assertRaisesRegex(ValueError, "unset_result"):
            _projection.steps(_layout.Layout(fields, fn, method), labels)
        fn.steps[30] = ("jump", 1234)
        with self.assertRaises(ValueError):
            _layout.Layout(fields, fn, method)

    def test_declared_results_cannot_double_as_the_condition(self):
        fields, fn, method = sample()
        fn.steps[10] = ("unless", 40, ("var", fn.outputs[0]))
        labels = _layout.Labels(PLAY, ("canIt", "reason", "reasonParam1", "reasonParam2",
                                      "targetedCard", "CallFunc_probe"), (), (("probe", (0,)),))
        with self.assertRaisesRegex(ValueError, "read_before_assignment"):
            _projection.steps(_layout.Layout(fields, fn, method), labels)

    def test_pair_output_order_cannot_be_inferred_from_a_matching_type(self):
        caller = ("var", (100, 0))
        branch = ("switch", ("var", (5, 0)), [
            (("const", False), 10, ("on", caller, ("member", 2))),
            (("const", True), 20, ("on", caller, ("member", 7)))], ("var", (3, 0)), 21)
        self.assertEqual(_pairs._select(branch, caller)[1], [2, 7])
        branch[2].reverse()
        with self.assertRaisesRegex(ValueError, "unverified_target_select"):
            _pairs._select(branch, caller)


class Forbidden(dict):
    def __init__(self, index, held):
        super().__init__(index)
        self.held = held

    def get(self, key, *default):
        if key in self.held:
            raise AssertionError("held-out program consulted")
        return super().get(key, *default)

    def __getitem__(self, key):
        if key in self.held:
            raise AssertionError("held-out program consulted")
        return super().__getitem__(key)


@unittest.skipUnless(inventory.STEAM.exists() and (alignment.HOME / "BotData/card-ir.json").is_file()
                     and shutil.which("dotnet"), "requires local reviewed sources")
class ActualGuards(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = inventory._build(inventory.STEAM)
        if build != static_evidence.BUILD or not (storage.DATA / "latest.json").exists():
            raise unittest.SkipTest("no matching completed report")
        run_id = storage.read(storage.DATA / "latest.json")["run_id"]
        report = storage.read(storage.DATA / build / run_id / "report.json")
        cls.rows = {r["id"]: r for r in report["cards"] if r.get("official_id")}
        cls.catalog = report["catalog"]
        cls.index, _ = alignment.load_index()
        cls.helpers = pipeline.helper_status(inventory.STEAM)
        cls.pending = {k for k, r in cls.rows.items() if not r.get("compiled") and not r.get("generated")
                       and r["static"]["has_local_functions"]}
        # Select complete hidden references by current declaration and length, before any labels.
        cls.held = set()
        with inventory._paths(inventory.STEAM)[2].open("rb", buffering=0) as stream:
            for key, row in sorted(cls.rows.items()):
                if not row.get("compiled"):
                    continue
                raw = inventory._entry(stream, row["offset"], row["size"])
                if any(_layout.declaration(f) and len(f.steps) == 17 for f in bytecode.decode(raw).values()):
                    cls.held.add(key)
                if len(cls.held) == 10:
                    break
        targets = cls.pending | cls.held
        guarded = Forbidden(cls.index, targets)
        cls.positive = shared.observe(cls.rows, cls.catalog, cls.helpers, index=guarded, targets=targets)
        cls.negative = native.observe(cls.rows, cls.catalog, cls.helpers, index=guarded, targets=targets)
        cls.proof = api.observe(cls.rows, cls.catalog, cls.positive, cls.negative,
                                cls.helpers, index=guarded, include_programs=True)
        cls.entries = {k: r["entry"] for k, r in cls.proof["cards"].items() if r["entry"]}

    def test_all_held_out_routes_compared_after_projection(self):
        self.assertEqual(len(self.held), 10)
        found = self.held & self.entries.keys()
        self.assertGreaterEqual(len(found), 3)
        for k in self.held:
            for proof in (self.negative, self.positive, self.proof):
                self.assertNotIn(k, proof["validation"]["cards"])
            if k not in found:
                self.assertEqual(self.proof["cards"][k]["status"], "blocked")
                continue
            item = dict(self.rows[k], steam_build=static_evidence.BUILD)
            raw = inventory.read_record(item)
            previous, _, _ = compiler.compile_current(item, bytecode.decode(raw), self.index[k],
                                                      self.helpers, training=True)
            self.assertEqual(novel._projection(self.entries[k]["program"], PLAY),
                             novel._projection(previous, PLAY))

    def test_shape_only_ablation_retains_counterexample(self):
        audit = self.proof["validation"]
        self.assertGreater(audit["mixed_bare"], 0)
        self.assertGreater(audit["counts"]["bare_wrong"], 0)
        self.assertGreater(audit["counts"]["exact_matched"], 100)
        self.assertEqual(audit["counts"].get("exact_wrong", 0), 0)
        wrong = [r for r in audit["cards"].values() if r["bare"] == "wrong"]
        self.assertTrue(wrong)
        for r in wrong:
            self.assertNotEqual(r["expected"], r["bare_counterexample"])
            self.assertNotEqual(r["exact"], "wrong")

    def test_kernel_mirrors_real_non_null_target_and_negative_control(self):
        for e in self.entries.values():
            self.assertFalse(e["execution_verified"] or e["normal_play_verified"] or e["eligible"])
            self.assertEqual(e["program_sha256"], storage.digest(e["program"]))
            t = e["trial"]
            self.assertIn(t["status"], ("conditional", "no_signal"))
            self.assertTrue(t["replay_equal"])
            self.assertFalse(t["effect_verified"] or t["live_verified"])
            self.assertEqual(t["samples"], 26)
            self.assertEqual({r["side"] for r in t["missing_target"] if not r["accepted"]}, {1, 2})
            self.assertEqual(len(t["outcomes"]), 12)
            self.assertEqual(len({r["accepted"] for r in t["outcomes"]}) == 2, t["query_verified"])
            self.assertEqual(t["host_restored_override"], bool(e["member_writes"]))
        self.assertGreater(self.proof["summary"]["observed_queries"], 0)

    def test_proof_is_recomputable_and_untrusted(self):
        proof = self.proof
        self.assertEqual(json.loads(storage.canonical(proof)), proof)
        self.assertEqual(api.totals(proof["cards"]), proof["summary"])
        self.assertEqual(proof["inputs"], api.input_summary(self.rows, self.catalog, self.positive, self.negative))
        self.assertFalse(proof["default_enabled"] or proof["normal_play_verified"] or proof["eligible"])
        bad = dict(self.negative, proof_sha256="bad")
        with self.assertRaisesRegex(ValueError, "invalid_signature_proof"):
            api.input_summary(self.rows, self.catalog, self.positive, bad)
        for row in proof["cards"].values():
            if row["dual"]:
                self.assertFalse(row["entry"])
                self.assertFalse(row["dual"]["execution_verified"])
                self.assertFalse(row["dual"]["eligible"])

    def test_dual_branch_rejects_a_swapped_first_and_second(self):
        pairs = [k for k, r in self.proof["cards"].items() if r["dual"]
                 and r["dual"]["status"] == "dispatch_only"]
        if not pairs:
            self.skipTest("no longer in pending population")
        key = pairs[0]
        row = self.proof["cards"][key]
        trace = row["dual"]
        self.assertGreater(trace["unknown_sites"], 0)
        self.assertTrue(trace["unresolved_callbacks"])
        slots = trace["slots"]
        for outcome in trace["outcomes"]:
            if outcome["path"] == "absent":
                self.assertIsNone(outcome["selected"])
            elif outcome["path"].startswith("explicit"):
                self.assertEqual(outcome["selected"], slots[3])
            else:
                self.assertEqual(outcome["selected"], slots[2])
        item = dict(self.rows[key], steam_build=static_evidence.BUILD)
        raw = inventory.read_record(item)
        hints = native.bindings(self.negative, item, raw, allow_context=True)
        routines = bytecode.decode(raw)
        fmap = field_evidence.function_map(raw, routines)
        method = next(m for m in class_fields.inspect_record(raw, routines)["methods"] if m["index"] == row["wrapper"])
        fn = deepcopy(routines[row["wrapper"]])
        pair_group = self.positive["groups"][key]
        dual = _pairs.sites(pair_group, 158, fn.index)[0]
        chooser = _pairs.sites(pair_group, 27, fn.index)[0]
        args = fn.steps[trace["pair_pc"]][3]
        args[0], args[1] = args[1], args[0]
        with self.assertRaisesRegex(ValueError, "incorrect_local_call"):
            _pairs.Dispatch(fn, method, routines, fmap, hints).trace(dual, chooser)


if __name__ == "__main__":
    unittest.main()
