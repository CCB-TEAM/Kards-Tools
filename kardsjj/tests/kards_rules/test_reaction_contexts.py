"""Anonymous stimuli on the real offline engine, with independently corrupted evidence."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_reaction_evidence import _fixture
from kards_rules.alignment import HOME
from kards_rules import reaction_contexts as contexts
from kards_rules.reaction_contexts import _driver, audit, evidence
from kards_rules.storage import digest


TOKEN = "card_unit_context_test"
FIELDS = dict(kind="infantry", faction="USA", cost=1, attack=2, defense=3, operation_cost=1, card_set="Basic",
              rarity="Common", range=1, heavy_armor=0, target_tax=0, cipher=0, keywords=[], effect_type=0, innate={},
              wait=False, select=False, targets=[], options=0, usedTriggers=[], suppressionExceptionTriggers=[],
              customName1="None", customName2="None")


def _record(name, program):
    return dict(id=name, compiled=True, kind="countermeasure", program_sha256=digest(program), sha256="pin",
                reaction=dict(accepted=False, status="prior_rejection", samples=[{"basis": "retained"}]),
                static=dict(id=name, steam_build="test", sha256="pin", reference_match=True, reference_pinned=True,
                            differing_fields=[], stats=dict(cost=2), trigger_count=1, trigger_indices=[27],
                            suppression_trigger_count=0, suppression_trigger_indices=[]))


def _programs():
    source, sites, helpers = _fixture()
    programs = {key: deepcopy(source) for key in ("cancel", "spawn", "discard", "spent")}
    for key in ("cancel", "spent"):
        del programs[key]["steps"][3]
    programs["cancel"]["steps"][2]["args"][2] = {"bool": True}
    programs["spawn"]["steps"][3] = dict(i=40, bo=40, op="call", fn=evidence.SPAWN, args=[
        {"int": 1}, {"bool": False}, {"name": TOKEN}, {"int": 31}, {"str": ""}, {"bool": False},
        {"int": -1}, {"int": 0}, {"bool": False}, {"bool": False}, {"var": "created", "scope": "local"},
        {"bool": True}], outs=[dict(slot="created", param=10)])
    helpers["spawn"] = dict(wrappers={evidence.SPAWN: dict(added_bool_slot=11, output_slot=10)},
                            methods={"false": 3, "true": 6})
    discard = programs["discard"]
    discard["definition"]["customName1"] = "gotchaAfterPlayFromHand"
    discard["steps"][3:4] = [
        dict(i=35, bo=35, op="call", fn="MoveUnitFromBoardToOwnersHand",
             args=[dict(var="K2Node_Event_cardPlayed", scope="local"), {"int": 31}], outs=[]),
        dict(i=40, bo=40, op="call", fn="DiscardRandomCardFromHand",
             args=[{"int": 2}, {"int": 31}, dict(var="id", scope="local")], outs=[dict(param=2, slot="id")])]
    return programs, sites, helpers


@unittest.skipUnless(shutil.which("dotnet") and (HOME / "KLink.Bot").is_dir(), "requires local KLink")
class ContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.programs, cls.sites, cls.helpers = _programs()
        definitions = json.loads((HOME / "BotData/cards.live.json").read_bytes())
        definitions[TOKEN] = dict(name=TOKEN, type="infantry", kredits=1, operationcost=1, attack=2,
                                  defense=3, range=1, faction="USA", rarity="Common", cardSet="Basic")
        plans = {k: ["unit" if k == "discard" else "order"] for k in cls.programs}
        signature = contexts.context_info(HOME)["context_sha256"]
        results = [_driver.run(sorted(plans), cls.programs, definitions, {TOKEN}, set(), plans, HOME, 1,
                               signature, mode) for mode in audit.MODES]
        cls.runs = {group[0]["name"]: [g["samples"][0] for g in group] for group in zip(*results, strict=True)}

    def decide(self, key, mutate=None, *, toggled=True, sites=None):
        runs = deepcopy(self.runs[key])
        if mutate:
            for sample in runs:
                mutate(sample)
        program = self.programs[key]
        refs = {TOKEN: dict(fields=FIELDS, data_only=True)} if key == "spawn" else {}
        return audit.assess(runs, program, self.sites if sites is None else sites, self.helpers,
                            _record(key, program)["static"], refs, toggled=toggled)

    def test_visible_cancel_versus_consumption_only(self):
        before = digest(self.runs)
        decision = self.decide("cancel")
        self.assertTrue(decision["accepted"], decision["basis"])
        self.assertEqual(decision["settlement"]["prevented_draw"], dict(id=45, armed="deck", control="hand"))
        self.assertEqual(decision["grade"], "yellow")
        self.assertFalse(decision["output_verified"] or decision["ok"] or decision["eligible"])
        self.assertFalse(self.decide("spent")["accepted"])
        self.assertFalse(self.decide("cancel", toggled=False)["accepted"])
        self.assertFalse(self.decide("cancel", sites=[])["accepted"])
        self.assertEqual(digest(self.runs), before)
        self.assertTrue(self.runs["cancel"][0]["warnings"])

    def test_opponent_and_trigger_integrity(self):
        for corrupt in (
            lambda r: r["control"].update(stopFurtherActions=True),
            lambda r: r["control"]["initialContext"][0].update(cost=99),
            lambda r: r["control"].update(readbacks=[]),
            lambda r: r["windows"].append(deepcopy(r["windows"][0])),
            lambda r: r["windows"][0]["log"][1].update(originalNull=False),
            lambda r: r["windows"][0].update(registered=False),
            lambda r: r["setup"].update(unimplemented={"<local-ran:unseen>": 1}),
            lambda r: r.update(triggerCount=2),
            lambda r: r.update(cursorAfterAction=5),
            lambda r: r.update(truncated=True),
            lambda r: r["calls"].append("Forecast(ghost#31)"),
        ):
            with self.subTest(corrupt=corrupt):
                self.assertFalse(self.decide("cancel", corrupt)["accepted"])

    def test_real_created_id_and_definition_are_required(self):
        decision = self.decide("spawn")
        self.assertTrue(decision["accepted"], decision["basis"])
        created = decision["experiment"]["creation"]
        self.assertEqual(created["method"], 6)
        self.assertEqual(created["instance"], decision["experiment"]["reads"][0]["value"])
        for corrupt in (
            lambda r: r["readbacks"][0].update(value=-1),
            lambda r: r["nativeCalls"][0].update(result=0),
            lambda r: r["created"][0]["fields"].update(attack=12),
            lambda r: r["created"][0].update(owner=2),
            lambda r: r["dependencies"].append("card_unknown"),
            lambda r: r.update(requestedSpawns=[]),
            lambda r: r.update(staticDependencies=[]),
            lambda r: next(x for x in r["evidence"] if x["fn"] == evidence.SPAWN).update(method=3),
        ):
            with self.subTest(corrupt=corrupt):
                self.assertFalse(self.decide("spawn", corrupt)["accepted"])

    def test_random_hand_order_ownership_and_rng_must_agree(self):
        decision = self.decide("discard")
        self.assertTrue(decision["accepted"], decision["basis"])
        self.assertEqual(decision["experiment"]["random"]["pool"], [43, 44, 45, 71])
        for corrupt in (
            lambda r: r["rolls"][0]["inputs"].reverse(),
            lambda r: r["rolls"][0]["selected"].pop(),
            lambda r: r["rolls"][0].update(index=-1),
            lambda r: r["rolls"][0].update(cursorAfter=999),
            lambda r: r["rolls"][0]["all"][0].update(owner=2),
            lambda r: r["after"]["discards"][1].clear(),
            lambda r: r["rolls"].clear(),
        ):
            with self.subTest(corrupt=corrupt):
                self.assertFalse(self.decide("discard", corrupt)["accepted"])

    def test_malformed_card_and_batch_fault_are_isolated(self):
        names = ["cancel", "bad", "broken", "changed"]
        programs = {name: self.programs["cancel"] for name in names}
        rows = {k: _record(k, v) for k, v in programs.items()}
        rows["changed"]["program_sha256"] = "stale"
        del programs["bad"]
        previous = deepcopy(rows)

        def fail_one(batch, *args, **kwargs):
            if "broken" in batch:
                raise ValueError("isolated failure")
            return _driver.run(batch, *args, **kwargs)

        with patch.object(contexts, "run", side_effect=fail_one):
            result = contexts.observe(programs, {"cancel": self.sites}, HOME, 1, self.helpers, rows=rows,
                                      catalog={"build": "test"}, targets=names)
        self.assertEqual(previous, rows)
        self.assertTrue(result["cancel"]["accepted"])
        self.assertEqual(["retained"], result["cancel"]["baseline"]["reasons"])
        self.assertEqual(result["broken"]["status"], "trial_error")
        self.assertFalse(any(result[k]["accepted"] for k in ("bad", "broken", "changed")))
        self.assertTrue(all(s["status"] == "vm_warning" and not s["output_verified"]
                            for s in result["cancel"]["samples"] if s["accepted"]))


if __name__ == "__main__":
    unittest.main()
