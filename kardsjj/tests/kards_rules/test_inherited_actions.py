"""Negative controls for unimplemented-card reports and implicit base-name lookup."""
from copy import deepcopy
from pathlib import Path
import shutil
import struct
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, inventory, kernel_bridge, static_evidence, storage
from kards_rules import inherited_actions as actions
from kards_rules.inherited_actions import bindings, controls, lineage


def synthetic(shift=0):
    # Minimal class table and property header, not a real asset or usable card.
    prefix = struct.pack("<Hiiii", 269, 0, -7, 0, 0) + struct.pack("<III", 0, 0, 0)
    trailer = struct.pack("<15i", 262144, -5, 1, 0, 0, 0, 0, 2, 0, 1, 2, 1, 3, 0, 14)
    slots = struct.pack("<4H", (3 << 9)+1+shift, (1 << 9)+4, (1 << 9)+10, (1 << 9)+256+4)
    return prefix + trailer + inventory.MARKER + slots + inventory.TAG, dict(
        cost=0, segments=0, static=dict(has_local_functions=False))


class NegativeExamples(unittest.TestCase):
    def test_empty_table_requires_separate_map_header_and_member_alignment(self):
        body, item = synthetic()
        row = lineage.envelope(body, item)
        self.assertEqual((row["children"], row["function_entries"], row["members"]), (0, 0, []))
        with self.assertRaisesRegex(ValueError, "unconfirmed_member_shift"):
            lineage.envelope(*synthetic(shift=1))
        changed = bytearray(body)
        struct.pack_into("<I", changed, 26, 1)
        with self.assertRaisesRegex(ValueError, "method_count_disagreement"):
            lineage.envelope(changed, item)
        with self.assertRaisesRegex(ValueError, "class_report_mismatch"):
            lineage.envelope(body, dict(item, segments=1))
        with self.assertRaisesRegex(ValueError, "class_report_mismatch"):
            lineage.envelope(body, dict(item, segments=False))

    def test_empty_variant_row_is_not_a_dispatch_barrier(self):
        entries = controls.expected_lookup("base_with_empty_variant", "variant", {"variant": "source"})
        self.assertTrue(entries["direct"])
        self.assertEqual((entries["resolved"], entries["names"]), ("variant", []))
        self.assertEqual(entries["shared"], [controls.HAND])
        self.assertTrue(entries["hand"])
        lookup = dict(name="variant", base_name="source")
        self.assertEqual(bindings.check(lookup, controls.marker(controls.HAND), True, entries, entries), entries)
        fake = dict(entries, shared=[])
        with self.assertRaisesRegex(ValueError, "unexpected_fallback"):
            bindings.check(lookup, controls.marker(controls.HAND), True, fake, fake)

    def test_markers_only_accept_the_designated_modes(self):
        subjects = {"subject": {"untrusted_script": "not_an_input"}}
        self.assertEqual(controls.library("same_name_empty", subjects, {}), {"subject": {}})
        with self.assertRaisesRegex(ValueError, "unknown_lookup_control"):
            controls.library("arbitrary", subjects, {})
        with self.assertRaisesRegex(ValueError, "invalid_base_probe"):
            controls.library("base_only", subjects, {"subject": "subject"})

    def test_missing_control_cannot_receive_a_pass(self):
        trial = dict(id="subject", test="duel", owner=1)
        with self.assertRaisesRegex(ValueError, "incomplete_lookup_matrix"):
            controls.compare(trial, {}, {}, {})


@unittest.skipUnless(inventory.STEAM.is_file() and kernel_bridge._library(alignment.HOME).is_file()
                     and shutil.which("dotnet"), "local Steam build and independent KLink required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = inventory._build(inventory.STEAM)
        if build != static_evidence.BUILD or not (storage.DATA / "latest.json").is_file():
            raise unittest.SkipTest("different build or no complete report")
        rid = storage.read(storage.DATA / "latest.json")["run_id"]
        doc = storage.read(storage.DATA / build / rid / "report.json")
        if "child_checks" not in doc:
            raise unittest.SkipTest("existing report lacks the reference declaration checks")
        cls.controls = {}
        original = controls.check

        def capture(mode, t, profiles, pairs, a, b, **options):
            if not options and t["test"] == "duel" and t["id"] in pairs:
                cls.controls.setdefault(mode, (t, profiles, pairs, a, b))
            return original(mode, t, profiles, pairs, a, b, **options)

        with patch.object(controls, "check", new=capture):
            cls.result = actions.inspect_report(doc)
        cls.groups = cls.result["groups"]
        cls.source = cls.result["source"]
        cls.stats = cls.result["summary"]

    def test_registry_and_empty_map_denominator(self):
        c = self.source["classes"]
        self.assertEqual((c["catalog"], c["direct"], c["empty_maps"], c["with_methods"]),
                         (1745, 1745, 156, 1589))
        self.assertEqual((c["method_entries"], c["member_shifts_checked"]), (5145, 1745))
        self.assertEqual((c["empty_with_zero_members"], c["empty_with_members"]), (153, 3))
        # Omission of class members alone would also admit 96 cards with methods.
        self.assertEqual(c["positive_without_members"], 96)
        for g in self.groups.values():
            decl = g["declaration"]
            self.assertEqual(decl["parent"], lineage.PARENT)
            self.assertTrue(decl["declared_native"])
            self.assertEqual(decl["generated_class"].split(".")[-1], g["id"]+"_C")
            self.assertEqual(decl["components"] + decl["replicated"] + decl["children"]
                             + decl["function_entries"], 0)
            self.assertEqual(decl["slot_shift"], len(decl["members"]))
            self.assertEqual(decl["context_slots"], g["contextual_slots"])

    def test_keep_eight_registered_or_event_variants_out(self):
        held = [g for g in self.groups.values() if g["blocked_by"]]
        self.assertEqual(len(held), 8)
        self.assertEqual(sum(bool(g["callbacks"]["trigger_indices"]) for g in held), 6)
        self.assertEqual(sum(g["callbacks"]["deployment"] or g["callbacks"]["destruction"] for g in held), 2)
        self.assertEqual(sorted(len(g["declaration"]["members"]) for g in held), [0]*5+[1, 2, 3])
        self.assertTrue(all(g["lookup"]["base"] and not g["paths"] and not g["locally_matched"] for g in held))
        self.assertTrue(all(not g["minimal_inputs_matched"] and not g["legacy_action"]["available"] for g in held))

    def test_recompiled_program_lookups_are_not_inheritance(self):
        f = self.source["fallback"]
        self.assertEqual((f["related"], f["variants_with_callbacks"]), (43, 8))
        self.assertGreaterEqual(f["compiled_bases"], 42)
        self.assertEqual(f["missing_bases"] + f["compiled_bases"], f["related"])
        self.assertGreaterEqual(f["shared_entries"], 183)
        self.assertGreaterEqual(f["exposed_hands"], 9)
        self.assertEqual(f["empty_row_still_shares"], f["compiled_bases"])
        self.assertEqual(f["executed_recompiled_programs"], 0)
        for row in self.groups.values():
            seen = row["lookup"]
            self.assertTrue(seen["empty_row_resolves_self"])
            self.assertFalse(seen["empty_row_lists_methods"] or seen["execution_attempted"])
            if seen["exposed_hand"]:
                self.assertTrue(seen["empty_row_still_shares"])
                self.assertIn("OnPlayedFromHand", seen["shared_methods"])
                self.assertFalse(row["inherited_program_verified"])

    def test_reservation_slot_is_not_official_catalog_membership(self):
        c = self.source["classes"]
        self.assertEqual((c["reserve_slot_matches"], c["registry_reserved"]), (1745, 563))
        self.assertEqual(c["direct_legacy_differences"], 0)
        self.assertEqual(c["reservation_differences"], dict(active=25, reserved=174))
        self.assertEqual(c["empty_reservation_differences"], 4)
        self.assertEqual(self.source["fallback"]["reservation_fallbacks"], 14)
        for row in self.groups.values():
            native, lookup = row["declaration"], row["lookup"]
            self.assertEqual(native["registry_reserved"], 26 in native["context_slots"])
            if lookup["reserved_by_base"]:
                self.assertTrue(lookup["reserved"])
                self.assertFalse(native["registry_reserved"])

    def test_no_promotion_and_minimal_inputs(self):
        doc, s = self.result, self.stats
        self.assertEqual(doc["report_sha256"], storage.digest({k: v for k, v in doc.items() if k != "report_sha256"}))
        self.assertEqual(s["tiers"], dict(blocked=8, variant_lookup=35, basic=5,
                                          reservation_only=17, other_context=57, other_fields=34))
        self.assertEqual((s["minimal_inputs_matched"], s["isolated_agreement"]), (22, 148))
        self.assertEqual(s["activated"], 0)
        for row in [doc, s, *self.groups.values()]:
            self.assertTrue(all(row[k] is False for k in actions.NO_RULE))
        for g in self.groups.values():
            self.assertFalse(g["native_implementation_verified"] or g["inheritance_verified"])
            if g["minimal_inputs_matched"]:
                self.assertEqual(g["scope"], "ordinary")
                self.assertFalse(g["limitations"] or g["declaration"]["members"] or g["lookup"]["base"])
                self.assertTrue(set(g["contextual_slots"]) <= {26})
                self.assertTrue(g["legacy_action"]["same_basic_actions"])

    def test_warning_disappears_without_an_execution(self):
        s = self.stats
        self.assertEqual((s["trials"], s["paired"], s["cases"], s["matched"]), (1480, 740, 6652, 6652))
        self.assertEqual((s["lookup_cases"], s["legacy_cases"], s["custom_trials"]), (312, 1560, 192))
        self.assertEqual(s["issues"], {})
        self.assertEqual((s["played"], s["denied"]), (1184, 296))
        self.assertEqual((s["missing"]["empty"], s["missing"]["same_name_empty"]), (1184, 1184))
        self.assertEqual((s["missing"]["unrelated_event"], s["calls"]["unrelated_event"]), (0, 0))
        self.assertEqual((s["missing"]["return_only"], s["calls"]["return_only"]), (0, 1184))
        self.assertEqual((s["positive_changes"], s["fallback_changes"]), (296, 70))
        for row in self.groups.values():
            for trial in row["paths"]:
                if trial["test"] == "crowded":
                    self.assertFalse(trial["observable_change"] or any(trial["missing"].values()))
                    self.assertFalse(any(trial["programs"].values()))
                if trial["base_control"]:
                    self.assertEqual(trial["attack"]+1, trial["controlled_attack"])
                    self.assertEqual(trial["programs"]["base_with_empty_variant"], 1)
                    self.assertEqual(trial["programs"]["base_only"], 1)


    def test_unrelated_event_not_equivalent_to_positive_execution(self):
        self.assertEqual(set(self.controls), set(controls.MODES))
        for mode, (trial, profiles, pairs, a, b) in self.controls.items():
            receipt = controls.check(mode, trial, profiles, pairs, a, b)
            self.assertEqual(receipt["calls"], int(mode not in ("empty", "same_name_empty", "unrelated_event")))
            self.assertTrue(receipt["played"])
        t, profiles, pairs, a, b = self.controls["unrelated_event"]
        for mutate in (lambda row: row["lookup"].update(hand=True),
                       lambda row: row["observation"].update(programs_executed=1),
                       lambda row: row["observation"]["unresolved"].update({"<unknown>": 1}),
                       lambda row: row["observation"]["log"][0]["after"]["units"][0].update(attack=99)):
            wrong = deepcopy(a)
            mutate(wrong)
            with self.assertRaisesRegex(ValueError, "different_repetition"):
                controls.check("unrelated_event", t, profiles, pairs, wrong, b)
            response = controls.observe("unrelated_event", t, profiles, pairs, wrong, deepcopy(wrong))
            self.assertIn("issue", response)

    def test_visible_change_is_required_even_with_a_hand_entry(self):
        t, profiles, pairs, a, b = self.controls["return_only"]
        self.assertTrue(a["lookup"]["hand"])
        with self.assertRaisesRegex(ValueError, "transition_0_play"):
            controls.check("change_attack", t, profiles, pairs, a, b)
        trials = {mode: controls.check(mode, *args) for mode, args in self.controls.items()}
        trials["change_attack"] = dict(trials["return_only"])
        result = controls.compare(t, pairs, trials, deepcopy(trials))
        self.assertFalse(result["matched"])
        self.assertIn("positive_control_failed", result["issues"])

    def test_legacy_mobility_can_affect_real_actions_and_is_not_inferred(self):
        old = self.source["legacy_comparison"]
        self.assertEqual((old["available"], old["cases"], old["same_basic_actions"]), (144, 1560, 142))
        self.assertEqual((old["different_units"], old["different_paths"]), (2, 10))
        changed = [r for r in self.groups.values() if r["legacy_action"]["different"]]
        for r in changed:
            legacy = r["legacy_action"]
            self.assertFalse(legacy["same_basic_actions"] or legacy["label_verified"] or r["minimal_inputs_matched"])
            self.assertIn("CanMoveAndAttackInTheSameTurn", legacy["labels"])
            self.assertEqual(len(legacy["original"]), len(legacy["masked"]))
            deviations = legacy["different"]
            self.assertEqual({x["owner"] for x in deviations if x["test"] == "advance"}, {1, 2})
            self.assertNotIn("retaliation", {x["test"] for x in deviations})
            for x in deviations:
                if x["test"] == "advance":
                    self.assertEqual(x["strikes"], 1)
                    original = next(t for t in r["paths"] if t["test"] == "advance" and t["owner"] == x["owner"])
                    self.assertEqual(original["strikes"], 0)

    def test_legacy_names_cannot_be_promoted_by_anonymous_slot_position(self):
        data = self.source["legacy_comparison"]
        self.assertEqual((data["custom_names"], data["custom_trials"]), (12, 192))
        self.assertEqual(data["changed_dimensions"],
                         dict(can_move_and_attack_in_same_turn=2, hit=4, enemy=4, selected=1))
        self.assertFalse(data["order_executed"] or data["labels_verified"])
        for row in self.groups.values():
            legacy = row["legacy_action"]
            if not legacy["labels"]:
                continue
            self.assertTrue(row["local_custom_slots"])
            self.assertFalse(legacy["label_verified"])
            self.assertEqual(len(legacy["controls"]), 8)
            if "AlwaysSelectedAsRandom" in legacy["labels"]:
                self.assertTrue(all("selected" not in p["changed"] for p in legacy["controls"] if p["skip"]))
                self.assertTrue(any("selected" in p["changed"] for p in legacy["controls"] if not p["skip"]))
            if "cantBePinned" in legacy["labels"]:
                self.assertIn("cantBePinned", row["profile"]["innate_abilities"])
                self.assertEqual(legacy["sensitive"], [])


if __name__ == "__main__":
    unittest.main()
