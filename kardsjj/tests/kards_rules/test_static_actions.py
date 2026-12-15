"""Real, version-bound KLink observations with strict negative controls."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, inventory, kernel_bridge, static_evidence, storage
from kards_rules import static_actions as actions
from kards_rules.static_actions import audit, oracle, scenes


class Unit(unittest.TestCase):
    def test_control_disallows_undeclared_properties(self):
        subject = dict(words=["Guard", "Fury"], left=2, abilities={}, tax=0, cipher=0)
        oracle.mask(subject, "Fury")
        self.assertEqual((subject["left"], subject["words"]), (1, ["Guard"]))
        for name in ("Fury", "Blitz", "unknown", "target_tax", "cipher"):
            with self.assertRaisesRegex(ValueError, "undeclared_mask"):
                oracle.mask(subject, name)

    def test_reject_mirror_swap_and_second_control_change(self):
        base = dict(id="unit", owner=1, test="guard", foe="unit", omit=None, credits=5)

        def receipt(scene):
            return dict(case_sha256=storage.digest(scene), matched=True, mirrored=False, outcome={}, issues=[])

        with self.assertRaisesRegex(ValueError, "no_mirror"):
            audit.pair([base], [receipt(base)])
        tests = [base, dict(base, owner=2, credits=6)]
        with self.assertRaisesRegex(ValueError, "different_mirror_context"):
            audit.pair(tests, list(map(receipt, tests)))
        tests = [base, dict(base, owner=2)]
        tests += [dict(t, omit="Guard", credits=6) for t in tests]
        with self.assertRaisesRegex(ValueError, "not_single_change"):
            audit.pair(tests, list(map(receipt, tests)))
        tests = [base, dict(base, owner=2)]
        paths = list(map(receipt, tests))
        paths[0]["outcome"]["damaged"] = True
        audit.pair(tests, paths)
        self.assertTrue(all(not x["mirrored"] and "mirror_unconfirmed" in x["issues"] for x in paths))

    def test_invalid_seed_and_type_are_not_accepted(self):
        for bad in (-1, 2**64, 0.0, True):
            with self.assertRaisesRegex(ValueError, "invalid_seed"):
                scenes.plan({}, bad)
        with self.assertRaisesRegex(ValueError, "mismatch"):
            audit._equal({"legal": 1}, {"legal": True}, "mismatch")


@unittest.skipUnless(inventory.STEAM.is_file() and kernel_bridge._library(alignment.HOME).is_file()
                     and shutil.which("dotnet"), "local Steam and independent engine required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = inventory._build(inventory.STEAM)
        if build != static_evidence.BUILD or not (storage.DATA / "latest.json").is_file():
            raise unittest.SkipTest("different build or no existing local report")
        rid = storage.read(storage.DATA / "latest.json")["run_id"]
        report = storage.read(storage.DATA / build / rid / "report.json")
        if "child_checks" not in report:
            raise unittest.SkipTest("existing report predates static profile and child checks")
        cls.traces = {}
        original = audit.path

        def trace(trial, profiles, first, second):
            if trial["test"] in ("last_slot", "cipher_above", "shock_again", "protect_hq"):
                cls.traces.setdefault(trial["test"], (trial, profiles, first, second))
            return original(trial, profiles, first, second)

        cls.sample = next(z for z in report["cards"] if z["id"] == "card_unit_tks")
        with patch.object(audit, "path", new=trace):
            cls.result = actions.inspect_report(report)
        cls.groups = cls.result["groups"]
        cls.stat = cls.result["summary"]
        cls.by_test = cls.stat["by_test"]

    def row(self, name, case, omit=None, side=1):
        return next(r for r in self.groups["card_unit_"+name]["paths"]
                    if r["test"] == case and r["omit"] == omit and r["owner"] == side)

    def value(self, name, case, omit=None, side=1):
        return self.row(name, case, omit, side)["outcome"]

    def test_coverage_limits_and_no_rule_activation(self):
        doc = self.result
        s = self.stat
        self.assertEqual(doc["report_sha256"], storage.digest({k: v for k, v in doc.items() if k != "report_sha256"}))
        self.assertEqual(s, audit.totals(self.groups))
        self.assertEqual((s["subjects"], s["direct_native"], s["data_only"]), (156, 156, 153))
        self.assertEqual((s["selected"], s["blocked"], s["current_only"]), (148, 8, 4))
        self.assertEqual((s["prior_placement"], s["prior_innate"], s["prior_without_trial"]), (79, 41, 28))
        self.assertEqual((s["matched"], s["cases"], s["mirror_pairs"]), (4000, 4000, 2000))
        self.assertEqual(s["issues"], {})
        self.assertEqual(s["control_pairs"], 464)
        self.assertEqual(s["changes"], dict(outcome=322, event_only=34, guard_marker_only=44, unchanged=64))
        self.assertEqual((s["subjects_with_control"], s["subjects_with_outcome_change"]), (94, 94))
        self.assertEqual((s["accepted_strikes"], s["deaths"], s["simultaneous_losses"]), (2572, 1692, 104))
        self.assertEqual(s["unresolved_plays"], 3734)
        self.assertEqual(s["activated"], 0)
        self.assertEqual(doc["source"]["programs"], 0)
        self.assertEqual(doc["repeats"], 2)
        for g in [doc, s, *self.groups.values()]:
            self.assertTrue(all(g[k] is False for k in audit.NO_RULE))
        for g in self.groups.values():
            self.assertEqual(g["locally_matched"], not g["blocked_by"])
            self.assertFalse(g["label_verified"] or g["inheritance_verified"])
            if g["blocked_by"]:
                self.assertFalse(g["paths"])
                self.assertTrue(set(g["blocked_by"]) & {"event_keyword", "registered_trigger"})

    def test_normal_deployment_short_budget_full_support_and_front_line(self):
        b = self.by_test
        self.assertEqual((b["last_space"]["played"], b["crowded"]["played"],
                          b["too_expensive"]["played"]), (69, 0, 0))
        self.assertEqual((b["exact"]["attacked"], b["short"]["attacked"]), (130, 0))
        self.assertEqual((b["duel"]["attacked"], b["range"]["attacked"]), (148, 40))
        self.assertEqual((b["contested"]["moved"], b["contested"]["attacked"]), (0, 148))
        self.assertEqual((b["advance"]["moved"], b["advance"]["attacked"]), (148, 27))
        self.assertEqual(b["strike_then_move"]["moved"], 26)
        self.assertEqual((b["immediate"]["attacked"], b["immediate"]["candidate_rejected"]), (35, 113))
        self.assertEqual((b["air_duel"]["subjects"], b["defend_air"]["counterdamage"]), (34, 18))
        self.assertEqual(self.value("10th_guards_regiment", "last_space")["source"]["slot"], 4)
        for case in ("crowded", "too_expensive"):
            sample = self.value("10th_guards_regiment", case)
            self.assertEqual((sample["source"]["at"], sample["events"], sample["unresolved"]), ("hand", [], {}))

    def test_ambush_fury_and_shock_second_attack(self):
        duo = self.value("3rd_guards", "consecutive")
        self.assertEqual([hit["damage"] for hit in duo["strikes"]], [0, 1])
        self.assertEqual([hit["damage"] for hit in self.value(
            "3rd_guards", "consecutive", "Ambush")["strikes"]], [1, 1])
        three = self.value("12th_ulan", "three_attempts")
        self.assertEqual(len(three["strikes"]), 2)
        self.assertIn("off3", set(three["legal"]) & set(three["rejected"]))
        self.assertEqual(len(self.value("12th_ulan", "three_attempts", "Fury")["strikes"]), 1)
        key = "t_34_85_1945"
        self.assertEqual(self.row(key, "keep_shock", "CantLoseShock")["comparison"]["delta"], "event_only")
        for mask, expected in [(None, [0, 0]), ("CantLoseShock", [0, 2])]:
            self.assertEqual([a["counter"] for a in self.value(key, "shock_again", mask)["strikes"]], expected)

    def test_adjacent_guard_remote_guard_and_bomber_bypass(self):
        name = "10th_guards_regiment"
        self.assertEqual(self.value(name, "protect_hq")["hq"], [20, 20])
        self.assertEqual(self.value(name, "protect_hq", "Guard")["hq"], [19, 20])
        self.assertEqual(self.value(name, "distant_hq")["hq"], [19, 20])
        bypass = self.value(name, "bypass_hq", side=2)
        self.assertEqual((bypass["guarded"], bypass["hq"]), (["guard"], [19, 20]))
        self.assertEqual(self.row(name, "bypass_hq", "Guard")["comparison"]["delta"], "guard_marker_only")

    def test_smoke_disappears_after_attack_or_advance(self):
        name = "no1_commando"
        self.assertFalse(self.value(name, "hidden")["strikes"])
        self.assertTrue(self.value(name, "hidden", "Smokescreen")["strikes"])
        for label in ("exposed", "smoke_move"):
            decision = self.value(name, label)
            self.assertIn("RemoveSmokescreen", decision["events"])
            self.assertIn("def2" if label == "exposed" else "def1", decision["accepted"])
            self.assertEqual(self.row(name, label, "Smokescreen")["comparison"]["delta"], "event_only")

    def test_growth_friendly_alpine_only_and_mobilize_damage(self):
        name = "136_gebirgsjager"
        for case, expected in [("mountain_0_1", 4), ("mountain_1_0", 5), ("mountain_2_0", 6)]:
            self.assertEqual(self.value(name, case)["source"]["attack"], expected)
            self.assertEqual(self.value(name, case, "Alpine")["source"]["attack"], 4)
        mobilize = "2nd_parachute"
        self.assertEqual(self.value(mobilize, "grow")["source"]["attack"], 3)
        hit = self.value(mobilize, "grow_and_hit")
        self.assertEqual((hit["source"]["attack"], hit["source"]["defense"]), (2, 1))
        self.assertIn("RemoveMobilize", hit["events"])

    def test_salvage_requires_active_turn_and_free_hand_then_pays_for_real_copy(self):
        for name in ("118_mixed_regiment", "infantry_regiment_11"):
            for state in ("capture_defending", "full_hand"):
                self.assertIsNone(self.value(name, state)["copy"])
            self.assertIsNone(self.value(name, "last_slot", "Salvage")["copy"])
            captured = self.value(name, "last_slot")
            obj = captured["copy"]
            self.assertIn("copy", captured["accepted"])
            self.assertEqual((obj["cost"], obj["attack"], obj["defense"], obj["at"]), (3, 4, 4, "support"))
            self.assertEqual(self.groups[obj["name"]]["profile"]["stats"]["cost"], 5)
            self.assertEqual(captured["credits"][0], 12 - captured["spent"] - obj["cost"])
            self.assertEqual(captured["hands"][0], 8)
            self.assertEqual(captured["unresolved"]["<card:"+obj["name"]+">"], 1)
        both = self.value("118_mixed_regiment", "capture")
        self.assertTrue(both["strikes"][0]["mutual_loss"])
        self.assertEqual(both["dead"], [31, 51])
        self.assertNotIn("DestroyUnit", both["events"])
        self.assertEqual(both["events"].count("LeaveBoardOrOwner"), 2)


    def test_tax_prohibits_unfunded_attack_and_cipher_respects_known_card(self):
        taxed = "pb4y_2_privateer"
        self.assertFalse(self.value(taxed, "tax_short")["strikes"])
        self.assertEqual(self.value(taxed, "tax_short", "target_tax")["spent"], 1)
        self.assertEqual(self.value(taxed, "tax_exact")["spent"], 3)
        for case, count in (("cipher_below", 2), ("cipher_exact", 3), ("cipher_above", 4)):
            q = self.value("tks", case)
            self.assertEqual((q["cursor"], len(q["seen"])), (count, 1 + min(3, count)))
            self.assertIn(71, q["seen"])
            disabled = self.value("tks", case, "cipher")
            self.assertEqual((disabled["seen"], disabled["cursor"]), ([71], 0))

    def test_direct_api_stimuli_are_not_claimed_as_normal_plays(self):
        for key, test, mask in (("10th_guards_regiment", "retreat", "cantRetreat"),
                                ("10th_guards_regiment", "suppress", "cantBeSuppressed"),
                                ("tiger_i", "pin", "cantBePinned")):
            self.assertEqual(self.row(key, test)["source"], "native_stimulus")
            self.assertIn(test, self.value(key, test)["rejected"])
            self.assertIn(test, self.value(key, test, mask)["accepted"])
        self.assertIn("replay", self.value("10th_guards_regiment", "retreat", "cantRetreat")["accepted"])
        self.assertIn("off1", self.value("tiger_i", "pin", "cantBePinned")["rejected"])

    def test_lethal_positive_defense_and_excess_damage(self):
        lethal = self.value("sissi", "lethal")
        self.assertGreater(lethal["strikes"][0]["remaining"], 0)
        self.assertIn(51, lethal["dead"])
        self.assertNotIn(51, self.value("sissi", "lethal", "lethal")["dead"])
        spill = self.value("756th_regiment", "spill")
        self.assertLess(spill["hq"][1], 20)
        self.assertEqual(self.value("756th_regiment", "spill", "excess")["hq"][1], 20)
        self.assertEqual(self.stat["mechanisms"]["HeavyArmor"]["changed_subjects"], 13)

    def test_faction_snapshot_and_anonymous_local_tags(self):
        name = "211th_tokyo"
        g = self.groups["card_unit_"+name]
        self.assertEqual((g["legacy_tags"], g["local_tag_slots"]), (["ability.bond"], [3]))
        self.assertFalse(g["label_verified"])
        self.assertEqual((self.stat["tag_slots"], self.stat["mismatched_tag_count"]), (8, 1))
        self.assertFalse(self.groups["card_unit_5th_parachute_brigade"]["same_tag_count"])
        for case, damage in (("bond_ally", 0), ("bond_enemy", 1), ("bond_absent", 1)):
            self.assertEqual(self.value(name, case)["fatigue"], [damage, 0])
            self.assertEqual(self.value(name, case, "legacy_bond")["fatigue"], [0, 0])
            self.assertEqual(self.row(name, case)["source"], "legacy_tag_control")

    def test_corrupted_and_even_reproducibly_wrong_traces_fail_closed(self):
        t, profiles, first, second = self.traces["last_slot"]
        audit.check(t, profiles, first, second)
        for mutate in (lambda a: a["spawned"][0].update(cost=5),
                       lambda a: a.update(vm_missing={"mystery": 1}),
                       lambda a: a["before"].update(cursor=False),
                       lambda a: a["log"][-2]["strikes"][0].update(damageAttacker=99),
                       lambda a: a["log"][0]["effects"].append("ZActionInvalid"),
                       lambda a: a["log"][-1]["after"]["hands"][0].append(9001),
                       lambda a: a["unresolved"].clear(),
                       lambda a: a["scene"].update(owner=2),
                       lambda a: a["declared"].update(cost=0)):
            wrong = deepcopy(first)
            mutate(wrong)
            with self.assertRaisesRegex(ValueError, "repeat_mismatch"):
                audit.check(t, profiles, wrong, second)
            record = audit.path(t, profiles, wrong, deepcopy(wrong))
            self.assertFalse(record["matched"])
            self.assertTrue(record["issues"])

    def test_identity_mismatch_and_unknown_trigger_are_never_admitted(self):
        row = self.sample
        g = self.groups[row["id"]]
        candidate = dict(g, static_fields=g["profile"], direct=True,
                         matches_legacy=True, opaque=[], blocked_by=[])
        for change in (dict(cost=row["cost"]+1), dict(sha256="0"*64),
                       dict(compiled=True), dict(segments=1), dict(has_hand_entry=True)):
            with self.assertRaisesRegex(ValueError, "stale_static_declaration"):
                scenes.classify(dict(row, **change), candidate)
        for field, reason in [("trigger_count", "registered_trigger"), ("has_deployment", "event_keyword"),
                              ("select_target", "target_selection")]:
            bad = dict(row, static=dict(row["static"], **{field: True}))
            self.assertIn(reason, scenes.classify(bad, candidate)["blocked_by"])
        self.assertIn("not_plain_native_child",
                      scenes.classify(dict(row, parent_verified=False), candidate)["blocked_by"])


if __name__ == "__main__":
    unittest.main()
