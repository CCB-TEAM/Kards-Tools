"""Static pool and read boundary tests. Synthetic programs; no account or live play."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import catalog, pool, pool_trials as trial
from kards_rules.pool_trials import filters
from kards_rules.storage import digest


def _loop():
    """A complete for-each with a unit-only filter and explicit result slots."""
    def var(name):
        return dict(var=name, scope="local")

    def call(fn, args, slot, receiver):
        return dict(op="call", fn=fn, args=args + [var(slot)], recv=receiver,
                    outs=[dict(param=len(args), slot=slot)])

    def write(key, src):
        return dict(op="set", dst=key, dst_scope="local", src=src)

    api = dict(var="cardFunction", scope="instance")
    items = var("items")
    pick = call("Array_Get", [items, var("idx")], "unit", filters.ARRAY)
    block = [
        dict(op="pushFlow", to=23),
        call("IsCardReserved", [dict(var="name", scope="instance")], "reserved", api),
        call(trial.ACTIVE, [{"bool": False}, var("reserved")], "items", api),
        write("i", {"int": 0}), write("idx", {"int": 0}),
        write("len", dict(call="Array_Length", args=[items], ctx=filters.ARRAY)),
        write("more", dict(math="Less_IntInt", args=[var("i"), var("len")])),
        dict(op="jumpIfNot", cond=var("more"), to=16), write("idx", var("i")),
        dict(op="pushFlow", to=20), pick, call("IsUnit", [], "test", var("unit")),
        dict(op="popFlowIfNot", cond=var("test")), deepcopy(pick),
        write("position", dict(call="Array_Add", args=[dict(var("options"), element_type="Object"),
                                                        var("unit")], ctx=filters.ARRAY)),
        dict(op="popFlow"), write("cards", dict(var("options"), element_type="Object")),
        write("markAsSeen", {"bool": False}), write("keepOrder", {"bool": True}),
        dict(op="jump", to=23),
        write("inc", dict(math="Add_IntInt", args=[var("i"), {"int": 1}])),
        write("i", var("inc")), dict(op="jump", to=5), dict(op="return"), dict(op="return")
    ]
    return [dict(s, i=i, bo=i) for i, s in enumerate(block)]


class PoolTrialTests(unittest.TestCase):
    def setUp(self):
        faces, self.cards = [], {}
        for name, edition, reserved in (("a", "Base", False), ("b", "CallToArms", False),
                                        ("c", "Base", True), ("c_vet", "Special", False),
                                        ("d", "OnlySpawnable", False)):
            key = "card_unit_" + name
            face = dict(id=key, official_id=name, import_id=name, edition=edition, reserved=reserved,
                        kind="infantry", cost=3, faction="Soviet", attack=2, defense=2, operation_cost=1)
            faces.append(face)
            group = "spawnable" if name == "d" else "reserved" if reserved else "active"
            self.cards[key] = dict(face, category=group, is_unit=True, ordinary=edition in ("Base", "CallToArms"),
                                   card_set=pool.EDITION_NAMES.get(edition, edition), rarity="Common")
        roster = digest(sorted(tuple(f[k] for k in (*pool.IDENTITY, "reserved")) for f in faces))
        counts = dict(active=3, reserved=1, spawnable=1)
        self.p = dict(build="123", complete=True, issues=[], categories=dict(counts), definitions=self.cards,
                      unknown={}, catalog_sha256=digest(faces))
        self.enterContext(patch.dict(pool.POOL_ID, {"123": roster}))
        self.enterContext(patch.dict(pool.COUNTS, {"123": counts}))
        self.enterContext(patch.object(catalog, "load_snapshot", return_value={
            "cards": faces, "available": True, "sha256": digest(faces)}))
        self.name, self.other = list(self.cards)[:2]
        self.loop = _loop()
        self.read = dict(index=2, slot="items", written=True, special=False, reserve=False,
                         ids=[self.name, self.other])
        self.choice = dict(ids=[self.name, self.other], mark=False, keep=True)
        self.observation = dict(id=self.name, function=trial.CHOOSE, local=True, reads=[self.read],
                                flags=[dict(name=self.name, slot="reserved", index=1, written=True, value=False)],
                                raw_choice=deepcopy(self.choice), choice=self.choice, steps=40, faults=0,
                                error=None, unsupported={}, missing={}, diagnostics={})

    def test_reject_mixed_build_identity_ambiguous_and_fixture_data_before_dotnet(self):
        with patch.object(trial._driver, "invoke") as invoke:
            for bad in (dict(build="2"), dict(complete=False), dict(catalog_sha256="bad"),
                        dict(unknown={self.name: {"card_set": "unknown"}}),
                        dict(definitions=dict(self.cards, card_location_berlin={})),
                        dict(definitions={**self.cards, self.name: dict(self.cards[self.name], reserved=True)})):
                report = trial.run({**self.p, **bad})
                self.assertFalse(report["matrix_matched"])
                self.assertTrue(report["issues"])
            invoke.assert_not_called()
        self.p["unknown"][self.name] = {"rarity": "no_comparison"}
        self.assertNotIn("rarity", trial._checked(self.p)[0])

    def test_separate_special_spawn_reserved_and_suffix_no_fallback(self):
        scopes = trial._scopes(self.p)
        self.assertEqual([len(v) for v in scopes.values()], [2, 3, 4, 5])
        self.assertIn("card_unit_c_vet", scopes[True, False])
        self.assertNotIn("card_unit_c", scopes[True, False])
        groups = [dict(special=s, reserve=r, ids=ids, repeat=True) for (s, r), ids in scopes.items()]
        self.assertTrue(all(g["matched"] for g in trial._compare(groups, scopes)))
        groups[0]["ids"] = list(reversed(groups[0]["ids"]))
        groups[1]["ids"] = [self.name] * 3
        groups[2]["repeat"] = False
        self.assertEqual([g["matched"] for g in trial._compare(groups, scopes)], [False, False, False, True])

    def test_read_requires_self_name_boolean_identity_slot_and_clean_vm(self):
        def valid(row):
            return trial._interpret(self.p, trial._scopes(self.p), row, self.loop, True)["read_matched"]

        self.assertTrue(valid(self.observation))
        for field, value in (("slot", "other"), ("reserve", True), ("special", 0),
                             ("ids", [self.other, self.name]), ("written", False), ("index", 5)):
            self.assertFalse(valid(dict(self.observation, reads=[dict(self.read, **{field: value})])))
        self.assertFalse(valid(dict(self.observation, faults=1)))
        self.assertFalse(valid(dict(self.observation, diagnostics={"missing": 1})))
        self.assertFalse(valid(dict(self.observation, flags=[])))
        self.loop[2]["args"][0] = {"bool": 0}
        self.assertFalse(valid(self.observation))
        self.loop[2]["args"][0] = {"bool": False}
        self.loop[1]["args"][0]["ctx"] = {"var": "TargetCard", "scope": "local"}
        self.assertFalse(valid(self.observation))

    def test_full_predicate_order_flags_and_unknowns(self):
        def evaluate():
            return filters.compare(self.p, self.loop, self.read, self.choice)
        self.assertTrue(evaluate()["matched"])
        self.choice["ids"].reverse()
        self.assertFalse(evaluate()["matched"])
        self.choice["ids"].reverse()
        self.choice["keep"] = False
        self.assertFalse(evaluate()["matched"])
        self.choice["keep"] = True
        self.loop[11] = dict(i=11, op="set", dst="test", dst_scope="local",
                             src=dict(math="EqualEqual_ByteByte", args=[
                                 dict(var="rarity", scope="instance", ctx=dict(var="unit", scope="local")),
                                 {"int": 1}]))
        self.assertTrue(evaluate()["matched"])
        self.p["unknown"][self.name] = {"rarity": "no_comparison"}
        self.assertEqual(evaluate()["reason"], "unknown_fields")
        self.loop[22]["to"] = 8
        self.assertEqual(evaluate()["reason"], "unsupported_predicate")

    def test_explicit_named_appends_remain_outside_ordinary_filter(self):
        self.loop[7]["to"] = 101
        self.loop[16:16] = [
            dict(i=101, op="set", dst="extra", dst_scope="local",
                 src=dict(math="GetStaticCard", args=[{"name": "card_unit_d"}])),
            dict(i=102, op="set", dst="added", dst_scope="local",
                 src=dict(call="Array_Add", ctx=filters.ARRAY,
                          args=[self.loop[16]["src"], dict(var="extra", scope="local")]))]
        self.assertFalse(filters.compare(self.p, self.loop, self.read, self.choice)["matched"])
        self.choice["ids"].append("card_unit_d")
        result = filters.compare(self.p, self.loop, self.read, self.choice)
        self.assertTrue(result["matched"])
        self.assertEqual(result["fixed"], ["card_unit_d"])
        self.loop[16]["src"]["args"][0]["name"] = "card_unit_diy"
        self.assertEqual(filters.compare(self.p, self.loop, self.read, self.choice)["reason"],
                         "missing_static_append")

    def test_reached_read_does_not_certify_unsupported_choice_or_other_card(self):
        row = trial._interpret(self.p, trial._scopes(self.p), self.observation, self.loop, True)
        self.assertTrue(row["read_matched"] and row["choice_matched"])
        for bad in (dict(raw_choice=None), dict(choice=dict(self.choice, keep=False))):
            row = trial._interpret(self.p, trial._scopes(self.p), dict(self.observation, **bad), self.loop, True)
            self.assertTrue(row["read_matched"])
            self.assertFalse(row["choice_matched"])
        self.assertFalse(trial._interpret(self.p, trial._scopes(self.p), self.observation,
                                          self.loop, False)["read_matched"])

    @unittest.skipUnless(shutil.which("dotnet") and (trial.HOME / "KLink.Bot").is_dir(),
                         "local offline KLink and .NET required")
    def test_temporary_engine_and_actual_vm_output_slots(self):
        ir = dict(steps=[], entrypoints={}, locals={trial.CHOOSE: self.loop})
        unsupported = dict(steps=[dict(i=0, op="call", fn=trial.ALL)], entrypoints={"OnPlayedFromHand": 0})
        programs = {self.name: ir, "card_unit_c": ir, "card_location_berlin": ir, self.other: unsupported}
        before = deepcopy(programs)
        report = trial.observe(self.p, programs)
        self.assertEqual(report, trial.observe(self.p, programs))
        self.assertEqual(before, programs)
        self.assertTrue(report["matrix_matched"])
        self.assertFalse(report["all_static_implemented"])
        self.assertFalse(report["legacy_gates"][0]["matched"])
        self.assertEqual([g["count"] for g in report["candidate"]], [2, 3, 4, 5])
        self.assertFalse(report["card_verified"] or report["live_equivalent"])
        rows = report["results"]
        self.assertFalse(rows["card_location_berlin"]["read_matched"])
        self.assertEqual(rows[self.other]["issues"], ["GetAllStaticCards_unsupported"])
        for n, count in ((self.name, 2), ("card_unit_c", 3)):
            row = rows[n]
            self.assertTrue(row["read_matched"], row)
            self.assertTrue(row["choice_matched"], row)
            self.assertEqual(len(row["trials"][0]["choice"]["ids"]), count)
            self.assertFalse(row["card_verified"])


if __name__ == "__main__":
    unittest.main()
