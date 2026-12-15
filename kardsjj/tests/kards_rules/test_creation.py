from copy import deepcopy
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules.bytecode import _signature
from kards_rules.derived import verify_creation


class CreationEvidence(unittest.TestCase):
    methods = {"true": 6, "false": 3}

    def setUp(self):
        self.zone = "SpawnCardInDeckBySide"
        self.unit = "SpawnCardOnBattlefield"
        self.desc = dict(refs=["child"], abi=[dict(name=self.unit, value=True)])
        self.row = dict(before=dict(units=[], decks=[[], []], hands=[[31], []]),
                        created=[dict(id=47, name="child")], requestedSpawns=["child"],
                        dependencies=["child"], calls=[self.zone + "(source#31)"],
                        after=dict(units=[], decks=[[], [47]], hands=[[], []]),
                        evidence=[dict(fn=self.zone, side=2, key="child", ids=[47], count=1,
                                       zone="decks", spawner=31)])

    def check(self, row):
        return verify_creation(row, self.desc, self.methods)

    def test_actual_identity_seat_and_number_are_required(self):
        self.assertTrue(self.check(self.row))
        for patch in (dict(ids=[31]), dict(ids=[]), dict(side=1), dict(zone="hands"), dict(key="other"),
                      dict(count=2), dict(count=True), dict(spawner=0), dict(fn="Unknown")):
            row = deepcopy(self.row)
            row["evidence"][0].update(patch)
            self.assertFalse(self.check(row), patch)
        for patch in (dict(created=[]), dict(created=[dict(id=47, name="other")]), dict(calls=[]),
                      dict(requestedSpawns=[]), dict(requestedSpawns=["other"]), dict(dependencies=[])):
            self.assertFalse(self.check({**self.row, **patch}), patch)

    def test_reused_or_multiply_placed_id_rejected(self):
        for state in ("before", "after"):
            row = deepcopy(self.row)
            row[state]["hands"][1].append(47)
            self.assertFalse(self.check(row))
        self.row["created"] *= 2
        self.assertFalse(self.check(self.row))

    def test_board_requires_entry_method_and_same_name(self):
        self.row.update(after=dict(units=[dict(id=47, name="child", owner=2)]),
                        calls=[self.unit + "(source#31)"],
                        evidence=[dict(fn=self.unit, spawned=47, spawner=31, flag=True, method=6)])
        self.assertTrue(self.check(self.row))
        self.assertFalse(verify_creation(self.row, self.desc, {}))
        for patch in (dict(flag=False), dict(method=3), dict(spawned=31), dict(spawner=-1)):
            row = deepcopy(self.row)
            row["evidence"][0].update(patch)
            self.assertFalse(self.check(row))
        self.row["after"]["units"][0]["name"] = "other"
        self.assertFalse(self.check(self.row))

    def test_array_can_be_name_zero_only_with_matching_inner_declaration(self):
        def field(typ, name, width, flags):
            return struct.pack("<7IQ11x", typ, 0, name, 0, 1, 1, width, flags)
        header = struct.pack("<BiiII", 1, 0, -2, 0, 1)
        array = field(0, 9, 16, 0x180)
        good = header + array + field(2, 9, 4, 0)
        parent, inputs, outputs, types = _signature(good, 0, len(good))
        self.assertEqual((parent, inputs, outputs, types), (-2, (), ((9, 0),), {(9, 0): "list"}))
        for bad in (header + array, header + array + field(2, 8, 4, 0)):
            self.assertIsNone(_signature(bad, 0, len(bad))[0])

    def test_multispawn_validates_capacity_order_and_created_ids(self):
        fn = "SpawnMultipleCardsOnBattlefield"
        self.desc["abi"] = [dict(name=fn, value=True)]
        for occupied in range(4):
            units = [dict(id=i, owner=1, location=5, slot=i, name="old") for i in range(1, occupied+1)]
            ids = list(range(40, 44-occupied))
            names = ["child"] * (len(ids)+1)
            arrivals = [dict(id=i, owner=1, location=5, slot=j, name="child")
                        for j, i in enumerate(ids, occupied+1)]
            stamp = dict(fn=fn, multiSummary=True, side=1, offset=0, used=occupied+1, remaining=5,
                         frontline=False, makeVeteran=False, bound=True, names=names, ids=ids)
            events = [dict(fn=fn, spawned=i, flag=True, method=6, spawner=31) for i in ids]
            self.row.update(before=dict(units=units), after=dict(units=units+arrivals),
                            created=[dict(id=i, name="child") for i in ids], requestedSpawns=names,
                            calls=[fn+"(source#31)"], evidence=events+[stamp])
            self.assertTrue(self.check(self.row))
            for patch in (dict(used=0), dict(remaining=4), dict(ids=ids[:-1]), dict(bound=False),
                          dict(frontline=True), dict(makeVeteran=True), dict(side=2), dict(offset=1)):
                self.assertFalse(self.check(dict(self.row, evidence=events+[dict(stamp, **patch)])), patch)
            self.assertFalse(self.check(dict(self.row, evidence=events)))
