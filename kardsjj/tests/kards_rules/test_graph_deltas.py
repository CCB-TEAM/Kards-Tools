"""Callers must never inherit a missing effect or an uninitialized local output."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, bytecode, compiler, graph_deltas as gd, inventory, pipeline, revision
from kards_rules.graph_deltas.formatting import _parts


class FiniteTransformations(unittest.TestCase):
    def test_unknown_return_and_back_edge_rejected(self):
        steps = {0: ("unless", 2, ("const", True)), 1: ("set",), 2: ("return",)}
        with self.assertRaisesRegex(ValueError, "uninitialized"):
            gd._assigned_returns(steps, {1}, [2])
        with self.assertRaisesRegex(ValueError, "cycle"):
            gd._assigned_returns({0: ("jump", 0)}, set(), [])
        gd._assigned_returns({0: ("set",), 1: ("return",)}, {0}, [1])

    def test_templates_are_finite_and_unambiguous(self):
        self.assertEqual(_parts("a +{left} -{right}", ["right", "left"]),
                         ["a +", "left", " -", "right", ""])
        for source, keys in [("{left}", ["right"]), ("{a}{a}", ["a","a"]), ("{a:.2f}", ["a"]),
                             ("{{a}}", ["a"]), ("{a}%", ["a"]), ("", [])]:
            with self.subTest(source=source), self.assertRaises(ValueError):
                _parts(source, keys)


@unittest.skipUnless(inventory.STEAM.is_file() and alignment.HOME.is_dir(), "requires local offline inputs")
class DeltaIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        inv = inventory.scan()
        if inv["source"]["steam_build"] != revision.BASE:
            raise unittest.SkipTest("requires the reviewed build")
        cls.items = {r["id"]:r for r in inv["cards"] if r["status"]=="matched" and r.get("official_id")}
        cls.index = alignment.load_index()[0]
        cls.helpers = pipeline.helper_status(inventory.STEAM)

    def read(self, name):
        item = self.items["card_"+name]
        return item, bytecode.decode(inventory.read_record(item)), self.index[item["id"]]

    def test_only_current_graph_addresses_are_executable(self):
        examples = dict(integer_format=("event_carrier_battle","event_seize_the_initiative","unit_115th_separate_btn"),
                        event_blocks=("event_cruiser_scouts","unit_yokosuka_e14y"),
                        self_destination=("event_high_altitude_bombing",),
                        vector_literal=("event_mass_deployment",),
                        unreferenced_empty_body=("unit_thunderbolt",),
                        return_slot=("event_patton",))
        for kind, keys in examples.items():
            for key in keys:
                with self.subTest(key=key):
                    item, routines, old = self.read(key)
                    original = deepcopy((routines, old))
                    with self.assertRaises(ValueError):
                        compiler.compile_current(item, routines, old, self.helpers, training=True)
                    pg, labels, _ = compiler.compile_current(item, routines, old, self.helpers)
                    self.assertEqual(original, (routines, old))
                    change, = labels.current_recovery
                    self.assertEqual(change["kind"], kind)
                    self.assertEqual([s["bo"] for s in pg["steps"]],
                        [p for f in routines.values() if f.graph for p,n in f.steps.items() if n[0]!="dispatch"])
                    self.assertTrue(all(s.get("dst", True) for s in pg["steps"]))
                    if kind=="event_blocks":
                        played = [s.get("fn") for s in pg["steps"] if s["bo"]>=change["pc"]]
                        self.assertIn("Forecast", played)
                        self.assertFalse(set(played).intersection(change["omitted"]))
                    if kind=="integer_format":
                        op = next(s for s in pg["steps"] if s["bo"]==change["pc"])
                        self.assertEqual(op["src"]["math"], "Concat_StrStr")
                        self.assertIn("Conv_IntToString", str(op))

    def test_unrecognized_object_destination_never_treated_as_self(self):
        item, fns, old = self.read("event_national_fire_service")
        with self.assertRaisesRegex(ValueError, "self_destination"):
            gd.match(item, fns, old, self.helpers)

    def test_cross_block_target_and_abandoned_reads_rejected(self):
        item, fns, old = self.read("event_cruiser_scouts")
        graph = next(f for f in fns.values() if f.graph)
        at = next(k for k,v in graph.steps.items() if v[0]=="jump")
        graph.steps[at] = ("jump", at)
        with self.assertRaisesRegex(ValueError, "missing_exit"):
            gd.match(item, fns, old, self.helpers)
        item, fns, old = self.read("event_cruiser_scouts")
        old = deepcopy(old)
        query = next(r for r in old["steps"] if r.get("fn")=="GetKreditsBySide")
        old["steps"][0]["args"][0] = {"var":query["outs"][0]["slot"], "scope":"local"}
        with self.assertRaisesRegex(ValueError,"retained_stale_read"):
            gd.match(item, fns, old, self.helpers)

    def test_skip_member_update_rejected(self):
        item, fns, old = self.read("event_carrier_battle")
        graph = next(f for f in fns.values() if f.graph)
        _, labels, _ = gd.match(item, fns, old, self.helpers)
        arg = labels.current_recovery[0]["arguments"][0]
        slot = graph.steps[arg["converter"]][2][3][0][1]
        graph.types[slot] = "object"
        with self.assertRaisesRegex(ValueError,"format_integer_input"):
            gd.match(item, fns, old, self.helpers)

    def test_changed_vector_or_missing_return_rejected(self):
        item, fns, old = self.read("event_mass_deployment")
        _, labels, _ = gd.match(item, fns, old, self.helpers)
        change, = labels.current_recovery
        graph = fns[change["routine"]]
        node = graph.steps[change["pc"]]
        graph.steps[change["pc"]] = (*node[:2], (*node[2][:2], (1.,0.,0.)))
        with self.assertRaisesRegex(ValueError, "not_zero_vector"):
            gd.match(item, fns, old, self.helpers)
        item, fns, old = self.read("event_patton")
        _, labels, _ = gd.match(item, fns, old, self.helpers)
        change, = labels.current_recovery
        local = fns[change["routine"]]
        first = next(p for p,n in local.steps.items() if n[0]=="unless")
        local.steps[first] = ("unless", change["pc"], local.steps[first][2])
        with self.assertRaisesRegex(ValueError, "uninitialized"):
            gd.match(item, fns, old, self.helpers)

    def test_different_build_rejected(self):
        item, fns, old = self.read("unit_thunderbolt")
        with self.assertRaisesRegex(ValueError, "unreviewed_delta"):
            gd.match(dict(item,steam_build="later"), fns, old, self.helpers)
