"""Regression gates for scoped, paired evidence. No card-specific behavior."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules.reactions import probe_reactions
from kards_rules.reaction_evidence import MODES, assess, observe


def _fixture():
    local = {"scope": "local"}
    steps = [
        dict(i=10, op="call", fn="ShouldGotchaTrigger", args=[{"int": 71}, dict(local, var="allowed")],
             outs=[dict(param=1, slot="allowed")]),
        dict(i=20, op="jumpIfNot", cond=dict(local, var="allowed"), to=50),
        dict(i=30, op="call", fn="GotchaTriggered",
             args=[{"self": True}, {"int": 71}, {"bool": False}, {"bool": False}, dict(local, var="result")],
             outs=[dict(param=4, slot="result")]),
        dict(i=40, op="call", fn="DrawCardFromDeck", args=[{"int": 1}, {"int": 1}]),
        dict(i=50, op="return"),
    ]
    event = "OnOtherCardPlayedFromHand"
    program = dict(definition=dict(type="gotcha", faction="USA", kredits=2, usedTriggers=[event]),
                   entrypoints={event: 10}, steps=[dict(step, bo=step["i"]) for step in steps])
    sites = [dict(fn="GotchaTriggered", routine=2, index=30, slot="result", callee=176,
                  type="bool", param=4, arity=5)]
    helpers = {"helpers": {"GotchaTriggered": dict(routine=176, output_type="bool", output_slot=4,
                                               signature="object num bool bool out:bool".split())}}
    return program, sites, helpers


class ReactionEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.program, cls.sites, cls.helpers = _fixture()
        cls.runs = [probe_reactions(["probe"], {"probe": cls.program}, mode=mode,
                                    scenes=["order"])[0]["samples"][0] for mode in MODES]

    def test_only_other_readable_state_counts(self):
        before = deepcopy(self.runs)
        output = assess(self.runs, self.program, self.sites, self.helpers, toggled=True)
        self.assertEqual(self.runs, before)
        self.assertTrue(output["accepted"], output["basis"])
        self.assertEqual("yellow", output["grade"])
        self.assertEqual({"decks", "hands"}, set(output["settlement"]))
        self.assertEqual([3, 4], output["settlement"]["hands"]["armed"][0])
        self.assertEqual([3], output["settlement"]["hands"]["control"][0])
        self.assertFalse(output["eligible"] or output["ok"] or output["output_verified"])

    def test_summary_preserves_raw_failure_and_trial_order(self):
        result = observe({"probe": self.program}, {"probe": self.sites}, None, 1, self.helpers)["probe"]
        self.assertEqual(list(MODES), result["mode_order"])
        self.assertTrue(result["accepted"])
        self.assertEqual(result["accepted_count"], sum(row["accepted"] for row in result["samples"]))
        for row in result["samples"]:
            if row["accepted"]:
                self.assertEqual("vm_warning", row["status"])
                self.assertEqual(["GotchaTriggered"], row["missing"])
                self.assertTrue(row["experiment"]["single_output"])
                self.assertFalse(row["output_verified"] or row["ok"] or row["eligible"])

    def test_unread_certificate_requires_exact_program_and_signature(self):
        program, sites, helpers = _fixture()
        program["steps"].append(dict(i=70, bo=70, op="jumpIfNot", to=50,
                                     cond=dict(scope="local", var="result")))
        helpers["helpers"]["GotchaTriggered"]["output_type"] = "num"
        for p, s, h in ((program, self.sites, self.helpers), (self.program, self.sites, helpers),
                        (self.program, [], self.helpers), (self.program, sites * 2, self.helpers),
                        (self.program, [dict(sites[0], index=0)], self.helpers)):
            self.assertFalse(assess(self.runs, p, s, h, toggled=True)["accepted"])
        self.assertFalse(assess(self.runs, self.program, self.sites, self.helpers, toggled=False)["accepted"])

    def test_false_positive_guards_apply_even_if_all_runs_agree(self):
        def edit(field, value):
            return lambda row: row.update({field: value})
        for change in (
            edit("triggerCount", 2), edit("choicePending", True), edit("truncated", True),
            edit("missingDependencies", ["unknown"]), edit("externalQueries", ["Forecast"]),
            edit("otherStateDiffers", False), edit("setupIssues", ["warning"]),
            lambda r: r["windows"].append(deepcopy(r["windows"][0])),
            lambda r: r["control"].update(triggerCount=1),
            lambda r: r["control"].update(scene="unit"),
            lambda r: r["control"].update(cursorAtAction=5),
            lambda r: r["control"]["before"].update(kredits=0),
            lambda r: r["calls"].append("GetRandomCard(probe#31)"),
            lambda r: r["calls"].append("selectTargetFromHand(probe#31)"),
            lambda r: r["windows"][0]["log"][0].update(value=False),
            lambda r: r["windows"][0]["log"][1]["after"].update(pending=True),
            lambda r: r["after"].update(hands=[[3], [43, 44]], decks=r["control"]["after"]["decks"]),
        ):
            runs = deepcopy(self.runs)
            for row in runs:
                change(row)
            self.assertFalse(assess(runs, self.program, self.sites, self.helpers, toggled=True)["accepted"])

    def test_changed_output_write_or_behavior_blocks_acceptance(self):
        for index, change in (
            (1, lambda row: row["steps"].append(99)),
            (2, lambda row: row["after"].update(kredits=0)),
            (3, lambda row: row["evidence"][0].update(forced=False)),
            (3, lambda row: row["evidence"][0].update(originalNull=False)),
            (3, lambda row: row["steps"].append(99)),
            (3, lambda row: next(out for out in row["outputs"] if out["fn"] == "GotchaTriggered")
             .update(write="result = False")),
            (4, lambda row: row["control"].update(status="error")),
        ):
            runs = deepcopy(self.runs)
            change(runs[index])
            self.assertFalse(assess(runs, self.program, self.sites, self.helpers, toggled=True)["accepted"])

    def test_additional_damage_needs_every_readback(self):
        program, sites, helpers = _fixture()
        helpers["damage"] = dict(output_slot=6, invalid_target=False,
                                 interpretation="post-effect total defense <= 0")
        program["steps"].insert(3, dict(i=35, bo=35, op="call", fn="DamageCard",
            args=[{"int": 42}, {"int": 1}, {"int": 31}, {"bool": False}, {"bool": False},
                  {"bool": False}, dict(scope="local", var="destroyed")],
            outs=[dict(param=6, slot="destroyed")]))
        runs = [probe_reactions(["damage"], {"damage": program}, mode=mode,
                                scenes=["order"])[0]["samples"][0] for mode in MODES]
        output = assess(runs, program, sites, helpers, toggled=True)
        self.assertTrue(output["accepted"], output["basis"])
        self.assertFalse(output["experiment"]["single_output"])
        self.assertEqual(1, len(output["experiment"]["damage"]))
        for case in ({"destroyed": True}, {"after": 0}, {"onBoard": False}):
            corrupt = deepcopy(runs)
            for row in corrupt[2:]:
                next(item for item in row["evidence"] if item["fn"] == "DamageCard").update(case)
            self.assertFalse(assess(corrupt, program, sites, helpers, toggled=True)["accepted"])


if __name__ == "__main__":
    unittest.main()
