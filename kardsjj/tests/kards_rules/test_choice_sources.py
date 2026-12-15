"""Exercise the isolated evidence gates without reading any match or account data."""
from copy import deepcopy
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules.choice_sources import evaluator as ev, verification as proof, tags, scenes
from kards_rules import choice_sources, revision
from kards_rules.storage import digest


def instruction(pc, op, **args):
    return dict(i=pc, bo=pc, op=op, **args)


def assign(i, k, x):
    return instruction(i, "set", dst_scope="local", dst=k, src=x)


def query():
    definition = dict(attack=0, defense=0, cost=2, faction="Britain", kind="order", ordinary=True, category="active")
    pool = dict(definitions={"subject": definition}, unknown={})
    s = [assign(0, "v", dict(math="GetStaticCard", args=[dict(name="subject")])),
         instruction(1, "setArray", dst="cards", dst_scope="local", values=[dict(scope="local", var="v")]),
         assign(2, "markAsSeen", dict(bool=False)), assign(3, "keepOrder", dict(bool=True)),
         instruction(4, "return")]
    program = dict(locals={"GetChooseSpawnCards": s})
    scene = next(scenes.cases("subject", program, pool, 5))
    return ev.Query(program, scene, pool, {}, {}), program, scene, pool


class TestTagFields(unittest.TestCase):
    def test_boundaries_and_distinct_local_slots(self):
        tags2 = struct.pack("<IIIII", 2, 7, 0, 18, 0)
        self.assertEqual(tags._slots(tags2, []), [7, 18])
        self.assertEqual(tags._slots(b"\x00\x01" + tags2, [-1]), [7, 18])
        for bad in (tags2[:-1], tags2 + b"\x00", b"\x00\x01" + tags2, struct.pack("<III", 1, 2, 1),
                    struct.pack("<IIIII", 2, 7, 0, 7, 0), struct.pack("<I", 0)):
            with self.assertRaises(ValueError):
                tags._slots(bad, [])


class TestQueries(unittest.TestCase):
    def test_undefined_nonunit_stat_never_defaults_to_zero(self):
        model = query()[0]
        model.env["local", "x"] = ev.UNKNOWN_ATTACK
        check = dict(math="LessEqual_IntInt", args=[dict(var="x", scope="local"), dict(int=2)])
        self.assertIs(model.expr(check), ev.UNKNOWN_TEST)
        for op, control in (("BooleanAND", False), ("BooleanOR", True)):
            self.assertIs(model.expr(dict(math=op, args=[check, dict(bool=control)])), control)
            with self.assertRaisesRegex(ValueError, "unknown_decision"):
                model.expr(dict(math=op, args=[check, dict(bool=not control)]))
        self.assertEqual(model.guard_masks, 2)
        with self.assertRaisesRegex(ValueError, "boolean_required"):
            ev._bool(ev.UNKNOWN_TEST)

    def test_candidates_are_instances_and_empty_return_is_distinct(self):
        model, program, scene, pool = query()
        result = model.evaluate()
        self.assertEqual(result["observed"], dict(names=["subject"], ids=[0], mark=False, keep=True))
        self.assertEqual(result["steps"], 5)
        program["locals"]["GetChooseSpawnCards"][1] = assign(1, "cards", dict(
            scope="local", var="notPopulated", element_type="Object"))
        result = ev.Query(program, scene, pool, {}, {}).evaluate()
        self.assertEqual(result["observed"]["ids"], [])
        self.assertIsNone(result["output"]["ids"])

    def test_invalid_branch_receiver_and_mode_are_rejected(self):
        model, program, scene, pool = query()
        with self.assertRaisesRegex(ValueError, "explicit_receiver"):
            model._call("GetOppositeSide", model.self_card, [], 0)
        with self.assertRaisesRegex(ValueError, "unknown_choice_method"):
            model._call("invented", ev.LIBRARY, [], 0)
        with self.assertRaisesRegex(ValueError, "invalid_range"):
            model._random(0, -1)
        program["locals"]["GetChooseSpawnCards"][0] = instruction(0, "jumpIfNot", cond=dict(bool=False), to=99)
        with self.assertRaisesRegex(ValueError, "invalid_pc"):
            ev.Query(program, scene, pool, {}, {})

    def test_absent_false_and_text_flag(self):
        model = query()[0]
        args = [{"self": True}, {"str": "checked"}]
        model.scene.update(flag="checked")
        self.assertEqual(model._call("JSON_GetBool", ev.LIBRARY, args, 4), (False, False))
        model.scene.update(value=False)
        self.assertEqual(model._call("JSON_GetBool", ev.LIBRARY, args, 4), (False, True))
        model.scene.update(as_text=True, value=True)
        self.assertEqual(model._call("JSON_GetBool", ev.LIBRARY, args, 4), (False, False))

    def test_card_selection_does_not_accept_forged_traces_or_payments(self):
        model, program, scene, pool = query()
        initial = proof._initial(scene, pool)
        observed = dict(model.evaluate(), scene=scene, finishes=1, before=initial, after=deepcopy(initial),
                        faction=2, faults=0, unsupported={}, missing={}, diagnostics={}, error=None)
        checked = proof.check(program, scene, pool, {}, {}, observed, deepcopy(observed))
        self.assertTrue(checked["matched"])
        for change in (lambda x: x.update(pc_sha256="x"), lambda x: x.update(consumed=5),
                       lambda x: x["after"]["credits"].__setitem__(0, 11),
                       lambda x: x["observed"]["ids"].__setitem__(0, 888)):
            wrong = deepcopy(observed)
            change(wrong)
            with self.assertRaises(ValueError):
                proof.check(program, scene, pool, {}, {}, wrong, deepcopy(wrong))

    def test_membership_change_retests_old_non_consumers_and_indirect_callers(self):
        from kards_rules.pipeline import impact
        original = [dict(id="newcomer", official_id="a", sha256="x", category="reserved"),
                    dict(id="selection", dependencies=["GetAllActiveStaticCards"]),
                    dict(id="caller", dependencies=["selection"]), dict(id="other")]
        updated = deepcopy(original)
        updated[0]["category"] = "active"
        self.assertEqual(impact(updated, dict(cards=original)), {"newcomer", "selection", "caller"})
        self.assertEqual(impact(original, dict(cards=original)), set())

    def test_scope_never_enables_or_promotes(self):
        model, program, scene, pool = query()
        cases = []
        for side in (1, 2):
            setup = dict(scene, owner=side)
            row = ev.Query(program, setup, pool, {}, {}).evaluate()
            cases.append(dict(row, scene=setup, matched=True, trace_sha256="a", null_list=False))
        groups = {"subject": dict(status="observed", cases=cases, program_sha256=digest(program),
                                  execution_verified=False, bindings_reusable=False, eligible=False)}
        result = dict(groups=groups, summary=proof.summary(groups), tag_fields={}, probe_sha256="b",
                      tag_summary=dict(records=1, label_verified=False), build=revision.BASE, repeats=2,
                      static_table_sha256=tags.TABLE, scope="isolated_chooser", live_verified=False, eligible=False)
        row = dict(id="subject", status="matched", official_id="id", grade="red", executable=False,
                   program_sha256=digest(program))
        choice_sources.attach(dict(cards=[row]), result)
        self.assertEqual((row["grade"], row["executable"]), ("red", False))
        groups["subject"]["eligible"] = True
        with self.assertRaises(ValueError):
            choice_sources.attach(dict(cards=[row]), result)
