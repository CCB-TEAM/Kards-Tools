"""Offline helper relocation and version-local dependency diagnostics.

Traverse only reviewed public v11 entry headers. Seek over encrypted payloads,
never read the package index, and do not migrate symbol bindings to a new file.
"""
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import struct

from . import helper_evidence, inventory
from .bytecode import calls, decode, require, class_names
from .field_evidence import local_target


PAGE = 2048
FOOTER_DISTANCE = 204
FOOTER = struct.Struct("<IIQQ")
BASELINE = dict(size=helper_evidence.SIZE, sha256=helper_evidence.DIGEST,
                sha1="b50e183584a34a3d8727914675f55f6f11741b13",
                profile=dict(routines=300, signatures=155, calls=4540, wrappers=10))


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _fingerprint(value):
    return _digest(json.dumps(value, separators=(",", ":"), sort_keys=True).encode())


def _data_end(stream):
    length = stream.seek(0, 2)
    require(length >= FOOTER_DISTANCE, "pak 末尾结构不完整")
    stream.seek(length - FOOTER_DISTANCE)
    magic, version, stop, size = FOOTER.unpack(stream.read(FOOTER.size))
    require(magic == 0x5A6F12E1 and version == 11 and 0 < stop <= stop + size <= length - FOOTER_DISTANCE,
            "仅支持经过验证的 v11 数据范围")
    return stop


def _entries(stream, stop):
    """Read one header at a time. Every seek is bounded by the public data extent."""
    position = 0
    while position < stop:
        stream.seek(position)
        page_left = PAGE - position % PAGE
        amount = min(inventory.HEADER.size, page_left, stop - position)
        raw = stream.read(amount)
        require(len(raw) == amount, "条目头截断")
        if not any(raw):
            require(page_left < PAGE and position + page_left <= stop, "无法确认下一处头位置")
            padding = stream.read(page_left - amount)
            require(len(padding) == page_left - amount and not any(padding), "页尾并非纯填充")
            position += page_left
            continue
        if amount < inventory.HEADER.size:
            require(position + inventory.HEADER.size <= stop, "条目头越界")
            raw += stream.read(inventory.HEADER.size - amount)
            amount = inventory.HEADER.size
            require(len(raw) == amount, "跨页条目头截断")
        zero, stored, size, method, sha1, flags, block = inventory.HEADER.unpack(raw)
        require(zero == method == block == 0 and flags in (0, 1) and stored == size,
                "发现未支持的条目头，拒绝盲扫正文")
        require(size or sha1 == hashlib.sha1(b"").digest(), "空条目摘要异常")
        offset = position + amount
        position = offset + ((size + 15) // 16 * 16 if flags else size)
        require(position <= stop, "条目超出已知数据范围")
        yield offset, size, sha1.hex(), flags


def _source(manifest):
    acf, listing, pak = inventory._paths(manifest)
    build = inventory._build(acf)
    content = listing.read_bytes()
    names = [line.split("\t", 1)[0].replace("\\", "/") for line in content.decode("utf-8-sig").splitlines()]
    require(names.count(inventory.PREFIX + "BP_CardFunctions.uexp") == 1, "共享函数清单缺失或重复")
    stat = pak.stat()
    return pak, dict(steam_build=build, manifest_sha256=_digest(content),
                     pak_size=stat.st_size, mtime_ns=stat.st_mtime_ns)


def _pins(fn):
    return [(category, key in fn.outputs) for key, category in fn.types.items()
            if key in fn.inputs or key in fn.outputs]


def _profile(code):
    return dict(routines=len(code), decoded=sum(not fn.issue for fn in code.values()),
                signatures=len({tuple(_pins(fn)) for fn in code.values()}),
                calls=sum(1 for fn in code.values() for _ in calls(fn)),
                wrappers=sum(fn.wrapper is not None for fn in code.values()))


def _diagnose(stream, possible, expected):
    """Report structural proximity only. A profile match is never an identity test."""
    candidates = []
    for offset, size in possible:
        stream.seek(offset + size - 4)
        if stream.read(4) != inventory.TAG:
            continue
        stream.seek(offset)
        if inventory.MARKER not in stream.read(min(size, 131072)):
            continue
        try:
            body = inventory._entry(stream, offset, size)
        except ValueError:
            continue
        candidate = dict(offset=offset, size=size, sha256=_digest(body), distance=None,
                         status="diagnostic_only", bindings_reusable=False)
        try:
            profile = _profile(decode(body))
            candidate["profile"] = profile
            distance = sum(abs(profile[k] - v) / max(v, 1) for k, v in expected.items())
            candidate["distance"] = round(distance, 6)
        except (ValueError, KeyError, IndexError, struct.error, RecursionError):
            candidate["issue"] = "decode_failed"
        candidates.append(candidate)
    return sorted(candidates, key=lambda item: (item["distance"] is None, item["distance"], item["offset"]))


def locate_helper(manifest=inventory.STEAM, *, baseline=None, diagnose=True):
    """Find a unique exact content match even if the build and entry offset changed.

    An optional baseline is inert metadata (size, sha256, optional sha1/profile).
    The caller must review any changed record. No ownership is inferred from
    entry order, filenames in the index, or the location of neighboring cards.
    """
    baseline = BASELINE if baseline is None else baseline
    length = baseline["size"]
    require(4 <= length <= inventory.MAX_RECORD and len(bytes.fromhex(baseline["sha256"])) == 32,
            "参考指纹不合法")
    pak, source = _source(manifest)
    counts = Counter(plaintext=0, skipped_encrypted=0, invalid_matches=0)
    exact, possible, candidates = [], [], []
    # Unbuffered reads keep Python from prefetching skipped records.
    with pak.open("rb", buffering=0) as stream:
        stop = _data_end(stream)
        for offset, size, sha1, flags in _entries(stream, stop):
            if flags:
                counts["skipped_encrypted"] += 1
                continue
            counts["plaintext"] += 1
            if max(4, length // 2) <= size <= min(2 * length, inventory.MAX_RECORD):
                possible.append((offset, size))
            if size != length or (baseline.get("sha1") and sha1 != baseline["sha1"]):
                continue
            try:
                body = inventory._entry(stream, offset, size)
            except ValueError:
                counts["invalid_matches"] += 1
                continue
            digest = _digest(body)
            if digest == baseline["sha256"]:
                exact.append(dict(offset=offset, size=size, sha1=sha1, sha256=digest))
        if diagnose and not exact:
            candidates = _diagnose(stream, possible, baseline.get("profile", BASELINE["profile"]))
    require(_source(manifest) == (pak, source), "定位期间客户端发生变化")
    status = ("ambiguous" if len(exact) > 1 else "invalid" if counts["invalid_matches"] else
              "exact" if exact else "diagnostic_only" if candidates else "missing")
    return dict(source=source, status=status, entry=exact[0] if status == "exact" else None,
                matches=exact, candidates=candidates, counts=dict(counts), bindings_reusable=False)


def _operand(node, fn):
    """Describe inputs without emitting strings, scripts or entire expressions."""
    kind = node[0]
    result = dict(kind=kind, sha256=_fingerprint(node))
    if kind == "var":
        result["type"] = fn.types.get(node[1], "unknown")
        result["field"] = list(node[1]) if node[1] else None
    elif kind == "const":
        value = node[1]
        result["type"] = type(value).__name__
        if type(value) in (bool, int, type(None)):
            result["value"] = value
    elif kind in ("member", "default", "object", "name"):
        result["reference"] = node[1]
        if len(node) == 3:
            result["suffix"] = node[2]
    return result


def _target(opcode, reference):
    if opcode in (0x1B, 0x45):
        domain = "name"
    elif reference is None:
        domain = "dynamic"
    elif reference == 0:
        domain = "null"
    else:
        domain = "export" if reference > 0 else "import"
    return f"{opcode:02x}/{domain}/{reference}"


def _sites(fn, code, mapping=None):
    sites = []

    def visit(node, context=(), parent=None, slot=None, receiver=None):
        if not isinstance(node, (tuple, list)) or not node:
            return
        if not isinstance(node[0], str):
            for child in node:
                visit(child, context, parent, slot)
            return
        kind = node[0]
        if kind in ("on", "safe_on", "class_on"):
            visit(node[1], context + (kind,), parent, slot)
            visit(node[2], context + (kind,), parent, slot, node[1])
        elif kind in ("call", "multicast", "delegate"):
            if kind == "call":
                _, opcode, reference, args = node
            elif kind == "multicast":
                _, reference, receiver, args = node
                opcode = 0x63
            else:
                _, opcode, receiver, function = node
                reference, args = None, [function]
            index = len(sites)
            site = dict(site=index, pc=pc, opcode=opcode, reference=reference,
                        target=_target(opcode, reference), kind=kind, context=list(context),
                        arity=len(args), args=[_operand(arg, fn) for arg in args],
                        parent_site=parent, parent_argument=slot,
                        sha256=_fingerprint((node, receiver)))
            if receiver is not None:
                site["receiver"] = _operand(receiver, fn)
            # Even an exact name index match cannot link an external receiver.
            if mapping and kind == "call" and opcode in (0x1B, 0x45):
                target = local_target(mapping, node, receiver)
                if target is not None:
                    site["local_routine"] = target
            if (kind == "call" and opcode == 0x46 and fn.wrapper
                    and receiver in (None, ("self",)) and reference in code and code[reference].graph
                    and fn.wrapper[1] in code[reference].steps):
                site["dispatch_routine"] = reference
                site["entry_pc"] = fn.wrapper[1]
            sites.append(site)
            if kind in ("multicast", "delegate"):
                visit(receiver, context + (kind,), index)
            for i, arg in enumerate(args):
                visit(arg, context + (kind,), index, i)
        else:
            for child in node[1:]:
                visit(child, context + (kind,), parent, slot)

    for pc, expr in fn.steps.items():
        visit(expr)
    require(sum(s["kind"] == "call" for s in sites) == sum(1 for _ in calls(fn)),
            "嵌套调用枚举不完整")
    return sites


def dependency_graph(body):
    """Build a record-local call graph. Numeric references have no cross-file identity."""
    require(4 <= len(body) <= inventory.MAX_RECORD, "记录大小异常")
    code = decode(body)
    require(code, "记录中没有可比对函数")
    routines, reverse = [], defaultdict(set)
    mapping = class_names(code)
    summary = Counter(local_bindings=len(mapping))
    for fn in code.values():
        sites = _sites(fn, code, mapping)
        signature = [dict(slot=i, type=t, direction="out" if out else "in")
                     for i, (t, out) in enumerate(_pins(fn))]
        definition = (fn.parent, fn.inputs, fn.outputs, list(fn.types.items()))
        end = fn.offset + 8 + fn.size
        routine = dict(index=fn.index, offset=fn.offset, size=fn.size, compiled=fn.compiled,
                       decoded=not fn.issue, signature=signature, signature_sha256=_fingerprint(signature),
                       declaration_sha256=_fingerprint(definition), sha256=_digest(body[fn.offset:end]),
                       sites=sites, sites_sha256=_fingerprint(sites))
        if fn.issue:
            routine["issue"] = "decode_failed"
        routines.append(routine)
        for site in sites:
            reverse[site["target"]].add(fn.index)
            summary[site["kind"]] += 1
            summary["nested_expression"] += bool(site["context"])
            summary["nested_argument"] += site["parent_argument"] is not None
            summary["dispatch_links"] += "dispatch_routine" in site
            summary["local_links"] += "local_routine" in site
    return dict(sha256=_digest(body), size=len(body), profile=_profile(code), routines=routines,
                targets={key: sorted(ids) for key, ids in sorted(reverse.items())},
                summary=dict(summary, distinct_targets=len(reverse)),
                scope="record_local", bindings_reusable=False)


def read_body(result, manifest=inventory.STEAM, *, candidate=None):
    """Revalidate the installation and digest. Diagnostic candidates need an explicit index."""
    pak, source = _source(manifest)
    require(source == result["source"], "定位结果与当前版本不一致")
    if candidate is None:
        require(result["status"] == "exact" and result["entry"], "没有唯一相同的明文条目")
        entry = result["entry"]
    else:
        require(type(candidate) is int and 0 <= candidate < len(result["candidates"]), "候选序号无效")
        entry = result["candidates"][candidate]
    with pak.open("rb", buffering=0) as stream:
        require(entry["offset"] + entry["size"] <= _data_end(stream), "记录范围越界")
        body = inventory._entry(stream, entry["offset"], entry["size"])
    require(_digest(body) == entry["sha256"] and _source(manifest) == (pak, source),
            "条目变化，拒绝复用定位结果")
    return body


def read_graph(result, manifest=inventory.STEAM, *, candidate=None):
    body = read_body(result, manifest, candidate=candidate)
    entry = result["entry"] if candidate is None else result["candidates"][candidate]
    return dict(dependency_graph(body), source=result["source"], offset=entry["offset"], status=result["status"])


def _reverse_dispatch(graph, direct):
    """Only verified local dispatch edges can propagate a possible impact."""
    affected = set(direct)
    pending = list(direct)
    parents = defaultdict(set)
    for fn in graph["routines"]:
        for site in fn["sites"]:
            if (target := site.get("dispatch_routine", site.get("local_routine"))) is not None:
                parents[target].add(fn["index"])
    while pending:
        callee = pending.pop()
        for caller in parents[callee] - affected:
            affected.add(caller)
            pending.append(caller)
    return sorted(affected - set(direct))


def compare_graphs(before, after):
    """Compare content, not symbol identity. Keep collisions and unparsed routines unresolved."""
    old = {fn["index"]: fn for fn in before["routines"]}
    new = {fn["index"]: fn for fn in after["routines"]}

    def grouped(records):
        groups = defaultdict(list)
        for index, row in records.items():
            if row["decoded"]:
                groups[(row["sha256"], row["declaration_sha256"], row["sites_sha256"])].append(index)
        return groups

    a, b = grouped(old), grouped(new)
    same_record = before["sha256"] == after["sha256"]
    matches = {}
    ambiguous = []
    for key in sorted(a.keys() & b.keys()):
        if len(a[key]) == len(b[key]) == 1:
            matches[a[key][0]] = b[key][0]
        elif same_record and a[key] == b[key]:
            matches.update((i, i) for i in a[key])
        else:
            ambiguous.append(dict(before=a[key], after=b[key]))
    prior = sorted(old.keys() - matches.keys())
    current = sorted(new.keys() - set(matches.values()))
    differences = []
    for index in sorted(set(prior) & set(current)):
        left, right = old[index], new[index]
        left_sites = Counter(site["sha256"] for site in left["sites"])
        right_sites = Counter(site["sha256"] for site in right["sites"])
        differences.append(dict(index=index, code_changed=left["sha256"] != right["sha256"],
                                signature_changed=left["signature_sha256"] != right["signature_sha256"],
                                declaration_changed=left["declaration_sha256"] != right["declaration_sha256"],
                                sites_changed=left["sites_sha256"] != right["sites_sha256"],
                                unmatched_before=sum((left_sites - right_sites).values()),
                                unmatched_after=sum((right_sites - left_sites).values())))
    return dict(same_record=same_record, same_contents=len(matches),
                moved=[dict(before=k, after=v) for k, v in sorted(matches.items()) if k != v],
                ambiguous=ambiguous, unresolved_before=prior, unresolved_after=current,
                same_slot_diagnostics=differences, upstream_before=_reverse_dispatch(before, prior),
                upstream_after=_reverse_dispatch(after, current), bindings_reusable=False,
                scope="structural_only")


if __name__ == "__main__":
    result = locate_helper()
    if result["status"] == "exact":
        graph = read_graph(result)
        result.update(profile=graph["profile"], dependencies=graph["summary"])
    print(json.dumps(result, ensure_ascii=False, indent=2))
