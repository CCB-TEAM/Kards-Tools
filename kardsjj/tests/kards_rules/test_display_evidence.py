from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, display_evidence as display, helper_evidence, inventory, validation
from kards_rules.bytecode import decode
from kards_rules.experimental import probe_experimental
from kards_rules.kernel_bridge import TAKE


def sample(ops, more=True):
    steps, sites = [], []
    for i, (who, text, style) in enumerate(ops, 1):
        slot = f"unread_{i}"
        steps.append(dict(op="call", i=i*10, fn=display.NAME,
            args=[{"int": who}, {"str": text}, {"int": style}, {"var": slot, "scope": "local"}],
            outs=[dict(param=3, slot=slot)]))
        sites.append(dict(fn=display.NAME, index=i*10, slot=slot))
    if more:
        steps.append(dict(op="call", i=70, fn=TAKE, args=[{"int": 42}, {"int": 31}]))
    steps.append(dict(op="return", i=80))
    return dict(definition=dict(type="order", kredits=4, usedTriggers=["OnPlayedFromHand"]),
                entrypoints={"OnPlayedFromHand": 10}, steps=steps), sites


@unittest.skipUnless(inventory.STEAM.is_file(), "requires local client data")
class DisplayDeclaration(unittest.TestCase):
    def test_actual_branches_and_unwritten_output(self):
        fs = decode(helper_evidence.reviewed_export(inventory.STEAM)[0])
        declaration = display.declaration(fs)
        self.assertEqual(declaration["styles"], [0, 1, 2])
        self.assertFalse(declaration["writes_result"])
        self.assertEqual(declaration["excluded_call"], 1558)
        for pc in (575, 736, 1391, 1507, 1558):
            changed = deepcopy(fs)
            changed[10].steps[pc] = ("return", ("const", None))
            with self.subTest(pc=pc), self.assertRaises(ValueError):
                display.declaration(changed)


@unittest.skipUnless(alignment.HOME.is_dir(), "requires local isolated kernel")
class NumericLabels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        program, cls.sites = sample([(31, "0", 0), (31, "2", 1), (31, "-2", 2), (31, "", 0)])
        inputs = {"example": program, "label": sample([(31, "1", 0)], False)[0],
                  "foreign": sample([(42, "4", 0)])[0], "other": sample([(31, "text", 1)])[0],
                  "style": sample([(31, "4", 3)])[0]}
        cls.runs = [probe_experimental(list(inputs), inputs, mode=mode)
                    for mode in ("baseline", *display.MODES)]

    def test_independent_suffix_projection_and_excluded_path(self):
        old, *rows = [batch[0] for batch in self.runs]
        self.assertEqual(old["status"], "vm_warning")
        row = dict(old, repeatable=True, baseline_equivalent=True, missing=validation.unknowns(old))
        validation.reconsider(row, rows, self.sites)
        self.assertTrue(row["experiment"]["matched"], row["experiment"])
        self.assertTrue(row["experiment"]["observer_assumed_false"])
        labels = row["experiment"]["numeric_labels"]
        self.assertEqual([a["suffix"] for a in labels], [" (0)", " (<green>2</>)", " (<red>-2</>)", ""])
        self.assertFalse(row["eligible"])

    def test_only_visible_gameplay_changes_can_count(self):
        for batch in self.runs[1:]:
            self.assertFalse(batch[1]["extraChange"])
            self.assertTrue(all(not validation.observed(row, experimental=True) for row in batch[1:]))
        for key, value in (("suffix", "x"), ("before", ""), ("readback", "wrong"), ("observer", True),
                           ("style", 0), ("forced", False), ("target", 32)):
            row = deepcopy(self.runs[1][0])
            row["evidence"][1][key] = value
            with self.subTest(key=key):
                self.assertFalse(display.verify(row, 4, False))
