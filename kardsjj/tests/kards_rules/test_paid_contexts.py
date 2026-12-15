"""Paid action, switched receiver sides, input tampering and fresh output controls."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, inventory, paid_contexts as paid, pipeline
from kards_rules.storage import digest


BASELINE = "27198077-28e5f3e1c0b9a87a767e"
PATH = Path(pipeline.DATA) / "27198077" / BASELINE / "report.json"


class IndependentReconstruction(unittest.TestCase):
    def test_cap_is_not_the_normal_start_of_turn_increment_limit(self):
        for before, after in ((9,10), (12,13), (23,24), (24,24)):
            state = {"units":{}, "max":before}
            request = dict(fn="GainKreditSlot", source=31, inputs=[31,1], result=None, consumed=0)
            paid.settlement._mutate(state,{},request,{},1,set())
            self.assertEqual(state["max"], after)
            with self.assertRaises(ValueError):
                paid.settlement._mutate(state,{},dict(request,inputs=[31,2]),{},1,set())

    def test_reject_unknown_or_ambiguous_write(self):
        request = dict(fn="JSON_SetInt", source=31, inputs=[31,"counter",2], result=None, consumed=0)
        state = {"units":{31:{"fields":{"counter":"1"}}}}
        for q in (request,dict(request,fn="unknown"),dict(request,source=32)):
            with self.assertRaises(ValueError):
                paid.settlement._mutate(state,{},q,{},1,set())

    def test_mirror_and_cost_control_required_even_when_both_sides_produced_effect(self):
        cases = []
        for owner in (1,2):
            for kind in ("effect","no_extra_result","insufficient"):
                cases.append(dict(scene=dict(owner=owner,event="E",mode=kind), negative=kind, issues=[],
                                  mirror_sha256=kind, checked=kind=="effect", counterOnly=False,
                                  negative_verified=kind!="effect"))
        group = dict(samples=cases)
        paid.evidence.pair(group)
        self.assertTrue(group["accepted"])
        for i in (0,1,2):
            missing = deepcopy(group)
            missing["samples"].pop(i)
            paid.evidence.pair(missing)
            self.assertFalse(missing["accepted"])
        cases[0]["mirror_sha256"]="different"
        paid.evidence.pair(group)
        self.assertFalse(group["accepted"])


@unittest.skipUnless(PATH.is_file() and inventory.STEAM.is_file() and alignment.HOME.is_dir(), "local evidence")
class LocalPayments(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if inventory._build(inventory.STEAM)!="27198077":
            raise unittest.SkipTest("client changed")
        report = pipeline.get_run(pipeline.DATA, BASELINE)
        before = digest(report["cards"])
        cls.result = paid.observe(report["cards"],report["catalog"],report["helpers"],seed=report["seed"])
        cls.immutable = digest(report["cards"])==before
        cls.positives = [s for g in cls.result["groups"].values() for s in g["samples"] if s["accepted"]]

    def test_recompile_current_and_verify_all_successes(self):
        self.assertTrue(self.immutable)
        batch = self.result
        self.assertFalse(batch["effect_verified"] or batch["eligible"] or batch["live_verified"])
        stats = batch["summary"]
        self.assertEqual(stats,paid.summary(batch))
        self.assertGreaterEqual(stats["effect_cards"],28)
        self.assertGreaterEqual(stats["insufficient"],90)
        self.assertEqual(stats["accepted"],stats["mirrors"]*2)
        for s in self.positives:
            a = s["payment"]
            self.assertEqual(a["before"]-a["paid"]+sum(a["extra"]),a["after"])
            self.assertEqual(s["target"]["entry"],s["target"]["steps"][0])
            self.assertNotEqual(s["settlement"]["replay_sha256"],s["settlement"]["baseline_sha256"])
            self.assertEqual(s["experiment"]["scalar"][0],s["experiment"]["scalar"][2])
            self.assertEqual(s["grade"],"yellow")

    def test_card_page_keeps_hand_choices_separate_from_observer_payments(self):
        from kards_rules import viewer
        case = next(p for p in self.positives if p["scene"]["owner"]==1)
        row = dict(id=case["scene"]["name"], grade="yellow", official_id="10", status="matched",
                   paid_contexts=dict(samples=[case]), predicate_tests=dict(samples=[]),
                   hand_replies=dict(samples=[], empty="guard_rejected"), selection_contexts=dict(paths=[]))
        card = viewer._card(row, None)
        self.assertEqual(card["paid"]["paths"], [])
        self.assertEqual(card["replies"]["empty"], "guard_rejected")
        self.assertEqual(card["paidObserver"]["paths"][0]["paid"], case["payment"]["cost"])
        self.assertEqual(card["selectionReplies"]["played"], 0)

    def test_modified_receipt_is_rejected_during_attachment(self):
        from kards_rules import event_checks
        sample = deepcopy(self.positives[0])
        record = dict(entries={sample["scene"]["event"]:sample["target"]["entry"]})
        event_checks._paid(sample, record)
        for field in ("zone", "paid", "after"):
            with self.subTest(field=field):
                wrong = deepcopy(sample)
                if field=="zone":
                    wrong["payment"]["zone"][1]=0
                else:
                    wrong["payment"][field]+=1
                with self.assertRaises(ValueError):
                    event_checks._paid(wrong,record)
        sample["settlement"]["changes"][0]["after"]="replaced"
        with self.assertRaises(ValueError):
            event_checks._paid(sample,record)

    def test_real_exile_and_same_kind_negative_do_not_share_a_constant(self):
        exile = [s for s in self.positives if "exile" in s["experiment"]["bindings"]]
        self.assertGreaterEqual(len({s["scene"]["name"] for s in exile}),3)
        self.assertGreaterEqual(len({s["scene"]["witness"] for s in exile}),3)
        for s in exile:
            proof = s["experiment"]["bindings"]["exile"]
            self.assertTrue(proof["proposed"] and not proof["old"])
            self.assertEqual(proof["host"],self.result["exile"]["hosts"][s["scene"]["witness"]])
            self.assertEqual(s["scene"]["actor"],1)
            controls = self.result["groups"][s["scene"]["name"]]["samples"]
            self.assertTrue(any(t["negative_verified"] and t["scene"]["actor"]==2
                                and t["scene"]["witness"]==s["scene"]["witness"] for t in controls))
            self.assertTrue(any(t["negative_verified"] and t["experiment"]["bindings"].get("exile",{}).get("proposed") is False
                                for t in controls))

    def test_repeated_effect_is_counted_once_and_requires_both_callbacks(self):
        repeated = [s for s in self.positives if s["scene"]["alternate"]]
        self.assertTrue(repeated)
        for s in repeated:
            self.assertNotEqual(s["scene"]["alternate"],s["target"]["event"])
            self.assertTrue(s["experiment"]["bindings"]["overlap"]["identical"])
            self.assertEqual(s["experiment"]["originals"][0],s["experiment"]["originals"][1])


if __name__ == "__main__":
    unittest.main()
