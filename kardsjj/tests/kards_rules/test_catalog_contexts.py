"""Full fake catalog and real offline decisions. All VM programs here are synthetic."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_pool_choices as fixture
from test_pool_trials import _loop
from kards_rules import catalog_contexts as contexts, pool_trials
from kards_rules.catalog_contexts import _driver, filters, validation
from kards_rules.storage import digest


SOURCE = fixture.SOURCE
UNIT = "card_unit_example_0"
HELPERS = {"spawn": {"hand_arity": 10, "hand_routine": 283}}
OFFLINE = shutil.which("dotnet") and (contexts.HOME / "KLink.Bot").is_dir()


def _local(slot):
    return dict(scope="local", var=slot)


def _spawn(name, *, seen=False):
    return dict(op="call", fn=filters.HAND, recv=filters.FUNCTIONS,
                args=[dict(scope="instance", var="side"), name, dict(scope="instance", var="cardID"),
                      {"bool": seen}, {"bool": False}, {"bool": False}, {"str": ""}, _local("campaign"),
                      {"int": 0}, _local("spawned")], outs=[])


def _random(event="OnPlayedFromHand", option=False):
    steps = _loop()
    array = dict(_local("options"), element_type="Object")
    steps[16] = dict(op="call", fn=filters.RANDOM, recv=filters.FUNCTIONS,
                     args=[array, {"bool": True}, _local("selected")], outs=[dict(param=2, slot="selected")])
    steps[17] = _spawn(dict(scope="instance", var="name", ctx=_local("selected")))
    steps[18] = dict(op="popFlow")
    if option:
        steps.insert(1, dict(op="call", fn="WhichChooseOne", args=[_local("choice")],
                             outs=[dict(param=0, slot="choice")]))
    steps.insert(1, dict(op="call", fn="Array_Clear", args=[array], recv=filters.ARRAY))
    for i, step in enumerate(steps):
        if "to" in step:
            step["to"] += 1 + int(option)
        step.update(i=i, bo=i)
    return dict(entrypoints={event: 1}, steps=steps, definition={
        "chooseOneOptionCount": 2 if option else 0, "chooseOneSelectTargets": [False, False] if option else []})


class CatalogTests(unittest.TestCase):
    def setUp(self):
        fixture.DynamicChoices.setUp(self)
        self.programs[SOURCE] = _random(option=True)
        self.rows[SOURCE]["static"]["choice_targets"] = [False, False]
        self.rows[SOURCE]["program_sha256"] = digest(self.programs[SOURCE])
        self.programs[UNIT] = _random(event="OnDestroyed")
        self.rows[UNIT].update(compiled=True, is_data_only=False, program_sha256=digest(self.programs[UNIT]))
        self.rows[UNIT]["static"]["has_local_functions"] = True
        self.p["definitions"][UNIT]["keywords"] = ["Destruction"]

    def test_complete_loop_preserves_order_and_branches(self):
        planned = contexts.plan(self.p, self.rows, self.programs, seeds=[1])
        self.assertFalse(planned["issues"])
        self.assertEqual([x["option"] for x in planned["subjects"][SOURCE]], [0, 1])
        expected = [f"card_unit_example_{i}" for i in range(5)]
        for branch in [*planned["subjects"][SOURCE], *planned["subjects"][UNIT]]:
            self.assertEqual(branch["candidates"], expected)
        sample = filters.draw(1, expected)
        self.assertEqual(planned["required"], [sample["selected"]])
        self.assertEqual(len(sample["ranges"]), sample["ranges"][0]["value"] + 2)
        self.assertEqual(sample["ranges"][-1]["value"], sample["index"])
        for seeds in ([], [True], [-1], [3, 3], [1, 1 + 2**32]):
            with self.assertRaises(ValueError):
                contexts.plan(self.p, self.rows, self.programs, seeds=seeds)

    def test_bad_signature_unknown_properties_and_changed_ir_fail_closed(self):
        changed = deepcopy(self.programs)
        pick = next(s for s in changed[SOURCE]["steps"] if s.get("fn") == filters.RANDOM)
        pick["args"][1] = {"bool": False}
        outcome = contexts.plan(self.p, self.rows, changed)
        self.assertIn("program_not_recompiled", outcome["issues"][SOURCE])
        self.rows[SOURCE]["program_sha256"] = digest(changed[SOURCE])
        self.assertIn("unverified_random_signature", contexts.plan(self.p, self.rows, changed)["issues"][SOURCE])
        self.p["unknown"][UNIT] = {"is_unit": "mismatch"}
        with self.assertRaises(ValueError):
            contexts.plan(self.p, self.rows, self.programs)

    @unittest.skipUnless(OFFLINE, "independent KLink required")
    def test_real_destruction_and_both_play_options(self):
        observations = []
        invoke = _driver.invoke

        def capture(*args, **kwargs):
            result = invoke(*args, **kwargs)
            observations.append(deepcopy(result[0]["results"]))
            return result

        with patch.object(_driver, "invoke", side_effect=capture):
            result = contexts.observe(self.p, self.rows, self.programs, seeds=[1, 2], helpers=HELPERS)
        self.assertEqual(result["effect_cards"], 2, {n: [p["issues"] for p in g["paths"]]
                                                    for n, g in result["results"].items()})
        self.assertEqual(result["accepted_count"], 6)
        self.assertEqual(observations[0], observations[1])
        self.assertFalse(result["eligible"] or result["card_verified"] or result["live_equivalent"])
        for group in result["results"].values():
            self.assertTrue(group["all_branches_sampled"])
            for path in group["paths"]:
                self.assertTrue(path["read_matched"] and path["draw_matched"] and path["settlement_matched"])
                self.assertEqual(path["spawns"][0]["actual"], path["creations"][0]["id"])
                self.assertEqual(path["grade"], "yellow")
        raw = observations[0][0]
        name = raw["id"]
        case = contexts.plan(self.p, self.rows, self.programs)["subjects"][name][0]
        scopes = pool_trials._scopes(self.p)
        deps = {n: [] for n in self.rows}

        def assess(data, repeat=None, *, helpers=HELPERS):
            return validation.assess(data, repeat or data, case, 1, self.p, scopes, self.programs[name], deps, helpers)

        self.assertTrue(assess(raw)["accepted"])
        self.assertFalse(assess(raw, helpers={})["accepted"])
        for mutate in (lambda r: r["draws"][0]["input"].reverse(),
                       lambda r: r["evidence"]["reads"][0]["ids"].reverse(),
                       lambda r: r["ranges"][0].update(cursor=99),
                       lambda r: r["ranges"][0].update(value=True),
                       lambda r: r["writes"][0].update(written=False),
                       lambda r: r["after"]["cards"][-1].update(cost=99),
                       lambda r: r["spawns"][0].update(actual=None),
                       lambda r: r["spawns"][0].update(slot="another"),
                       lambda r: r.update(trace_sha256="forged"),
                       lambda r: r.update(waiting=True),
                       lambda r: r["warnings"].append("unresolved output")):
            modified = deepcopy(raw)
            mutate(modified)
            self.assertFalse(assess(modified)["accepted"])
            self.assertFalse(assess(raw, modified)["repeatable"])
        deps[raw["creations"][0]["name"]] = ["unbound_dependency"]
        blocked = assess(raw)
        self.assertTrue(blocked["settlement_matched"])
        self.assertFalse(blocked["accepted"])
        self.assertEqual(blocked["issues"], ["unresolved_dependencies"])

    @unittest.skipUnless(OFFLINE, "independent KLink required")
    def test_offer_receipt_cannot_clear_a_missing_dependency(self):
        offer = fixture._program()
        offer["definition"]["waitForHandTarget"] = True
        offer["entrypoints"]["OnHandTargetSelected"] = 80
        offer["steps"].extend([dict(_spawn({"name": UNIT}, seen=True), i=80, bo=80),
                               dict(op="popFlow", i=90, bo=90)])
        self.rows[SOURCE]["static"].update(choice_targets=[], wait_for_hand_target=True)
        self.rows[SOURCE]["program_sha256"] = digest(offer)
        self.programs[SOURCE] = offer
        clean = contexts.observe_offers(self.p, self.rows, self.programs, seeds=[2], helpers=HELPERS)
        self.assertEqual(clean["readbacks"], 3, clean)
        self.assertEqual(clean["accepted_count"], 3)
        self.rows[UNIT]["static"]["trigger_count"] = 1
        blocked = contexts.observe_offers(self.p, self.rows, self.programs, seeds=[2], helpers=HELPERS)
        self.assertEqual(blocked["readbacks"], 3)
        self.assertEqual(blocked["accepted_count"], 0)
        for row in blocked["results"][SOURCE]["paths"]:
            self.assertIn("unknown_trigger_registration", row["dependencies"][UNIT])
            self.assertIn("extra_spawn_out_unverified", row["issues"])


if __name__ == "__main__":
    unittest.main()
