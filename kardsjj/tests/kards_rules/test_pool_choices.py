"""Dynamic choice tests use synthetic definitions and a temporary engine, no installed client."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_pool_trials import _loop
from kards_rules import catalog, pool, pool_choices as choices, pool_trials
from kards_rules.pool_choices import validation, _driver
from kards_rules.storage import digest


SOURCE = "card_event_synthetic"


def _program():
    steps = _loop()
    steps[18]["src"] = {"bool": False}
    return dict(definition={"waitForHandTarget": False}, entrypoints={"OnPlayedFromHand": 10},
                locals={pool_trials.CHOOSE: steps}, steps=[
                    dict(i=0, bo=0, op="pushFlow", to=71),
                    dict(i=10, bo=10, op="call", fn=choices.SELECT,
                         args=[dict(var="cardID", scope="instance"), {"bool": False}, {"bool": False},
                               dict(var="answer", scope="local")],
                         outs=[dict(param=3, slot="answer")], recv=dict(var="cardFunction", scope="instance")),
                    dict(i=70, bo=70, op="popFlow"), dict(i=71, bo=71, op="return")])


class DynamicChoices(unittest.TestCase):
    def setUp(self):
        faces, cards, self.rows = [], {}, {}
        self.programs = {SOURCE: _program()}
        for i, key in enumerate([SOURCE, *(f"card_unit_example_{j}" for j in range(5))]):
            unit = key != SOURCE
            face = dict(id=key, official_id=key[5:], import_id=str(i), edition="Base", reserved=False,
                        kind="infantry" if unit else "order", cost=i+1, faction="Soviet", attack=int(unit),
                        defense=2*int(unit), operation_cost=int(unit))
            faces.append(face)
            cards[key] = dict(face, category="active", is_unit=unit, ordinary=True, card_set="Basic",
                              rarity="Common", keywords=[], range=int(unit), heavy_armor=0, cipher=0, target_tax=0)
            profile = dict(id=key, stats=cards[key], sha256=digest(key), steam_build="123",
                           has_local_functions=not unit, trigger_count=0, suppression_trigger_count=0,
                           custom_name_indices={}, reference_match=True, reference_pinned=True,
                           effect_type=0, select_target=False, wait_for_hand_target=False, choice_targets=[],
                           innate_abilities={})
            self.rows[key] = dict(id=key, static=profile, sha256=digest(key), compiled=not unit,
                                  program_sha256=digest(self.programs.get(key)), is_data_only=unit)
        roster = digest(sorted(tuple(f[k] for k in (*pool.IDENTITY, "reserved")) for f in faces))
        counts = dict(active=6, reserved=0, spawnable=0)
        self.p = dict(build="123", complete=True, issues=[], categories=counts, definitions=cards,
                      unknown={}, catalog_sha256=digest(faces))
        self.enterContext(patch.dict(pool.POOL_ID, {"123": roster}))
        self.enterContext(patch.dict(pool.COUNTS, {"123": counts}))
        self.enterContext(patch.object(catalog, "load_snapshot", return_value={
            "cards": faces, "available": True, "sha256": digest(faces)}))

    def test_shuffle_seed_width_and_last_consumption(self):
        original = list("abcdefghijk")
        self.assertEqual(choices._shuffle(original, 0, False), (list("chkafgibedj"), 2115546477))
        self.assertEqual(choices._shuffle(original, 1, False), choices._shuffle(original, 2**32+1, False))
        self.assertEqual(choices._shuffle(original, 5, True), (original, 5))
        self.assertEqual(choices._shuffle(["a"], 0, False), (["a"], 907633515))
        self.assertEqual(original, list("abcdefghijk"))
        for invalid in (-1, True, 2**64):
            with self.assertRaises(ValueError):
                choices._shuffle(original, invalid, False)

    def test_unsupported_selection_cannot_schedule_synthetic_offers(self):
        pg = self.programs[SOURCE]
        self.assertIsNotNone(choices._selector(pg))
        for slot, value in ((0, {"int": 31}), (1, {"bool": True}), (2, {"bool": 0}), (3, {"int": 0})):
            changed = deepcopy(pg)
            changed["steps"][1]["args"][slot] = value
            self.assertIsNone(choices._selector(changed))
        with patch.object(_driver, "invoke") as launch:
            bad = choices.run(self.p, self.programs, {"matrix_matched": False}, rows=self.rows)
            self.assertEqual(bad["issues"], ["unverified_roster"])
            launch.assert_not_called()

    def test_program_pin_and_trigger_or_custom_name_unknowns(self):
        def read():
            return choices._profile(self.p, self.rows, self.programs, SOURCE)
        self.assertFalse(read()[2])
        self.rows[SOURCE]["static"]["trigger_count"] = 1
        self.rows[SOURCE]["static"]["custom_name_indices"] = {"customName1": 123}
        self.assertEqual(read()[2], ["unknown_trigger_registration", "unknown_custom_name"])
        self.rows[SOURCE]["program_sha256"] = "stale"
        self.assertIsNone(read()[1])
        self.assertIn("program_not_recompiled", read()[2])
        self.rows[SOURCE]["static"]["steam_build"] = "456"
        self.assertEqual(read()[2], ["unbound_metadata"])

    @unittest.skipUnless(shutil.which("dotnet") and (choices.HOME / "KLink.Bot").is_dir(),
                         "independent offline KLink required")
    def test_three_natural_plays_and_tamper_controls(self):
        evidence = pool_trials.observe(self.p, self.programs)
        self.assertTrue(evidence["results"][SOURCE]["choice_matched"], evidence["results"])
        need = choices.required(evidence, self.programs)
        self.assertEqual(len(need), 3)
        observed, invoke = [], _driver.invoke

        def observe(*args):
            result = invoke(*args)
            observed.append(deepcopy(result[0]["results"]))
            return result

        with patch.object(_driver, "invoke", side_effect=observe):
            result = choices.run(self.p, self.programs, evidence, rows=list(self.rows.values()))
        self.assertEqual(result["settled"], 3, result["results"])
        self.assertFalse(result["card_verified"] or result["eligible"] or result["live_equivalent"])
        self.assertEqual(observed[0], observed[1])
        self.assertEqual(sorted(row["selected"] for row in result["results"][SOURCE]["paths"]), need)
        reference = observed[0][0]
        match = evidence["results"][SOURCE]["trials"][0]
        deps = {k: [] for k in self.rows}

        def check(row, repeat=None):
            return validation.assess(row, repeat or row, self.p, pool_trials._scopes(self.p), match,
                                     self.programs[SOURCE], deps, 27198077, 0)

        self.assertTrue(check(reference)["settled"])
        for edit in (lambda r: r["offers"][0]["options"].reverse(),
                     lambda r: r["last_pick"].update(code="wrong"),
                     lambda r: r["assignments"][0].update(queued=0),
                     lambda r: r["pools"][0]["ids"].reverse(),
                     lambda r: r["shuffles"][0].update(cursor=0),
                     lambda r: r["evidence"]["reads"][0].update(written=False),
                     lambda r: r.update(waiting=True)):
            row = deepcopy(reference)
            edit(row)
            self.assertFalse(check(row)["pick_matched"])
            self.assertFalse(check(reference, row)["repeatable"])
        row = deepcopy(reference)
        row["developed"][0]["card"]["owner"] = 2
        self.assertTrue(check(row)["pick_matched"])
        self.assertFalse(check(row)["created_matched"])
        row = deepcopy(reference)
        row["after"]["cards"][-1]["zone"] = "DeckLeft"
        self.assertTrue(check(row)["created_matched"])
        self.assertFalse(check(row)["delta_matched"])
        row = deepcopy(reference)
        row["missing"].append("unknown_null_output")
        self.assertFalse(check(row)["settled"])
        deps[reference["last_pick"]["chosen_name"]] = ["uncompiled_dependency"]
        self.assertTrue(check(reference)["delta_matched"])
        self.assertFalse(check(reference)["settled"])


if __name__ == "__main__":
    unittest.main()
