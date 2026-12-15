"""Two opt-in lookups. Never edit original programs or the installed engine."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import re
from tempfile import gettempdir

from ..bytecode import require
from ..experimental.probe import _stage
from ..outputs import _uses
from ..storage import digest


READ = "getHasGameplayTag"
STRUCT = "/Script/GameplayTags.GameplayTag"
REVEALED = "isRevealed"
PROBE = Path(__file__).with_name("LookupReceipts.cs")


def dependency_info():
    return dict(tag=dict(fn=READ, receiver="local CardInstance", input_struct=STRUCT, result_slot=1,
                         consumer=["jumpIfNot", "popFlowIfNot"], outputs_inferred=True),
                reveal=dict(field=REVEALED, fallback="CardInstance.IsRevealed",
                            callback="LookupReceipts.Begin(trial, position)", temporary_source=PROBE.name,
                            original="KismetVm.GetMember", preserves_stored_nulls=True),
                required_controls=["same_initial_state", "untouched_original_twice", "negative", "mirror"],
                output_verified=False)


def tag_sites(program):
    """Only an immediate boolean consumer of one unaliased local result is repairable."""
    uses = Counter(_uses(program))
    for kind in ("local_inputs", "local_outputs"):
        for vector in program.get(kind, {}).values():
            uses.update(vector)
    uses.update(program.get("instance_defaults", {}).keys())
    result = []
    for body, steps in ((None, program["steps"]), *program.get("locals", {}).items()):
        jumps = {s["to"] for s in steps if type(s.get("to")) is int}
        if body is None:
            jumps.update(program.get("entrypoints", {}).values())
        for i, (call, following) in enumerate(zip(steps, steps[1:])):
            if call.get("fn") != READ or call.get("outs") != []:
                continue
            if (call.get("op") != "call" or call["i"] != call["bo"] or len(call["args"]) != 2
                    or following["op"] not in ("jumpIfNot", "popFlowIfNot")
                    or following["i"] != following["bo"] or following["i"] <= call["i"]
                    or following["i"] in jumps):
                continue
            tag, target = call["args"]
            slot = target.get("var")
            receiver = call.get("recv", {})
            if (not slot or uses[slot] != 2 or target != {"var": slot, "scope": "local"}
                    or following["cond"] != target or set(receiver) != {"var", "scope"}
                    or receiver["scope"] != "local" or not receiver["var"] or receiver["var"] == slot
                    or tag.get("struct") != STRUCT or len(tag.get("array", [])) != 1):
                continue
            text = tag["array"][0].get("name")
            if (not isinstance(text, str) or not re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+", text)
                    or tag != dict(struct=STRUCT, array=[dict(name=text)])):
                continue
            result.append(dict(body=body, index=i, pc=call["i"], slot=slot, param=1, tag=text,
                               receiver=receiver["var"], reader=following["i"], function=READ,
                               operation=following["op"], sha256=digest([call, following])))
    return result


def stage_tags(program):
    candidate = deepcopy(program)
    sites = tag_sites(program)
    for site in sites:
        body = candidate["locals"][site["body"]] if site["body"] else candidate["steps"]
        step = body[site["index"]]
        step["outs"] = [dict(slot=site["slot"], param=1)]
    return candidate, sites


def stage_revealed(scratch):
    """Observe the fallback lookup. Supply a bool only if no stored/current value exists."""
    scratch = Path(scratch).resolve()
    vm = (scratch / "KLink.Bot/Effects/Blueprint/KismetVm.cs").resolve()
    require(Path(gettempdir()).resolve() in scratch.parents and scratch in vm.parents
            and vm.is_file() and not (scratch/PROBE.name).exists(), "requires_fresh_temporary_kernel")
    _stage(PROBE, scratch/PROBE.name, {})
    marker = "return saved; // Stored null must remain null.\n                return GetMember(_ctx.Self, name);"
    _stage(vm, vm, {marker: marker.replace("return GetMember(_ctx.Self, name);",
        'var original=GetMember(_ctx.Self,name);\n'
        '                if (name=="isRevealed" && _ctx.Self is { } card)\n'
        '                    return LookupReceipts.Reveal(card,original);\n'
        '                return original;')})


def validate_tag(row, site, expected_subject, expected_value, *, original=False, source=31):
    matches = [r for r in row["receipts"] if r["fn"] == READ and r["source"] == source
               and row["trace"][r["start"]-1]["pc"] == site["pc"]]
    record, = matches
    require(site["param"] == 1 and record["subject"] == expected_subject
            and record["result"] is expected_value and type(expected_value) is bool
            and record["inputs"] == [[site["tag"]], None] and record["start"] == record["end"]
            and row["trace"][record["end"]]["pc"] == site["reader"], "unbound_tag_call")
    slots = [o for o in row["outputs"] if (o["source"], o["pc"], o["fn"]) == (source, site["pc"], READ)]
    if original:
        require(not slots, "original_tag_already_bound")
    else:
        slot, = slots
        require(slot["slot"] == site["slot"] and slot["param"] == 1 and slot["value"] is expected_value
                and slot["result"] is expected_value, "tag_not_received")
    return record


def validate_reveal(row, expected, *, original=False, source=31):
    read, = row["reveals"]
    require(type(expected) is bool and read["source"] == source and read["flag"] is expected
            and read["was_null"] and read["raw"] is None and read["repaired"] is not original
            and read["value"] is (None if original else expected), "is_revealed_unconfirmed")
    return read
