"""Exact entry/PC matching and anonymous receiver controls, without gameplay."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import receiver_evidence as receiver
from kards_rules.receiver_evidence import audit, sites
from kards_rules.storage import digest


OTHER = "OnOtherCardDestroyed"
SPECIAL = "card_event_special_attack"
KOKURA = "card_unit_kokuras_sword"
ENGAGE = "card_event_engage_range"
YAMATO = "card_event_yamato"
OPP = sites.OPPOSITE


def _position(name, entry, address, pc):
    return dict(id=name, entry=entry, entry_pc=address, method=OPP, pc=pc, program_sha256=digest(name))


REPORT = dict(isolate={
    SPECIAL: [_position(SPECIAL, OTHER, 665, 738)],
    KOKURA: [_position(KOKURA, OTHER, 1451, 1451)],
    YAMATO: [_position(YAMATO, OTHER, 1268, 1341)],
    ENGAGE: [_position(ENGAGE, "CanPlayFromHand", 0, 69)],
})


def _receipt(name, event, start, steps, hit=None):
    out = dict(name=name, entry=start, event=event, entryReached=True, steps=steps, truncated=False,
               calls=[], guardCalls=[], outputs=[])
    if hit is not None:
        out["calls"].append(f"{OPP}({name}#31)")
        out["outputs"].append(dict(index=hit, fn=OPP))
    return out


class PathTests(unittest.TestCase):
    def test_special_attack_after_play_is_hit_but_unprepared_trigger_and_play_are_not(self):
        # Preserve the addresses and distinct entry receipts, not any card program.
        play = _receipt(SPECIAL, None, 546, [-1000000, -999999, 546, 591, 637, 660, 1012])
        plain = _receipt(SPECIAL, OTHER, 665, [-1000000, -999999, 665, 728, 1012])
        prepared = _receipt(SPECIAL, OTHER, 665, [-1000000, -999999, 665, 728, 738, 779, 842, 935, 1011, 1012], 738)
        prepared.update(setupEntry="OnPlayedFromHand", setupSteps=play["steps"])
        row = dict(id=SPECIAL, program_sha256=digest(SPECIAL), trial=play,
                   triggers={OTHER: plain}, histories={OTHER + "/after_play": prepared})
        self.assertEqual(receiver.path_status(REPORT, row, row["trial"]), "outside")
        self.assertEqual(receiver.path_status(REPORT, row, row["triggers"][OTHER]), "skipped")
        self.assertEqual(receiver.path_status(REPORT, row, row["histories"][OTHER + "/after_play"]), "hit")
        self.assertTrue(receiver.touches(REPORT, row, prepared))
        self.assertFalse(receiver.touches(REPORT, row, plain))
        self.assertEqual(receiver.sites_for(REPORT, SPECIAL, "OnPlayedFromHand"), [])
        self.assertEqual(len(receiver.sites_for(REPORT, SPECIAL, 665)), 1)

    def test_no_name_only_match_and_partial_history_remains_unknown(self):
        normal = _receipt(KOKURA, "OnDestroyed", 15, [15, 34, 62, 2052], 15)
        other = _receipt(KOKURA, OTHER, 1451, [1451, 1492, 1520, 2052], 1451)
        self.assertEqual(receiver.path_status(REPORT, KOKURA, normal), "outside")
        self.assertEqual(receiver.path_status(REPORT, KOKURA, other), "hit")
        self.assertEqual(receiver.path_status(REPORT, YAMATO, dict(event=OTHER, entry=1268)), "unknown")
        for lost in (dict(steps=None), dict(name=SPECIAL), dict(entry=15), dict(calls=[], outputs=[])):
            self.assertEqual(receiver.path_status(REPORT, KOKURA, dict(other, **lost)), "unknown")
        self.assertEqual(receiver.path_status(REPORT, dict(id=KOKURA, program_sha256="new"), other), "unknown")
        self.assertFalse(receiver.touches(REPORT, KOKURA, dict(other, steps=[], truncated=True)))

    def test_guard_requires_both_location_and_actual_call(self):
        trial = _receipt(ENGAGE, None, 117, [], 69)
        trial.update(entryReached=False, guardCalls=trial["calls"], calls=[])
        self.assertTrue(receiver.touches(REPORT, ENGAGE, trial))
        self.assertFalse(receiver.touches(REPORT, ENGAGE, dict(trial, guardCalls=[])))
        self.assertFalse(receiver.touches(REPORT, ENGAGE, dict(trial, outputs=[dict(index=70, fn=OPP)])))
        self.assertFalse(receiver.touches(REPORT, ENGAGE, dict(trial, outputs=[dict(index=69, fn="IsUnit")])))


def _slot(label, scope="local"):
    return dict(scope=scope, var=label)


def _call(name, args, output, receiver=None, pc=7):
    row = dict(i=pc, bo=pc, fn=name, op="call", args=args,
               outs=[dict(param=i, slot=args[i]["var"]) for i in output])
    if receiver is not None:
        row["recv"] = receiver
    return row


def _examples():
    var = _slot("target")
    side = _slot("queriedSide")
    getter = _slot("cardFunction", "instance")
    opposite = _call(OPP, [side], [0], var)
    location = _call(sites.LOCATION, [_slot("hq"), _slot("hqId"), side], [0, 1], getter, 57)
    count = _call(sites.LOOKUP, [_slot("idValue"), _slot("instance")], [1], getter)
    is_unit = _call("IsUnit", [_slot("isUnit")], [0], var)
    rows = [([opposite, location], "local", None), ([count], "library", "local_id"),
            ([is_unit], "local", None), ([_call(OPP, [side], [0])], "implicit", None)]
    result = {}
    for block, role, argument in rows:
        key = digest(block)
        site = dict(shape=key, receiver=role, method=block[0]["fn"], argument=argument, origin="local")
        if len(block) == 2:
            site.update(consumer=sites.LOCATION)
        result[key] = site, block
    return result


class EvidenceTests(unittest.TestCase):
    def test_unknown_slot_or_changed_receiver_is_rejected(self):
        unit = _call("IsUnit", [_slot("isUnit")], [0], _slot("target"))
        changed = dict(unit, recv=_slot("another"))
        with self.assertRaisesRegex(ValueError, "symbol_form_changed"):
            sites._bind(changed, unit, None, None, None, None, None, None)
        with self.assertRaisesRegex(ValueError, "unknown_receiver_origin"):
            sites._consumer([unit, dict(i=17)], unit, "unresolved")
        with self.assertRaisesRegex(ValueError, "ambiguous_id"):
            site, block = list(_examples().values())[1]
            audit.controls(dict(site, argument="unknown"), block)

    def test_conflict_observation_and_stale_outputs_cannot_be_replaced_with_defaults(self):
        site, block = list(_examples().values())[1]
        _, expected, warning, _ = audit.controls(site, block)[2]
        self.assertEqual(warning, "missing_id_retained_output")
        self.assertEqual(expected["result"]["instance"], {"id": 61})
        valid = dict(expected, seed=3, consumed_count=0, unchanged=True, actions=0, stop_further_actions=False,
                     programs_executed=1, steps_executed=len(expected["pcs"]), faults=0, unsupported=0)
        audit.compare(valid, valid, expected, 3)
        for mutation in (dict(pcs=[]), dict(used=[31]), dict(result={"instance": None}), dict(faults=1),
                         dict(stores=[{"slot": "instance", "value": None}]), dict(unchanged=False)):
            fake = dict(valid, **mutation)
            with self.assertRaises(ValueError):
                audit.compare(fake, fake, expected, 3)
        changed = deepcopy(valid)
        changed["calls"][0]["recv"] = {"id": 51}
        with self.assertRaisesRegex(ValueError, "nondeterministic"):
            audit.compare(valid, changed, expected, 3)

    @unittest.skipUnless(shutil.which("dotnet") and (receiver.alignment.HOME / "KLink.Bot").is_dir(),
                         "offline kernel required")
    def test_real_receiver_pair_preserves_receiver_conflict_and_negative_controls(self):
        shapes = _examples()
        result, identity = audit.run(shapes, receiver.alignment.HOME, 12)
        self.assertEqual(len(identity), 64)
        explicit, lookup, unit, bare = [result[token] for token in shapes]
        self.assertEqual(explicit["status"], "receiver_conflict", explicit)
        self.assertEqual([x["observed_side"] for x in explicit["conflicts"]], [2, 1])
        self.assertEqual([x["receiver_result"][1] for x in explicit["conflicts"]], [1, 41])
        self.assertEqual(lookup["warnings"], {"missing_id_retained_output": 2})
        self.assertEqual(unit["warnings"], {"null_receiver_read_self": 2})
        self.assertEqual(bare["status"], "offline_pair")
        self.assertEqual(bare["warnings"], {})


if __name__ == "__main__":
    unittest.main()
