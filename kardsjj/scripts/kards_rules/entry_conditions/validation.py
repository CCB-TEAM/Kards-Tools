"""Separate held-out graph agreement from the evidence for individual operators."""
from collections import Counter, defaultdict

from .. import class_fields, novel_candidates, symbol_evidence
from ..entry_extensions import recovery, validation
from . import evidence, project


def family(entry):
    if entry["positions"]:
        return "position_arithmetic"
    if "NotEqual_ByteByte" in entry["operators"]:
        return "choice_counter" if entry["counters"] else "choice"
    if entry["counters"]:
        return "bounded_counter"
    if "IsValid" in entry["operators"]:
        return "valid_object"
    if any(v["name"] == "DamageCard" for v in entry["effects"]):
        return "damage_branch"
    return "other"


def _compare(row, method, entry, program, rules):
    result = validation.compare(row, method, entry, program, rules.verified)
    for name in entry["locals"]:
        if name not in row.reference.get("locals", {}):
            return "different_local"
        for key in ("local_inputs", "local_outputs"):
            if program[key][name] != row.reference[key][name]:
                return "different_local_parameters"
        if novel_candidates._projection(program, name) != novel_candidates._projection(row.reference, name):
            return "different_local_body"
    if result == "different_program" and entry["external_inputs"]:
        # Diagnose, but never accept, a missing host-side event binding.
        keys = novel_candidates._keys(method, row.export.routines[entry["owner"]])
        aliases = {entry["inputs"][i]: row.names.locals.get((entry["owner"], keys[i]))
                   for i in entry["external_inputs"]}

        def rename(value):
            if isinstance(value, list):
                return [rename(x) for x in value]
            if isinstance(value, dict):
                return {k: aliases.get(v, v) if k == "var" else rename(v) for k, v in value.items()}
            return value

        if all(aliases.values()) and validation.compare(
                row, method, entry, rename(program), rules.verified) == "identical":
            return "external_input_name"
    return result


def validate(samples, facts, library, declarations, names, multi):
    groups, components, errors, included = defaultdict(Counter), defaultdict(Counter), [], set()
    for fold in range(5):
        train = {k: v for k, v in samples.items() if symbol_evidence._fold(k, 5) != fold}
        rules = recovery.learn(train, library, declarations)
        votes = evidence.operators({k: facts[k] for k in train})
        for key in sorted(samples.keys() - train.keys()):
            row = samples[key]
            for kind, label in facts[key]:
                # Component evidence concerns a known operand role, not a
                # successful projection of the enclosing card or full event.
                if kind == "byte_query" or len(votes.votes.get(kind, {})) != 1:
                    continue
                predicted = next(iter(votes.votes[kind]))
                if votes.support(kind, predicted) >= 2:
                    components[kind]["agreed" if label == predicted else "different"] += 1
            for method, issue, entry, program, _ in project.project(row.export, rules, votes, multi, names.get(key)):
                if issue or not class_fields._label(method, row.names):
                    continue
                included.add(key)
                group = groups[family(entry)]
                group["selected"] += 1
                outcome = _compare(row, method, entry, program, rules)
                group[outcome] += 1
                if outcome not in ("identical", "output_annotation"):
                    errors.append(dict(id=key, fold=fold, name=entry["name"], issue=outcome))
                    group["wrong"] += 1
    return dict(folds=5, training_cards=len(samples), selected_cards=len(included),
                entries=sum(group["selected"] for group in groups.values()), errors=errors, wrong=len(errors),
                groups=dict(groups), components=dict(components))
