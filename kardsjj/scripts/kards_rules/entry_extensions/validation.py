"""Whole-card holdouts, including output-annotation differences."""
from collections import Counter, defaultdict
from copy import deepcopy

from .. import bytecode, class_fields, novel_candidates as novel, symbol_evidence as symbols
from ..bytecode import require
from . import recovery


def candidates(evidence, export, names):
    schema, options = evidence.schema, None
    for method in export.fields["methods"]:
        label = class_fields._suggest(method, export.fields, schema.methods)["name"]
        if not label or (method["kind"] != "event" and label != recovery.SELECTOR):
            continue
        if options is None:
            options = {(v["opcode"], v["reference"]): v for v in symbols._rows(export.calls, schema.model)}
        try:
            builder = recovery.Extended(evidence, export, method, label, options, names)
            if label == recovery.SELECTOR:
                entry, program = builder.build_selector()
            else:
                entry, program = builder.build_event()
        except ValueError as exc:
            yield method, str(exc), None, None
        else:
            yield method, "", entry, program


def family(entry):
    return (entry["name"] if entry["name"] == recovery.SELECTOR else
            entry["name"] + "/" + "+".join(entry["declared_outputs"]))


def compare(sample, method, entry, program, verified):
    name = entry["name"]
    if class_fields._label(method, sample.names) != name:
        return "wrong_name"
    fn = sample.export.routines[entry["owner"]]
    aliases = {}
    for step in fn.steps.values():
        for node in bytecode.walk(step):
            if node[0] == "var":
                alias = sample.names.locals.get((fn.index, node[1]))
                if alias:
                    aliases[recovery._temp(node[1])] = alias

    def rename(value):
        if isinstance(value, list):
            return [rename(x) for x in value]
        if isinstance(value, dict):
            return {k: aliases.get(v, v) if k in ("var", "slot", "dst") else rename(v) for k, v in value.items()}
        return value

    if entry["kind"] == "override" and any(program[table][name] != sample.reference[table].get(name)
                                           for table in ("local_inputs", "local_outputs")):
        return "wrong_formals"
    generated = rename(novel._projection(program, name))
    original = deepcopy(novel._projection(sample.reference, name))
    if novel._digest(generated) == novel._digest(original):
        return "identical"
    # Normalization is limited to positions already witnessed by independent
    # shared-function reads. Keep the raw comparison count in the report.
    for row in original:
        label = row.get("fn")
        if row["op"] != "call" or label not in verified:
            continue
        positions = verified[label]["slots"]
        previous = [x["param"] for x in row["outs"]]
        if previous == positions:
            continue
        if previous and not (label == "ForceCardChangeLocation" and previous == [2, 3, 4, 5, 6]):
            return "wrong_slots"
        if any(row["args"][i].get("scope") != "local" or not row["args"][i].get("var") for i in positions):
            return "unknown_destination"
        row["outs"] = [dict(param=i, slot=row["args"][i]["var"]) for i in positions]
    return "output_annotation" if novel._digest(generated) == novel._digest(original) else "different_program"


def validate(samples, library, proof, names):
    """A rejected candidate counts as an abstention. Never train on another entry of the test card."""
    groups = defaultdict(Counter)
    errors, selected = [], set()
    for fold in range(5):
        known = {key: row for key, row in samples.items() if symbols._fold(key, 5) != fold}
        evidence = recovery.learn(known, library, proof)
        for key in sorted(samples.keys() - known.keys()):
            sample = samples[key]
            for method, issue, entry, program in candidates(evidence, sample.export, names.get(key)):
                if issue or not class_fields._label(method, sample.names):
                    continue
                selected.add(key)
                result = compare(sample, method, entry, program, evidence.verified)
                group = groups[family(entry)]
                group["selected"] += 1
                group[result] += 1
                if result not in ("identical", "output_annotation"):
                    group["wrong"] += 1
                    errors.append(dict(id=key, entry=entry["name"], fold=fold, reason=result))
    return dict(training_cards=len(samples), folds=5, selected_cards=len(selected),
                selected=sum(x["selected"] for x in groups.values()), wrong=len(errors),
                groups=dict(groups), errors=errors)


def attach_selector(export, evidence, selector):
    """Attach only the uniquely recovered ordinary entry which asks for this chooser."""
    eligible = [(e, p) for _, error, e, p in novel._build(evidence.schema, export)
                if not error and e["name"] == "OnPlayedFromHand" and not e["used_inputs"]]
    require(len(eligible) == 1, "no_closed_caller")
    entry, program = eligible[0]
    calls = [r for r in program["steps"] if r.get("fn") == "selectCardToDraw"]
    require(len(calls) == 1 and calls[0]["args"][1:3] == [{"bool": False}, {"bool": False}]
            and calls[0]["args"][0] == dict(var="cardID", scope="instance"), "unsupported_draw_mode")
    require(all(e["name"] in ("selectCardToDraw", "GetLocationCardBySide", "DamageCard")
                for e in entry["effects"]), "unconfirmed_caller_effect")
    for table in ("locals", "local_inputs", "local_outputs"):
        require(not program[table], "ambiguous_callback")
        program[table] = selector[table]
    return entry, program
