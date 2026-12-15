"""Check e.g. a stat change after creation against the exact same world.

For a missing result we perturb only the observed source's proven-unused
write. Require the original spawn ledger and every visible operation to
match in both counterfactuals, then replay the first perturbation.
"""
from .bytecode import require
from .outputs import SCALARS
from . import display_evidence as display
from .storage import digest
from .validation import comparable, observed, unknowns, unresolved_dependencies

MODES = ("spawn0", "spawn1", "spawn0")
SIGNATURES = {**SCALARS, display.NAME: display.SIGNATURE}


def _projection(row):
    return dict(comparable(row, include_steps=True), **{k: row.get(k) for k in
                ("created", "requestedSpawns", "staticDependencies", "scene", "choicePending")})


def _applicable(row, desc, proofs):
    if (row.get("mode") != "both" or row.get("status") != "vm_warning" or not row.get("repeatable")
            or not row.get("entryReached") or not row.get("extraChange") or not row.get("payment_matched")
            or not row.get("created") or not row.get("requestedSpawns") or not row.get("derived")
            or row.get("ok") or not proofs or not row.get("warnings") or row.get("truncated")):
        return False
    missing = set(row["missing"])
    owners = {row["name"], *(c["name"] for c in row["created"])}
    covered = {site["fn"] for name in owners for site in proofs.get(name, [])}
    if (not missing or missing != set(unknowns(row)) or not missing <= SIGNATURES.keys()
            or unresolved_dependencies(row, desc["refs"]) or missing - covered):
        return False
    # LegacyProbe de-duplicates warning strings. The separate per-invocation
    # records below must still account for every iteration of each loop.
    expected = {f'[!] {fn} 返回 null，输出槽未写入' for fn in missing}
    return expected == set(row["warnings"]) and len(row["warnings"]) == len(expected)


def _sites(row, proofs):
    owners = {31: row["name"]}
    for child in row["created"]:
        require(child["id"] not in owners and type(child["id"]) is int, "生成实例身份重复")
        owners[child["id"]] = child["name"]
    evidence = []
    nulls = [a for a in row["assignments"] if a["value"] is None]
    warnings = [o for o in row["outputs"] if o.get("warning")]
    require(nulls and len(nulls) == len(warnings) and {a["fn"] for a in nulls} == set(row["missing"]),
            "空返回次数与逐次告警不符")
    for call, out in zip(nulls, warnings, strict=True):
        source, fn = call["source"], call["fn"]
        display_guard = (fn == display.NAME and source == 31 and call["duringPlay"] is False
                         and f"{fn}({owners[31]}#31)" in row.get("guardCalls", []))
        require(type(source) is int and source in owners and call["count"] == 1 and call["handled"] is True
                and call["local"] is True and (call["duringPlay"] is True or display_guard) and call["readback"] is False
                and out["fn"] == fn and out["index"] == call["index"] and not out.get("write")
                and out["warning"] == f"[!] {fn} 返回 null，输出槽未写入", "缺失返回的实例或地址不符")
        # The legacy trace is indexed against the parent only. A nested
        # program must be matched to its own real slot and own static proof.
        if out["expectedSlots"] or source == 31:
            require(out["expectedSlots"] == [call["slot"]], "静态名称与实际槽不一致")
        matches = [s for s in proofs.get(owners[source], []) if all(s[k] == call[k] for k in
                   ("fn", "index", "param", "arity", "slot"))]
        require(len(matches) == 1 and fn in SIGNATURES and len(SIGNATURES[fn].split()) == call["arity"]
                and SIGNATURES[fn].split()[call["param"]] == "out:" + matches[0]["type"],
                "生成卡的输出可能仍被读取")
        evidence.append(dict(matches[0], source=source, owner=owners[source], during_play=call["duringPlay"]))
    return evidence


def _readbacks(row, result, sites, flag):
    initial = row["assignments"]
    require(len(initial) == len(result["assignments"]), "输出数量不同")
    forced = [v for v in result["evidence"] if v.get("fn") in SIGNATURES]
    require(len(forced) == len(sites), "扰动次数与静态写入不一致")
    position = 0
    for old, new in zip(initial, result["assignments"], strict=True):
        if old["value"] is not None:
            require(digest(old) == digest(new), "其他调用的输出改变")
            continue
        ev, proof = forced[position], sites[position]
        expected = int(flag) if proof["type"] == "num" else flag
        restored = dict(old, value=expected, readback=True)
        del restored["local"]
        require(digest(new) == digest(restored) and ev.get("originalNull") is True
                and ev.get("duringPlay") is proof["during_play"]
                and ev.get("source") == proof["source"] and ev.get("fn") == proof["fn"]
                and type(ev.get("forced")) is type(expected) and ev["forced"] == expected,
                "扰动结果与本次实际变量写入不符")
        position += 1


def assess(row, variants, proofs, desc, methods):
    from .derived import verify_creation
    require(_applicable(row, desc, proofs), "生成路径带有未能解释的缺项")
    require(tuple(r.get("mode") for r in variants) == MODES and digest(variants[0]) == digest(variants[-1]),
            "生成试验次序错误或同条件重跑不一致")
    require(verify_creation(row, desc, methods), "原始生成记录未能逐一核对")
    sites = _sites(row, proofs)
    base = digest(_projection(row))
    for flag, result in zip((False, True, False), variants, strict=True):
        require(observed(result, experimental=True, dependencies=desc["refs"])
                and digest(_projection(result)) == base, "扰动改变了可观察结果、执行路径或生成对象")
        _readbacks(row, result, sites, flag)
        if display.NAME in row["missing"]:
            labels = [s for s in sites if s["fn"] == display.NAME]
            require(display.verify(result, len(labels), flag, owners={s["source"] for s in labels}),
                    "生成后显示字段写入未能确认")
        rest = [v for v in result["evidence"] if v.get("fn") not in SIGNATURES]
        require(digest(rest) == digest(row["evidence"])
                and verify_creation(dict(result, evidence=rest), desc, methods), "生成编号、位置或附加写入证据变化")
    return dict(matched=True, modes=list(MODES), statuses=[v["status"] for v in variants],
                observer_assumed_false=display.NAME in row["missing"],
                numeric_labels=[e for e in variants[0]["evidence"] if e["fn"] == display.NAME],
                initial_warnings=row["warnings"], initial_missing=row["missing"], initial_status=row["status"],
                hashes=[digest(v) for v in variants], unread=sites, opposite_results_equal=True,
                sources=sorted({s["source"] for s in sites}), verified_creation=True, projection_sha256=base)


def exercise(results, subjects, programs, proofs, methods, options):
    from .experimental import probe_experimental
    keys = [k for k in sorted(results) if _applicable(results[k], subjects[k], proofs)]
    if not keys:
        return
    batches = []
    for mode in MODES:
        batch = probe_experimental(keys, programs, **dict(options, mode=mode))
        require([item["name"] for item in batch] == keys, "返回值对照顺序发生变化")
        batches.append(batch)
    for key, *variants in zip(keys, *batches, strict=True):
        row = results[key]
        try:
            proof = assess(row, variants, proofs, subjects[key], methods)
        except (KeyError, TypeError, IndexError, ValueError) as exc:
            row["experiment"] = dict(matched=False, modes=list(MODES), issue=str(exc))
        else:
            row.update(experiment=proof, status="derived_outputs_observed", missing=[], ok=True,
                       experimental=True, eligible=False, error=None)
