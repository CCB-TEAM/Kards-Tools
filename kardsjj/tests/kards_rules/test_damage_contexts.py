"""Offline anonymous arithmetic, real KLink controls and archived input regression."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_veteran_profiles import _profile
from kards_rules import alignment, damage_contexts as dc, inventory
from kards_rules.damage_contexts import _driver, evidence, fixtures as fx, receipts
from kards_rules.storage import digest


KERNEL = bool(shutil.which("dotnet") and (alignment.HOME/"KLink.Bot").is_dir())
REPORT = ROOT / "data/kards-rules/27198077/27198077-7eb4ff783e3697afbf12/report.json"


def synthetic():
    """Four unrelated anonymous definitions, including a neutral callback."""
    definitions = {p["id"]: p for p in fx._anonymous()}
    programs, tags, cases = {}, {}, []
    for index, (fn, number) in enumerate([(fx.ADD, 2), (fx.AFTER, -1), (fx.OWN, 5), (fx.ADD, 0)]):
        inputs, outputs = [s.split() for s in fx.SIGNATURES[fn]]
        key = "card_unit_damage_fixture_" + str(index)
        profile = _profile(key)
        profile["stats"]["defense"] = 9
        profile["observers"] = tags[key] = [] if fn == fx.OWN else [fn]
        definitions[key] = profile
        steps = [dict(bo=10*i, i=10*i, op="set", dst=name, dst_scope="local",
                      src={"int": number} if not i else {"bool": False}) for i, name in enumerate(outputs)]
        steps.append(dict(bo=40, i=40, op="return"))
        programs[key] = dict(steps=[], entrypoints={}, locals={fn: steps},
                             local_inputs={fn: inputs}, local_outputs={fn: outputs})
        for owner in (1, 2):
            cases.append(dict(name=key, owner=owner, enabled=True, event=fn, mode="combat", witness=None,
                              dealer=1, receiver=2, dealing="self" if fn == fx.OWN else "fixture_tank",
                              receiving="fixture_infantry", zone="support", amount=3, slots=12, adjacent=0,
                              choice=-1))
    return dict(definitions=definitions, profiles=definitions, programs=programs, staged=programs, tags=tags), cases


class PureDamageReceipts(unittest.TestCase):
    def test_masked_legacy_names_never_license_a_changed_path(self):
        label = {"customName1": "previous"}
        def raw(fields):
            card = dict(id=31, name="sample", fields=fields)
            return dict(scene={"name": "sample"}, before={"units": [card]}, after={"units": [deepcopy(card)]})
        base = [raw(label), raw(label)]
        alters = [[raw({}), raw({})], [raw({"customName1": "damage_probe_opaque"}) for _ in range(2)]]
        data = {"opaque": {"sample": label}}
        result = evidence._sensitivity("sample", base, alters, data)
        self.assertFalse(result["names_verified"])
        for mutate in (lambda t: t.pop(), lambda t: t[0][1]["after"].update(hq=[19, 20]),
                       lambda t: t[1][0]["after"]["units"][0].update(fields={})):
            changed = deepcopy(alters)
            mutate(changed)
            with self.assertRaises(ValueError):
                evidence._sensitivity("sample", base, changed, data)

    def test_private_helper_requires_the_actual_input_and_both_returns(self):
        fn = receipts.REDUCE
        frames = [dict(body=fn, start=i+1, end=i+2, local=True) for i in (0, 2)]
        row = dict(private_calls=[dict(source=31, pc=100, fn=fn, pos=2+2*i, inputs={"Damage": amount},
                                  outputs={"DamageReduction": 4-amount}) for i, amount in enumerate([7, 4])],
                   output_frames=frames, calls=[fn+"()"]*2, target=1, state_issues={f"<local-ran:{fn}>": 2},
                   trace=[dict(source=31, fn=fn, pc=100), {}]*2,
                   related=[dict(fn=fx.ADD, pos=3+2*i, inputs=dict(damage=amount),
                                 outputs=dict(damageToAdd=4-amount, reRunAtEnd=True))
                            for i, amount in enumerate([7, 4])],
                   outputs=[dict(fn=fn, value=amount, param=1, pc=100) for amount in (-3, 0)] +
                           [dict(fn=receipts.HQ_COUNTER, value=0)]*2)
        pg = dict(local_inputs={fn: ["Damage"]}, local_outputs={fn: ["DamageReduction"]})
        receipts._adjacent(row, pg)
        for change in (lambda r: r["private_calls"].pop(),
                       lambda r: r["private_calls"][0]["inputs"].update(Damage=1),
                       lambda r: r["related"][0]["outputs"].update(reRunAtEnd=False),
                       lambda r: r["outputs"][0].update(value=0),
                       lambda r: r["state_issues"].update(extra=1)):
            copy = deepcopy(row)
            change(copy)
            with self.assertRaises(ValueError):
                receipts._adjacent(copy, pg)

    def test_precalculation_and_postcalculation_must_consume_typed_outputs_in_order(self):
        # 3 + 2 on the first pass, then 5 - 1 on the second.
        row = dict(trace=[{}, {}, {}, {}], phases=[
            dict(source=32, target=42, phase="modify", flags=[True, False, False], input=3, result=5, start=0, end=2),
            dict(source=32, target=42, phase="after", flags=[True, True, False], input=5, result=4, start=2, end=4)],
            related=[dict(fn=fx.ADD, inputs=receipts._inputs(fx.ADD, 32, 42, 3, True, False, False),
                          outputs=dict(damageToAdd=2, reRunAtEnd=False), pos=2),
                     dict(fn=fx.AFTER, inputs=receipts._inputs(fx.AFTER, 32, 42, 5, True, False, False),
                          outputs=dict(damageToAdd=-1, stopAdding=True), pos=4)])
        def settle(r):
            return receipts.consume(r, 32, 42, 3, True, False, False)[0]
        self.assertEqual(settle(row), 4)
        for mutate in (lambda r: r["phases"][0].update(result=4), lambda r: r["phases"][1].update(start=0),
                       lambda r: r["related"][0]["outputs"].update(reRunAtEnd=True),
                       lambda r: r["related"][1]["inputs"].update(damage=3),
                       lambda r: r["related"][1].update(pos=2)):
            copy = deepcopy(row)
            mutate(copy)
            with self.assertRaises(ValueError):
                settle(copy)

    def test_real_entry_signature_rejects_swapped_flags_and_unpaired_side(self):
        prepared, cases = synthetic()
        pg = prepared["programs"][cases[0]["name"]]
        self.assertTrue(fx.signature(pg, fx.ADD))
        pg["local_outputs"][fx.ADD].reverse()
        with self.assertRaises(ValueError):
            fx.signature(pg, fx.ADD)
        group = {"samples": [dict(scene=cases[0], issues=[], checked=True, transition_observed=True)]}
        evidence.pair(group)
        self.assertFalse(group["accepted"])
        self.assertEqual(group["samples"][0]["issues"], ["missing_mirror"])


@unittest.skipUnless(KERNEL, "requires independent KLink")
class AnonymousNativeDamage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.cases = synthetic()
        arms = [a for case in cls.cases for a in (case, dict(case, enabled=False))]
        cls.runs, cls.identity = _driver.invoke(alignment.HOME, 137, list(cls.data["definitions"].values()),
                                               arms, cls.data["staged"])

    def sample(self, index=0, change=None, adjust=None):
        pair = [[deepcopy(run["cases"][2*index+j]) for run in self.runs] for j in range(2)]
        if change:
            for row in pair[0]:
                change(row)
        if adjust:
            adjust(*pair)
        return evidence.assess(self.cases[index], *pair, [], [], self.data, {}, 137)

    def test_three_numeric_callbacks_and_neutral_control_both_owners(self):
        self.assertEqual(self.identity, dc.context_info()["driver_sha256"])
        for i, damage in enumerate([5, 2, 5, 3]):
            group = {"samples": [self.sample(2*i), self.sample(2*i+1)]}
            evidence.pair(group)
            for sample in group["samples"]:
                self.assertFalse(sample["issues"], sample["issues"])
                self.assertEqual(sample["settlement"]["settled"], damage)
                self.assertEqual(sample["experiment"]["withheld"]["settled"], 3)
                self.assertEqual(sample["settlement"]["applied"][0]["after"], 9-damage)
                self.assertEqual(sample["accepted"], damage != 3)
                self.assertEqual(sample["negative_verified"], damage == 3)
                self.assertFalse(sample["ok"] or sample["eligible"] or sample["effect_verified"])

    def test_anonymous_inputs_and_complete_raw_transcript_fingerprints(self):
        self.assertEqual(digest([self.data, self.cases]),
                         "f707445c6c11b73e8617621a5c168edc955dceec75fee9d944a2a739740c7f94")
        self.assertEqual([digest(r) for r in self.runs],
                         ["4461e64bb2128be9894035feadf38b5adad82e0efcf3ff29729ea2e76c7cf2f0"]*2)

    def test_edited_parameters_output_receipts_and_hidden_errors_cannot_pass(self):
        for change in (
            lambda r: r["assigned"][0].update(pc=91),
            lambda r: r["assigned"][0].update(scope="instance"),
            lambda r: r["assigned"][0].update(value=True),
            lambda r: r["related"][0]["outputs"].update(damageToAdd=3),
            lambda r: r["related"][0]["inputs"].update(toCard=32),
            lambda r: r["phases"][1].update(result=6),
            lambda r: r["applied"][0].update(after=9),
            lambda r: r["before"]["units"][-1].update(attack=9),
            lambda r: r["after"]["units"][-1].update(attack=9),
            lambda r: r["state_issues"].update(unknown=1),
            lambda r: r["diagnostics"].append("unknown"),
            lambda r: r["calls"].append("GetAllActiveStaticCards()"),
            lambda r: r.update(waiting=True),
            lambda r: r.update(stop_further_actions=True),
        ):
            self.assertFalse(self.sample(change=change)["checked"])

    def test_nonrepeatable_or_incomplete_controls_cannot_pass(self):
        for adjust in (
            lambda a, i: a[1].update(setup=9),
            lambda a, i: i[1].update(error="unstable"),
            lambda a, i: [x.update(skips=0) for x in i],
            lambda a, i: [x.update(skips=2) for x in i],
            lambda a, i: [x["after"].update(credits=8) for x in i],
        ):
            self.assertFalse(self.sample(adjust=adjust)["checked"])


@unittest.skipUnless(KERNEL and REPORT.is_file() and inventory.STEAM.exists(), "requires matching offline snapshot")
class DamageSnapshot(unittest.TestCase):
    def test_current_deterministic_batch_from_immutable_inputs(self):
        snapshot = json.loads(REPORT.read_bytes())
        if inventory._build(inventory.STEAM) != snapshot["build"]:
            raise unittest.SkipTest("client changed since snapshot")
        original = digest(snapshot["cards"])
        result = dc.observe(snapshot["cards"], snapshot["catalog"], snapshot["helpers"], seed=27198077)
        self.assertEqual(digest(snapshot["cards"]), original)
        self.assertEqual(result["driver_sha256"], dc.context_info()["driver_sha256"])
        self.assertEqual(result["summary"], dc.summary(result))
        summary = result["summary"]
        self.assertEqual(summary["tested"], 34)
        self.assertEqual(summary["effect_cards"], 34)
        self.assertEqual(summary["numeric_cards"], 21)
        self.assertEqual(summary["notifications"], 40)
        self.assertEqual(summary["accepted"], 2*summary["mirrors"])
        self.assertEqual(summary["negative"], 158)
        self.assertEqual(summary["issues"], {"missing_notification_write": 8})
        self.assertEqual(digest(result["groups"]), "bb1132045c3080b4cbc71b77158f20c0564755eeeab18107a102267906909fb3")
        for name, group in result["groups"].items():
            self.assertFalse(group["baseline"]["executable"])
            for record in group["samples"]:
                if not record["accepted"]:
                    continue
                self.assertFalse(record["issues"], name)
                self.assertTrue(record["transition_observed"] and record["checked"], name)
                self.assertFalse(record["effect_verified"] or record["eligible"] or record["output_verified"])
                self.assertEqual(record["experiment"]["control"]["skips"], 1)
                self.assertEqual(record["experiment"]["active"]["before_sha256"],
                                 record["experiment"]["control"]["before_sha256"])
                if record["target"]["numeric"]:
                    self.assertNotEqual(record["experiment"]["withheld"]["settled"], record["settlement"]["settled"])


if __name__ == "__main__":
    unittest.main()
