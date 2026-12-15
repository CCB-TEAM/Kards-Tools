"""Current bytecode replays, contradictory inputs and an independent import-order check."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, compiler, guard_changes as guards, inventory
from kards_rules.bytecode import decode
from kards_rules.pipeline import helper_status


@unittest.skipUnless(inventory.STEAM.is_file() and alignment.HOME.is_dir(), "requires local offline inputs")
class GuardUpdate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        inv = inventory.scan()
        if inv["source"]["steam_build"] != "27198077":
            raise unittest.SkipTest("requires the reviewed build")
        cls.items = {r["id"]:r for r in inv["cards"] if r["status"] == "matched" and r.get("official_id")}
        cls.index = alignment.load_index()[0]
        cls.helpers = helper_status(inventory.STEAM)

    def parts(self, name):
        c = self.items[name]
        return c, decode(inventory.read_record(c)), self.index[name]

    def test_injected_conditions_are_not_training_labels(self):
        total = 0
        changes = []
        for key in self.items.keys() & self.index.keys():
            if guards.EVENT not in self.index[key]["entrypoints"]:
                continue
            item, routines, old = self.parts(key)
            original = deepcopy(old)
            try:
                _, hints = guards.reconcile(routines, old)
            except ValueError:
                continue
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    compiler.compile_current(item, routines, old, self.helpers, training=True)
                pg, names, _ = compiler.compile_current(item, routines, old, self.helpers)
                self.assertEqual(old, original)
                info, = names.guard_changes
                changes.append(info)
                self.assertEqual(info["values"], [1,6])
                self.assertTrue(info["inferred"])
                self.assertEqual(info["entry"], pg["entrypoints"][guards.EVENT])
                self.assertEqual(info["entry"], hints.entries[guards.EVENT])
                self.assertEqual([s["bo"] for s in pg["steps"]], [
                    p for f in routines.values() if f.graph for p, s in f.steps.items() if s[0] != "dispatch"])
                total += info["comparisons_checked"]
        self.assertEqual(len(changes), 12)
        self.assertEqual(total, 5376)
        self.assertEqual(sum(bool(g["moved"]) for g in changes), 1)
        self.assertEqual(sum(g["previous"] == [1,2,3] for g in changes), 2)

    def test_current_values_are_read_not_assumed(self):
        c, r, old = self.parts("card_unit_argyllshire_highlanders")
        graph = next(f for f in r.values() if f.graph)
        pg, s, _ = compiler.compile_current(c, r, old, self.helpers)
        info, = s.guard_changes
        second = info["comparisons"][1]
        graph.steps[second][2][3][1] = ("const", 7)
        changed, labels, _ = compiler.compile_current(c, r, old, self.helpers)
        self.assertEqual(labels.guard_changes[0]["values"], [1,7])
        self.assertNotEqual(changed["steps"], pg["steps"])
        with self.assertRaises(ValueError):
            guards.verify(changed, info)
        graph.steps[second][2][3][1] = ("const", True)
        with self.assertRaises(ValueError):
            compiler.compile_current(c, r, old, self.helpers)

    def test_ambiguous_import_and_cross_event_reads_are_isolated(self):
        for name in ("card_unit_139_gebirgsjager", "card_unit_caproni_ca_133", "card_unit_sissiosasto_5d"):
            with self.assertRaises(ValueError):
                compiler.compile_current(*self.parts(name), self.helpers)

    def test_bad_byte_source_branch_or_unrelated_call_rejected(self):
        c, raw, old = self.parts("card_unit_argyllshire_highlanders")
        _, hints, _ = compiler.compile_current(c, raw, old, self.helpers)
        change, = hints.guard_changes
        for action in ("type", "import", "branch", "event", "output", "target"):
            r = deepcopy(raw)
            f = next(f for f in r.values() if f.graph)
            comparisons = change["comparisons"]
            join = change["combine"]
            method = f.steps[comparisons[0]][2][3][0][1]
            if action == "type":
                f.types[method] = "bool"
            elif action == "import":
                x = f.steps[join]
                f.steps[join] = (*x[:2], ("call", 104, -99, x[2][3]))
            elif action == "branch":
                f.steps[change["branch"]] = ("unless", comparisons[1], f.steps[change["gate"]][1])
            elif action == "event":
                wrapper = next(w for w in r.values() if w.wrapper)
                wrapper.types[wrapper.inputs[1]] = "num"
            elif action == "output":
                f.steps[join][2][3][1] = f.steps[comparisons[0]][1]
            else:
                pc = next(p for p, s in f.steps.items() if s[0] == "jump")
                f.steps[pc] = ("jump", join)
            with self.subTest(action=action), self.assertRaises(ValueError):
                compiler.compile_current(c, r, old, self.helpers)

    def test_receiver_reaudit_must_check_the_new_object_and_the_old_signature(self):
        from kards_rules import receiver_evidence, analysis
        from kards_rules.storage import digest
        c, raw, old = self.parts("card_unit_blue_legion")
        pg, signs, _ = compiler.compile_current(c, raw, old, self.helpers)
        analysis._apply_profile(pg, analysis._profile(c, inventory.read_record(c)))
        row = dict(c, compiled=True, program_sha256=digest(pg))
        result = receiver_evidence.run([row], helpers=self.helpers, index=self.index, details=True)
        self.assertEqual((result["failed"], result["isolate"]), ({}, {}))
        self.assertEqual(result["summary"]["status"], {"offline_pair": 4})
        change, = signs.receiver_changes
        self.assertEqual(next(s["origin"] for s in result["sites"] if s["pc"] == change["pc"]), "event_0")
        graph = next(f for f in raw.values() if f.graph)
        labels = receiver_evidence.sites._labels(graph, pg["steps"], pg, raw)
        frozen = deepcopy(old)
        for key, value in (("field", "K2Node_Event_other"), ("parameter", 1), ("pc", 416)):
            bad = deepcopy(signs)
            bad.receiver_changes[0][key] = value
            with self.subTest(key=key), self.assertRaises((ValueError, KeyError)):
                receiver_evidence.sites._reference_forms(old["steps"], pg["steps"], graph, labels, bad)
        self.assertEqual(frozen, old)

    def test_receiver_and_variable_order_must_both_be_recovered(self):
        c, raw, old = self.parts("card_unit_blue_legion")
        frozen = deepcopy(old)
        program, names, _ = compiler.compile_current(c, raw, old, self.helpers)
        site, = names.receiver_changes
        self.assertTrue(site["paired_outputs"])
        target = next(t for t in program["steps"] if t["bo"] == site["pc"])
        self.assertEqual(target["recv"], dict(scope="local", var="K2Node_Event_cardMoved"))
        self.assertEqual(old, frozen)
        with self.assertRaises(ValueError):
            compiler.compile_current(c, raw, old, self.helpers, training=True)
        frame = next(f for f in raw.values() if f.graph)
        frame.types[frame.steps[site["pc"]][1][1]] = "bool"
        with self.assertRaises(ValueError):
            compiler.compile_current(c, raw, old, self.helpers)

    def test_current_import_neighbors_on_cards_outside_reconstruction(self):
        votes, sources = Counter(), set()
        for key in self.items.keys() & self.index.keys():
            if "BooleanAND" not in str(self.index[key]) or "EqualEqual_ByteByte" not in str(self.index[key]):
                continue
            _, body, reference = self.parts(key)
            try:
                labels = alignment.align(body, reference)
            except ValueError:
                continue
            # Hide the middle import. Predict it from typed arguments and its two anchors alone.
            names = {i:n for (op,i),n in labels.methods.items() if op == 104 and i < 0}
            for f in body.values():
                for node in f.steps.values():
                    op = guards._binary(f, node)
                    if (op and names.get(op[2]-1) == guards.EQUAL and names.get(op[2]+1) == guards.BOTH
                            and all(v[0] == "var" and f.types.get(v[1]) == "bool" for v in op[3])):
                        votes[names[op[2]]] += 1
                        sources.add(key)
        self.assertEqual(set(votes), {guards.EITHER})
        self.assertGreaterEqual(len(sources), 30)
        self.assertGreaterEqual(votes[guards.EITHER], 45)


if __name__ == "__main__":
    unittest.main()
