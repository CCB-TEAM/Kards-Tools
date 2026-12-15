"""Regression tests for declaration matching, cohort leakage and scoped alias hints."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, inventory, pipeline, shared_signatures as api, static_evidence, storage
from kards_rules.shared_signatures import _learning as learning, _physical as physical, _resolver as resolver


class NegativeExamples(unittest.TestCase):
    def test_complete_order_uses_actual_class_keys(self):
        ranks = {51: 8, 52: 1, 53: 6}
        self.assertEqual(physical.reduce_order([[51, 52], [53, 52], [51, 53]], ranks), [(52,), (53,), (51,)])
        with self.assertRaises(ValueError):
            physical.reduce_order([[51], [52]], ranks)
        with self.assertRaises(ValueError):
            physical.reduce_order([[51], [51]], ranks)
        with self.assertRaisesRegex(ValueError, "duplicate_scope_rank"):
            physical.reduce_order([[51], [52]], {51: 6, 52: 6})

    def test_output_annotation_cannot_name_another_variable(self):
        step = dict(op="call", fn="x", recv=dict(var="cardFunction", scope="instance"),
                    args=[{"var": "y"}], outs=[dict(param=0, slot="y")])
        self.assertEqual(learning._slots(step, "x"), (0,))
        for changed in (dict(step, outs=[dict(param=0, slot="z")]),
                        dict(step, outs=[dict(param=False, slot="y")]),
                        dict(step, recv=dict(var="cardFunction", scope="local"))):
            with self.assertRaises(ValueError):
                learning._slots(changed, "x")

    def test_false_boolean_role_requires_operand_and_immediate_control(self):
        shape = (("self", "object"), ("var", "bool"), ("var", "object"))
        def role(kind, index=1, selected=True):
            site = physical.Site(3, 14, True, shape, ((index, 23, kind),), (), (), (), ())
            return set(physical._contexts({9: [site]}, selected)[0][9])
        self.assertEqual(role("unless"), {"selected_object_guard"})
        self.assertFalse(role("unless", 2))
        self.assertFalse(role("unless", selected=False))
        self.assertFalse(role("pop_unless"))

    def test_context_never_overrules_physical_match(self):
        known = dict(route="declaration", name="a", status="supported")
        weaker = dict(route="shape", name="b", status="supported")
        self.assertEqual(resolver._pick([known, weaker], False), (known, "declaration"))
        self.assertEqual(resolver._pick([dict(known, status="insufficient_examples"), weaker], False),
                         (None, "contradictory_routes"))
        self.assertEqual(resolver._pick([weaker], True), (None, "ambiguous_pattern"))

    def test_full_record_excluded_even_when_repeated(self):
        class TestLibrary:
            ranks = {3: 2, 4: 4}
        ref = physical.Site(3, 14, True, (("self", "object"),), (), (), (), (), ())
        group = physical.Group(8, (ref, ref), (3, 4), (3, 4), ())
        obs = learning.Example({6: group}, {6: learning.Label("a", ((), ()))})
        corpus = learning.Corpus({"x": obs}, TestLibrary())
        self.assertEqual(corpus.model().support, {"a": 1})
        model = corpus.model(frozenset({"x"}))
        self.assertFalse(model.support)
        self.assertEqual(list(corpus.guesses(group, model)), [])


class Forbidden(dict):
    def __init__(self, source, withheld):
        super().__init__(source)
        self.withheld = withheld

    def get(self, key, *default):
        if key in self.withheld:
            raise AssertionError("consulted held-out card index")
        return super().get(key, *default)

    def __getitem__(self, key):
        if key in self.withheld:
            raise AssertionError("consulted held-out card index")
        return super().__getitem__(key)


@unittest.skipUnless(inventory.STEAM.is_file() and (alignment.HOME / "BotData/card-ir.json").is_file(),
                     "requires reviewed local sources")
class LocalSignatures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = inventory._build(inventory.STEAM)
        if build != static_evidence.BUILD or not (storage.DATA / "latest.json").exists():
            raise unittest.SkipTest("missing local report or unreviewed build")
        run = storage.read(storage.DATA / "latest.json")["run_id"]
        report = storage.read(storage.DATA / build / run / "report.json")
        cls.rows = {r["id"]: r for r in report["cards"] if r.get("official_id")}
        cls.catalog = report["catalog"]
        cls.index, _ = alignment.load_index()
        cls.helpers = pipeline.helper_status(inventory.STEAM)
        cls.targets = {k for k, r in cls.rows.items() if r["static"]["has_local_functions"]
                       and not r.get("generated") and not r.get("compiled")}
        cls.proof = api.inspect_report(report, helpers=cls.helpers, index=Forbidden(cls.index, cls.targets))

    def body(self, key):
        return inventory.read_record(dict(self.rows[key], steam_build=static_evidence.BUILD))

    def test_queue_summary_and_denominator(self):
        p = self.proof
        self.assertEqual(json.loads(json.dumps(p)), p)
        self.assertEqual(p["inputs"], api.input_summary(self.rows, self.catalog))
        self.assertEqual(set(p["groups"]), self.targets)
        self.assertFalse(self.targets.intersection(p["validation"]["cards"]))
        s = p["summary"]
        self.assertEqual((s["shared_methods"], s["signature_shapes"], s["single_signature_methods"]), (300, 155, 103))
        self.assertEqual(s["structural"] + s["conditional"] + s["unresolved"], s["calls"])
        self.assertEqual(sum(s["blocked"].values()), s["unresolved"])
        self.assertGreater(s["unique_declarations"], s["unique_before_order"])
        self.assertLessEqual(s["all_shared_candidates"], s["with_candidate"])
        self.assertFalse(p["eligible"] or p["default_enabled"] or p["execution_verified"])
        self.assertFalse(any(g["whole_card"] or g["eligible"] for g in p["groups"].values()))

    def test_all_held_routes_preserve_known_counterexamples(self):
        scores = self.proof["validation"]
        self.assertEqual(len(scores["cards"]), scores["held_cards"])
        self.assertGreaterEqual(scores["routes"]["declaration"]["correct"], 2600)
        self.assertEqual(scores["routes"]["declaration"]["wrong"], 0)
        self.assertGreater(scores["routes"]["declaration"]["output_mismatch"], 0)
        self.assertGreater(scores["routes"]["shape"]["wrong"], 0)
        self.assertGreater(scores["routes"]["paired_second"]["wrong"], 0)
        self.assertIn("ChangeHeavyArmor", {f["observed"] for f in scores["failures"]})
        for c in scores["challenges"].values():
            self.assertEqual(c["wrong"].get("declaration", 0), 0)
            self.assertTrue(c["failures"])

    def test_explicit_target_can_remove_the_only_counterexample(self):
        withheld = {"card_unit_su_152", "card_event_guerilla_warfare_school", "card_unit_24th_uhlan"}
        p = api.observe(self.rows, self.catalog, self.helpers, index=Forbidden(self.index, withheld), targets=withheld)
        self.assertEqual(set(p["groups"]), withheld)
        self.assertNotIn("card_unit_su_152", p["validation"]["cards"])
        self.assertEqual(p["inputs"], api.input_summary(self.rows, self.catalog, targets=sorted(withheld)))
        for key, number in [("card_unit_su_152", 21), ("card_event_guerilla_warfare_school", 45),
                            ("card_unit_24th_uhlan", 21)]:
            allowed = api.bindings(p, self.rows[key], self.body(key), allow_context=True, allow_unused_adapters=True)
            self.assertNotIn((0x45, number), allowed)
        # Another method on the same card is recoverable by a physical declaration.
        key = "card_event_guerilla_warfare_school"
        m = api.bindings(p, self.rows[key], self.body(key))[0x45, 44]
        self.assertEqual((m["name"], m["declaration"], m["outputs"]), ("GetRandomCard", 151, [2]))

    def test_compiler_options_and_stale_sources(self):
        key = next(k for k, g in self.proof["groups"].items()
                   if any(t["compiler_candidate"] and t["route"] == "declaration" for t in g["methods"].values()))
        row, raw = self.rows[key], self.body(key)
        result = api.bindings(self.proof, row, raw)
        self.assertTrue(result)
        for (op, _), hint in result.items():
            self.assertEqual(op, 0x45)
            self.assertFalse(hint["conditional"] or hint["eligible"] or hint["execution_verified"])
            self.assertEqual(hint["outputs"], [i for i, p in enumerate(hint["signature"]) if p.startswith("out:")])
        altered = deepcopy(self.proof)
        altered["groups"][key]["methods"][str(next(iter(result))[1])]["receiver"] = 0
        with self.assertRaisesRegex(ValueError, "stale_shared_proof"):
            api.bindings(altered, row, raw)
        with self.assertRaises(ValueError):
            api.bindings(self.proof, row, raw[:-1])
        with self.assertRaises(ValueError):
            api.bindings(self.proof, dict(row, sha256="bad"), raw)
        with self.assertRaises(ValueError):
            api.bindings(self.proof, row, raw, allow_context=1)

    def test_unused_adapter_is_opt_in_and_not_accepted_if_referenced(self):
        p = self.proof
        n = 0
        for key, group in p["groups"].items():
            checks = {int(i): m for i, m in group["methods"].items()
                      if (m.get("contract") or {}).get("adapter")}
            if not checks:
                continue
            row, raw = self.rows[key], self.body(key)
            normal = api.bindings(p, row, raw, allow_context=True)
            extended = api.bindings(p, row, raw, allow_context=True, allow_unused_adapters=True)
            for index, method in checks.items():
                self.assertNotIn((0x45, index), normal)
                if method["contract"]["referenced_elsewhere"]:
                    self.assertNotIn((0x45, index), extended)
                elif method["contract"]["unused_temporaries"]:
                    entry = extended[0x45, index]
                    self.assertIn(entry["adapter"], ("implicit_id", "isolated_spawn"))
                    self.assertTrue(all(set(entry["outputs"]) <= set(s["unused_temporaries"]) for s in entry["sites"]))
                    n += len(entry["sites"])
        self.assertGreater(n, 0)
        self.assertEqual(n, p["summary"]["adapters_unused"])


if __name__ == "__main__":
    unittest.main()
