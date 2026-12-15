"""Offline paired countermeasure tests, deliberately independent of real card names."""
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules.reactions import probe_reactions, scenes_for


def reactive(*, local=False, guard=True, stop=False, extra=None, cost=2):
    event = "OnOtherCardAttacks" if local else "OnOtherCardPlayedFromHand"

    def var(key):
        return dict(var=key, scope="local")

    steps = [
        dict(op="call", i=10, fn="ShouldGotchaTrigger", args=[{"int": 42}, var("ready")],
             outs=[dict(param=1, slot="ready")]),
        dict(op="jumpIfNot", i=20, cond=var("ready"), to=60),
        dict(op="call", i=30, fn="GotchaTriggered",
             args=[{"self": True}, {"int": 42 if local else 71}, {"bool": stop}, {"bool": False}, var("qqq")],
             outs=[dict(param=4, slot="qqq")]),
        *([extra] if extra else []),
        dict(op="return", i=60)]
    if not guard:
        steps = steps[2:]
        steps[0]["i"] = 10
    definition = dict(type="gotcha", kredits=cost, faction="USA", usedTriggers=[event])
    if local:
        return dict(definition=definition, locals={event: steps})
    return dict(definition=definition, steps=steps, entrypoints={event: 10})


class ReactionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.programs = dict(normal=reactive(), local=reactive(local=True), bypass=reactive(guard=False),
                            stop=reactive(stop=True), dear=reactive(cost=13),
                            fault=reactive(extra=dict(i=45, op="call", fn="UnknownReactionHelper", args=[])))
        cls.scenes = ("order", "attack_unit", "second_order")
        cls.groups = probe_reactions(list(cls.programs), cls.programs, scenes=cls.scenes)
        cls.rows = {(g["name"], r["scene"]): r for g in cls.groups for r in g["samples"]}

    def test_real_activation_and_cancel(self):
        toggle = self.groups[0]["toggle"]
        self.assertTrue(toggle["verified"])
        self.assertEqual((2, 10, 2), (toggle["paid"], toggle["remaining"], toggle["refund"]))
        self.assertEqual((1, 0), (toggle["active"]["activated"], toggle["cancelled"]["activated"]))
        row = self.rows["normal", "order"]
        self.assertEqual((12, 10, True), (row["activation"]["initial"], row["activation"]["remaining"],
                                         row["activation"]["listed"]))
        self.assertEqual(10, row["control"]["activation"]["remaining"])
        self.assertTrue(row["pairedTrigger"])
        self.assertEqual(0, row["control"]["triggerCount"])
        gate, response = row["windows"][0]["log"]
        self.assertIs(gate["value"], True)
        self.assertEqual((3, 8), (response["before"]["location"], response["after"]["location"]))
        self.assertTrue(response["originalNull"])
        self.assertTrue(row["onlyMissingTriggerOutput"])
        self.assertFalse(row["triggerOutputVerified"] or row["eligible"] or row["ok"])

    def test_local_and_regular_callbacks_are_separate(self):
        local = self.rows["local", "attack_unit"]
        self.assertTrue(local["pairedTrigger"] and local["windows"][0]["local"])
        self.assertEqual(["OnOtherCardAttacks"], local["triggerEvents"])
        self.assertIn("attack_unit", scenes_for(self.programs["local"]))
        self.assertNotIn("order", scenes_for(self.programs["local"]))
        self.assertEqual("entry_not_reached", self.rows["normal", "attack_unit"]["status"])
        self.assertFalse(self.rows["local", "order"]["triggerObserved"])

    def test_confounds_and_incomplete_effects_stay_visible(self):
        forged = self.rows["bypass", "order"]
        self.assertTrue(forged["spent"] and forged["control"]["spent"])
        self.assertFalse(forged["triggerObserved"] or forged["pairedTrigger"] or forged["matchedControl"])
        broken = self.rows["fault", "order"]
        self.assertIn("UnknownReactionHelper", broken["unresolvedCalls"])
        self.assertTrue(broken["triggerObserved"])
        self.assertFalse(broken["onlyMissingTriggerOutput"] or broken["eligible"])
        first = self.rows["normal", "second_order"]
        self.assertIn("already_triggered", first["setupIssues"])
        self.assertEqual((1, 0), (first["setup"]["triggerCount"], first["triggerCount"]))
        self.assertFalse(first["stimulusAccepted"] or first["pairedTrigger"])

    def test_stop_is_seen_in_the_call_window(self):
        stopped = self.rows["stop", "order"]
        self.assertTrue(stopped["stopObserved"] and stopped["stopRequested"])
        self.assertTrue(stopped["windows"][0]["log"][1]["after"]["stop"])
        self.assertFalse(stopped["choicePending"])
        self.assertIn("blocked", self.rows["stop", "second_order"]["setupIssues"])

    def test_unbound_source_cost_and_unsupported_actions(self):
        dear = self.rows["dear", "order"]
        self.assertFalse(dear["activationVerified"] or dear["stimulusAccepted"] or dear["triggerObserved"])
        self.assertEqual("activation_rejected", dear["status"])
        other = reactive()
        other["definition"]["type"] = "order"
        bad = probe_reactions(["missing", "other"], {"other": other})
        self.assertEqual(["unbound_input", "unsupported_type"], [g["status"] for g in bad])
        self.assertFalse(any(g["samples"] for g in bad))
        for args in (dict(scenes=[]), dict(scenes=["arbitrary"]), dict(scenes=["order", "order"]),
                     dict(mode="replace"), dict(static_dependencies=["normal"])):
            with self.subTest(args=args), self.assertRaises(ValueError):
                probe_reactions(["normal"], self.programs, **args)

    def test_replay_and_perturbations_never_forge_a_result(self):
        repeated = probe_reactions(list(self.programs), self.programs, scenes=self.scenes)
        self.assertEqual(self.groups, repeated)
        for mode, value in (("bool0", False), ("bool1", True)):
            row = probe_reactions(["normal"], self.programs, scenes=["order"], mode=mode)[0]["samples"][0]
            self.assertTrue(row["pairedTrigger"] and row["windows"][0]["log"][1]["originalNull"])
            self.assertIs(row["evidence"][0]["forced"], value)
            self.assertFalse(row["triggerOutputVerified"] or row["eligible"] or row["ok"])
            self.assertIn("triggerOutputUnverified", row["statusFlags"])

    def test_perturbation_exposes_a_real_downstream_read(self):
        program = reactive(extra=dict(op="jumpIfNot", i=40, cond=dict(var="qqq", scope="local"), to=60))
        program["steps"].insert(-1, dict(op="call", i=50, fn="GetStopFurtherActions",
            args=[dict(var="paused", scope="local")], outs=[dict(param=0, slot="paused")]))
        rows = [probe_reactions(["branch"], {"branch": program}, scenes=["order"], mode=mode)[0]["samples"][0]
                for mode in ("bool0", "bool1")]
        self.assertTrue(all(row["pairedTrigger"] and not row["triggerOutputVerified"] for row in rows))
        self.assertNotIn(50, rows[0]["steps"])
        self.assertIn(50, rows[1]["steps"])
        self.assertNotEqual(rows[0]["calls"], rows[1]["calls"])


if __name__ == "__main__":
    unittest.main()
