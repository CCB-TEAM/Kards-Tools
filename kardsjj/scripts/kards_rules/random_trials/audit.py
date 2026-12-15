"""Independent arithmetic and ordered-zone checks for the instrumented KLink version."""
from struct import pack, unpack


def _int32(n):
    return (n + 2**31) % 2**32 - 2**31


def _single(x):
    return unpack("<f", pack("<f", x))[0]


def roll(seed, low, high):
    """One inclusive KLink stream range with signed Int32 and Single arithmetic."""
    width = _int32(high - low + 1)
    if width <= 0:
        return seed, low, 0
    seed = (seed * 196314165 + 907633515) & 0xFFFFFFFF
    fraction = (seed >> 9) / (1 << 23)
    return seed, _int32(low + int(_single(fraction * _single(width)))), 1


def _padded(event, ranges):
    count = event["emptyConsume"]
    samples = ranges[-(count + 2):]
    return (1 <= count <= 10 and len(samples) == count + 2
            and samples[0]["cursorBefore"] == event["cursorBefore"]
            and (samples[0]["min"], samples[0]["max"], samples[0]["value"]) == (1, 10, count)
            and all((r["min"], r["max"]) == (0, 1) for r in samples[1:-1])
            and (samples[-1]["min"], samples[-1]["max"], samples[-1]["value"])
            == (event["minimum"], event["maximum"], event["value"])
            and samples[-1]["cursorAfter"] == event["cursorAfter"])


def _shuffle(event, ranges):
    items = list(event["before"])
    if not items:
        return not event["after"] and event["cursorBefore"] == event["cursorAfter"]
    samples = ranges[-len(items):]
    if (len(samples) != len(items) or None in items or samples[0]["cursorBefore"] != event["cursorBefore"]
            or samples[-1]["cursorAfter"] != event["cursorAfter"]):
        return False
    for pos, r in enumerate(samples):
        if (r["min"], r["max"]) != (pos, len(items) - 1):
            return False
        other = r["value"]
        if not pos <= other < len(items):
            return False
        items[pos], items[other] = items[other], items[pos]
    return items == event["after"]


def _draw(event):
    before, chosen = event["deckBefore"], event["chosenId"]
    if (not before or len(set(before)) != len(before) or chosen not in before
            or event["handSide"] not in (1, 2) or event["deckSide"] not in (1, 2)
            or event["handCount"] < 0 or event["full"] is not (event["handCount"] >= 9)):
        return False
    requested = event["selectedId"]
    if chosen != (before[0] if requested is None else requested):
        return False
    if event["deckAfter"] != [card for card in before if card != chosen]:
        return False
    if event["full"]:
        return event["location"] == "Discard" and chosen not in event["handAfter"]
    return (event["location"] == {1: "HandLeft", 2: "HandRight"}[event["handSide"]]
            and event["handAfter"].count(chosen) == 1)


def _pool(event, previous, ranges):
    original = event["input"]
    priority = [c for c in original if c["priority"] and not event["skipPriority"]]
    options = priority or original
    index = event["index"]
    if (not original or type(index) is not int or not 0 <= index < len(options) or options != event["effective"]
            or options[index] != event["chosen"] or previous.get("kind") != "padded"
            or (previous["minimum"], previous["maximum"], previous["value"]) != (0, len(options) - 1, index)
            or any(previous[k] != event[k] for k in ("cursorBefore", "cursorAfter"))
            or ranges[-(previous["emptyConsume"] + 2)]["seedBefore"] != event["seedBefore"]
            or ranges[-1]["seedAfter"] != event["seedAfter"]):
        return None
    # A matching zone proves the list in this constructed state only. A
    # filtered, duplicated or external list cannot prove a full-pool query.
    zones = [key for key, values in event["zones"].items() if values == original
             and len({c["id"] for c in values}) == len(values) and all(c["id"] > 0 for c in values)]
    return dict(index=index, chosenId=options[index]["id"], inputCount=len(original),
                effectiveCount=len(options), matchingZones=zones)


def audit_random(row):
    """Audit arithmetic, candidate-list integrity and draws independently of rule grading."""
    trace = row.get("randomTrace", [])
    issues, ranges, pools, draws = [], [], [], []
    shuffles, padded = 0, 0
    if row.get("randomTruncated") or row.get("truncated"):
        issues.append("trace_truncated")
    if trace:
        try:
            seed, cursor, previous = row["seed"], 0, {}
            if (type(seed) is not int or not 0 <= seed < 2**32
                    or (row["seedBefore"], row["cursorBefore"]) != (seed, cursor)):
                issues.append("preloaded_stream")
            for event in trace:
                kind = event["kind"]
                if kind == "range":
                    if any(type(event[k]) is not int or _int32(event[k]) != event[k] for k in ("min", "max", "value")):
                        issues.append("invalid_range")
                    if (event["seedBefore"], event["cursorBefore"]) != (seed, cursor):
                        issues.append("stream_gap")
                    seed, value, used = roll(seed, event["min"], event["max"])
                    cursor += used
                    if (event["seedAfter"], event["cursorAfter"], event["value"]) != (seed, cursor, value):
                        issues.append("range_mismatch")
                    ranges.append(event)
                elif kind == "padded":
                    if previous.get("kind") != "range" or not _padded(event, ranges):
                        issues.append("padding_mismatch")
                    padded += 1
                elif kind == "pool":
                    pool = _pool(event, previous, ranges)
                    if pool is None:
                        issues.append("pool_or_index_mismatch")
                    else:
                        pools.append(pool)
                elif kind == "shuffle":
                    if ((event["before"] and previous.get("kind") != "range") or not _shuffle(event, ranges)):
                        issues.append("shuffle_mismatch")
                    shuffles += 1
                elif kind == "draw":
                    if not _draw(event):
                        issues.append("draw_mismatch")
                    draws.append(event["chosenId"])
                else:
                    issues.append("unknown_trace_event")
                previous = event
            if (row["seedAfter"], row["cursorAfter"]) != (seed, cursor):
                issues.append("stream_tail_mismatch")
        except (TypeError, ValueError, KeyError, IndexError, OverflowError):
            issues.append("invalid_trace")
    elif row.get("cursorAfter", 0) != row.get("cursorBefore", 0):
        issues.append("missing_trace")
    methods = {c.partition("(")[0] for c in row.get("calls", [])}
    external = sorted(methods & {"Forecast", "GetAllForecastCards", "GetAllActiveStaticCards",
                                 "GetAllStaticCards", "GetChooseSpawnCards"})
    interactive = sorted(methods & {"selectTargetFromHand", "selectTargetFromDeck", "selectCardToDraw", "WhichChooseOne"})
    full = bool(pools) and not issues and not external and not interactive and not row.get("missingDependencies")
    return dict(issues=sorted(set(issues)), traceConsistent=bool(trace) and not issues,
                streamVerified=bool(ranges) and not issues, drawVerified=bool(draws) and not issues,
                ranges=len(ranges), padded=padded, shuffles=shuffles, pools=pools, draws=draws,
                externalQueries=external, choiceQueries=interactive,
                fullZonePools=full and all(p["matchingZones"] for p in pools))
