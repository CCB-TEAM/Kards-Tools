"""Native import hypotheses must survive independent exclusions, or stay as counterexamples."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, inventory, native_signatures as api, pipeline, static_evidence, storage
from kards_rules.native_signatures import _audit, _extract, _model, _report


def use(index=5, kind="bool", serial=0, stem="branch"):
    slot = _extract.Slot(index, serial, True, True, stem, 61)
    return _extract.Use(3, 15, True, "implicit", (), (("var", kind),), (slot,), None)


def query(number, calls):
    return _extract.Group(0x1c, number, "normal", 0, "before", "absent", tuple(calls))


def sample(labels):
    groups, names = {}, {}
    for index, word, observations in labels:
        groups[index] = query(index, observations)
        slots = ((0, "CallFunc_" + word + "_value"),)
        names[index] = _extract.Label(word, None, ((0,),) * len(observations), (slots,) * len(observations))
    return _extract.Sample(groups, names)


class IndependentEvidence(unittest.TestCase):
    def test_equal_boolean_shapes_agree_about_the_slot_only(self):
        a = sample([(-3, "HasA", [use()])])
        b = sample([(-5, "HasB", [use()])])
        model = _model.Corpus(dict(a=a, aa=a, b=b, bb=b))
        unknown = dict(model.predict({-17: query(-17, [use()])}))[-17]
        self.assertIsNone(unknown.candidate)
        self.assertEqual(_audit.consensus(unknown.typed), (0,))
        self.assertEqual({o.name for o in unknown.ranked}, {"HasA", "HasB"})
        # No absolute index survives across records, even when both match by accident.
        self.assertIsNone(dict(model.predict(a.groups))[-3].candidate)

    def test_complete_card_removal_also_drops_the_only_opposing_observation(self):
        a = sample([(-3, "HasA", [use(), use(serial=2)])])
        b = sample([(-8, "HasB", [use()])])
        model = _model.Corpus(dict(a=a, b=b, c=b))
        result = dict(model.predict(a.groups, "a"))[-3]
        self.assertEqual(result.candidate.name, "HasB")
        self.assertEqual(result.support, 2)
        scores = _audit.validate(model, dict(a=a, b=b, c=b))
        self.assertEqual(scores["routes"]["typed"]["wrong"], 2)
        self.assertFalse(_audit.supported(scores, "typed", "HasB"))
        self.assertTrue(scores["counterexamples"])
        self.assertEqual(dict(model.predict(a.groups, {"a", "b", "c"}))[-3].typed, ())

    def test_local_rank_and_import_order_are_separate_constraints(self):
        both = sample([(-2, "HasB", [use(11)]), (-3, "HasA", [use(7)])])
        model = _model.Corpus(dict(a=both, b=both, c=both))
        guess = dict(model.predict({-9: query(-9, [use(25)]), -10: query(-10, [use(18)])}))
        self.assertEqual(guess[-9].route, "rank")
        self.assertEqual(guess[-9].candidate.name, "HasB")
        self.assertEqual(guess[-10].candidate.name, "HasA")
        # The local-name order can resolve both aliases by itself. Reverse only
        # the two import positions and check the independent pair evidence.
        reversed_imports = {-2: query(-2, [use(7)]), -3: query(-3, [use(11)])}
        self.assertFalse(dict(model.predict(reversed_imports))[-2].consistent)
        lone = dict(model.predict(reversed_imports, {"a", "b"}))[-2]
        self.assertTrue(lone.consistent)
        self.assertEqual(lone.support, 1)
        self.assertEqual(_report._status(lone, {}), "insufficient_cards")

    def test_duplicate_name_or_unwritable_slot_cannot_break_a_tie(self):
        a = sample([(-3, "HasA", [use()])])
        model = _model.Corpus(dict(a=a, b=a))
        blocked = dict(model.predict({-4: query(-4, [use()]), -5: query(-5, [use(9)])}))
        self.assertTrue(all(not p.consistent and p.candidate is None for p in blocked.values()))
        wrong = replace(use(), slots=(replace(use().slots[0], temporary=False),))
        self.assertEqual(model.domain(query(-7, [wrong]), frozenset()), ())

    def test_reference_annotations_are_checked_against_the_same_argument(self):
        class Names:
            locals = {(3, (5, 0)): "value"}
        group = query(-2, [use()])
        step = dict(i=15, bo=15, fn="HasA", args=[dict(scope="local", var="value")],
                    outs=[dict(param=0, slot="value")])
        def check(row):
            return _extract._annotations(row, group, group.uses[0], Names(), "HasA", None)
        self.assertEqual(check(step), (0,))
        for row in (dict(step, bo=18), dict(step, fn="HasB"),
                    dict(step, outs=[dict(param=0, slot="other")]),
                    dict(step, outs=[dict(param=False, slot="value")])):
            with self.assertRaises(ValueError):
                check(row)

    def test_serial_spelling_and_ambiguous_stem(self):
        group = query(-3, [use(8), use(8, serial=2)])
        method = dict(arity=1, sites=_extract.trace(group))
        alias = dict(generated=[0], stems=[dict(position=0, early=True, base="CallFunc_Test", cards=3)])
        result = _report._locals(method, alias)
        self.assertEqual([r["values"][0]["name"] for r in result], ["CallFunc_Test", "CallFunc_Test_1"])
        alias["stems"].append(dict(position=0, early=True, base="CallFunc_test", cards=1))
        self.assertIsNone(_report._locals(method, alias))


class Exclude(dict):
    def __init__(self, source, forbidden):
        super().__init__(source)
        self.forbidden = forbidden

    def get(self, key, *default):
        if key in self.forbidden:
            raise AssertionError("consulted target's old program")
        return super().get(key, *default)

    def __getitem__(self, key):
        if key in self.forbidden:
            raise AssertionError("consulted target's old program")
        return super().__getitem__(key)


@unittest.skipUnless(inventory.STEAM.exists() and (alignment.HOME / "BotData/card-ir.json").is_file(),
                     "requires local reviewed build")
class ReviewedProgram(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = inventory._build(inventory.STEAM)
        if build != static_evidence.BUILD or not (storage.DATA / "latest.json").exists():
            raise unittest.SkipTest("missing reviewed report")
        run = storage.read(storage.DATA / "latest.json")["run_id"]
        report = storage.read(storage.DATA / build / run / "report.json")
        cls.rows = {r["id"]: r for r in report["cards"] if r.get("official_id")}
        cls.targets = {k for k, r in cls.rows.items() if r["static"]["has_local_functions"]
                       and not r.get("generated") and not r.get("compiled")}
        cls.catalog = report["catalog"]
        cls.index, _ = alignment.load_index()
        cls.helpers = pipeline.helper_status(inventory.STEAM)
        cls.proof = api.inspect_report(report, helpers=cls.helpers, index=Exclude(cls.index, cls.targets))

    def body(self, key):
        return inventory.read_record(dict(self.rows[key], steam_build=static_evidence.BUILD))

    def test_counts_and_stable_json(self):
        proof = self.proof
        self.assertEqual(json.loads(storage.canonical(proof)), proof)
        self.assertEqual(proof["inputs"], api.input_summary(self.rows, self.catalog))
        self.assertEqual(proof["groups"].keys(), self.targets)
        self.assertFalse(self.targets.intersection(proof["validation"]["cards"]))
        self.assertFalse(proof["eligible"] or proof["execution_verified"] or proof["default_enabled"])
        summary = proof["summary"]
        for key, value in api.totals(proof["groups"]).items():
            self.assertEqual(summary[key], value)
        self.assertEqual(summary["structural_calls"] + summary["conditional_calls"], summary["candidate_calls"])
        self.assertEqual(sum(summary["opcode_calls"].values()), summary["calls"])
        self.assertEqual(sum(summary["status_calls"].values()), summary["calls"])
        self.assertLessEqual(summary["candidate_calls"], summary["annotation_consensus"])
        self.assertGreater(summary["structural_calls"], 0)
        self.assertGreater(summary["status_calls"]["multiple"], 0)
        self.assertGreater(summary["consensus_boolean_calls"], summary["candidate_boolean_calls"])

    def test_holdouts_and_failures_remain_visible(self):
        checks = self.proof["validation"]
        self.assertGreater(checks["repeated_structure_cards"], 0)
        for run in (checks, checks["same_structure"]):
            self.assertGreater(run["consensus"]["calls"], 12000)
            self.assertEqual(run["consensus"]["wrong"], 0)
            self.assertGreater(run["routes"]["loop"]["matched"], 3500)
            self.assertEqual(run["routes"]["loop"]["wrong"], 0)
            self.assertGreater(run["routes"]["flow"]["wrong"], 0)
            self.assertGreater(run["routes"]["neighbor"]["wrong"], 0)
        self.assertTrue(any(row["predicted"] == "BooleanAND" and row["expected"] == "BooleanOR"
                            for row in checks["counterexamples"]))
        self.assertTrue(any(row["predicted"] == "IsLocatedOnBoard" and row["expected"] == "IsLocatedInHand"
                            for row in checks["counterexamples"]))

    def test_extra_output_slots_and_annotation_divergence_are_not_bound(self):
        labels = self.proof["aliases"]
        self.assertEqual(labels["Map_Find"]["generated"], [2, 3])
        self.assertEqual(labels["Split"]["generated"], [2, 3, 6])
        self.assertEqual({tuple(r["outputs"]) for r in labels["getHasGameplayTag"]["annotations"]}, {(), (1,)})
        for group in self.proof["groups"].values():
            for m in group["methods"].values():
                if m["hypothesis"] in ("getHasGameplayTag", "Map_Find", "Split"):
                    self.assertFalse(m["compiler_candidate"])
                if m["compiler_candidate"]:
                    self.assertFalse(m["eligible"] or m["execution_verified"])
                    for site in m["locals"]:
                        self.assertEqual([v["parameter"] for v in site["values"]],
                                         [None] if m["assignment"] else m["outputs"])

    def test_bindings_reject_stale_inputs_and_context_is_optional(self):
        key = next(k for k, group in self.proof["groups"].items()
                   if any(m["route"] == "conditional" for m in group["methods"].values()))
        item, body = self.rows[key], self.body(key)
        basic = api.bindings(self.proof, item, body)
        extra = api.bindings(self.proof, item, body, allow_context=True)
        self.assertTrue(basic.keys() < extra.keys())
        self.assertEqual(extra, api.reconstruct(self.proof, item, allow_context=True))
        for (op, n), proposal in extra.items():
            self.assertIn(op, (0x1c, 0x68))
            self.assertLess(n, 0)
            self.assertFalse(proposal["execution_verified"] or proposal["eligible"])
        with self.assertRaises(ValueError):
            api.bindings(self.proof, item, body[:-1])
        with self.assertRaises(ValueError):
            api.bindings(self.proof, dict(item, sha256="bad"), body)
        with self.assertRaises(ValueError):
            api.bindings(self.proof, item, body, allow_context=1)
        changed = deepcopy(self.proof)
        method = next(m for m in changed["groups"][key]["methods"].values() if m["compiler_candidate"])
        method["outputs"] = [99]
        with self.assertRaisesRegex(ValueError, "stale_native_proof"):
            api.bindings(changed, item, body)
        changed["groups"][key]["methods_sha256"] = storage.digest(changed["groups"][key]["methods"])
        with self.assertRaisesRegex(ValueError, "changed_native_destinations"):
            api.reconstruct(changed, item, allow_context=True)

    def test_explicit_target_even_if_it_had_a_reference(self):
        key = next(k for k, v in self.proof["validation"]["cards"].items() if v["imports"] >= 10)
        rows = dict(self.rows)
        rows[key] = dict(rows[key], program_sha256="target-program-must-not-be-used", dependencies=["forbidden"])
        p = api.observe(rows, self.catalog, self.helpers, index=Exclude(self.index, {key}), targets=key)
        self.assertEqual(p["inputs"], api.input_summary(rows, self.catalog, targets=[key]))
        self.assertEqual(set(p["groups"]), {key})
        self.assertNotIn(key, p["validation"]["cards"])
        self.assertTrue(p["groups"][key]["methods"])


if __name__ == "__main__":
    unittest.main()
