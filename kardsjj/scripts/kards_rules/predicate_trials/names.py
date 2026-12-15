"""Sensitivity check for opaque local name indices. No inferred label becomes a binding."""
from ..bytecode import require
from ..storage import digest


def slots(row):
    return sorted(int(s) for s in row["static"].get("custom_name_indices", {}))


def removed(plan, keys):
    """Keep the same definitions and programs, overriding only opaque name slots."""
    definitions = plan["definitions"].copy()
    for key in keys:
        fields = {"customName" + str(s - 118): "None" for s in plan["opaque"][key]}
        require(fields and fields.keys() <= {"customName1", "customName2"} and
                all(definitions[key].get(n) for n in fields) and
                not fields.keys() & plan["programs"][key]["definition"].keys(), "opaque_definition_changed")
        definitions[key] = dict(definitions[key], **fields)
    return dict(plan, definitions=definitions, opaque={})


def _projection(path, expected):
    result = dict(path)
    for zone, capture in (("before", "initialNames"), ("after", "finalNames")):
        marker = path[capture]
        require(marker["corresponds"] is True and marker["slots"] == expected
                and type(marker["otherKeys"]) is int and marker["otherKeys"] >= 0
                and len(marker["digest"]) == 64 and (zone == "after" or marker["otherKeys"] == 0),
                "unknown_initial_fields")
        flags = path[zone]["flags"]
        require(("31" in flags) == bool(expected or marker["otherKeys"]), "unexpected_source_marker")
        result[capture] = dict(marker, slots=[])
        # Other source keys and their types remain bound by FieldMask.Digest.
        result[zone] = dict(path[zone], flags={key: v for key, v in flags.items() if key != "31"})
    if path.get("control") is not None:
        result["control"] = _projection(path["control"], expected)
    return result


def pair(path, erased, expected):
    try:
        require(expected and set(expected) <= {119, 120}, "unrecognized_field")
        treated = digest(_projection(path, expected))
        require(treated == digest(_projection(erased, [])), "name_changes_result")
        path["name_check"] = dict(matched=True, slots=expected, masked_sha256=digest(erased), projection=treated)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        path["name_check"] = dict(matched=False, slots=expected, issue=str(exc))
