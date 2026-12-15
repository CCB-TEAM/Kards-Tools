"""Program locations and skip pins must agree before joining name and draw observations."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"))
from kards_rules.name_checks import compare


class NameChecks(unittest.TestCase):
    def setUp(self):
        self.site=dict(local="helper",pc=7,skip_custom_always=False,receiver="cardFunction")
        self.pick=dict(pc=7,local="helper",skip=False,candidates=["a","b"],selected="a")

    def run_sample(self, **kwargs):
        test=dict(resolved=True,official=[dict(self.pick,**kwargs)],client=[])
        return compare(dict(samples=[dict(pool_test=test)]),[self.site],"b")

    def test_slot_candidate_and_branch(self):
        self.assertEqual(self.run_sample(),dict(official_consulted=1,official_offered=1,official_sensitive=1))
        self.assertEqual(self.run_sample(candidates=["a"]),dict(official_consulted=1))
        self.site["skip_custom_always"]=True
        self.assertEqual(self.run_sample(skip=True),dict(official_skipped=1))

    def test_local_program_not_interchangeable_with_main_graph(self):
        for values in (dict(local=None),dict(pc=17),dict(selected="c"),dict(skip=True),dict(skip=0)):
            with self.assertRaises(ValueError):
                self.run_sample(**values)

    def test_unknown_site_never_turns_into_effect(self):
        self.site["receiver"]="unbound"
        with self.assertRaises(ValueError):
            self.run_sample()
        self.assertEqual(compare(dict(samples=[dict(pool_test={})]), [], "b"),{})
