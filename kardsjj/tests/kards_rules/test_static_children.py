"""Only anonymous test definitions, a scratch kernel and synthetic result envelopes."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import static_children as sc
from kards_rules.static_children import evidence as ev, receipts, _driver
from kards_rules.storage import digest


CHILD = "card_unit_test_child"
PARENT = "card_event_test_parent"


def _fields():
    return dict(id=CHILD, stats=dict(kind="infantry", faction="Soviet", cost=3, attack=4, defense=5,
                                     operation_cost=1, range=1, rarity="Common", card_set="Basic"),
                heavy_armor=0, target_tax=0, cipher=0, keywords=[], innate_abilities={"lethal": [0]}, effect_type=9)


def _seal(r):
    r["input_sha256"] = digest(r["candidates"])
    r["report_sha256"] = sc._seal(r)
    return r


def _fixture(opaque=()):
    candidate = dict(id=CHILD, sha256=digest(CHILD), category="active", scope="restricted" if opaque else "passive",
                     blocked_by=[], direct=True, data_only=True, matches_legacy=True, static_fields=_fields(),
                     opaque=list(opaque), eligible=False, effect_verified=False)
    methods = {key: dict(available=True, tested=ev.per_method(key), repeatable=True, unresolved=[],
                         proof_sha256=digest(key)) for key in ev.METHODS}
    evidence = dict(sha256=candidate["sha256"], status="compared", methods=methods, later=[])
    return _seal(dict(seed=11, build=sc.static_evidence.BUILD, catalog_sha256=sc.rarity.SNAPSHOT,
                      source=dict(sha256=sc.helper_evidence.DIGEST, steam_build=sc.static_evidence.BUILD),
                      window="creation_only", tags_sha256=sc.profiles.TAGS,
                      legacy={"live": sc.static_evidence.LIVE_HASH, "keywords": sc.static_evidence.TABLE_HASH},
                      candidates={CHILD: candidate}, eligible=False, effect_verified=False, live_verified=False,
                      results={CHILD: evidence}, methods=list(ev.METHODS), flags={"true": 6, "false": 3}))


def _sample():
    report = _fixture(["custom"])
    args = [receipts.SIDE, {"bool": False}, {"name": CHILD}, receipts.ID, {"var": "a", "scope": "local"},
            {"bool": True}, {"int": -1}, {"int": 0}, {"bool": False}, {"bool": False},
            {"var": "out", "scope": "local"}, {"bool": True}]
    program = {"entrypoints": {"OnPlayedFromHand": 10},
               "steps": [dict(i=10, op="call", fn=ev.BOARD, args=args, recv=receipts.API), dict(i=20, op="return")]}
    report["restricted_callers"] = {PARENT: dict(sha256=digest(program), kind="order", cost=2)}
    before = dict(kredits=7, cost=2, hq=[20, 20], units=[], hands=[[31], []], decks=[[], []], discards=[[], []])
    child = dict(id=1001, name=CHILD, owner=1, location=5, slot=1, attack=4, defense=5, maxDefense=5,
                 kredits=3, operation=1, pinned=0, armor=0, customAbility=None, keywords=["Blitz"])
    after = dict(before, kredits=5, units=[child], hands=[[], []], discards=[[31], []])
    row = dict(name=PARENT, seed=11, ok=True, repeatable=True, payment_matched=True, derived=True, experimental=True,
               played=True, canPlay=True, entryReached=True, entry=10, steps=[10, 20], calls=[ev.BOARD + f"({PARENT}#31)"],
               warnings=[], missing=[], faults=0, unsupportedOps={}, localRuns={}, entrypointRuns={}, unimplemented={},
               choicePending=False, guardCalls=[], error=None, unresolvedCalls=[], truncated=False,
               requestedSpawns=[CHILD], staticDependencies=[CHILD], verified_static=[CHILD], dependencies=[CHILD],
               events=["ZActionPlayOrderCardFromHand", "ZActionSpawnCard"], before=before, after=after,
               assignments=[dict(fn=ev.BOARD, index=10, slot="out", value=1001, source=31, duringPlay=True,
                                 handled=True, arity=12, param=10, count=1, readback=True)],
               created=[dict(name=CHILD, id=1001)], evidence=[dict(fn=ev.BOARD, spawner=31, spawned=1001,
                                                                 flag=True, method=6, trace=[])])
    return _seal(report), row, program


class StaticChildren(unittest.TestCase):
    def test_restricted_tag_not_a_hand_or_default_dependency(self):
        report = _fixture(["tag"])
        self.assertEqual(sc.accepted(report), {})
        self.assertEqual(sc.accepted(report, restricted=True), {})
        for methods in ([ev.HAND], [ev.BOARD, ev.HAND]):
            self.assertEqual(sc.accepted(report, restricted=True, methods=methods), {})
        self.assertEqual(sc.accepted(report, restricted=True, methods=ev.BOARD), {CHILD: digest(CHILD)})
        with self.assertRaises(ValueError):
            sc.accepted(report, methods=[])
        with self.assertRaises(ValueError):
            sc.accepted(report, methods=["OnPlayedFromHand"])
        with self.assertRaises(ValueError):
            sc.accepted(report, restricted=1)

    def test_metadata_cannot_turn_an_unusable_result_into_a_static_child(self):
        self.assertIn(CHILD, sc.accepted(_fixture()))
        for mutation in (dict(scope="blocked"), dict(blocked_by=["registered_trigger"]), dict(direct=False),
                         dict(matches_legacy=False), dict(data_only=False), dict(eligible=True),
                         dict(sha256="bad"), dict(id="other"), dict(effect_verified=True)):
            report = _fixture()
            report["candidates"][CHILD].update(mutation)
            self.assertEqual(sc.accepted(_seal(report), restricted=True), {}, mutation)
        for change in (dict(available=False), dict(repeatable=False), dict(tested=2),
                       dict(unresolved=["tag:autoplay"]), dict(proof_sha256=None)):
            report = _fixture()
            report["results"][CHILD]["methods"][ev.BOARD].update(change)
            self.assertEqual(sc.accepted(_seal(report), methods=ev.BOARD), {}, change)
        report = _fixture()
        report["results"][CHILD]["methods"].pop(ev.NEXT)
        self.assertFalse(sc.accepted(_seal(report), methods=[ev.BOARD]))
        report = _fixture()
        report["candidates"][CHILD]["static_fields"]["stats"]["cost"] = 99
        self.assertFalse(sc.accepted(report))
        report = _fixture()
        report["flags"]["false"] = 6
        self.assertFalse(sc.accepted(_seal(report)))
        report = _fixture()
        report["results"][CHILD]["status"] = "invalid_definition"
        self.assertFalse(sc.accepted(_seal(report)))

    def test_definition_copies_only_the_current_projection(self):
        report = _fixture(["custom"])
        with self.assertRaises(ValueError):
            sc.definitions(report, [CHILD])
        data = sc.definitions(report, [CHILD], methods=[ev.BOARD], restricted=True)[CHILD]
        self.assertEqual(data["innateAbilities"], {"lethal": [0]})
        self.assertEqual(data["effectType"], "UASSETAPI_INVALID_ENUM_IDX_9")
        self.assertNotIn("customName1", data)
        data["innateAbilities"]["lethal"][0] = 20
        self.assertEqual(report["candidates"][CHILD]["static_fields"]["innate_abilities"]["lethal"], [0])

    def test_definition_catches_stale_keyword_flag_and_trigger(self):
        candidate = _fixture()["candidates"][CHILD]
        current = dict(_fields(), triggers=0, exceptions=0, targets=False, scripted=False, custom=0)
        ev.declaration(candidate, dict(original=current, current=current))
        for fix in (dict(keywords=["Guard"]), dict(effect_type=0), dict(innate_abilities={}),
                    dict(exceptions=1), dict(scripted=True), dict(targets=True), dict(custom=1)):
            with self.assertRaises(ValueError):
                ev.declaration(candidate, dict(original=dict(current, **fix), current=current))

    def test_restricted_receipt_rejects_unsupported_fields_and_extra_events(self):
        report, outcome, program = _sample()
        self.assertTrue(sc.receipt(report, outcome, program))
        for bad in (dict(missing=["CustomName1HasAttribute"]), dict(truncated=True), dict(seed=8),
                    dict(calls=outcome["calls"] + ["GetKreditCost"]), dict(entry=11),
                    dict(events=outcome["events"] + ["ZActionMoveCard"]), dict(steps=[10, 20, 99])):
            self.assertFalse(sc.receipt(report, dict(outcome, **bad), program), bad)
        for data, key, value in (("evidence", "trace", ["callback"]), ("evidence", "flag", False),
                                 ("assignments", "readback", False), ("assignments", "source", 42),
                                 ("created", "id", 31)):
            row = deepcopy(outcome)
            row[data][0][key] = value
            self.assertFalse(sc.receipt(report, row, program))
        altered = deepcopy(outcome)
        altered["after"]["units"][0]["keywords"] = []
        self.assertFalse(sc.receipt(report, altered, program))
        program["steps"][0]["args"][8] = {"bool": True}
        report["restricted_callers"][PARENT]["sha256"] = digest(program)
        self.assertFalse(sc.receipt(_seal(report), outcome, program))

    @unittest.skipUnless(shutil.which("dotnet") and (sc.alignment.HOME / "KLink.Bot").is_dir(),
                         "independent kernel required")
    def test_six_real_methods_in_both_directions_and_callback_negative(self):
        report = _fixture()
        cases = ev.scenarios(CHILD)
        legacy = sc.definitions(report, [CHILD])
        runs, _ = _driver.invoke(sc.alignment.HOME, 11, [_fields()], legacy, cases)
        results = ev.assess(report["candidates"], cases, runs, 11, report["flags"])[CHILD]
        self.assertEqual(set(results["methods"]), set(ev.METHODS))
        self.assertEqual(sum(m["tested"] for m in results["methods"].values()), 24)
        self.assertTrue(all(m["available"] for m in results["methods"].values()), results)
        row = deepcopy(runs[0]["cases"][0])
        for version in ("current", "original"):
            row[version]["chronology"].pop()
        with self.assertRaisesRegex(ValueError, "chronology"):
            ev.check(cases[0], row, row, report["candidates"][CHILD], 11, report["flags"])
        runs[1]["cases"][-1]["original"]["pending"] = True
        results = ev.assess(report["candidates"], cases, runs, 11, report["flags"])[CHILD]
        self.assertFalse(results["methods"][ev.DECK]["available"])
        runs[1]["cases"].pop()
        with self.assertRaises(ValueError):
            ev.assess(report["candidates"], cases, runs, 11, report["flags"])
