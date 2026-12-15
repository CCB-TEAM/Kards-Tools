"""Offline report projection, safety and immutable publication tests."""
import base64
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules.viewer import write_viewer, export_report


def sample():
    return dict(
        build="27198077", run_id="private-run-marker", raw="never-embed",
        catalog=dict(total=2, matched=2, secret="never-embed"),
        cards=[
            dict(id="first", title_zh="样例牌", title="SAMPLE", kind="order", cost=0,
                 grade="yellow", official_id="sample", status="matched", category="active",
                 sha256="a"*64, parsed=True, extracted=True, executable=True,
                 dependencies=["Move", "Move"], entries={"OnPlayedFromHand": 10},
                 flow=[dict(flow=[dict(op="unless", payload="never-embed")])],
                 trial=dict(status="observed_effect", ok=True, repeatable=True,
                            calls=["Move(never-embed)", "Draw(never-embed)"], missing=["Missing"],
                            before=dict(kredits=8, zone="hand", hands=["never-embed"], decks=["never-embed"]),
                            after=dict(kredits=6, zone="discard", units=[{"name":"never-embed"}]),
                            warnings=["never-embed"], baseline_equivalent={"token": "never-embed"}),
                 asset="never-embed", description="never-embed", account="never-embed"),
            dict(id="second", title_zh="有缺口", grade="red", official_id="other",
                 reason=r"异常 C:\Users\never-embed\save", changes=[{"name":"Move"}]),
            dict(id="third", title="第三条", status="conflict"),
        ], blockers={"执行/Missing": ["second"]}, dependencies={"Move": ["first", "second"]},
        control=dict(passed=True, build="27198077", cards={"first": dict(
            id="first", sha256="a"*64, targets=["friendly_unit", "enemy_unit"],
            matrix=dict(boards=2, illegal=1, ok=1),
            normal=dict(before=dict(kredits=10, zone="hand"),
                        calls=[[3,0,"Move"]],
                        trace=[dict(fn="Move", target="A", state=dict(kredits=8, zone="discard",
                                  units=[dict(id="A", owner=2, location=6, slot=2, name="never-embed"),
                                         dict(id="never-embed", owner=1)]))]))}))


class Projection(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags, self.ids = [], set()
        self.feed(html)
        self.data = json.loads(html.split('<script id="report" type="application/json">',1)[1]
                              .split("</script>",1)[0])

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        self.ids.add(dict(attrs).get("id"))


class ViewerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "子目录" / "报告.html"

    def test_projection_and_cross_card_filter_sources(self):
        self.assertEqual(write_viewer(self.path, sample()), self.path)
        html = self.path.read_text("utf-8")
        projection = Projection(html)
        self.assertNotIn("never-embed", html)
        self.assertNotIn("private-run-marker", html)
        a,b,c = projection.data["cards"]
        self.assertEqual(a["cost"], 0)
        self.assertEqual(a["trial"]["calls"], ["Move","Draw"])
        self.assertEqual(a["trial"]["before"]["kredits"], 8)
        self.assertEqual(a["branches"], 1)
        self.assertEqual(a["control"]["trace"][0]["state"]["units"],
                         [{"id":"A","owner":2,"location":6,"slot":2}])
        self.assertEqual(a["deps"], ["Move"])
        self.assertEqual(b["deps"], ["Move"])
        self.assertEqual(set(b["gaps"]), {"执行/Missing", "新参数/Move"})
        self.assertEqual(c["grade"], "red")
        self.assertTrue({"query","grades","scope","fn","stage","list","detail","clear"} <= projection.ids)

    def test_different_output_contract_keeps_inference_and_requires_review(self):
        report = sample()
        item = report["cards"][1]
        method = dict(route="declaration", name="Move", declaration=7, declaration_candidates=[7],
                      compiler_candidate=False, signature=["out:num"], sites=[dict(routine=3,pc=6)],
                      contract=dict(status="adapter_required"))
        item["external_signatures"] = dict(methods={"wrong":method,"unused":dict(method,compiler_candidate=True)})
        write_viewer(self.path, report)
        card = Projection(self.path.read_text(encoding="utf8")).data["cards"][1]
        self.assertEqual([s["name"] for s in card["sharedCalls"]], ["","Move"])
        self.assertTrue(all(s["status"]=="adapter_required" for s in card["sharedCalls"]))

    def test_entry_experiments_and_output_recovery_keep_raw_bodies_local(self):
        report = sample()
        item = report["cards"][1]
        item.update(declared_cards=["first"], relations_corroborated=True,
            output_changes=[dict(method="Draw", pc=112, target=64, handling="declared",
                                 previous=[], current=[5], private="never-embed")],
            novel_entries=dict(entries=[dict(name="Isolated", effects=[dict(name="Run")],
                external_inputs=[1, 2], program="never-embed", trial=dict(status="projection_matched",
                cases={"ready": dict(entered=True, events=["never-embed"]), "insufficient": dict(
                    entered=False, status="credit_rejected")}))]),
            entry_extensions={"Select": dict(name="Select", program="never-embed", holdouts=3,
                uninitialized_temporaries=["never-embed"], trial=dict(scope="offered_and_received",
                status="observed", repeatable=True, static_only=["third"], paths=[
                dict(index=1, selected="first", created_id=14, trace="never-embed")]))},
            catalog_tests={"draw": dict(paths=[dict(seed=7, option=0, event="OnDestroyed",
                selected="first", missing={"third": ["never-embed"]}, after="never-embed")])})
        write_viewer(self.path, report)
        html = self.path.read_text("utf-8")
        self.assertNotIn("never-embed", html)
        card = Projection(html).data["cards"][1]
        self.assertEqual(card["related"], {"ids": ["first"], "matched": True})
        self.assertEqual(card["bindings"][0]["new"], [5])
        self.assertEqual(card["isolated"][0]["rejected"], 1)
        self.assertEqual(card["isolated"][0]["calls"], ["Run"])
        extension = card["extensions"][0]
        self.assertEqual(extension["paths"], [dict(index=1, selected="first", instance=14)])
        self.assertEqual((extension["uninitialized"], extension["holdouts"]), (1, 3))
        self.assertEqual(extension["static"], ["third"])
        self.assertEqual(card["catalogPaths"][0]["missing"], ["third"])
        self.assertEqual(card["grade"], "red")

    def test_creation_and_paired_paths_only_publish_counts_and_known_fields(self):
        report = sample()
        item = report["cards"][1]
        item.update(child_checks=dict(scope="passive", available=["SpawnNextToCard"], proofs="never-embed"),
                    child_inputs=["first"], response=dict(samples=[dict(scene="unit", accepted=True, paired=True,
                    settlement={"hand_cost": ["never-embed"], "never-embed": 4},
                    experiment=dict(random={"secret": "never-embed"}, reads=["never-embed"],
                                    creation={"name":"first", "detail":"never-embed"}))]))
        write_viewer(self.path, report)
        html = self.path.read_text("utf-8")
        self.assertNotIn("never-embed", html)
        card = Projection(html).data["cards"][1]
        self.assertEqual(card["child"]["available"], ["SpawnNextToCard"])
        path = card["response"]["samples"][0]
        self.assertEqual((path["changes"], path["created"], path["reads"]), (["hand_cost"], "first", 1))

    def test_mismatched_control_is_omitted(self):
        data = sample()
        data["control"]["cards"]["first"]["sha256"] = "b" * 64
        write_viewer(self.path, data)
        self.assertNotIn("control", Projection(self.path.read_text("utf-8")).data["cards"][0])

    def test_safe_random_and_picker_projection(self):
        report = sample()
        row = report["cards"][0]
        row["record_source"] = "registry"
        row["picker"] = dict(tree_complete=True, paths=[dict(ok=True, choiceVerified=True,
            replies=[dict(kind="deck", index=1, offers=["never-embed"] * 2)])])
        row["randomness"] = dict(status="checked", repeatable=True, same_registry=True, varied=True,
            consistent=1, samples=[dict(seed=9, randomAudit=dict(traceConsistent=True, draws=["never-embed"],
                pools=[dict(index=0, inputCount=2, effectiveCount=1, chosenId="never-embed")]))])
        html = write_viewer(self.path, report).read_text("utf-8")
        result = Projection(html).data["cards"][0]
        self.assertNotIn("never-embed", html)
        self.assertIn("牌库 2/2", result["picker"][0]["title"])
        self.assertTrue(result["registry"] and result["random"]["checked"])
        self.assertEqual(result["random"]["samples"][0]["draws"], 1)

    def test_script_escape_and_inline_content_hashes(self):
        data = sample()
        injected = '</script><img src=x onerror="alert(1)"> & \u2028'
        data["cards"][0].update(title_zh=injected, dependencies=[injected], reason=injected)
        write_viewer(self.path,data)
        html = self.path.read_text("utf-8")
        parsed = Projection(html)
        self.assertEqual(sum(tag == "script" for tag, _ in parsed.tags), 2)
        self.assertTrue(parsed.data["cards"][0]["title_zh"].startswith("</script>"))
        self.assertNotIn("<img", html)
        for tag, attrs in parsed.tags:
            self.assertNotIn(tag, ("img","iframe","link","object","embed","form"))
            self.assertFalse(any(k.startswith("on") or k in ("src","href") for k in attrs))
        for tag in ("script","style"):
            body = html.split(f"<{tag}>",1)[1].split(f"</{tag}>",1)[0]
            sign = base64.b64encode(sha256(body.encode()).digest()).decode()
            self.assertIn(f"{tag}-src 'sha256-{sign}'",html)
        for unsafe in ("eval(", "innerHTML", "fetch(", "XMLHttpRequest", "unsafe-inline", "unsafe-eval"):
            self.assertNotIn(unsafe,html)
        self.assertIn("default-src 'none'", html)

    def test_empty_is_a_real_empty_report(self):
        write_viewer(self.path, {"cards": []})
        data = Projection(self.path.read_text("utf-8")).data
        self.assertEqual(data["cards"], [])
        self.assertEqual(data["build"], "未确认")

    def test_identical_reuse_and_conflict_preserve_first_output(self):
        write_viewer(self.path, sample())
        original = self.path.read_bytes()
        timestamp = self.path.stat().st_mtime_ns
        write_viewer(self.path, sample())
        self.assertEqual(self.path.stat().st_mtime_ns, timestamp)
        with self.assertRaisesRegex(ValueError, "拒绝覆盖"):
            write_viewer(self.path, {"cards":[]})
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_interrupted_export_leaves_no_partial_file(self):
        with patch("kards_rules.viewer.os.link",side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                write_viewer(self.path, sample())
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_worker_with_cached_exporter_cannot_reserve_new_output_name(self):
        report = dict(sample(), run_id="27198077-" + "f"*20)
        with patch("kards_rules.viewer._render", return_value=b"old"):
            old = export_report(self.path.parent, report)
        current = export_report(self.path.parent, report)
        self.assertNotEqual(current, old)
        self.assertEqual(old.read_bytes(), b"old")
        self.assertIn(sha256(current.read_bytes()).hexdigest()[:16], current.name)
        self.assertEqual(current, export_report(self.path.parent, report))


if __name__ == "__main__":
    unittest.main(verbosity=2)
