"""Observe local KLink's real PRNG, candidate lists, deck order and draw destinations."""
import atexit
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..experimental import probe
from .audit import audit_random


SOURCE = Path(__file__).with_name("RandomProbe.cs")


def random_info(home=None):
    home = bridge._home(home)
    inputs = (SOURCE, Path(__file__), SOURCE.with_name("audit.py"), probe.DRIVER,
              probe.ROOT / "Experimental.csproj", probe.ROOT / "ProbeExtensions.cs",
              Path(probe.__file__), Path(bridge.__file__))
    digest = hashlib.sha256("".join(bridge._sha(p) for p in inputs).encode()).hexdigest()
    return {"kernel_source": probe._source_sha(home), "random_sha256": digest,
            "cards_sha256": bridge.kernel_info(home)["cards_sha256"]}


def _stage_engine(src, root):
    probe._stage(src / "Engine/UeRandomStream.cs", root / "UeRandomStream.cs", {
        "public sealed class UeRandomStream": "public sealed partial class UeRandomStream",
        "return range <= 0 ? min : unchecked(min + (int)(GetFraction() * range));":
            """uint seedBefore = Seed;
        long cursorBefore = ConsumedCount;
        int value = range <= 0 ? min : unchecked(min + (int)(GetFraction() * range));
        TrialLog?.Invoke(new { kind = "range", seedBefore, cursorBefore, min, max, value,
                               seedAfter = Seed, cursorAfter = ConsumedCount });
        return value;""",
        "int last = list.Count - 1;": """var before = TrialLog == null ? null : Items(list);
        long cursorBefore = ConsumedCount;
        int last = list.Count - 1;""",
        "if (i != j)\n            {\n                (list[i], list[j]) = (list[j], list[i]);\n            }\n        }":
            """if (i != j)
            {
                (list[i], list[j]) = (list[j], list[i]);
            }
        }
        TrialLog?.Invoke(new { kind = "shuffle", before, after = Items(list),
                               cursorBefore, cursorAfter = ConsumedCount });""",
    })
    probe._stage(src / "Engine/MatchEngine.cs", root / "MatchEngine.cs", {
        f'FireSubAction("ZActionDrawCardFromDeck", DrawValues({full}));':
            f'FireSubAction("ZActionDrawCardFromDeck", DrawValues({full}));\n'
            f'        LogDraw(side, handSide, selectedCardId, deck, card, preQtyInHand, {full});'
        for full in ("true", "false")
    })
    probe._stage(src / "Effects/CardApi.cs", root / "CardApi.cs", {
        "if (newGiveBlitz)": "ObserveTrialEntry(card);\n        if (newGiveBlitz)",
        "int emptyConsume = State.Random.RandRange(1, 10);":
            """long cursor = State.Random.ConsumedCount;
        int emptyConsume = State.Random.RandRange(1, 10);""",
        "return State.Random.RandRange(minimum, maximum);":
            """int value = State.Random.RandRange(minimum, maximum);
        _engine.TrialLog?.Invoke(new { kind = "padded", minimum, maximum, emptyConsume, value,
                                   cursorBefore = cursor, cursorAfter = State.Random.ConsumedCount });
        return value;""",
        "CardInstance picked = selectionPool[index];":
            "CardInstance picked = selectionPool[index];\n"
            "        LogPool(pool, selectionPool, skipCustomAlways, index, seedBefore, cursorBefore);",
    })


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, signature):
    work = TemporaryDirectory(prefix="KardsJJ-Random-")
    try:
        root = Path(work.name)
        src = home / "KLink.Bot"
        project = root / "RandomProbe.csproj"
        probe._stage(probe.ROOT / "Experimental.csproj", project, {
            "$(SourceRoot)/Effects/CardApi.cs":
                "$(SourceRoot)/Effects/CardApi.cs;$(SourceRoot)/Engine/MatchEngine.cs;$(SourceRoot)/Engine/UeRandomStream.cs",
            "ProbeExtensions.cs": "RandomProbe.cs;MatchEngine.cs;UeRandomStream.cs;ProbeExtensions.cs",
        })
        _stage_engine(src, root)
        probe._stage(SOURCE, root / SOURCE.name, {})
        probe._stage(probe.ROOT / "ProbeExtensions.cs", root / "ProbeExtensions.cs", {})
        probe._stage(probe.DRIVER, root / "LegacyProbe.cs", {
            "static class LegacyProbe": "static partial class LegacyProbe",
            "sealed class Observation(": "sealed partial class Observation(",
            "string directory = args[0];": "string directory = args[0];\n        ConfigureRandom(directory, json);",
            "Inspect(db, library, result);": "ObserveSeeds(db, library, result);",
            "state.CreateWithId(UnitName, side, id + 2, side.HandOf(), 0);\n"
            "            for (int i = 0; i < 4; ++i) state.CreateWithId(UnitName, side, id + 3 + i, side.DeckOf(), i);":
                "FillStock(state, side, id);",
            "var card = state.CreateWithId(name, Side.Left, Source, CardLocation.HandLeft, 1);":
                "var card = state.CreateWithId(name, Side.Left, Source, CardLocation.HandLeft, settings.Hand.Length);",
            "var engine = Scene(db, row.Seed);": "var engine = Scene(db, row.Seed);\n        BeginTrial(engine, row);",
            "row.Played = engine.PlayCard(card, target);":
                "engine.Api.ProbePlaying = true;\n            try { row.Played = engine.PlayCard(card, target); }"
                "\n            finally { engine.Api.ProbePlaying = false; }",
            "row.After = Snapshot(state, card);":
                "row.After = Snapshot(state, card);\n            row.SeedAfter = state.Random.Seed;"
                "\n            row.CursorAfter = state.Random.ConsumedCount;",
        })
        build = bridge.quiet_process(
            ["dotnet", "build", str(project), "-c", "Release", "--nologo", "-v:q",
             "--artifacts-path", str(root), "-p:SourceRoot=" + str(src), "-p:Scratch=" + str(root)],
            cwd=root, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if build.returncode:
            raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-2400:])
        if random_info(home)["random_sha256"] != signature:
            raise ValueError("构建期间随机试验来源有变化")
        atexit.register(work.cleanup)
        return root / "bin/RandomProbe/release/RandomProbe.dll"
    except BaseException:
        work.cleanup()
        raise


def probe_random(names, programs, home=None, *, seeds=(0, 1, 2, 3), mode="baseline",
                 repair_dispatch=True, dependencies=(), static_dependencies=(), hand=None, deck=None):
    """Return one sample per explicit 32-bit KLink seed. No live-client probability claims."""
    seeds = list(seeds)
    if not seeds or any(type(s) is not int or not 0 <= s < 2**32 for s in seeds):
        raise ValueError("随机试验请使用无符号 32 位种子")
    names = bridge._explicit_names(names, seeds[0])
    dependencies = set(bridge._explicit_names(dependencies, seeds[0]))
    static = set(bridge._explicit_names(static_dependencies, seeds[0]))
    if static.intersection([*names, *dependencies]):
        raise ValueError("静态依赖与源卡或可执行依赖重叠")
    if mode not in ("baseline", "damage", "bool0", "bool1", "counters", "spawn", "both"):
        raise ValueError("不支持此随机试验模式")
    hand = [bridge.INERT[1]] if hand is None else bridge._explicit_names(hand, seeds[0])
    deck = [bridge.INERT[1]] * 4 if deck is None else bridge._explicit_names(deck, seeds[0])
    # The left player's 9th hand slot is reserved for the source card.
    if len(hand) > 8 or len(deck) > 10 or set(hand + deck) - {bridge.INERT[1]} - static:
        raise ValueError("需要显式且不超出局面容量的静态牌")
    if not names:
        return []
    home = bridge._home(home)
    info = random_info(home)
    definitions = json.loads((home / "BotData/cards.live.json").read_bytes())
    if any(definitions.get(n, {}).get("name") != n for n in static):
        raise ValueError("缺少 KLink 同名静态定义")
    driver = _build(home, info["random_sha256"])
    groups = [dict(name=n, samples=[], experimental=True, eligible=False, mode=mode) for n in names]
    # _observe owns the card batches. Re-partitioning them here would change
    # the visible registry for effects querying all cards.
    width = max(1, min(8, 256 // len(names)))
    for start in range(0, len(seeds), width):
        batch = seeds[start:start + width]
        out = probe._observe(names, programs, batch[0], mode, repair_dispatch, driver, definitions,
                             sorted(dependencies), static, scene=dict(hand=hand, deck=deck, seeds=batch))
        for i, group in enumerate(out):
            samples = group.get("samples") or [
                bridge._single_failure(group["name"], s, group["status"], group.get("error")) for s in batch]
            if [row["seed"] for row in samples] != batch:
                raise ValueError("随机种子对应关系不一致")
            for row in samples:
                row.pop("samples", None)
                row.update(experimental=True, eligible=False, mode=mode, repairDispatch=repair_dispatch,
                           definitionSource=group["definitionSource"], definitionOverrides=group["definitionOverrides"])
                generated = set(row.get("dependencies", ())) - set(bridge.INERT)
                needed = generated | set(row.get("requestedSpawns", ()))
                row["staticDependencies"] = sorted(needed & static)
                row["missingDependencies"] = sorted(needed - dependencies - static - {row["name"]})
                if row["missingDependencies"]:
                    row["observedWithoutDiagnostic"] = False
                    if row["ok"]:
                        row.update(ok=False, status="missing_dependency")
                row["randomAudit"] = audit_random(row)
                groups[i]["samples"].append(row)
    if random_info(home) != info:
        raise ValueError("随机试验期间来源发生变化")
    return groups
