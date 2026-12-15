"""Enumerate actual picker offers even without a wait-for-hand-target declaration."""
import atexit
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..choices import probe as choices
from ..experimental import probe


SOURCE = Path(__file__).with_name("SelectionTree.cs")


def tree_info(home=None):
    source = choices.choice_info(home)
    digest = hashlib.sha256((source["choice_sha256"] + bridge._sha(SOURCE)
                             + bridge._sha(Path(__file__))).encode()).hexdigest()
    return {**source, "tree_sha256": digest}


def fixed_pool(program):
    """Prove a straight-line, ordered, literal GetChooseSpawnCards offer list.

    Returning None is intentional for dynamic pools, shuffles, filters, alias
    mutations, partial arrays and unknown expressions.
    """
    slots, terminal = {}, False
    steps = program.get("locals", {}).get("GetChooseSpawnCards", [])
    for step in steps:
        if step.get("op") == "return":
            terminal = True
            continue
        dst = step.get("dst")
        if terminal or not dst or dst in slots or step.get("dst_scope") != "local":
            return None
        if step.get("op") == "setArray":
            values = step.get("values", [])
            if not values or any(v.get("scope") != "local" or
                                 not isinstance(slots.get(v.get("var")), str) for v in values):
                return None
            slots[dst] = tuple(slots[v["var"]] for v in values)
        elif step.get("op") == "set":
            expr = step.get("src", {})
            args = expr.get("args", [])
            if (expr.get("math") == "GetStaticCard" and len(args) == 1
                    and isinstance(args[0].get("name"), str) and args[0]["name"].startswith("card_")):
                slots[dst] = args[0]["name"]
            elif type(expr.get("bool")) is bool:
                slots[dst] = expr["bool"]
            elif expr.get("scope") == "local" and expr.get("var") in slots:
                slots[dst] = slots[expr["var"]]
            else:
                return None
        else:
            return None
    names = slots.get("cards")
    if (not terminal or slots.get("keepOrder") is not True or type(slots.get("markAsSeen")) is not bool
            or not isinstance(names, tuple) or len(names) > 3 or len(set(names)) != len(names)):
        return None
    return names


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, signature):
    work = TemporaryDirectory(prefix="KardsJJ-SelectionTree-")
    try:
        root = Path(work.name)
        src = home / "KLink.Bot"
        project = root / "SelectionTree.csproj"
        probe._stage(probe.ROOT / "Experimental.csproj", project, {
            "ProbeExtensions.cs": "SelectionTree.cs;ChoiceProbe.cs;ProbeExtensions.cs"})
        probe._stage(choices.SOURCE, root / choices.SOURCE.name, {
            "int answer = row.AnswerIndex;": "int answer = row.NextIndex(cards.Count);",
            "row.Replies.Count == 0 && answer < cards.Count": "answer >= 0 && answer < cards.Count",
        })
        probe._stage(SOURCE, root / SOURCE.name, {})
        probe._stage(probe.ROOT / "ProbeExtensions.cs", root / "ProbeExtensions.cs", {})
        probe._stage(src / "Effects/CardApi.cs", root / "CardApi.cs", {
            "if (newGiveBlitz)": "ObserveTrialEntry(card);\n        if (newGiveBlitz)",
            "if (localsSeed is null)":
                "using var response = ObserveAnswer?.Invoke(ctx, programName);\n"
                "            if (localsSeed is null)",
        })
        probe._stage(probe.DRIVER, root / "LegacyProbe.cs", {
            "static class LegacyProbe": "static partial class LegacyProbe",
            "sealed class Observation(": "sealed partial class Observation(",
            "string directory = args[0];": "string directory = args[0];\n        Configure(directory, json);",
            "Inspect(db, library, result);": "Explore(db, library, result);",
            "state.CreateWithId(UnitName, side, id + 2, side.HandOf(), 0);\n"
            "            for (int i = 0; i < 4; ++i) state.CreateWithId(UnitName, side, id + 3 + i, side.DeckOf(), i);":
                "DealStock(state, side, id);",
            "var card = state.CreateWithId(name, Side.Left, Source, CardLocation.HandLeft, 1);":
                "var card = state.CreateWithId(name, Side.Left, Source, CardLocation.HandLeft, stock.Hand.Length);"
                "\n        SetUpChoice(engine, ir, card, row);\n        TrackSelection(engine, card, row);",
            "if (definition.ChooseOneOptionCount > 0 || definition.WaitForHandTarget)":
                "if (definition.ChooseOneOptionCount > 0)",
            "if (engine.Api.CanTarget(card, unit).Can)":
                "var check = engine.Api.CanTarget(card, unit);\n"
                "                    row.TargetAttempts.Add(new { id, check.Can, check.Reason });\n"
                "                    if (check.Can)",
            "row.Played = engine.PlayCard(card, target);":
                "engine.Api.ProbePlaying = true;\n            try { row.Played = engine.PlayCard(card, target); }"
                "\n            finally { engine.Api.ProbePlaying = false; }",
            "row.ChoicePending = state.StopFurtherActions;": "FinishChoice(engine, card, row);",
            'if (state.StopFurtherActions) row.Stop("choice_pending");':
                'if (row.ChoicePending) row.Stop("choice_pending");',
        })
        build = bridge.quiet_process(
            ["dotnet", "build", str(project), "-c", "Release", "--nologo", "-v:q",
             "--artifacts-path", str(root), "-p:SourceRoot=" + str(src), "-p:Scratch=" + str(root)],
            cwd=root, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if build.returncode:
            raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-2500:])
        if tree_info(home)["tree_sha256"] != signature:
            raise ValueError("构建期间选择分支来源有变化")
        atexit.register(work.cleanup)
        return root / "bin/SelectionTree/release/SelectionTree.dll"
    except BaseException:
        work.cleanup()
        raise


def _all_paths(paths):
    """An offer set must be stable and every child present at every prefix."""
    offered, selected, seen = {}, {}, set()
    for row in paths:
        seq = tuple(r["index"] for r in row["replies"])
        row["answerPath"] = list(seq)
        if not seq or seq in seen or list(seq[:len(row["planned"])]) != row["planned"]:
            return False
        seen.add(seq)
        for index, reply in enumerate(row["replies"]):
            prefix = seq[:index]
            options = offered.setdefault(prefix, reply["offers"])
            if not options or options != reply["offers"]:
                return False
            selected.setdefault(prefix, set()).add(reply["index"])
    return bool(paths) and all(selected[p] == set(range(len(offered[p]))) for p in offered)


def _audit_response(row, pool):
    if not row["played"] or not row["entryReached"]:
        return "play_not_observed"
    if row["choicePending"] or row["continuationPending"]:
        return "selection_pending"
    if not row["replies"] or len(row["queries"]) != len(row["replies"]):
        return "query_reply_mismatch"
    if row["callbackExpected"] and len(row["selectionEvents"]) != len(row["replies"]):
        return "missing_or_multiple_callbacks"
    if not row["callbackExpected"] and row["selectionEvents"]:
        return "undeclared_callback"
    consumed = set()
    for i, (query, reply) in enumerate(zip(row["queries"], row["replies"], strict=True)):
        if query["sourceId"] != 31 or reply["sourceId"] != 31 or query["queued"] != 1:
            return "unconfirmed_queue"
        if query["fn"] == "selectCardToDraw" and (query["originalNull"] or query["immediate"] != 0):
            return "unexpected_draw_return"
        selected = reply["selected"]
        if (not selected or reply["index"] not in range(len(reply["offers"]))
                or selected != reply["offers"][reply["index"]]):
            return "invalid_selection"
        name, card_id = selected["name"], selected["id"]
        kind = "hand" if query["fn"] == "selectTargetFromHand" else "deck" if query["fromDeck"] else "pool"
        if kind != reply["kind"]:
            return "unexpected_picker"
        if kind == "pool":
            if not pool or tuple(c["name"] for c in reply["offers"]) != pool:
                return "unproven_pool"
            zone = "Discard" if query["isEffect"] else "HandLeft"
            made = [c for c in row["created"] if c["id"] not in consumed and c["name"] == name
                    and c["owner"] == 1 and c["location"] == zone]
            if not made:
                return "missing_created_instance"
            card_id = made[0]["id"]
            consumed.add(card_id)
            reply["createdId"] = card_id
        if row["callbackExpected"]:
            event = row["selectionEvents"][i]
            if (not event["entryReached"] or event["instigator"] != 31 or event["name"] != name or
                    event["chosenId"] != card_id or event["subjectId"] != card_id):
                return "callback_mismatch"
        elif kind == "hand":
            return "unconfirmed_hand_selection"
        elif kind == "deck":
            if (card_id not in row["before"]["decks"][0] or card_id in row["after"]["decks"][0]
                    or card_id not in row["after"]["hands"][0]):
                return "draw_not_observed"
        else:
            zone = "discards" if query["isEffect"] else "hands"
            if card_id not in row["after"][zone][0] or card_id in row["before"][zone][0]:
                return "created_instance_not_in_zone"
    return None


def _audit(group, program, dependencies, static):
    paths = group["paths"] = group.get("paths") or []
    pool = fixed_pool(program) if isinstance(program, dict) else None
    group["fixedPool"] = list(pool or ())
    complete = _all_paths(paths) and not group.get("treeLimited")
    group["enumerationComplete"] = complete
    for row in paths:
        row.pop("paths", None)
        row.update(experimental=True, eligible=False, mode=group["mode"], treeComplete=complete,
                   repairDispatch=group["repairDispatch"], definitionSource=group["definitionSource"],
                   definitionOverrides=group["definitionOverrides"])
        row["answerPath"] = [r["index"] for r in row["replies"]]
        issue = _audit_response(row, pool)
        generated = set(row["dependencies"])
        requested = set(row["requestedSpawns"]) | set(pool or ())
        row["staticDependencies"] = sorted(static.intersection(generated | requested))
        missing = (generated - set(bridge.INERT) | requested) - dependencies - static - {row["name"]}
        if missing:
            row["missingDependencies"] = sorted(missing)
            issue = "missing_dependency"
        if not issue and not complete:
            issue = "incomplete_tree"
        row["choiceIssue"] = issue
        row["choiceVerified"] = not issue
        if issue:
            row["observedWithoutDiagnostic"] = False
            if row["ok"]:
                row.update(ok=False, status=issue)
    group["verifiedChoices"] = sum(p["choiceVerified"] for p in paths)
    group["observedChoices"] = sum(p["ok"] for p in paths)
    group["treeComplete"] = complete and group["verifiedChoices"] == len(paths)
    for row in paths:
        row["treeComplete"] = group["treeComplete"]
    if paths and complete:
        group["status"] = ("observed_choices" if group["observedChoices"] == len(paths) else
                           "partial_choices" if group["observedChoices"] else "choices_probed")


def probe_selection_tree(names, programs, home=None, seed=1, *, mode="baseline", repair_dispatch=True,
                         dependencies=(), static_dependencies=(), hand=None, deck=None,
                         max_depth=4, max_paths=64):
    """Replay short selection trees from a fresh state per path, including implicit requests."""
    names = bridge._explicit_names(names, seed)
    dependencies = set(bridge._explicit_names(dependencies, seed))
    static = set(bridge._explicit_names(static_dependencies, seed))
    if static.intersection([*names, *dependencies]):
        raise ValueError("静态依赖与源卡或可执行依赖重叠")
    if mode not in ("baseline", "selection", "damage", "bool0", "bool1", "spawn", "both"):
        raise ValueError("不支持此选择试验模式")
    if type(max_depth) is not int or type(max_paths) is not int or not (1 <= max_depth <= 8 and 1 <= max_paths <= 256):
        raise ValueError("选择分支上限不合法")
    if not names:
        return []
    hand = [bridge.INERT[1]] * 2 if hand is None else bridge._explicit_names(hand, seed)
    deck = [bridge.INERT[1]] * 4 if deck is None else bridge._explicit_names(deck, seed)
    if len(hand) > 9 or len(deck) > 10 or set(hand + deck) - {bridge.INERT[1]} - static:
        raise ValueError("需要显式且不超出测试局面容量的静态牌")
    home = bridge._home(home)
    info = tree_info(home)
    definitions = json.loads((home / "BotData/cards.live.json").read_bytes())
    if any(definitions.get(n, {}).get("name") != n for n in static):
        raise ValueError("缺少 KLink 的同名静态定义")
    driver = _build(home, info["tree_sha256"])
    rows = probe._observe(names, programs, seed, mode, repair_dispatch, driver, definitions,
                          sorted(dependencies), static,
                          scene=dict(hand=hand, deck=deck, maxDepth=max_depth, maxPaths=max_paths))
    if tree_info(home) != info:
        raise ValueError("选择分支试验期间来源发生变化")
    for group in rows:
        _audit(group, programs.get(group["name"]), dependencies, static)
    return rows
