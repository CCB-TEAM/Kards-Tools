"""Counterfactual event windows in an isolated KLink process, with synthetic peers."""
import atexit
from collections import Counter, defaultdict
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..event_scenes import probe as history
from ..experimental import events, probe
from ..flow import reachable


SOURCE = Path(__file__).with_name("EventContext.cs")
EVENTS = ("OnOtherCardPlayedFromHand", "OnEnterPlay", "OnOtherCardEnterPlay",
          "OnBeforeOtherCardPlayedFromHand", "OnEndOfTurn", "OnStartOfTurn", "OnOtherCardDestroyed")
FACTIONS = ("", "Germany", "Britain", "Japan", "Soviet", "USA", "France", "Italy",
            "Poland", "Finland", "Anzac", "Allies", "Neutral")


def context_info(home=None):
    info = history.scene_info(home)
    sources = [SOURCE, Path(__file__), Path(__file__).with_name("__init__.py")]
    digest = hashlib.sha256((info["scene_sha256"] + "".join(bridge._sha(p) for p in sources)).encode())
    return {**info, "contexts_sha256": digest.hexdigest()}


def _stimulus(fixtures, kind, faction):
    """Anonymous card with one read-only hand entry. Never an actual card's IR."""
    name = f"card_unit_kardsjj_context_{kind}_{faction.lower()}"
    if name not in fixtures:
        card = events._stimulus()
        a, d, cost = {"order": (0, 0, 2), "fighter": (4, 4, 5), "tank": (5, 6, 6),
                      "bomber": (3, 5, 4), "artillery": (2, 4, 3), "infantry": (1, 2, 2)}[kind]
        card["definition"].update(type=kind, faction=faction, attack=a, defense=d, kredits=cost,
                                  operationcost=0 if kind == "order" else 2)
        fixtures[name] = card
    return name


def _conditions(program, event):
    body = program.get("steps", [])
    if body and all("bo" in row for row in body) and event in program.get("entrypoints", {}):
        try:
            body = reachable(body, program["entrypoints"][event])
        except (ValueError, KeyError, TypeError):
            pass  # Only a fixture hint. Never taken as control-flow proof.
    encoded = json.dumps(body, ensure_ascii=False)
    calls = set(re.findall(r'"(?:fn|call|math)": "(\w+)"', encoded))
    tags = sorted(set(re.findall(r'"name": "((?:subtype|ability)\.[a-zA-Z0-9_.]+)"', encoded)))
    factions = sorted({FACTIONS[a["int"]] for step in body if step.get("fn") == "EnumCompareFaction"
                       for a in step.get("args", []) if type(a.get("int")) is int and 0 < a["int"] < len(FACTIONS)})
    return calls, tags, factions


@lru_cache(maxsize=2)
def _profiles(home, table_hash, definition_hash):
    """The checked KLink tag table supplies fixture hints only, never source IR."""
    table = (home / "KLink.Bot/Effects/GameplayTagTable.cs").read_bytes()
    cards = (home / "BotData/cards.live.json").read_bytes()
    if hashlib.sha256(table).hexdigest() != table_hash or hashlib.sha256(cards).hexdigest() != definition_hash:
        raise ValueError("标签或静态定义变化")
    definitions = json.loads(cards)
    result = defaultdict(Counter)
    for key, names in re.findall(r'\["(card_\w+)"\] = \[([^\]]+)\],', table.decode("utf8")):
        data = definitions.get(key, {})
        kind, nation = data.get("type"), data.get("faction")
        if kind not in ("infantry", "fighter", "tank", "order", "bomber", "artillery") or nation not in FACTIONS[1:]:
            continue
        for tag in re.findall(r'"([\w.]+)"', names):
            result[tag][kind, nation] += 1
    return {tag: [profile for profile, n in pairs.most_common()] for tag, pairs in result.items()}


def _plans(event, program, fixtures, profiles):
    op = events.STIMULI[event]
    definition = program.get("definition", {})
    kind = definition.get("type")
    faction = definition.get("faction")
    nation = faction if faction in FACTIONS[1:] else "USA"
    calls, tags, factions = _conditions(program, event)
    plans = []

    def add(label, *, other="infantry", side=False, left=False, tag=None, keyword=None,
            scene="reference", bench=False, front=0, hurt=False, method=3, country=nation):
        if op == "play":
            if label == "reference":
                fixtures[events.STIMULUS] = events._stimulus()
                stimulus = events.STIMULUS
            else:
                stimulus = _stimulus(fixtures, other, country)
        else:
            stimulus = None
        peers = ["fighter", "artillery", "tank", "infantry", "bomber", "order"]
        board = [_stimulus(fixtures, t, country) for t in peers] if bench else []
        tagged = _stimulus(fixtures, other, country) if tag else None
        plans.append(dict(label=label, scene=scene, opposite=side, other=stimulus, left=left,
                          tag=tag, taggedFixture=tagged, keyword=keyword, method=method,
                          bench=board, wounded=hurt, front=front))

    add("reference")
    if op == "play":
        add("tank", other="tank")
        add("enemy_tank", other="tank", side=True)
        add("fighter", other="fighter")
        add("enemy_fighter", other="fighter", side=True)
        add("left", left=True)
        add("guard", keyword="Guard")
        if event != "OnOtherCardEnterPlay":
            add("order_left", other="order", left=True)
            add("enemy_order_left", other="order", side=True, left=True)
        if calls & {"IsLocatedInHand", "IsLocatedInHandOrDeck"}:
            add("hand_tank", scene="in_hand", other="tank")
            add("hand_enemy_order", scene="in_hand", other="order", side=True)
        if calls & {"IsBomber", "IsAirUnit", "GetAirUnits", "IsPlane"}:
            add("bomber", other="bomber")
        if calls & {"HasBond", "getHasBond"}:
            add("bond", keyword="Bond")
        if calls & {"getHasAlpine", "HasAlpine"}:
            add("alpine", keyword="Alpine")
        if "GetCombatKeywords" in calls:
            add("blitz", keyword="Blitz", other="tank")
        for f in sorted(set(factions) - {nation}):
            add("nation_" + f.lower(), country=f)
    else:
        add("own_front", bench=True, front=1)
        add("enemy_front", bench=True, front=2)
        add("wounded", bench=True, front=1, hurt=True, keyword="Guard")
        if op == "enter":
            add("method6", method=6)
            add("from_hand_mixed", scene="from_hand", bench=True, front=1)
        else:
            add("active_enemy", bench=True, front=2, side=True)
            if "IsLocatedInHand" in calls or kind == "order":
                add("hand_mixed", bench=True, scene="in_hand", front=1)
        if calls & {"getHasAlpine", "HasAlpine"}:
            add("alpine", bench=True, front=1, keyword="Alpine")
        if "GetCombatKeywords" in calls:
            add("blitz", bench=True, front=1, keyword="Blitz")
    for tag in tags:
        available = [(kind, country) for kind, country in profiles.get(tag, ())
                     if event != "OnOtherCardEnterPlay" or kind != "order"]
        if available:
            t, country = min(available, key=lambda p: p[1] != nation)
            add(t + "_" + tag, tag=tag, other=t, country=country,
                bench=op != "play", front=1 if op != "play" else 0)
    return plans


def contexts_for(event, program, home=None):
    if event not in EVENTS:
        raise ValueError("未核对的事件")
    home = bridge._home(home)
    profiles = _profiles(home, bridge._sha(home / "KLink.Bot/Effects/GameplayTagTable.cs"),
                         bridge._sha(home / "BotData/cards.live.json"))
    return tuple(plan["label"] for plan in _plans(event, program, {}, profiles))


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, signature):
    work = TemporaryDirectory(prefix="KardsJJ-EventContexts-")
    try:
        root = Path(work.name)
        src = home / "KLink.Bot"
        project = root / "EventContext.csproj"
        probe._stage(probe.ROOT / "Experimental.csproj", project, {
            "ProbeExtensions.cs": "EventContext.cs;EventProbe.cs;EventScene.cs;ProbeExtensions.cs"})
        history._stage_events(root)
        probe._stage(root / events.SOURCE.name, root / events.SOURCE.name, {
            "var card = SetUpBoard(state, name, definition.IsOrder);":
                "var card = PrepareContext(engine, name, definition.IsOrder, row);",
            'if (Operation == "play")\n            state.CreateWithId("card_unit_kardsjj_observer_stimulus", '
            'state.ActiveSide, 32, state.ActiveSide.HandOf(), state.Hand(state.ActiveSide).Count);':
                'engine.Api.OmitWindowBody = row.ControlOnly;',
            'row.Stimulus = "MatchEngine.ExecuteOnEnterPlayEvents(31, 3)";':
                'row.Stimulus = $"MatchEngine.ExecuteOnEnterPlayEvents(31, {Current.Method})";',
            "engine.ExecuteOnEnterPlayEvents(card, 3);": "engine.ExecuteOnEnterPlayEvents(card, Current.Method);",
            "var countersBefore = CaptureCounters(state);":
                "row.SeedAtWindow = state.Random.Seed;\n"
                "            row.CursorAtWindow = state.Random.ConsumedCount;\n"
                "            row.WindowCards = CardsDigest(state);\n"
                "            var countersBefore = CaptureCounters(state);",
            "row.SceneAfter = Snapshot(state, card);":
                "row.SceneAfter = Snapshot(state, card);\n            row.SettledCards = CardsDigest(state);",
        })
        probe._stage(history.SOURCE, root / history.SOURCE.name, {
            'static bool Opposing => SceneName is "opponent" or "opponent_order";':
                "static bool Opposing => Current.Opposite;",
        })
        probe._stage(SOURCE, root / SOURCE.name, {})
        probe._stage(probe.ROOT / "ProbeExtensions.cs", root / "ProbeExtensions.cs", {})
        probe._stage(src / "Effects/CardApi.cs", root / "CardApi.cs", {
            'var program = library?.FindProgram(card.Definition.Name, "OnPlayedFromHand");\n'
            "        if (program is not null)\n        {\n            Vm.Run(program, ctx);":
                'var program = library?.FindProgram(card.Definition.Name, "OnPlayedFromHand");\n'
                "        if (program is not null)\n        {\n            ObserveHistoryPlay?.Invoke(card);\n"
                "            Vm.Run(program, ctx);",
            "if (localsSeed is null)":
                "using var window = ObserveWindow?.Invoke(ctx, programName);\n"
                "            if (window is not null && OmitWindowBody) return;\n"
                "            if (localsSeed is null)",
        })
        probe._stage(probe.DRIVER, root / "LegacyProbe.cs", {
            "static class LegacyProbe": "static partial class LegacyProbe",
            "sealed class Observation(": "sealed partial class Observation(",
            "public string Name => name;": "public string Name => name;\n        " + probe.CREATION_LIST,
            "string directory = args[0];": 'string directory = args[0];\n        LoadEvent(directory);\n'
                "        LoadContexts(directory, json);",
            "Inspect(db, library, result);": "InspectContexts(db, library, result);",
            "row.CanPlay != true || !row.Played || row.ChoicePending":
                "!row.StimulusAccepted || row.DispatchCount != 1 || row.ChoicePending",
        })
        build = bridge.quiet_process(
            ["dotnet", "build", str(project), "-c", "Release", "--nologo", "-v:q",
             "--artifacts-path", str(root), "-p:SourceRoot=" + str(src), "-p:Scratch=" + str(root)],
            cwd=root, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if build.returncode:
            raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-2500:])
        if context_info(home)["contexts_sha256"] != signature:
            raise ValueError("构建期间事件验证来源有变化")
        atexit.register(work.cleanup)
        return root / "bin/EventContext/release/EventContext.dll"
    except BaseException:
        work.cleanup()
        raise


def _annotate(row, group, event):
    row.update(scene=row["context"], event=event, experimental=True, eligible=False)
    for field in ("definitionSource", "definitionOverrides", "mode", "repairDispatch"):
        row[field] = group[field]
    for prefix in ("", "setup"):
        setup = bool(prefix)
        generated = set(row["setupDependencies" if setup else "dependencies"])
        requested = set(row["setupRequested" if setup else "requestedSpawns"])
        # A temporary board card cannot satisfy a generated dependency.
        missing = (generated - set(bridge.INERT) | requested) - {row["name"]}
        row["setupMissingDependencies" if setup else "missingDependencies"] = sorted(missing)
    if row["unverifiedDependencies"] or row["setupMissingDependencies"] or row["missingDependencies"]:
        row["observedWithoutDiagnostic"] = False
        if row["ok"]:
            row.update(ok=False, status="unverified_dependency")
    if control := row.get("control"):
        _annotate(control, group, event)
    row.pop("samples", None)


def probe_contexts(names, programs, home=None, seed=1, *, event=EVENTS[0],
                   contexts=None, mode="baseline", repair_dispatch=True):
    """Run only the explicit subjects. Every context starts from a fresh engine."""
    if event not in EVENTS or mode not in ("baseline", "damage", "bool0", "bool1", "display0", "display1"):
        raise ValueError("未审核的事件或输出试验模式")
    names = bridge._explicit_names(names, seed)
    if not names:
        return []
    if len(set(names)) != len(names):
        raise ValueError("重复的源卡")
    if contexts is not None:
        contexts = bridge._explicit_names(contexts, seed)
        if not contexts or len(set(contexts)) != len(contexts):
            raise ValueError("测试局面为空或重复")
    home = bridge._home(home)
    info = context_info(home)
    definitions = json.loads((home / "BotData/cards.live.json").read_bytes())
    profiles = _profiles(home, bridge._sha(home / "KLink.Bot/Effects/GameplayTagTable.cs"), info["cards_sha256"])
    fixtures, plans = {}, {}
    for name in names:
        candidate = programs.get(name)
        candidates = _plans(event, candidate if isinstance(candidate, dict) else {}, fixtures, profiles)
        if contexts is not None:
            lookup = {p["label"]: p for p in candidates}
            if set(contexts) - lookup.keys():
                raise ValueError("与事件条件不符的测试局面")
            candidates = [lookup[label] for label in contexts]
        plans[name] = candidates
    if set(fixtures) & (programs.keys() | definitions.keys() | set(names)):
        raise ValueError("匿名测试卡名称冲突")
    driver = _build(home, info["contexts_sha256"])
    result = probe._observe(names, {**programs, **fixtures}, seed, mode, repair_dispatch, driver, definitions,
                            sorted(fixtures), set(), event=(event, events.STIMULI[event], "reference"), scene=plans)
    for group in result:
        group["event"] = event
        samples = group.get("samples") or []
        group["samples"] = samples
        expected = plans[group["name"]]
        if samples and [x["context"] for x in samples] != [x["label"] for x in expected]:
            raise ValueError("事件局面次序不符")
        for sample in samples:
            _annotate(sample, group, event)
    if context_info(home) != info:
        raise ValueError("事件验证期间来源发生变化")
    return result
