"""Independent signatures only. Never consume a target's earlier program while generating."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import (alignment, bytecode, compiler, inventory, native_signatures as native,
                         novel_candidates as novel, pipeline, shared_signatures as shared,
                         signature_bodies as api, static_evidence, storage)
from kards_rules.signature_bodies import _evidence, _paths, _probe


class AssignmentChecks(unittest.TestCase):
    @staticmethod
    def graph():
        return SimpleNamespace(body={0: None, 10: None, 20: None}, entry=(0, ()),
                               edges={(0, ()): ((10, ()), (20, ())),
                                      (10, ()): ((20, ()),), (20, ()): ()})

    def test_all_paths_must_write_result(self):
        rows = {0: dict(op="jumpIfNot", cond=dict(var="input", scope="local")),
                10: dict(op="set", dst="result", dst_scope="local", src=dict(int=1)), 20: dict(op="return")}
        with self.assertRaisesRegex(ValueError, "unset_result"):
            _paths.check(self.graph(), rows, ["input"], ["result"], {})
        rows[0] = dict(op="set", dst="result", dst_scope="local", src=dict(int=0))
        self.assertEqual(_paths.check(self.graph(), rows, [], ["result"], {}), [20])

    def test_incomplete_instance_assignment_requires_a_declared_default(self):
        key = "__class_3_0"
        graph = SimpleNamespace(body={0: None, 10: None}, entry=(0, ()),
                                edges={(0, ()): ((10, ()),), (10, ()): ()})
        rows = {0: dict(op="call", args=[dict(var=key, scope="instance")]), 10: dict(op="return")}
        with self.assertRaisesRegex(ValueError, "read_before_assignment"):
            _paths.check(graph, rows, [], [], {})
        self.assertEqual(_paths.check(graph, rows, [], [], {key: 2}), [10])

    def test_member_and_local_are_distinct(self):
        graph = SimpleNamespace(body={0: None, 10: None}, entry=(0, ()),
                                edges={(0, ()): ((10, ()),), (10, ()): ()})
        rows = {0: dict(op="set", dst="result", dst_scope="instance", src=dict(int=1)), 10: dict(op="return")}
        with self.assertRaisesRegex(ValueError, "unset_result"):
            _paths.check(graph, rows, [], ["result"], {})
        rows[0]["dst_scope"] = "local"
        with self.assertRaisesRegex(ValueError, "overwritten_input"):
            _paths.check(graph, rows, ["result"], [], {})

    def test_one_card_many_uses_does_not_identify_a_variable(self):
        self.assertEqual(_evidence.single({"x": {"a", "b"}}, "weak"), "x")
        for candidates in ({"x": {"a"}}, {"x": {"a", "b"}, "y": {"c"}}, {}):
            with self.assertRaisesRegex(ValueError, "weak"):
                _evidence.single(candidates, "weak")

    def test_conditional_paths_never_enter_trial(self):
        entry = dict(conditional=True)
        self.assertEqual(_probe.prepare({}, {("X", "Y"): (entry, object())}, None, 1), ({}, [], {}, {}))
        self.assertEqual(entry["trial"]["status"], "conditional_only")


class Forbidden(dict):
    def __init__(self, index, held):
        super().__init__(index)
        self.held = held

    def get(self, key, *default):
        if key in self.held:
            raise AssertionError("consulted an excluded program")
        return super().get(key, *default)

    def __getitem__(self, key):
        if key in self.held:
            raise AssertionError("consulted an excluded program")
        return super().__getitem__(key)


@unittest.skipUnless(inventory.STEAM.exists() and (alignment.HOME / "BotData/card-ir.json").is_file()
                     and shutil.which("dotnet"), "requires local reviewed sources")
class ActualBodies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = inventory._build(inventory.STEAM)
        if build != static_evidence.BUILD or not (storage.DATA / "latest.json").exists():
            raise unittest.SkipTest("no matching completed report")
        run = storage.read(storage.DATA / "latest.json")["run_id"]
        report = storage.read(storage.DATA / build / run / "report.json")
        cls.rows = {r["id"]: r for r in report["cards"] if r.get("official_id")}
        cls.catalog = report["catalog"]
        cls.index, _ = alignment.load_index()
        cls.helpers = pipeline.helper_status(inventory.STEAM)
        pending = {k for k, r in cls.rows.items() if not r.get("compiled") and not r.get("generated")
                   and r["static"]["has_local_functions"]}
        # Hold back every reference using only this three-method chain, before building either proof.
        cls.held = {k for k, r in cls.rows.items() if r.get("compiled")
                    and set(r["dependencies"]) == {"GetOppositeSide", "GetLocationCardBySide", "DamageCard"}}
        targets = pending | cls.held
        guarded = Forbidden(cls.index, targets)
        cls.positive = shared.observe(cls.rows, cls.catalog, cls.helpers, index=guarded, targets=targets)
        cls.negative = native.observe(cls.rows, cls.catalog, cls.helpers, index=guarded, targets=targets)
        cls.proof = api.observe(cls.rows, cls.catalog, cls.positive, cls.negative,
                                cls.helpers, index=guarded, include_programs=True)
        cls.observed = {e["trial"]["family"]: e for c in cls.proof["cards"].values() for e in c["entries"].values()
                        if e["trial"]["status"] == "observed"}

    def test_whole_reference_chain_excluded_then_compared(self):
        self.assertTrue(self.held)
        recovered, omitted = set(), set()
        for k in self.held:
            self.assertNotIn(k, self.negative["validation"]["cards"])
            self.assertNotIn(k, self.positive["validation"]["cards"])
            row = self.proof["cards"][k]
            if not row["entries"]:
                self.assertTrue(row["rejected"])
                omitted.add(k)
                continue
            # Consult the held-out reference only after our complete projection exists.
            item = dict(self.rows[k], steam_build=static_evidence.BUILD)
            raw = inventory.read_record(item)
            previous, _, _ = compiler.compile_current(item, bytecode.decode(raw), self.index[k],
                                                      self.helpers, training=True)
            for name, entry in row["entries"].items():
                self.assertEqual(novel._projection(entry["program"], name), novel._projection(previous, name))
                recovered.add(k)
        self.assertGreaterEqual(len(recovered), 2)
        self.assertTrue(omitted)

    def test_summary_and_closed_scope(self):
        proof = self.proof
        self.assertEqual(json.loads(storage.canonical(proof)), proof)
        self.assertEqual(proof["summary"], api.totals(proof["cards"]))
        self.assertEqual(proof["inputs"], api.input_summary(self.rows, self.catalog, self.positive, self.negative))
        self.assertFalse(proof["normal_play_verified"] or proof["execution_verified"] or proof["eligible"])
        for group in proof["cards"].values():
            for name, entry in group["entries"].items():
                self.assertEqual(storage.digest(entry["program"]), entry["program_sha256"])
                self.assertFalse(entry["eligible"] or entry["whole_card"] or entry["execution_verified"])
                self.assertEqual([r["bo"] for r in novel._projection(entry["program"], name)], entry["addresses"])
                if entry["conditional"]:
                    self.assertEqual(entry["trial"]["status"], "conditional_only")
                if entry["kind"] == "override":
                    self.assertTrue(entry["outputs"])
                    self.assertFalse(entry["program"]["steps"])
                    self.assertTrue(entry["exits"])

    def test_choice_default_and_direct_effects(self):
        entry = self.observed["choice_damage"]
        self.assertEqual(entry["default"]["value"], 2)
        checks = self.proof["training"]["observed_defaults"]
        self.assertGreaterEqual(len(checks), 2)
        self.assertTrue(all(v["matches"] for v in checks.values()))
        trial = entry["trial"]
        self.assertEqual(trial["tested_edges"], 3)
        self.assertEqual(trial["edges"], 4)
        self.assertEqual(len(trial["cases"]), 16)
        self.assertEqual(entry["external_inputs"], [1])
        for record in trial["cases"]:
            case = record["case"]
            amount = case["override"] or entry["default"]["value"]
            self.assertEqual(record["amount"], amount)
            self.assertEqual(record["unused_unfilled_outputs"], 1+case["choice"])
            before = {v["id"]: v["hp"] for v in record["before"]}
            for v in record["after"]:
                diff = amount if v["id"] in case["targets"][:case["choice"]+1] else 0
                self.assertEqual(before[v["id"]] - v["hp"], diff)

    def test_consumed_missing_return_rejected_before_running(self):
        entry = deepcopy(self.observed["choice_damage"])
        program = entry["program"]
        output = next(s["outs"][0]["slot"] for s in program["steps"] if s.get("fn") == "DamageCard")
        program["steps"].append(dict(op="jumpIfNot", cond=dict(var=output, scope="local")))
        entry["program_sha256"] = storage.digest(program)
        profile = dict(stats=dict(kind="order"), choice_targets=[True, True])
        with self.assertRaisesRegex(ValueError, "damage_return_consumed"):
            list(_probe._controls(entry, profile, "choice_damage"))

    def test_a_successful_move_does_not_establish_final_positions(self):
        entry = self.observed["exchange"]
        trial = entry["trial"]
        self.assertEqual(trial["outcomes"], dict(same_row_unchanged=4, same_object_no_change=4,
                                                exchanged=2, rows_exchanged_position_differs=2))
        self.assertEqual(len(trial["cases"]), 12)
        for r in trial["cases"]:
            self.assertEqual(r["calls"][0]["result"][1:], r["calls"][1]["args"][2:4])
            if r["outcome"] == "same_row_unchanged":
                self.assertTrue(all(c["result"][0] for c in r["calls"]))
                self.assertEqual(r["before"], r["after"])

    def test_provenance_cannot_mix_two_target_lists(self):
        bad = dict(self.negative, inputs=dict(self.negative["inputs"], targets=[]))
        with self.assertRaisesRegex(ValueError, "different_signature_populations"):
            api.input_summary(self.rows, self.catalog, self.positive, bad)
        bad = dict(self.negative, proof_sha256="bad")
        with self.assertRaisesRegex(ValueError, "invalid_signature_proof"):
            api.input_summary(self.rows, self.catalog, self.positive, bad)


if __name__ == "__main__":
    unittest.main()
