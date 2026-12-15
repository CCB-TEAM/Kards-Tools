"""Compare the tracker solver to exhaustive KLink replays of tiny boards."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from client.analysis import solve
from .export_frames import DEFAULT_HOME, KERNEL, SOURCE, catalog_lookup, compile_driver, invoke, normalize


# Empty enemy board and hands, no draw or deployment, already deployed units.
# Each tuple is a real card key suffix and its initial frontline flag.
LAYOUTS = [
    [("1st_infantry_regiment", True)],
    [("grenadier_245", False)],
    [("panzer_ii_a", False)],
    [("panzer_iii_j", False)],
    [("panzer_iv_g", False)],
    [("jagdpanther", True)],
    [("henschel_hs_123", False)],
    [("junkers_ju_88", False)],
    [("me_bf_109_g", False)],
    [("panzer_iii_j", False), ("1st_infantry_regiment", True)],
    [("panzer_ii_a", False), ("henschel_hs_123", False)],
    [("jagdpanther", False), ("panzer_iv_g", False)],
]


def prepared_board(initial, lookup):
    # This opt-in applies only to these preselected boards. Values that would
    # affect play may not be dropped when projecting to the solver's schema.
    state = normalize(initial, lookup)
    for c in state["cards"]:
        if c.pop("effectType") != 0:
            raise ValueError("基础攻击测试不能忽略被动或触发效果")
        if (c["zone"] not in ("front", "support") or c.pop("enteredTurn") >= state["turn"]
                or c.pop("pinnedTurns") or c.pop("armedOrder")):
            raise ValueError("存在未核验的区域、部署限制、压制或反制")
        c["tags"] = [t.lower() for t in c["tags"]]
        c["key"] = c.pop("catalogId", c["key"])
    state.update(analysisReady=True, analysisHandCounts={"my": 0, "enemy": 0})
    return state


def run(root, driver):
    def batch(items):
        return json.loads(invoke(root, str(driver), str(root), "--boards", stdin=json.dumps(items).encode()))

    boards = [dict(credits=credits, hq=hq, units=[dict(key="card_unit_" + k, front=f) for k, f in layout])
              for layout in LAYOUTS for credits in range(7) for hq in (1, 2, 4, 5, 6, 10)]
    references = batch(boards)
    lookup = catalog_lookup()
    routes, differences = [], []
    sample = None
    summary = dict(boards=len(boards), units=len({k for layout in LAYOUTS for k, _ in layout}),
                   nodes=0, lethal=0, nonlethal=0, replayedSteps=0)
    for i, (board, ref) in enumerate(zip(boards, references, strict=True)):
        summary["nodes"] += ref["nodes"]
        state = prepared_board(ref["initial"], lookup)
        result = solve(state, timeout_ms=2000)
        lethal = ref["best"] == board["hq"]
        summary["lethal" if lethal else "nonlethal"] += 1
        if (not result["complete"] or not result["verified"] or result["lethal"] != lethal
                or ref["best"] != result["damage"]):
            differences.append((i, board, ref["best"], result["status"], result["damage"], result["reasons"]))
        routes.append(dict(**board, steps=result["steps"]))
        if (board["credits"] == 4 and board["hq"] == 5 and len(board["units"]) == 2
                and board["units"][0]["key"] == "card_unit_panzer_iii_j"):
            sample = dict(version=1, source="klink", title="前线突破 · KLink 离线构造局",
                          build=f"KLink {KERNEL[:8]} / data {SOURCE[:7]}", initial=state, events=[])
    # Re-run the exact proposed actions in the real kernel, including the
    # order, paying costs and terminal outcome. Compare after every action.
    for i, (request, actual) in enumerate(zip(routes, batch(routes), strict=True)):
        expected = request["steps"]
        if len(expected) != len(actual["steps"]):
            differences.append((i, "route length mismatch"))
        for n, (s, a) in enumerate(zip(expected, actual["steps"]), 1):
            if (not a["ok"] or a["credits"] != s["after"] or max(0, a["hq"]) != s["hq"]
                    or a["won"] != (s["hq"] == 0)):
                differences.append((i, n, s, a))
            else:
                summary["replayedSteps"] += 1
    if differences:
        raise AssertionError(f"{len(differences)} 处差异，首次出现在 {differences[0]}")
    return summary, sample


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=os.environ.get("KARDS_KLINK_HOME", DEFAULT_HOME))
    parser.add_argument("--example", type=Path, help="另存为可分析的构造局，不覆盖现有文件")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="KardsJJ-Boards-") as work:
        root = Path(work)
        result, example = run(root, compile_driver(root, args.home))
        print(json.dumps(result, ensure_ascii=False))
        if args.example:
            with args.example.open("x", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(example, ensure_ascii=False, indent=2) + "\n")
