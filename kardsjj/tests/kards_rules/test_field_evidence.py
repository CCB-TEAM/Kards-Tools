"""Bounded local function maps and explicit receiver isolation."""
from collections import Counter
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import asset_registry, bytecode, field_evidence, helper_evidence, inventory


def synthetic(entries=((51, 0, 3), (61, 0, 4)), children=(4, 3)):
    body = (bytes(10) + struct.pack("<i4I", -8, 2, *children, 0)
            + struct.pack("<3I", 0, 0, 2)
            + b"".join(struct.pack("<iii", *entry) for entry in entries)
            + struct.pack("<15i", 262144, -4, 13, 0, 0, 0, 0, 21, 0, 1, 2, 1, 2, 0, 14)
            + inventory.MARKER + bytes(80) + inventory.TAG)
    return body, {i: SimpleNamespace(index=i, offset=len(body) - 20 + i) for i in (3, 4)}


class LocalFunctionMap(unittest.TestCase):
    def test_two_independent_tables_may_have_different_order(self):
        mapping = field_evidence.function_map(*synthetic())
        self.assertEqual(mapping, {(51, 0): 3, (61, 0): 4})
        for op in (0x45, 0x1B):
            self.assertEqual(field_evidence.local_target(mapping, ("call", op, 61, [])), 4)
        self.assertEqual(field_evidence.local_target(mapping, ("call", 0x46, 3, [])), 3)
        self.assertIsNone(field_evidence.local_target(mapping, ("call", 0x46, -3, [])))

    def test_no_fallback_on_malformed_headers_or_duplicate_ids(self):
        for body, functions in (synthetic(entries=((51, 0, 3), (51, 0, 4))),
                                synthetic(entries=((51, 0, 3), (61, 0, 3))),
                                synthetic(entries=((51, 0, 3), (-1, 0, 4))),
                                synthetic(children=(3, 3))):
            with self.assertRaises(ValueError):
                field_evidence.function_map(body, functions)
        body, functions = synthetic()
        for corrupt in (body[:-1], body.replace(inventory.MARKER, inventory.MARKER * 2),
                        body.replace(inventory.MARKER, b"x" + inventory.MARKER)):
            with self.assertRaises(ValueError):
                field_evidence.function_map(corrupt, functions)

    def test_external_receiver_or_numbered_alias_cannot_bind_by_coincidence(self):
        mapping = field_evidence.function_map(*synthetic(entries=((51, 0, 3), (51, 2, 4))))
        call = ("call", 0x45, 51, [])
        self.assertEqual(field_evidence.local_target(mapping, call, ("self",)), 3)
        self.assertIsNone(field_evidence.local_target(mapping, call, ("member", 1)))
        self.assertIsNone(field_evidence.local_target(mapping, ("call", 0x68, 51, [])))
        self.assertIsNone(field_evidence.local_target({(51, 2): 4}, call))
        other = ("call", 0x45, 51, [])
        routine = SimpleNamespace(index=3, steps={12: ("set", ("var", (5, 0)), ("on", ("member", 4), call)),
                                                  66: ("unless", 90, other)})
        self.assertEqual([r[-1] for r in field_evidence.call_sites({3: routine}, mapping)], [None, 3])


@unittest.skipUnless(inventory.STEAM.is_file(), "local Steam installation required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if inventory._build(inventory.STEAM) != helper_evidence.BUILD:
            raise unittest.SkipTest("fixture applies only to the reviewed build")

    def test_shared_take_and_release_dispatch_to_the_same_declaration(self):
        body = helper_evidence._read(inventory.STEAM)
        code = bytecode.decode(body)
        mapping = field_evidence.function_map(body, code)
        self.assertEqual(len(mapping), 300)
        edges = list(field_evidence.call_sites(code, mapping))
        self.assertEqual(sum(op[1] == 0x45 and recv is None and to is not None
                             for _, _, op, recv, to in edges), 969)
        self.assertEqual({(owner, pc, to) for owner, pc, _, _, to in edges
                          if owner in (237, 291) and pc == 41}, {(291, 41, 42), (237, 41, 42)})
        collisions = [to for _, _, op, recv, to in edges if recv and recv != ("self",)
                      and op[1] in (0x45, 0x1B) and (op[2], 0) in mapping]
        self.assertEqual(collisions, [None] * 16)

    def test_all_activated_exports_with_local_programs_have_independent_maps(self):
        stats = Counter()
        for row in asset_registry.augment(inventory.scan())["cards"]:
            if row["status"] != "matched":
                continue
            reader = asset_registry if row.get("record_source") == "registry" else inventory
            body = reader.read_record(row)
            routines = bytecode.decode(body)
            if not routines:
                continue
            mapping = field_evidence.function_map(body, routines)
            self.assertEqual(set(mapping.values()), set(routines))
            stats.update(cards=1, functions=len(mapping))
            if row["id"] == "card_event_code_talkers":
                roles = {}
                for owner, pc, call, _, target in field_evidence.call_sites(routines, mapping):
                    if owner == 6 and target in (9, 10):
                        self.assertEqual(call[3][0][0], "var")
                        slot = routines[owner].inputs.index(call[3][0][1])
                        roles[slot] = bytecode.strings(routines[target]) & {"friendly_unit", "enemy_unit"}
                self.assertEqual(roles, {0: {"friendly_unit"}, 1: {"enemy_unit"}})
                stats["dual"] += 1
        self.assertEqual(stats, dict(cards=1801, functions=5958, dual=1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
