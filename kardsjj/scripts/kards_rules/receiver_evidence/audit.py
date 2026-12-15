"""Build paired VM controls and predict the receipt independently.

Deliberately distinguish the current receiver from the source, the controller,
the event and an unrelated target. No turn, AI or player action runs here.
"""
from collections import Counter

from ..bytecode import require
from ..storage import canonical, digest
from .sites import ABILITY, ACTIVE, LIBRARY, LOCATION, LOOKUP, OPPOSITE, SIDE, SIGNATURES, TARGET, TYPES, ZONES
from . import _driver


def _ref(n):
    return {"id": n} if n else None


def _piece(side, high):
    return dict(owner=side, kind="infantry", zone=8, high=high)


def _read(fn, card, side):
    high, kind, zone = card["high"], card["kind"], card["zone"]
    if fn in TYPES:
        return kind in TYPES[fn]
    if fn == "IsSameSideUnit":
        return kind in TYPES["IsUnit"] and card["owner"] == side
    if fn in ZONES:
        return {"IsLocatedOnBoard": zone in (5, 6, 7) and kind != "location",
                "IsLocatedInHand": zone in (3, 4), "IsLocatedInDeck": zone in (1, 2)}[fn]
    if fn == "IsVeteran":
        return high
    return {"getTotalKreditCost": 99 if high else 1, "getAndDecryptKredit": 103 if high else 1,
            "getTotalAttack": 7 if high else 2, "getTotalDefense": 9 if high else 3,
            "getTotalOperationCost": 4 if high else 1}[fn]


def _side_result(fn, side, active, args):
    base = 1 if side == 1 else 41
    if fn == ACTIVE:
        return side == active
    if fn == LOCATION:
        return [_ref(base), base]
    if fn == "GetSupportLineLocationBySide":
        return 4 + side
    if fn == "GetCardsOnBoardBySide":
        return [_ref(base + 1)] if args[1] else [_ref(base), _ref(base + 1)]
    if fn == "GetCardsInHandBySide":
        return [_ref(base + 2)]
    if fn == "GetDeckByside":
        return [base + 3]
    raise ValueError("unknown_side_query")


def _scene(site, block, owner, mode):
    guard = site.get("guard")
    row = block[2] if guard else block[0]
    fn, form = row["fn"], site["argument"]
    positive, absent = mode == "positive", mode == "absent"
    explicit = site["receiver"] in ("formal", "local", "instance")
    source = _piece(owner, not positive if explicit else positive)
    other = _piece(owner if positive else 3 - owner, positive)
    bindings, values = {}, {}
    active = owner
    current = override = self_giver = other_giver = 0
    attribute = None
    if fn in TYPES:
        yes = TYPES[fn][0]
        no = "infantry" if "infantry" not in TYPES[fn] else "order"
        for card in (source, other):
            card["kind"] = yes if card["high"] else no
    if fn in ZONES:
        for card in (source, other):
            if card["high"]:
                card["zone"] = {"IsLocatedOnBoard": 4, "IsLocatedInHand": 2, "IsLocatedInDeck": 0}[fn] + card["owner"]
    if fn == "IsSameSideUnit":
        source["kind"] = "order"

    def bind(arg, kind, value):
        key = (arg["scope"], arg["var"])
        record = dict(scope=key[0], var=key[1], type=kind, value=value)
        require(bindings.setdefault(key, record) == record, "ambiguous_seed")

    def record(step, receiver, args, output):
        calls.append(dict(fn=step["fn"], recv=_ref(receiver), args=args, handled=True, result=output))
        if output is None:
            return
        parts = output if len(step["outs"]) > 1 else [output]
        for param, value in zip(step["outs"], parts, strict=True):
            stores.append(dict(slot=param["slot"], value=value))
            values[param["slot"]] = value

    calls, stores, used = [], [], []
    event = fn == OPPOSITE and site["origin"] == "event_0"
    recv = 31 if site["receiver"] in ("library", "self") else None
    if explicit:
        recv = None if absent else 51
        if not event and guard != TARGET:
            bind(row["recv"], "ref", recv or 0)
    args = [a.get("bool") for a in row["args"]]
    side = None
    if fn in SIDE:
        k = SIGNATURES[fn].index("side")
        arg = row["args"][k]
        if form in ("self_side", "self_originalSide"):
            side = owner
        elif form == "literal_side":
            side = arg["int"]
        elif form in ("object_side", "object_originalSide"):
            bind(arg["ctx"], "ref", 51)
            side = other["owner"]
        else:
            require(form in ("local_side", "formal_side", "instance_side"), "ambiguous_side")
            side = 3 - owner
            bind(arg, "int", side)
        args[k] = side
        if fn == ACTIVE:
            active = side if positive else 3 - side
    warning = alternate = alternative = None
    rejected = mode == "guard_reject"
    if guard == ABILITY:
        attribute, self_giver, other_giver = block[0]["args"][0]["str"], 61, 61 if rejected else 31
        used.append(51)
        record(block[0], 51, [attribute, 31, None], not rejected)
    elif guard == TARGET:
        current, override = (0, 0) if rejected else (61, 51)
        record(block[0], 31, [_ref(31), None, None], [not rejected, _ref(override)])
    if fn == OPPOSITE:
        # Predict the pinned implementation and the explicit-receiver reading
        # separately; their disagreement alone does not establish client truth.
        value = 3 - owner
        if explicit and not rejected:
            require(len(block) == (4 if guard else 2), "missing_consumer")
            alternate = 3 - other["owner"]
    elif fn == TARGET:
        args[0] = _ref(31)
        current, override = (61, 51) if positive else (0, 0) if absent else (51, 0)
        value = [not absent, _ref(override or current)]
    elif fn == LOOKUP:
        number = 51 if positive else 404 if absent else 31
        arg = row["args"][0]
        if form == "object_cardID":
            bind(arg["ctx"], "ref", 0 if absent else number)
            if absent:
                number = None
        elif form == "id_array_first":
            bind(arg["args"][0], "list", number)
        else:
            require(form in ("local_id", "formal_id", "instance_id"), "ambiguous_id")
            bind(arg, "int", number)
        args[0] = number
        value = _ref(number) if not absent else None
        if absent:
            # The current VM does not write a single output when lookup returns
            # null. Seed the old value to detect this even if it is still usable.
            bind(row["args"][1], "ref", 61)
            values[row["outs"][0]["slot"]] = _ref(61)
            warning = "missing_id_retained_output"
    elif fn in LIBRARY or fn == ACTIVE:
        value = _side_result(fn, side, active, args)
    else:
        if fn == "IsSameSideUnit":
            other["owner"] = 3 - side if mode == "negative" else side
            if mode == "nonunit":
                other["kind"] = "order"
        subject = recv or 31
        used.append(subject)
        if fn == ABILITY:
            attribute = row["args"][0]["str"]
            args[:2] = [attribute, 31]
            self_giver = 31 if source["high"] else 61
            other_giver = 31 if other["high"] else 61
            value = (self_giver if subject == 31 else other_giver) == 31
        else:
            value = _read(fn, source if subject == 31 else other, side)
        if absent:
            warning = "null_receiver_read_self"
    if not rejected:
        record(row, recv, args, value)
    conflict = None
    if alternate is not None:
        nxt = block[-1]
        if nxt["op"] == "set":
            actual, changed = value == owner, alternate == owner
            values[nxt["dst"]] = actual
        else:
            method = nxt["fn"]
            passed = [value, None] if method == ACTIVE else [None, None, value]
            actual = _side_result(method, value, active, passed)
            changed = _side_result(method, alternate, active, passed)
            record(nxt, None if method == ACTIVE else 31, passed, actual)
        alternative = dict(side=alternate, value=changed)
        if alternate != value:
            require(canonical(actual) != canonical(changed), "insensitive_consumer")
            conflict = dict(owner=owner, other=other["owner"], observed_side=value, receiver_side=alternate,
                            observed=actual, receiver_result=changed)
    key = "q" + site["shape"]
    scene = dict(key=key, active=active, self=source, other=other, current=current, override=override,
                 event=event, bindings=list(bindings.values()), capture=list(values),
                 attribute=attribute, self_giver=self_giver, other_giver=other_giver,
                 compare=site.get("consumer") if not rejected else None)
    pcs = [s["i"] for s in block] + [block[-1]["i"] + 1]
    if rejected:
        pcs = pcs[:2] + ([block[1]["to"]] if guard == TARGET else [])
    expected = dict(key=key, pcs=pcs, alternative=alternative,
                    calls=calls, stores=stores, used=used, result=values)
    return scene, expected, warning, conflict


def controls(site, block):
    fn = site["method"]
    skip = 2 if site.get("guard") else 0
    require(fn in SIGNATURES and block[skip]["fn"] == fn and block[skip]["op"] == "call", "unverified_shape")
    require(len(block) == 1 or len(block) == skip + 2 and fn == OPPOSITE
            and (block[-1].get("fn") in (ACTIVE, LOCATION) or block[-1]["op"] == "set"), "unverified_chain")
    modes = ["positive", "negative"]
    if (fn in (TARGET, LOOKUP)
            or site["receiver"] in ("local", "formal", "instance") and fn not in (OPPOSITE, ACTIVE)):
        modes.append("absent")
    if fn == "IsSameSideUnit":
        modes.append("nonunit")
    if skip:
        modes.append("guard_reject")
    return [_scene(site, block, owner, mode) for owner in (1, 2) for mode in modes]


def compare(first, repeat, expected, seed):
    require(canonical(first) == canonical(repeat), "nondeterministic")
    require("error" not in first, "kernel_exception")
    for key, val in expected.items():
        require(canonical(first.get(key)) == canonical(val), "mismatch:" + key)
    health = dict(seed=seed & 0xffffffff, consumed_count=0, actions=0, stop_further_actions=False, programs_executed=1,
                  steps_executed=len(expected["pcs"]), faults=0, unsupported=0, unchanged=True)
    require(canonical({k: first.get(k) for k in health}) == canonical(health), "dirty_runtime")


def run(shapes, home, seed):
    programs, scenes, jobs, results = {}, [], {}, {}
    for token, (site, block) in sorted(shapes.items()):
        try:
            cases = controls(site, block)
            end = block[-1]["i"] + 1
            code = block + [dict(i=end, bo=end, op="return")]
            if site.get("guard") == TARGET:
                # The negative control stops at the original rejection edge.
                stop = block[1]["to"]
                require(stop > end, "invalid_rejection_edge")
                code.append(dict(i=stop, bo=stop, op="return"))
            programs["q" + token] = code
            jobs[token] = len(scenes), cases
            scenes.extend(scene for scene, *_ in cases)
        except (ValueError, TypeError, IndexError, KeyError):
            results[token] = dict(status="blocked", reason="unverified_scene")
    if not programs:
        return results, None
    runs, signature = _driver.invoke(home, seed, {"fixture": dict(locals=programs)}, scenes)
    require(len(runs) == 2 and all(len(rows) == len(scenes) for rows in runs), "missing_receipts")
    for token, (start, cases) in jobs.items():
        warnings, conflicts = Counter(), []
        try:
            for i, (_, expected, warning, conflict) in enumerate(cases, start):
                compare(runs[0][i], runs[1][i], expected, seed)
                if warning:
                    warnings[warning] += 1
                if conflict:
                    conflicts.append(conflict)
            status = "receiver_conflict" if conflicts else "offline_pair"
            results[token] = dict(status=status, pairs=len(cases) // 2, cases=len(cases),
                                  warnings=dict(warnings), conflicts=conflicts,
                                  observations_sha256=digest(runs[0][start:start + len(cases)]))
        except (ValueError, TypeError, IndexError, KeyError) as exc:
            results[token] = dict(status="blocked", reason=str(exc) if isinstance(exc, ValueError) else "bad_receipt")
    return results, signature
