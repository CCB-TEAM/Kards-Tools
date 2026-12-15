"""Prove that unresolved scalar returns cannot influence the observed path.

Each occurrence across every entry and local body must be an output-only
argument to an independently checked signature. No output is inferred.
"""
from collections import Counter
from .bytecode import calls, walk


# An explicit opt-in list of methods with an actual legacy effect handler.
# Never enable the null-only text formatter or an opaque object/list return.
SCALARS = {
    **dict.fromkeys(("ChangeAttack", "ChangeDefense", "ChangeHeavyArmor", "ChangeKreditCost"),
                    "object num num byte bool out:bool"),
    "CustomAbilityAdd": "string_like num num bool bool bool out:bool",
    "CustomAbilityRemove": "string_like num num bool out:bool",
    "GotchaTriggered": "object num bool bool out:bool",
    "MakeVeteran": "object out:num",
    "RemoveCardFromBoard": "num num out:bool",
    "RemoveBlitz": "num out:bool num bool",
    "GiveImmune": "num num out:bool",
    "RemoveImmune": "num num out:bool bool",
    "RemovePin": "object out:num",
    "SuppressMultipleUnits": "list num out:bool",
    "MoveCardToTopOfOwnersDeck": "num num num out:num",
    "MoveMultipleCardsToTopOfOwnersDeck": "list num num out:num",
    "GiveKreditsBySide": "byte num num out:bool",
    "SuppressUnit": "num num out:bool",
    "DestroyMultipleCards": "list num out:num",
    "MakeCardsFight": "object object num out:num",
    "ShuffleDeckBySide": "byte bool num out:bool",
    "DiscardCardFromHand": "num num bool bool out:bool",
    "DiscardCardFromDeck": "num num bool bool out:bool",
    **dict.fromkeys(("GiveShock", "GiveBond", "RemoveBond", "GiveMobilize", "GiveSalvage"), "num num out:num"),
    "RemoveSalvage": "num num out:num bool",
}
MUTATORS = frozenset(SCALARS)


def _uses(value):
    """Check both raw identifiers and the lowered IR, including alias collisions."""
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ("var", "dst"):
                yield child
            else:
                yield from _uses(child)
    elif isinstance(value, list):
        for child in value:
            yield from _uses(child)


def unobserved_returns(routines, names, program, helpers):
    """Every use of the slot must be a uniquely identifiable write."""
    from . import display_evidence as display
    signatures = SCALARS
    if helpers.get("display_output", {}).get("body_sha256") == display.BODY:
        signatures = {**SCALARS, display.NAME: display.SIGNATURE}
    reads = Counter(_uses(program))
    for key in ("local_inputs", "local_outputs"):
        for names_in_scope in program.get(key, {}).values():
            reads.update(names_in_scope)
    reads.update(program.get("instance_defaults", {}).keys())
    proof = []
    raw_refs = Counter()
    for fn in routines.values():
        if fn.issue:
            return []
        rows = program["steps"] if fn.graph else program.get("locals", {}).get(names.functions.get(fn.index), [])
        lower = {step["bo"]: step for step in rows if type(step.get("bo")) is int}
        if len(lower) != len(rows):
            return []
        for expr in fn.steps.values():
            raw_refs.update((fn.index, sub[1]) for sub in walk(expr) if sub[0] == "var")
        for pc, call in calls(fn):
            method = names.name(call)
            if method not in signatures:
                continue
            signature = helpers.get("helpers", {}).get(method, {})
            pins = signatures[method].split()
            result = next(i for i, name in enumerate(pins) if name.startswith("out:"))
            kind = pins[result][4:]
            if (signature.get("signature") != pins or signature.get("output_slot") != result
                    or signature.get("output_type") != kind):
                continue
            root = fn.steps[pc]
            body = root[2] if root[0] in ("on", "safe_on", "class_on") else root
            if body is not call or len(call[3]) != len(pins) or call[3][result][0] != "var":
                continue
            ref = call[3][result][1]
            slot = names.locals.get((fn.index, ref))
            step = lower.get(pc, {})
            if not slot or ref in fn.inputs or ref in fn.outputs or fn.types.get(ref) != kind:
                continue
            if (step.get("op") != "call" or step.get("fn") != method or len(step.get("args", ())) != len(pins)
                    or step["args"][result] != {"scope": "local", "var": slot}
                    or step.get("outs") != [{"slot": slot, "param": result}]):
                continue
            proof.append(((fn.index, ref), dict(fn=method, routine=fn.index, index=pc, slot=slot,
                                               callee=signature["routine"], type=kind, param=result,
                                               arity=len(pins))))
    # A slot name may legitimately recur in several local frames. Count
    # both namespaces. Any raw read, lowered alias, or ambiguous trace
    # invalidates the entire name, including occurrences in other branches.
    raw_writes = Counter(ref for ref, _ in proof)
    writes = Counter(p["slot"] for _, p in proof)
    sites = Counter((p["fn"], p["index"], p["slot"]) for _, p in proof)
    blocked = {p["slot"] for ref, p in proof
               if raw_refs[ref] != raw_writes[ref] or reads[p["slot"]] != writes[p["slot"]]
               or sites[p["fn"], p["index"], p["slot"]] != 1}
    return [p for _, p in proof if p["slot"] not in blocked]


def check_unknown_returns(original, false_run, true_run, sites, *, signatures=SCALARS):
    """Require every value substitution to have a corresponding client-side certificate.

    The VM traces contain both method name and instruction index. Two local
    bodies that share an index cannot be disambiguated by that alone, so the
    output slot must also be present and unique.
    """
    if not sites or original.get("truncated"):
        return False
    static = Counter((s["fn"], s["index"], s["slot"]) for s in sites)
    if not all(count == 1 for count in static.values()):
        return False
    dynamic = Counter()
    for r in original.get("outputs", []):
        if r.get("fn") not in signatures or not r.get("warning"):
            continue
        if r["warning"] != f'[!] {r["fn"]} 返回 null，输出槽未写入':
            return False
        slots = r.get("expectedSlots", [])
        if len(slots) != 1 or static[r["fn"], r["index"], slots[0]] != 1:
            return False
        dynamic[r["fn"]] += 1
    if not dynamic or any(t.get("truncated") for t in (false_run, true_run)):
        return False
    for row, value in ((false_run, False), (true_run, True)):
        evidence = [ev for ev in row.get("evidence", []) if ev.get("fn") in signatures]
        for ev in evidence:
            forced = ev.get("forced")
            expected = int(value) if "out:num" in signatures[ev["fn"]] else value
            if type(forced) is not type(expected) or forced != expected or ev.get("originalNull") is not True:
                return False
        if Counter(ev["fn"] for ev in evidence) != dynamic:
            return False
    return True
