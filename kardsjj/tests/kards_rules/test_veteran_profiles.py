"""Current-form identity, VM output and scratch-engine checks. No account or game required."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import veteran_profiles as vp, veteran_trials as vt
from kards_rules.veteran_trials import _driver, evidence
from kards_rules.storage import digest


def _faces():
    faces, links, relation = {}, {}, []
    for i in range(44):
        name = "card_unit_example" + str(i)
        base = dict(id=name, official_id="base" + str(i), import_id="b" + str(i),
                    kind="infantry", cost=2, faction="Soviet", edition="Basic")
        vet = dict(base, id=name + "_vet", official_id=base["official_id"] + "_vet",
                   import_id="v" + str(i), edition="Special")
        links[name] = [vet["id"], "card_event_option"]
        faces[name], faces[vet["id"]] = base, vet
        relation.append(tuple(r[k] for r in (base, vet) for k in ("id", "official_id", "import_id")))
    return faces, links, digest(sorted(relation))


class VeteranReferences(unittest.TestCase):
    def test_current_tag_directions_are_independent(self):
        examples = [dict(real_name="card_unit_one", id="tag", import_id="id", attributes=["BecomesVeteran:variant"]),
                    dict(real_name="card_unit_one_vet", id="variant", import_id="alt", attributes=["VeteranOf:tag"])]
        self.assertEqual(vp._official_relation(examples), [
            ("card_unit_one", "tag", "id", "card_unit_one_vet", "variant", "alt")])
        for index, fix in [(0, dict(attributes=[])), (1, dict(attributes=["VeteranOf:unknown"])),
                           (1, dict(attributes=["VeteranOf:tag", "VeteranOf:tag"])),
                           (1, dict(import_id="id")), (1, dict(real_name="card_unit_one"))]:
            bad = deepcopy(examples)
            bad[index].update(fix)
            with self.assertRaises(ValueError, msg=fix):
                vp._official_relation(bad)

    def test_exact_two_endpoint_fingerprint_and_exclusive_links(self):
        faces, links, known = _faces()
        name = next(iter(links))
        with patch.object(vp, "RELATION", known):
            pairs, proof = vp._relations(faces, set(faces), links)
            self.assertEqual(len(pairs), 44)
            self.assertTrue(proof["matched"])
            for entry in ([], [name + "_vet_extra"], ["card_unit_example1_vet"],
                          [name + "_vet", name + "_vet"], ["card_unit_example1_vet", name + "_vet"]):
                altered = {**links, name: entry}
                pairs, proof = vp._relations(faces, set(faces), altered)
                self.assertNotIn(name, pairs)
                self.assertFalse(proof["matched"])
                self.assertIn(name, proof["conflicts"])
            for fix in (dict(import_id="x"), dict(official_id="stale"), dict(cost=3), dict(kind="fighter")):
                bad = deepcopy(faces)
                bad[name + "_vet"].update(fix)
                self.assertFalse(vp._relations(bad, set(bad), links)[1]["matched"], fix)

    def test_legacy_trigger_count_and_current_event_must_both_match(self):
        profile = _profile("card_unit_test")
        profile.update(compared_fields={"trigger_count": True}, trigger_count=1)
        reference = dict(pinned=True, live={profile["id"]: {"usedTriggers": [vp.OTHER]}})
        programs = {profile["id"]: {"entrypoints": {vp.OTHER: 6}}}
        def names():
            return vt._definitions({profile["id"]: profile}, programs, vp.alignment.HOME)[0]["observers"]
        with patch.object(vp.static, "load_reference", return_value=reference):
            self.assertEqual(names(), [vp.OTHER])
            profile["trigger_count"] = 2
            self.assertEqual(names(), [])
            profile["trigger_count"] = 1
            programs.clear()
            self.assertEqual(names(), [])

    def test_old_index_change_cannot_execute_programs(self):
        audit = dict(source=dict(source={}, routine=77))
        helpers = dict(source={}, helpers={vp.MAKE: {"routine": 77}})
        with patch.object(vp.alignment, "load_index", return_value=({}, "stale")), \
                patch.object(vp.analysis, "recompile") as called:
            with self.assertRaises(ValueError):
                vt._programs(audit, {}, {}, None, None, helpers)
            called.assert_not_called()


class VeteranTrace(unittest.TestCase):
    def test_callback_entry_requires_next_step_address_and_correct_object(self):
        trace = [dict(kind="event", name=vp.OTHER, source=32, target=31),
                 dict(kind="step", source=32, pc=53)]
        program = dict(entrypoints={vp.OTHER: 53})
        self.assertEqual(evidence._entry(trace, vp.OTHER, 32, 31, program), 0)
        for malformed in (trace * 2, trace[:1], [trace[0], dict(trace[1], pc=54)],
                          [dict(trace[0], target=32), trace[1]], [trace[0], dict(trace[1], source=31)]):
            with self.assertRaises(ValueError):
                evidence._entry(malformed, vp.OTHER, 32, 31, program)

    def test_mutated_query_output_and_wrong_receiver_never_count(self):
        trace = [dict(kind="step", source=32, fn=None, pc=17),
                 dict(kind="step", source=32, fn=vp.QUERY, pc=28),
                 dict(kind="result", source=32, fn=vp.QUERY, pc=28, receiver=31, value=True, slot=True),
                 dict(kind="step", source=32, fn=vp.MAKE, pc=53)]
        program = dict(steps=[{"fn": vp.QUERY, "i": 28}], entrypoints={"OnPlayedFromHand": 17})
        self.assertIs(evidence._query(trace, program, True, "order"), True)
        for fix in (dict(receiver=32), dict(source=31), dict(value=False), dict(slot=False), dict(slot=1)):
            altered = deepcopy(trace)
            altered[2].update(fix)
            with self.assertRaises(ValueError, msg=fix):
                evidence._query(altered, program, True, "order")
        with self.assertRaises(ValueError):
            evidence._query(trace[:-1], program, True, "order")
        trace[2].update(value=False, slot=False)
        self.assertIs(evidence._query(trace[:-1], program, False, "order"), False)
        with self.assertRaises(ValueError):
            evidence._query(trace, program, False, "order")

    def test_credit_return_requires_matching_step_and_friendly_literal(self):
        trace = [dict(kind="step", source=31, fn="GiveKreditsBySide", pc=57)]
        args = [{"var": "side", "scope": "instance"}, {"int": 3},
                {"var": "cardID", "scope": "instance"}, {"var": "discarded"}]
        program = {"steps": [dict(fn="GiveKreditsBySide", i=57, args=args)]}
        self.assertEqual(evidence._credit_gain(program, trace), 3)
        self.assertEqual(evidence._credit_gain(program, []), 0)
        for index, fix in ((0, {"var": "enemy"}), (1, {"int": True}), (2, {"var": "other"})):
            malformed = deepcopy(program)
            malformed["steps"][0]["args"][index] = fix
            with self.assertRaises(ValueError):
                evidence._credit_gain(malformed, trace)

    def test_different_response_identity_fails_even_with_matching_lengths(self):
        case = vt._scene("card_unit_test", "direct", 1)
        first = dict(restores={}, cases=[dict(scene=case)])
        with self.assertRaises(ValueError):
            vt._results({"static": [case]}, {"static": [first, dict(first, cases=[])]}, 1, {}, {}, {})
        with self.assertRaises(ValueError):
            vt._results({"static": [case]}, {"static": [first, dict(first, cases=[dict(scene={})])]}, 1, {}, {}, {})


def _profile(name, *, promoted=False):
    stats = dict(kind="infantry", faction="Soviet", cost=2, operation_cost=0 if promoted else 1,
                 attack=5 if promoted else 1, defense=6 if promoted else 2, rarity="Common",
                 card_set="Special" if promoted else "Basic", range=1)
    return dict(id=name, stats=stats, heavy_armor=1 if promoted else 0, effect_type=0, cipher=0,
                target_tax=0, keywords=["Guard"] if promoted else [], innate_abilities={},
                select_target=False, wait_for_hand_target=False, choice_targets=[], observers=[])


@unittest.skipUnless(shutil.which("dotnet") and (vp.alignment.HOME / "KLink.Bot").is_dir(),
                     "independent KLink required")
class VeteranKernel(unittest.TestCase):
    def test_real_isolated_upgrades_both_sides_controls_and_replay(self):
        name = "card_unit_fixture_synthetic"
        variant = name + "_vet"
        profiles = {name: _profile(name), variant: _profile(variant, promoted=True)}
        cases = [vt._scene(name, mode, owner, zone) for owner in (1, 2) for mode, zone in
                 [("direct", "hq"), ("direct", "front"), ("direct", "hand"), ("missing", "hq"), ("dead", "hq")]]
        cases.append(vt._scene(variant, "lookup", 1))
        suites = {"static": cases}
        runs, _ = _driver.invoke(vp.alignment.HOME, 3, list(profiles.values()), suites, {})
        results = vt._results(suites, runs, 3, profiles, {}, {})
        self.assertEqual(len(results), 11)
        self.assertTrue(all(t["reproduced"] for t in results), results)
        self.assertEqual(sum(t["upgraded"] for t in results), 4)
        self.assertEqual(sum(t["checked"] for t in results), 10)
        self.assertEqual(results[-1]["issues"], ["variant_self_lookup"])
        self.assertFalse(any(t["eligible"] or t["effect_verified"] for t in results))
        row = runs["static"][0]["cases"][0]
        for change in ("position", "stats", "marker", "duplicate", "lookup", "fallback", "fault", "new_card"):
            tampered = deepcopy(row)
            if change == "duplicate":
                tampered["trace"] *= 2
            elif change == "fallback":
                tampered["variant_fallbacks"] = 1
            elif change == "fault":
                tampered["faults"] = 1
            elif change == "new_card":
                tampered["created"] = [{"id": 99}]
            elif change == "lookup":
                tampered["before"]["lookup"] = name
            else:
                key = {"position": "slot", "stats": "attack", "marker": "flag"}[change]
                for unit in (tampered["after"]["target"], tampered["second"]["target"], tampered["trace"][0]["unit"]):
                    unit[key] = False if key == "flag" else 8
            result = evidence.assess(cases[0], tampered, tampered, 3, profiles, {}, {})
            self.assertFalse(result["reproduced"], (change, result))
            self.assertFalse(evidence.assess(cases[0], row, tampered, 3, profiles, {}, {})["repeatable"])


if __name__ == "__main__":
    unittest.main()
