from pathlib import Path
from dataclasses import replace
from copy import deepcopy
import json
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from kards_rules import inventory
from kards_rules.alignment import align, load_index, HOME
from kards_rules.bytecode import Reader, decode
from kards_rules.demo import run_demo, SELECTION
from kards_rules.linker import link_transfer, FRIEND, ENEMY
from kards_rules.runtime import ordinary_board, play
from kards_rules.storage import snapshot, read, save


class PureTests(unittest.TestCase):
    def test_body_rejects_misaligned_jump_and_unknown_token(self):
        with self.assertRaisesRegex(ValueError, "指令边界"):
            Reader(bytes([6, 2, 0, 0, 0, 83])).read(6)
        with self.assertRaisesRegex(ValueError, "0xff"):
            Reader(bytes([255, 83])).read(2)
        with self.assertRaisesRegex(ValueError, "完整结束"):
            decode(b"card_event_123_title")

    def test_no_empty_approval(self):
        with self.assertRaises(ValueError):
            align({}, {"steps": []})
        with self.assertRaises(ValueError):
            link_transfer({})

    def test_immutable_report(self):
        with tempfile.TemporaryDirectory() as folder:
            obj = {"build": "123", "name": "示例"}
            path = snapshot(folder, "test", obj)
            self.assertEqual(path, snapshot(folder, "test", obj))
            with self.assertRaises(ValueError):
                save(path, {}, immutable=True)
            self.assertEqual(read(path), obj)


@unittest.skipUnless(inventory.STEAM.is_file() and HOME.is_dir(), "requires local client and offline KLink")
class CrossCard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inv = inventory.scan()
        cls.items = {row["id"]: row for row in cls.inv["cards"] if row["id"] in SELECTION}
        cls.symbols = load_index()[0]
        cls.bodies = {key: decode(inventory.read_record(row)) for key, row in cls.items.items()}

    def test_identification_ignores_name_text_and_numeric_indices(self):
        from kards_rules.linker import TRANSFER
        for key, functions in self.bodies.items():
            program = link_transfer(functions, self.symbols.get(key))
            self.assertTrue(program.sites)
            self.assertTrue(all(program.symbols.name(functions[program.graph].steps[pc][2]) == TRANSFER
                                for pc, _ in program.sites))
        # Deliberately assign a different reference to *all* occurrences of
        # a symbol. The two cards' identifiers are not global method names.
        before = link_transfer(self.bodies[SELECTION[0]])
        test = deepcopy(before.code)
        fn = test[before.graph]
        steps = fn.steps
        for pc, _ in before.sites:
            old = steps[pc]
            steps[pc] = (*old[:2], ("call", old[2][1], 45678, old[2][3]))
        after = link_transfer(test)
        self.assertEqual(after.targets, (FRIEND, ENEMY))
        self.assertEqual(play(after, 8, ordinary_board(), ("A", "B")),
                         play(before, 8, ordinary_board(), ("A", "B")))
        # A different single call is not a safe re-numbering.
        steps[pc] = old
        with self.assertRaises(ValueError):
            link_transfer(test)

    def test_changed_constant_does_not_reuse_old_meaning(self):
        key = SELECTION[1]
        reference = deepcopy(self.symbols[key])
        code = reference["locals"]["CanPlayFromHand"]
        changed = next(s for s in code if s.get("src", {}).get("str") == "enemy_unit")
        changed["src"]["str"] = "changed"
        with self.assertRaisesRegex(ValueError, "常量"):
            align(self.bodies[key], reference)

    def test_dual_target_map_is_checked_not_inferred_from_order(self):
        routines = deepcopy(self.bodies[SELECTION[0]])
        guard = link_transfer(routines).guard
        pair = link_transfer(routines).check_pair
        # The two predicates have the same function signature. Repointing
        # either wrapper to the other's predicate must invalidate the path.
        first, second = routines[4].local_name, routines[5].local_name
        routines[4] = replace(routines[4], local_name=second)
        routines[5] = replace(routines[5], local_name=first)
        with self.assertRaisesRegex(ValueError, "本地名称表"):
            link_transfer(routines)
        routines = deepcopy(self.bodies[SELECTION[0]])
        call = next(s for s in routines[guard].steps.values()
                    if s[0] == "call" and s[2] == routines[pair].local_name[0])
        call[3][:2] = call[3][1::-1]
        with self.assertRaisesRegex(ValueError, "目标查询与检查顺序"):
            link_transfer(routines)

    def test_ordinary_and_frontline_without_old_tables(self):
        prog = link_transfer(self.bodies[SELECTION[1]], self.symbols[SELECTION[1]])
        self.assertEqual(prog.targets, (ENEMY,))
        for extra, status in ((0, "ok"), (1, "illegal")):
            before = ordinary_board(left=4, front="B", extra=extra)
            executed = play(prog, 10, before, ["B"])
            self.assertEqual(executed["status"], status)
        self.assertEqual(executed["after"], before)

    def test_full_demo_with_independent_positions(self):
        report = run_demo(inv=self.inv)
        self.assertEqual((report["total_boards"], report["kernel_attempts"]), (384, 576))
        self.assertEqual(report["live_games"], 0)
        self.assertEqual(report["grade"], "yellow")
        self.assertEqual(report["isolation"]["committed_steps"], 0)
        self.assertEqual(report["isolation"]["unaffected_branch"], "ok")
        self.assertEqual(report["first_changed_step"], {"step": 2, "field": "units"})
        double, single = (report["cards"][x] for x in SELECTION)
        self.assertEqual(double["normal"]["after"]["kredits"], 2)
        self.assertEqual(single["normal"]["after"]["kredits"], 0)
        self.assertEqual(single["normal"]["after"]["units"][1]["slot"], 2)
        self.assertEqual(double["matrix"]["forced_order"], 28)
        # Optional old evidence is checked only after the new immutable result exists.
        old = ROOT / "evidence/code-talkers-20261212/client-result.json"
        if old.is_file() and report["build"] == "27198077":
            summary = json.loads(old.read_bytes())["independent_primitives"]
            for key, old_key in (("ok", "allowed"), ("illegal", "rejected")):
                self.assertEqual(double["matrix"][key], 2 * summary[old_key])


if __name__ == "__main__":
    unittest.main(verbosity=2)
