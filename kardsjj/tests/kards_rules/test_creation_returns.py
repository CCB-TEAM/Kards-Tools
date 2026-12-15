from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, creation_returns as check, validation
from kards_rules.experimental import probe_experimental


CHILD = "card_unit_synthetic_destination"
FN = "SpawnCardOnBattlefield"
DESC = dict(refs=[CHILD], abi=[dict(name=FN, value=False)])
METHODS = {"false": 3, "true": 6}


def fixtures(child=False, read=False):
    target = dict(var="spawned", scope="local")
    slot = dict(var="unused", scope="local")
    no = {"bool": False}
    spawn = dict(op="call", fn=FN, i=10, args=[
        {"int": 1}, no, {"name": CHILD}, {"int": 31}, {"str": ""}, no, {"int": -1},
        {"int": 0}, no, no, target, no], outs=[dict(param=10, slot="spawned")])
    mutation = dict(op="call", fn="GiveShock", i=24, args=[{"int": 42} if child else target,
                    {"int": 31}, slot], outs=[dict(param=2, slot="unused")])
    branch = [dict(op="jumpIfNot", i=30, cond=slot, to=50), dict(op="set", i=40, dst="visited",
                  dst_scope="local", src={"int": 3})] if read else []
    effect = [mutation, *branch]
    source = dict(definition=dict(type="order", kredits=4, usedTriggers=["OnPlayedFromHand"]),
                  entrypoints={"OnPlayedFromHand": 10},
                  steps=[spawn, *([] if child else effect), dict(op="return", i=50)])
    receiver = dict(definition=dict(type="infantry", kredits=3, attack=1, defense=5, usedTriggers=["OnEnterPlay"]),
                    entrypoints={"OnEnterPlay": 24 if child else 50},
                    steps=[*(effect if child else []), dict(op="return", i=50)])
    proofs = {CHILD if child else "subject": [dict(fn="GiveShock", slot="unused", index=24, type="num",
                                                  arity=3, param=2, routine=5, callee=99)]}
    return {"subject": source, CHILD: receiver}, proofs


def experiment(child=False, read=False):
    programs, proofs = fixtures(child, read)
    def run(mode):
        return probe_experimental(["subject"], programs, seed=41, mode=mode, dependencies=[CHILD])[0]
    row = run("both")
    repeat = run("both")
    row.update(derived=True, repeatable=row == repeat, payment_matched=row["before"]["kredits"] -
               row["after"]["kredits"] == row["before"]["cost"], missing=validation.unknowns(row))
    return row, [run(mode) for mode in check.MODES], proofs


@unittest.skipUnless(alignment.HOME.is_dir(), "requires the independent local kernel")
class CreatedOutputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = [experiment(child) for child in (False, True)]

    def test_runtime_owner_and_readback(self):
        for (row, trials, proofs), owner in zip(self.rows, (31, 1001), strict=True):
            result = check.assess(row, trials, proofs, DESC, METHODS)
            self.assertEqual(result["sources"], [owner])
            self.assertEqual(row["status"], "vm_warning")
            self.assertEqual(row["assignments"][-1 if owner == 31 else 0]["value"], None)
            self.assertEqual([x["after"] for x in trials], [row["after"]]*3)

    def test_rejects_wrong_instance_slot_or_missing_static_proof(self):
        for row, trials, proofs in self.rows:
            for field, value in [("source", 999), ("count", 2), ("local", False),
                                 ("slot", "other"), ("index", 34), ("duringPlay", False)]:
                copy = deepcopy(row)
                next(a for a in copy["assignments"] if a["value"] is None)[field] = value
                with self.subTest(field=field), self.assertRaises(ValueError):
                    check.assess(copy, trials, proofs, DESC, METHODS)
            with self.assertRaises(ValueError):
                check.assess(row, trials, {}, DESC, METHODS)

    def test_changed_path_readback_ledger_or_replay_isolated(self):
        row, trials, proofs = self.rows[0]
        for key in ("steps", "assignments", "evidence", "replay"):
            copy = deepcopy(trials)
            if key == "steps":
                copy[1]["steps"].append(400)
            elif key == "assignments":
                copy[1]["assignments"][-1]["value"] = True
            elif key == "evidence":
                copy[1]["evidence"][0]["spawned"] = 1002
            else:
                copy[-1]["eligible"] = True
            with self.subTest(key=key), self.assertRaises(ValueError):
                check.assess(row, copy, proofs, DESC, METHODS)

    def test_forged_unread_certificate_does_not_hide_changed_decision(self):
        row, trials, proofs = experiment(read=True)
        self.assertNotEqual(trials[0]["steps"], trials[1]["steps"])
        with self.assertRaises(ValueError):
            check.assess(row, trials, proofs, DESC, METHODS)
