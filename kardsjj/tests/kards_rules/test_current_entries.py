"""Same export only. No recovered entry can be used to fill a hole in another card."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/"scripts"))
from kards_rules import alignment, analysis, asset_registry, current_entries, inventory, pipeline
from kards_rules.current_entries import binding, evidence, execution, scenes
from kards_rules.storage import digest

BASE = ROOT/"data/kards-rules/27198077/27198077-45a8e6ee867a6475fecc/report.json"
READY = BASE.is_file() and inventory.STEAM.exists() and shutil.which("dotnet") and alignment.HOME.is_dir()


class SceneProof(unittest.TestCase):
    def test_other_selectors_and_unknown_values_are_not_guessed(self):
        for name in ("Unknown", "WhichChooseOne"):
            with self.assertRaises(ValueError):
                execution._call(dict(fn=name, outs=[]), {}, None, [], [], [], [])

    def test_zero_cost_does_not_create_negative_budget(self):
        self.assertNotIn("denied", dict(scenes.layouts(scenes.PLAY, 0, False)))
        self.assertEqual(dict(scenes.layouts(scenes.PLAY, 4, True))["denied"]["balance"], 3)

    def test_no_ambiguous_jumps_or_unaccounted_steps(self):
        class Graph:
            steps = {0: ("dispatch",), 10: ("jump", 20), 20: ("return",), 22: ("end",)}
        seq = [dict(i=10, bo=10, op="jump", to=20), dict(i=20, bo=20, op="return")]
        binding._covered(Graph(), seq)
        for altered in (seq[:1], seq[1:], [dict(seq[0], to=10), seq[1]], list(reversed(seq))):
            with self.subTest(steps=altered), self.assertRaises(ValueError):
                binding._covered(Graph(), altered)


@unittest.skipUnless(READY, "requires pinned offline snapshot")
class ClientGraphProof(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshot = json.loads(BASE.read_bytes())
        r = cls.snapshot
        if inventory._build(inventory.STEAM) != r["build"]:
            raise unittest.SkipTest("client changed")
        cls.rows = {c["id"]:c for c in r["cards"] if c.get("official_id")}
        cls.inv = asset_registry.augment(inventory.scan(inventory.STEAM), inventory.STEAM)
        if cls.inv["catalog"].get("sha256") != r["catalog"]["sha256"]:
            raise unittest.SkipTest("archived catalog unavailable")
        cls.index = alignment.load_index()[0]
        cls.source = {v["id"]: v for v in cls.inv["cards"] if v.get("status") == "matched"}
        programs = {k:{f: v[f] for f in ("program_sha256","entries","local_events","dependencies")}
                    for k, v in cls.rows.items() if v["compiled"]}
        jobs = {"veteran-actions":dict(programs=programs, static_sha256=digest(r["pool"]))}
        payload = current_entries.plan(r["cards"],jobs,r["build"])[current_entries.KEY]
        cls.batch = current_entries.run(payload, cls.source, cls.inv, inventory.STEAM, cls.index, alignment.HOME,
                                       r["seed"], r["helpers"], pipeline.load_reference(alignment.HOME))
        cls.relevant = [v for k,v in cls.rows.items() if k in payload["subjects"]]

    def attach(self, batch):
        out = dict(cards=deepcopy(self.relevant))
        current_entries.attach(out,batch,seed=self.snapshot["seed"],catalog=self.snapshot["catalog"])
        return out

    def test_graph_coverage_and_distinct_grades(self):
        report = self.attach(self.batch)
        totals = analysis.totals(report["cards"])
        self.assertEqual((totals["compiled"], totals["generated"], totals["executable"]), (0,9,7))
        for row in report["cards"]:
            self.assertNotIn(row["id"], self.index)
            self.assertEqual(row["grade"], "yellow" if row["executable"] else "red")
            self.assertFalse(self.rows[row["id"]]["generated"])
            self.assertEqual(row["executable"], bool(list(analysis.observed_paths(row))))
        stats = report["current_checks"]["summary"]
        self.assertEqual([stats[k] for k in ("instructions","entries","cases","matched","accepted","negative","isolated")],
                         [81,12,228,228,104,46,78])
        self.assertEqual(stats["reasons"],dict(child_program_unresolved=48, hand_capacity=6,
                                              requested_slot_occupied=20,row_capacity=12))
        self.assertEqual((stats["returned_objects"],stats["withheld_writes"]), (172,50))

    def test_both_entries_and_literal_selectors(self):
        multi = [g for g in self.batch["groups"].values() if len(g["entries"]) > 1]
        self.assertEqual(len(multi), 1)
        self.assertEqual(set(multi[0]["result"]["events"]), {scenes.PLAY, scenes.MOVE})
        selectors = [g for g in self.batch["groups"].values() if g["local_events"]]
        self.assertEqual(len(selectors), 2)
        for g in selectors:
            self.assertEqual(set(g["targets"]), {n for t in g["samples"] for n in t.get("selected",())})
            self.assertTrue(g["unresolved"])
            for trial in g["samples"]:
                if trial["accepted"]:
                    self.assertNotIn(trial["selected"][0], g["unresolved"])

    def test_mirror_and_balance_required_for_each_choice(self):
        g = next(g for g in self.batch["groups"].values() if g["local_events"])
        trials = deepcopy(g["samples"])
        active = next(t for t in trials if t["accepted"])
        active["after"] += 1
        evidence.reconcile(trials)
        self.assertFalse(active["accepted"])
        trials = [t for t in trials if t["scene"]["mode"]!="denied"]
        self.assertEqual(evidence.reconcile(trials)["accepted"],0)

    def test_rejects_stale_proof_and_changed_position(self):
        for mutation in ("proof", "owner", "slot"):
            batch = deepcopy(self.batch)
            group = next(g for g in batch["groups"].values() if g["result"]["accepted"])
            chosen = next(t for t in group["samples"] if t["accepted"] and t["created"])
            if mutation == "proof":
                group["proofs_sha256"] = "wrong"
            elif mutation == "owner":
                chosen["source"]["side"] = 3
            else:
                chosen["created"][0]["slot"] = 19
            batch["proof_sha256"] = digest([batch["groups"], batch["rejected"]])
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                self.attach(batch)


if __name__ == "__main__":
    unittest.main()
