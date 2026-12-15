"""Strict partial observations. No account, permanent deck or prior runtime state."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, helper_evidence, inventory, kernel_bridge, more_helpers, storage
from kards_rules import selection_contexts as sc
from kards_rules.selection_contexts import audit, effects, plans, queries, receipts


def _selector():
    slot = dict(var="answer", scope="local")
    call = dict(op="call", fn="selectCardToDraw", recv=dict(var="cardFunction", scope="instance"), i=120,
                args=[dict(var="cardID", scope="instance"), dict(bool=False), dict(bool=False), slot],
                outs=[dict(slot="answer", param=3)])
    return dict(steps=[call], entrypoints={"OnPlayedFromHand": 120})


class Unit(unittest.TestCase):
    def test_strict_receiver_immediate_and_result_slot(self):
        self.assertEqual(plans.select(_selector())["i"], 120)
        for mutate in (lambda x: x.update(recv={"self": True}),
                       lambda x: x["outs"][0].update(param=2),
                       lambda x: x["args"][1].update(bool=True),
                       lambda x: x["args"][2].update(bool=1)):
            pg = _selector()
            mutate(pg["steps"][0])
            with self.assertRaisesRegex(ValueError, "unsupported_selection_pins"):
                plans.select(pg)
        pg = _selector()
        pg["entrypoints"] = {"OnStartOfTurn": 120}
        self.assertIsNone(plans.select(pg))

    def test_second_shuffle_continues_first_cursor_without_new_random_calls(self):
        first = dict(observed=dict(names=["same", "other", "same", "extra"], ids=[1, 2, 3, 4], keep=False),
                     consumed=0, end=27198077, draws=[])
        selected, seed, count = plans.ordered(first)
        second = plans.next_list(first, first, {}, {}, {}, {}, seed)
        again, after, more = plans.ordered(second)
        self.assertEqual((count, more), (4, 4))
        self.assertNotEqual(first["end"], seed)
        self.assertNotEqual(seed, after)
        self.assertNotEqual(selected, again)
        self.assertEqual(sorted(selected), sorted(again))
        self.assertEqual({i for n, i in selected if n == "same"}, {1, 3})

    def test_writes_and_numeric_types_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "type_conflict"):
            queries.equal(dict(keep=0), dict(keep=False), "type_conflict")
        with self.assertRaisesRegex(ValueError, "unexpected_selection_writes"):
            receipts._assignments(dict(picks=[]), None, dict(assignments=[{"immediate": 0}]))

    def test_empty_deck_still_consumes_stream_padding(self):
        self.assertEqual(effects.ranged(511311055, 0), (2069420712, 0, 3))
        self.assertEqual(effects.ranged(511311055, 4), (2069420712, 2, 3))

    def test_metadata_duplicates_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate_metadata"):
            sc._indexed([dict(id="same"), dict(id="same")])

@unittest.skipUnless(inventory.STEAM.is_file() and kernel_bridge._library(alignment.HOME).is_file()
                     and shutil.which("dotnet"), "Steam data and independent KLink required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = inventory._build(inventory.STEAM)
        if (build != helper_evidence.BUILD or
                kernel_bridge._sha(alignment.HOME / "BotData/card-ir.json") != more_helpers.IR_DIGEST
                or not (storage.DATA / "latest.json").is_file()):
            raise unittest.SkipTest("different client/reference pair or no local report")
        rid = storage.read(storage.DATA / "latest.json")["run_id"]
        folder = storage.DATA / build
        report = storage.read(folder / rid / "report.json")
        if "choice_sources" not in report or report["seed"] != 27198077:
            raise unittest.SkipTest("the installed report does not include the reference selector run")
        cls.cases = {}
        original = audit.path

        def trace(trial, shape, replay, first, second, dependencies, previous=None):
            if (trial["id"] in {"card_event_blitz_doctrine", "card_event_bpf", "card_event_pilot_escape"}
                    and trial["mode"] == "play" and trial["owner"] == 1 and not any(trial["picks"])):
                cls.cases.setdefault(trial["id"], (trial, shape, replay, first, dependencies, previous))
            return original(trial, shape, replay, first, second, dependencies, previous)

        with patch.object(audit, "path", side_effect=trace):
            cls.result = sc.inspect_report(report)
        cls.groups = cls.result["groups"]
        cls.totals = cls.result["summary"]

    def group(self, suffix):
        return self.groups["card_event_" + suffix]

    def test_double_run_summary_and_no_promotion(self):
        self.assertEqual(self.totals, audit.totals(self.groups))
        self.assertEqual(self.totals["subjects"], 33)
        self.assertEqual(self.totals["catalog_subjects"], 23)
        self.assertEqual(self.totals["chosen_subjects"], 31)
        self.assertEqual(self.totals["catalog_chosen"], 22)
        self.assertEqual(self.totals["issues"], {})
        self.assertEqual(self.totals["matched"], self.totals["cases"])
        self.assertGreaterEqual(self.totals["queries"], 450)
        self.assertGreaterEqual(self.totals["replies"], 338)
        self.assertEqual(self.totals["picks"], self.totals["handoffs"])
        self.assertEqual(self.totals["old_matches"], 33)
        self.assertEqual(self.totals["old_matched_subjects"], 11)
        self.assertEqual(self.totals["activated"], 0)
        self.assertFalse(any(self.result[k] for k in ("eligible", "execution_verified", "live_verified",
                                                       "label_verified")))
        self.assertTrue(all(not p["eligible"] and p["repeatable"] and p["delta_matched"]
                            for g in self.groups.values() for p in g["paths"]))

    def test_direct_empty_is_not_a_play(self):
        self.assertEqual(self.totals["direct_empty"], 8)
        self.assertEqual(self.totals["blocked_empty"], 8)
        self.assertEqual(self.totals["payment_denied"], 64)
        for g in self.groups.values():
            for p in g["paths"]:
                mode = p["scene"]["mode"]
                if mode in ("direct_empty", "empty_guard"):
                    self.assertFalse(p["played"] or p["local"] or p["pick_matched"] or p["records"])
                    self.assertTrue(p["can"])
                    self.assertEqual(p["payment"]["paid"], 0)
                    self.assertEqual(len(p["queries"]), int(mode == "direct_empty"))
                    if p["queries"]:
                        self.assertFalse(p["queries"][0]["offered"])
                if mode == "insufficient":
                    self.assertFalse(p["played"] or p["can"] or p["queries"])
                    self.assertEqual(p["payment"]["paid"], 0)
                    self.assertEqual(p["payment"]["remaining"], p["payment"]["cost"]-1)

    def test_second_request_and_slot_exhaustion(self):
        self.assertEqual(self.totals["capacity_denied"], 8)
        for key in ("bpf", "the_rock_of_gibraltar", "retribution4", "baker_street_irregulars"):
            paths = self.group(key)["paths"]
            pairs = [p for p in paths if len(p["records"]) == 2]
            self.assertEqual(len(pairs), 18)
            for p in pairs:
                a, b = p["queries"]
                self.assertEqual(a["end_cursor"], b["cursor"])
                self.assertEqual([w["queued"] for w in p["writes"]], [1, 1])
                self.assertTrue(p["effects"]["requeued"])
                self.assertEqual(p["notifications"], 2)
            limited = [p for p in paths if p["scene"]["mode"] == "last_slot"]
            self.assertEqual(len(limited), 2)
            for p in limited:
                self.assertEqual([w["queued"] for w in p["writes"]], [1, 0])
                self.assertEqual(len(p["records"]), 1)
        self.assertGreater(self.totals["duplicates_redirected"], 0)

    def test_weather_double_dispatch_retains_instance_arrays_and_does_not_reroll(self):
        special = [g for g in self.groups.values() if g["observed_special_dispatch"]]
        self.assertEqual(len(special), 3)
        for g in special:
            for p in g["paths"]:
                self.assertIn("kernel_special_dispatch", p["warnings"])
                self.assertIn("tag_label_unverified", p["warnings"])
                self.assertFalse(p["clean_path"])
                a, b = p["queries"]
                self.assertEqual(a["candidate_sha256"], b["candidate_sha256"])
                self.assertTrue(a["draws"] and b["cached_arrays"])
                self.assertFalse(b["draws"] or b["template_reads"])
                self.assertEqual(b["cursor"], b["end_cursor"])
                self.assertEqual([w["queued"] for w in p["writes"]], [1, 2])
                self.assertEqual(p["effects"]["last_effect_reference"], p["records"][-1]["created_id"])

    def test_controlled_balances_and_discount(self):
        self.assertGreater(self.totals["static_cost_reads"], 22000)
        seen = set()
        for p in self.group("bomber_mafia")["paths"]:
            if p["scene"]["mode"] != "balance":
                continue
            fx = p["effects"]
            self.assertEqual(p["payment"]["remaining"], fx["balance"])
            seen.add((fx["balance"], fx["damage"]))
        self.assertEqual(seen, {(4, 0), (5, 2)})
        offers = [p for p in self.group("pilot_escape")["paths"] if p["records"]]
        self.assertEqual(len({p["scene"]["faction"] for p in offers}), 5)
        for p in offers:
            self.assertIn("unwritten_outputs", p["warnings"])
            r, = p["records"]
            self.assertGreater(p["effects"]["nation_reads"], 0)
            self.assertEqual(max(0, r["base_cost"] - 1), r["final_cost"])
            self.assertEqual(max(0, r["base_operation"] - 1), r["final_operation"])

    def test_deck_position_and_dynamic_target_are_explicit(self):
        redirects = [p["effects"]["redirect"] for p in self.group("pams")["paths"] if p["records"]]
        self.assertEqual({(r["upper"], r["position"]) for r in redirects}, {(0, 0), (4, 2)})
        for p in self.group("sea_embargo")["paths"]:
            if p["scene"]["mode"] == "ground":
                self.assertTrue(p["played"] and p["effects"]["target"])
                self.assertFalse(p["queries"])
            if p["scene"]["mode"] == "no_target":
                self.assertIn("retained_target_override", p["warnings"])
                self.assertFalse(p["played"])
        self.assertTrue(self.groups["card_unit_tropic_lightning"]["selector_elsewhere"])
        self.assertFalse(self.groups["card_unit_2nd_west_africa"]["selects_from_play"])

    def test_tamper_with_a_repeatable_trace_is_still_rejected(self):
        cases = [
            ("blitz_doctrine", lambda x: x["choices"][0]["costs"][0].update(result=999)),
            ("blitz_doctrine", lambda x: x["offers"][0].update(index=True)),
            ("bpf", lambda x: x["assignments"][1].update(queued=2)),
            ("bpf", lambda x: x["replies"][0].update(queue=[])),
            ("bpf", lambda x: x["choices"][1]["entered"]["state"].update(cursor=1)),
            ("pilot_escape", lambda x: x["after"].update(left=999)),
            ("pilot_escape", lambda x: x["triggers"][0].update(selected=0)),
            ("pilot_escape", lambda x: x["developed"][0]["card"].update(id=31)),
        ]
        for name, mutate in cases:
            with self.subTest(name=name):
                t, shape, replay, raw, deps, old = self.cases["card_event_" + name]
                altered = deepcopy(raw)
                mutate(altered)
                path = audit.path(t, shape, replay, altered, deepcopy(altered), deps, old)
                self.assertTrue(path["repeatable"] and path["issues"])
                self.assertFalse(path["matched"] or path["eligible"] or path["clean_path"])

    def test_missing_combination_or_promoted_record_rejected(self):
        sample = {"card_event_bpf": deepcopy(self.group("bpf"))}
        paths = sample["card_event_bpf"]["paths"]
        paths[0]["eligible"] = True
        with self.assertRaisesRegex(ValueError, "scope_promoted"):
            audit.check_control(sample)
        paths[0]["eligible"] = False
        paths.pop(next(i for i, item in enumerate(paths) if item["scene"]["picks"] == [0, 0]))
        with self.assertRaisesRegex(ValueError, "missing_answer_combination"):
            audit.check_control(sample)


if __name__ == "__main__":
    unittest.main()
