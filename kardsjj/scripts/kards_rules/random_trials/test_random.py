"""Run from project root using python -B -m unittest scripts.kards_rules.random_trials.test_random."""
from copy import deepcopy
import unittest

from ..kernel_bridge import INERT
from ..experimental import probe_experimental
from . import audit_random, probe_random
from .audit import roll


def _programs():
    def call(pos, fn, args, out=None):
        return dict(i=pos, op="call", fn=fn, args=args,
                    outs=[] if out is None else [dict(param=out, slot=args[out]["var"])])

    def program(*steps):
        return dict(definition=dict(type="order", kredits=4, faction="USA", usedTriggers=["OnPlayedFromHand"]),
                    entrypoints={"OnPlayedFromHand": 10}, steps=[*steps, dict(op="return", i=50)])

    def select(skip):
        cards = dict(var="pool", scope="local", element_type="Object")
        return program(call(10, "GetCardsInHandBySide", [one, cards], 1),
                       call(20, "GetRandomCard", [cards, {"bool": skip}, dict(var="picked", scope="local")], 2),
                       draw)

    one = {"int": 1}
    draw = call(30, "DrawCardFromDeck", [one, one])
    return dict(
        roll=program(call(10, "RandomIntFromRangeWithStream",
                          [{"int": 0}, {"int": 8}, dict(var="number", scope="local")], 2), draw),
        hand=select(False), skip=select(True),
        shuffle=program(call(10, "ShuffleDeckBySide", [one, {"bool": False}, {"int": 31},
                                                       dict(var="ok", scope="local")], 3), draw),
        draw=program(call(10, "DrawCardFromDeck", [one, {"int": 2}])))


def _event(row, kind):
    return next(e for e in row["randomTrace"] if e["kind"] == kind)


class RandomTrials(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.programs = _programs()
        special = "card_unit_royal_scots"  # Static customName1 = AlwaysSelectedAsRandom.
        cls.groups = {g["name"]: g["samples"] for g in probe_random(
            list(cls.programs), cls.programs, seeds=(1, 0, 0xFFFFFFFF, 1),
            hand=[INERT[1], special, INERT[1]], static_dependencies=[special])}

    def test_observer_is_passive_and_reproducible(self):
        for samples in self.groups.values():
            self.assertEqual(samples[0], samples[-1])
            for row in samples:
                self.assertFalse(row["eligible"])
                self.assertEqual(64, len(row["registry"]["cardsSha256"]))
                self.assertTrue(row["randomAudit"]["traceConsistent"])
        names = list(self.programs)
        base = probe_experimental(names, self.programs, mode="baseline")
        for original, result in zip(base, probe_random(names, self.programs, seeds=[1]), strict=True):
            for key in ("status", "before", "after", "calls", "outputs", "warnings", "unimplemented"):
                self.assertEqual(original.get(key), result["samples"][0].get(key), (result["name"], key))

    def test_priority_filter_and_skip(self):
        for key, count in (("hand", 1), ("skip", 3)):
            row = self.groups[key][0]
            audit = row["randomAudit"]
            self.assertTrue(audit["fullZonePools"])
            match, = audit["pools"]
            self.assertEqual((3, count, ["Left.hand"]),
                             (match["inputCount"], match["effectiveCount"], match["matchingZones"]))
        self.assertEqual(16, self.groups["hand"][0]["randomAudit"]["pools"][0]["chosenId"])
        self.assertEqual((1, 3, 0), roll(1, 3, 1))
        self.assertEqual((1, -(2**31), 0), roll(1, -(2**31), 2**31 - 1))

    def test_draw_burn_and_warning_are_separate_from_rng(self):
        row, = probe_random(["draw"], self.programs, seeds=[1], hand=[INERT[1]] * 8)[0]["samples"]
        self.assertEqual(["HandLeft", "Discard"], [e["location"] for e in row["randomTrace"]])
        self.assertTrue(row["randomAudit"]["drawVerified"])
        self.assertFalse(row["randomAudit"]["streamVerified"])
        shuffle = self.groups["shuffle"][0]
        self.assertEqual("vm_warning", shuffle["status"])
        self.assertFalse(shuffle["ok"])
        self.assertEqual(1, shuffle["randomAudit"]["shuffles"])

    def test_tampering_fails_closed(self):
        for case, kind, field, replacement, issue in (
            ("hand", "range", "value", -123, "range_mismatch"),
            ("hand", "range", "cursorBefore", -1, "stream_gap"),
            ("hand", "range", "seedAfter", -1, "range_mismatch"),
            ("hand", "padded", "emptyConsume", 0, "padding_mismatch"),
            ("hand", "pool", "skipPriority", True, "pool_or_index_mismatch"),
            ("hand", "pool", "index", -1, "pool_or_index_mismatch"),
            ("hand", "pool", "effective", [], "pool_or_index_mismatch"),
            ("shuffle", "shuffle", "after", [], "shuffle_mismatch"),
            ("draw", "draw", "location", "HandRight", "draw_mismatch"),
            ("draw", "draw", "deckAfter", [], "draw_mismatch"),
            ("draw", "draw", "handCount", 9, "draw_mismatch"),
            ("draw", "draw", "kind", "unknown", "unknown_trace_event"),
        ):
            with self.subTest(case=case, kind=kind, field=field):
                row = deepcopy(self.groups[case][0])
                _event(row, kind)[field] = replacement
                audit = audit_random(row)
                self.assertIn(issue, audit["issues"])
                for key in ("streamVerified", "fullZonePools", "traceConsistent", "drawVerified"):
                    self.assertFalse(audit[key], key)

    def test_local_zone_evidence_does_not_extend_to_unknown_pools(self):
        original = self.groups["hand"][0]
        row = deepcopy(original)
        _event(row, "pool")["zones"]["Left.hand"].reverse()
        self.assertFalse(audit_random(row)["fullZonePools"])
        for update in (dict(calls=["GetAllActiveStaticCards(x)"]), dict(calls=["selectTargetFromDeck(x)"]),
                       dict(missingDependencies=["missing"]), dict(truncated=True), dict(randomTruncated=True)):
            self.assertFalse(audit_random({**original, **update})["fullZonePools"])
        self.assertIn("missing_trace", audit_random(dict(original, randomTrace=[]))["issues"])
        self.assertFalse(audit_random({})["traceConsistent"])

    def test_reject_invalid_fixtures_and_missing_ir(self):
        for args in (dict(seeds=[]), dict(seeds=[True]), dict(seeds=[-1]), dict(seeds=[2**32]),
                     dict(hand=[INERT[1]] * 9), dict(deck=[INERT[1]] * 11),
                     dict(hand=["unknown"]), dict(static_dependencies=["unknown"]),
                     dict(static_dependencies=["hand"])):
            with self.subTest(args=args), self.assertRaises(ValueError):
                probe_random(["hand"], self.programs, **args)
        rows = probe_random(["unknown"], self.programs, seeds=[0, 1])[0]["samples"]
        self.assertEqual(["unbound_input"] * 2, [r["status"] for r in rows])
        self.assertFalse(any(r["randomAudit"]["traceConsistent"] for r in rows))
