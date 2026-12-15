"""Real KLink positive, negative, damaged-evidence and current-client regression tests."""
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
from kards_rules import alignment, conversion_contexts as cx, inventory
from kards_rules.conversion_contexts import _driver, declarations, evidence, fixtures
from kards_rules.storage import digest


SOURCE = "card_unit_fixture_change"
RESULT = "card_unit_fixture_changed"
KERNEL = bool(shutil.which("dotnet") and (alignment.HOME / "KLink.Bot").is_dir())
REPORT = ROOT / "data/kards-rules/27198077/27198077-dfe3de19dde485bc9399/report.json"


def synthetic():
    defs = {n: _profile(n) for n in (SOURCE, RESULT, "fixture_infantry")}
    defs[SOURCE].update(observers=["OnEndOfTurn"], differing_fields=[])
    defs[RESULT]["stats"].update(attack=3, defense=4, cost=5)
    current = dict(var="cardID", scope="instance")
    output = dict(param=5, slot="converted")
    steps = [dict(bo=10, i=10, op="setArray", dst="old", dst_scope="local", values=[current]),
             dict(bo=20, i=20, op="call", fn="ConvertCard", recv=dict(var="cardFunction", scope="instance"),
                  args=[dict(var="old", scope="local", element_type="Int"), current, dict(name=RESULT),
                        dict(int=0), dict(bool=False), dict(var="converted", scope="local", element_type="Int")],
                  outs=[output]),
             dict(bo=30, i=30, op="return")]
    entry = dict(steps=steps, entrypoints={"OnEndOfTurn": 10})
    pins = {20: dict(output, kind="list", pc=20, fn="ConvertCard")}
    return dict(profiles=defs, programs={SOURCE: entry}, bindings={SOURCE: pins}, definitions=list(defs.values()),
                targets={SOURCE: RESULT}, options=[], observers={RESULT: []}, failed={})


class ConversionDeclarations(unittest.TestCase):
    def test_ambiguous_or_runtime_pointer_is_rejected(self):
        pg = synthetic()["programs"][SOURCE]
        self.assertEqual(declarations.destination(pg), RESULT)
        for arg in (dict(var="unknown", scope="local"), dict(var="name", ctx={"var": "unverified"})):
            changed = deepcopy(pg)
            changed["steps"][1]["args"][2] = arg
            with self.assertRaises(ValueError):
                declarations.destination(changed)
        changed = deepcopy(pg)
        changed["steps"][1]["args"][3] = {"int": 12}
        with self.assertRaises(ValueError):
            declarations.destination(changed)

    @unittest.skipUnless(inventory.STEAM.exists(), "requires the inspected local client")
    def test_no_fixed_scalar_inferred_from_unwritten_output(self):
        result = cx.inspect_signatures()["helpers"]
        self.assertEqual(result["ConvertCard"]["output_slot"], 5)
        self.assertEqual(result["ConvertCard"]["write_pcs"], [1330])
        self.assertEqual(result["ConvertCard"]["method"], 5)
        self.assertEqual(result["AddCustomGameplayTag"]["output_type"], "num")
        self.assertFalse(result["AddCustomGameplayTag"]["write_pcs"])
        self.assertIsNone(result["AddCustomGameplayTag"]["fixed_value"])


@unittest.skipUnless(KERNEL, "requires independent KLink")
class AnonymousNativeConversion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prepared = synthetic()
        cls.scenes = fixtures.plan(cls.prepared)
        cases = [arm for case in cls.scenes for arm in (case, dict(case, enabled=False), dict(case, muted=True))]
        cls.runs, _ = _driver.invoke(alignment.HOME, 123, cls.prepared["definitions"], cases, cls.prepared["programs"])

    def sample(self, i=0, mutate=None, adjust=None):
        raw = [[deepcopy(r["cases"][i*3+j]) for r in self.runs] for j in range(3)]
        if mutate:
            for group in raw[::2]:
                for row in group:
                    mutate(row)
        if adjust:
            adjust(*raw)
        return evidence.assess(self.scenes[i], *raw, [], self.prepared, 123)

    def test_immediate_conversion_methods_and_both_turns(self):
        group = {"samples": [self.sample(i) for i in range(len(self.scenes))]}
        cx._pair(group)
        self.assertEqual(group["accepted_count"], 4, group["samples"][0]["issues"])
        for sample in group["samples"]:
            self.assertEqual(sample["settlement"]["selected"], [31])
            self.assertEqual(sample["settlement"]["receipts"][0]["attack"], 3)
            self.assertEqual(sample["settlement"]["receipts"][0]["entered_play_on_turn"], 7)
            self.assertEqual(sample["grade"], "yellow")
            self.assertFalse(sample["effect_verified"] or sample["eligible"] or sample["output_verified"])

    def test_readback_is_bound_to_current_slot_and_actual_instance(self):
        mutations = [
            lambda r: r["outputs"][0].update(value=[751]),
            lambda r: r["outputs"][0].update(slot="foreign"),
            lambda r: r["dispatch"][0]["values"].__setitem__(3, 31),
            lambda r: r["dispatch"][0].update(result=[31]),
            lambda r: r["dispatch"][0].update(input_ids=False),
            lambda r: r["dispatch"][0].update(source=32),
            lambda r: r["dispatch"][0]["values"].__setitem__(0, [31, 31]),
        ]
        for change in mutations:
            self.assertFalse(self.sample(mutate=change)["checked"])

    def test_extra_mutations_or_wrong_zone_and_method_are_rejected(self):
        for change in (
            lambda r: r["created"][0]["template"].update(cost=8),
            lambda r: r["created"][0]["unit"].update(owner=2),
            lambda r: r["after"]["units"][-1].update(slot=2),
            lambda r: r["after"]["units"][-1].update(attack=4),
            lambda r: r["dispatch"][0]["after"]["units"][-1].update(zone=3),
            lambda r: r["dispatch"][0]["after"].update(credits=7),
            lambda r: r["after"]["units"][0].update(defense=99),
            lambda r: next(x for x in r["trace"] if x["kind"] == "enter_play").update(method=6),
            lambda r: r.update(waiting=True),
            lambda r: r["state_issues"].update(unknown=1),
            lambda r: r["diagnostics"].append("extra"),
            lambda r: r["calls"].append("GetAllActiveStaticCards()"),
        ):
            self.assertFalse(self.sample(mutate=change)["checked"])

    def test_no_acceptance_without_replay_controls_and_opposite_side(self):
        for adjust in (
            lambda a, i, m: a[1].update(error="fault"),
            lambda a, i, m: m[1].update(acted=False),
            lambda a, i, m: [x.update(waiting=True) for x in i],
            lambda a, i, m: [x["dispatch"][0].update(result=[743]) for x in i],
            lambda a, i, m: [x["after"].update(credits=8) for x in m],
        ):
            self.assertFalse(self.sample(adjust=adjust)["checked"])
        single = {"samples": [self.sample()]}
        cx._pair(single)
        self.assertFalse(single["accepted"])


@unittest.skipUnless(KERNEL and REPORT.is_file() and inventory.STEAM.exists(), "requires local archived report and client")
class CurrentConversionRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        snapshot = json.loads(REPORT.read_bytes())
        if inventory._build(inventory.STEAM) != snapshot["build"]:
            raise unittest.SkipTest("client changed since snapshot")
        cls.rows = {r["id"]: r for r in snapshot["cards"]}
        names = sorted(n for n, r in cls.rows.items() if r.get("compiled") and not r.get("executable")
                       and r.get("official_id") and "ConvertCard" in r["dependencies"])
        db = cx.pool.build_pool(snapshot["cards"], snapshot["catalog"], home=alignment.HOME)
        cls.prepared = declarations.prepare(names, cls.rows, db, inventory.STEAM, alignment.HOME, snapshot["helpers"])
        cls.cases = fixtures.plan(cls.prepared)
        arms = [arm for case in cls.cases for arm in (case, dict(case, enabled=False), dict(case, muted=True))]
        cls.runs, _ = _driver.invoke(alignment.HOME, 27198077, cls.prepared["definitions"], arms,
                                     cls.prepared["programs"], cls.prepared["options"])
        tags = [c for c in cls.cases if c["mode"] == "deck"]
        cls.tags, _ = _driver.invoke(alignment.HOME, 27198077, cls.prepared["definitions"], tags,
                                     cls.prepared["programs"], cls.prepared["options"], modes=cx.TAG_MODES)
        cls.tag_ids = {digest(s): i for i, s in enumerate(tags)}

    def sample(self, scene, mutate=None, perturb=None):
        i = self.cases.index(scene)
        groups = [[deepcopy(r["cases"][3*i+j]) for r in self.runs] for j in range(3)]
        tags = [deepcopy(r["cases"][self.tag_ids[digest(scene)]]) for r in self.tags] if scene["mode"] == "deck" else []
        if mutate:
            for group in groups[::2]:
                for row in group:
                    mutate(row)
        if perturb:
            perturb(tags)
        return evidence.assess(scene, *groups, tags, self.prepared, 27198077)

    def test_archived_unresolved_callers_and_negative_controls(self):
        groups = {}
        for scene in self.cases:
            sample = self.sample(scene)
            self.assertEqual(sample["issues"], [], scene)
            groups.setdefault(scene["name"], {"samples": []})["samples"].append(sample)
        for group in groups.values():
            cx._pair(group)
        counts = cx.summary({"groups": groups})
        self.assertEqual((counts["tested"], counts["effect_cards"], counts["negative"]), (14, 14, 32))
        self.assertEqual((counts["accepted"], counts["templates"], counts["converted"]), (72, 12, 112))

    def test_selection_randomness_legal_targets_and_post_actions(self):
        for mode, change in (
            ("choose", lambda r: r["choices"][0].update(picked=99)),
            ("combat", lambda r: r["related"][-1]["values"][0].reverse()),
            ("deck", lambda r: r["dispatch"][0]["before"].update(cursor=0)),
            ("target", lambda r: r["legal"].append(100)),
            ("return", lambda r: r["moved"].clear()),
            ("observe", lambda r: r["after"]["units"][-1].update(abilities={})),
        ):
            scene = next(c for c in self.cases if c["mode"] == mode and self.sample(c)["checked"])
            self.assertFalse(self.sample(scene, mutate=change)["checked"], scene)

    def test_missing_tag_or_intervention_must_not_pass(self):
        scene = next(c for c in self.cases if c["mode"] == "deck")
        self.assertTrue(self.sample(scene)["checked"])
        for change in (lambda x: x[1]["forced"][0].update(value=True),
                       lambda x: x[1]["after"]["units"][-1].update(tags=[]),
                       lambda x: x[0]["diagnostics"].append("unresolved"),
                       lambda x: x[1]["outputs"][-1].update(result=1, value=0)):
            self.assertFalse(self.sample(scene, perturb=change)["checked"])
