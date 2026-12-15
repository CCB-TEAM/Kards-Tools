"""Compare changed plaintext helper libraries without reusing a build's permission.

The snapshot contains digests and local edges, never a body. A candidate must
preserve the bytes *between* bodies, the declaration/parameter layout and the
entire name-to-function table. All affected methods, including callers via
removed edges, stay off. A scoped experiment still needs the exact input card,
a pinned reference, every actual call site and a fresh execution.
"""
from collections import defaultdict
import json
import struct

from . import catalog, helper_evidence as he, inventory, relocation, result_slots
from .bytecode import class_names, decode, require, walk
from .field_evidence import call_sites
from .storage import digest, fingerprint
from .versions import affected


BASELINE = catalog.CATALOG_DIR / (he.BUILD + ".helper-shape.json")
STAMP = "14154e6cda2bde6ef4d41d629798c96a49c37d164aad6bcbea4c1b38a0c97851"
FORMAT = "kardsjj-helper-layout-1"
CLOSED = (ValueError, KeyError, TypeError, IndexError, struct.error, RecursionError)


def _analyze(body):
    programs = decode(body)
    graph = relocation.dependency_graph(body)
    mapping = class_names(programs)
    require(len(programs) == len(mapping) == 300 and set(mapping.values()) == programs.keys()
            and graph["profile"]["decoded"] == len(programs), "共用函数声明表或指令不完整")
    frame, cursor = [], 0
    signatures, deps = {}, defaultdict(set)
    for fn in sorted(graph["routines"], key=lambda f: f["offset"]):
        start = fn["offset"]
        require(cursor <= start and fn["decoded"], "共用函数区间或解码不完整")
        frame.append([fn["index"], fingerprint(body[cursor:start]), fn["signature_sha256"], fn["declaration_sha256"]])
        cursor = start + 8 + fn["size"]
        key = f"routine/{fn['index']}"
        signatures[key] = digest([fn[k] for k in ("sha256", "signature_sha256", "declaration_sha256", "sites_sha256")])
        for site in fn["sites"]:
            target = site.get("dispatch_routine", site.get("local_routine"))
            if target is not None:
                require(target in programs, "存在未定位的库内调用目标")
                deps[key].add(f"routine/{target}")
    require(cursor <= len(body), "共用函数超出记录")
    shape = digest([frame, fingerprint(body[cursor:]), sorted(mapping.items())])
    return shape, signatures, {k: sorted(v) for k, v in deps.items()}, graph, programs


def reference(body, index):
    """Make metadata from the exact reviewed build and its already checked graph."""
    require(fingerprint(body) == he.DIGEST and index["status"] == "same_build_checked",
            "只允许从已核对的原始共用函数生成参考")
    layout, signatures, links, _, _ = _analyze(body)
    require(signatures.items() <= index["fingerprints"].items() and
            links == {k: v for k, v in index["graph"].items() if k.startswith("routine/")},
            "共用函数图与对照记录不同")
    routing = index["review"]
    require(routing["helper_sha256"] == he.DIGEST and routing["execution_verified"] is False
            and routing["bindings_reusable"] is False, "待核对依赖和已核实声明混用")
    return dict(format=FORMAT, layout=layout, build=he.BUILD, sha256=he.DIGEST,
                labels=index["bindings"], fingerprints=index["fingerprints"], graph=index["graph"],
                review=routing["graph"], reference_sha256=routing["reference_sha256"])


def _baseline():
    raw = BASELINE.read_bytes()
    require(fingerprint(raw) == STAMP, "共用函数历史声明指纹不符")
    value = json.loads(raw)
    require(value["format"] == FORMAT and value["build"] == he.BUILD and value["sha256"] == he.DIGEST,
            "共用函数历史声明版本不符")
    return value


def compare(body, build):
    """An identical library belongs to the exact path, never the changed path."""
    current = fingerprint(body)
    require(isinstance(build, str) and build.isdecimal() and int(build) > int(he.BUILD)
            and current != he.DIGEST, "仅接受较新构建中的变化记录")
    baseline = _baseline()
    layout, routines, links, graph, programs = _analyze(body)
    require(layout == baseline["layout"], "共用函数的身份、声明或非指令字段已变化")
    original = baseline["graph"]
    routes = {k: v for k, v in original.items() if not k.startswith("routine/")}
    routes.update(links)
    old = baseline["fingerprints"]
    require(routines.keys() == {k for k in old if k.startswith("routine/")}, "共用函数编号集合变化")
    changed = {k for k in routines if routines[k] != old[k] or original.get(k, []) != routes.get(k, [])}
    require(changed and len(changed) < len(routines), "无法隔离变化函数")
    signed = {**old, **routines}
    # Include the previous review map for prioritization, never for execution.
    all_routes = {k: set(original.get(k, [])) | set(routes.get(k, [])) | set(baseline["review"].get(k, []))
                  for k in original.keys() | routes.keys() | baseline["review"].keys()}
    invalid = affected(changed, all_routes)
    labels = baseline["labels"]
    unchanged = {k: v for k, v in labels.items() if k not in invalid and f"routine/{v}" not in invalid}
    counts = {f["index"]: len(f["signature"]) for f in graph["routines"]}
    available = {k: counts[v] for k, v in unchanged.items()}
    # These output positions are reconstructed from the current export. A
    # different-body method can never acquire permission via equal arity.
    slots = {k: result_slots._evidence(programs[v]) for k, v in unchanged.items() if k in result_slots.SIGNATURES}
    for k, declaration in slots.items():
        require(declaration["signature"] == result_slots.SIGNATURES[k].split(), "共用返回类型变化")
    access = dict(build=build, sha256=current, baseline=STAMP, reference_sha256=baseline["reference_sha256"],
                  calls=available, slots_sha256=digest(slots))
    review = dict(graph=baseline["review"], reference_sha256=access["reference_sha256"],
                  helper_sha256=he.DIGEST, execution_verified=False, bindings_reusable=False)
    mechanisms = dict(status="partial", graph=routes, fingerprints=signed, summary=graph["summary"],
                      inferred=True, bindings=unchanged, review=review, changed=sorted(changed),
                      affected=sorted(invalid), withdrawn=sorted(labels.keys() - unchanged.keys()))
    return dict(status="limited", access=access, access_sha256=digest(access), mechanisms=mechanisms,
                result_slots=slots, eligible=False, live_verified=False)


def inspect(manifest):
    """Refuse ambiguous identity, even if several records share the same bytes."""
    found = relocation.locate_helper(manifest)
    require(found["status"] == "diagnostic_only" and not found["matches"], "没有可独立核验的新共用库")
    build = found["source"]["steam_build"]
    matched = []
    for i, record in enumerate(found["candidates"]):
        profile = record.get("profile", {})
        if profile.get("routines") != 300 or profile.get("decoded") != 300:
            continue
        body = relocation.read_body(found, manifest, candidate=i)
        require(len(body) == record["size"] and fingerprint(body) == record["sha256"], "候选指纹变化")
        try:
            matched.append(compare(body, build))
        except CLOSED:
            continue
    require(len(matched) == 1, "无法唯一核实共用函数的声明和布局")
    return matched[0]


def permitted(helpers, build, reference_sha256):
    if not helpers or helpers.get("status") != "limited":
        return False
    access = helpers.get("access", {})
    return bool(reference_sha256 and access.get("build") == build and access.get("baseline") == STAMP
                and access.get("reference_sha256") == reference_sha256 and helpers.get("eligible") is False
                and helpers.get("access_sha256") == digest(access)
                and digest(helpers.get("result_slots")) == access.get("slots_sha256"))


def check_sites(item, helpers, routines, names):
    """Reject inherited virtual calls, unknown receivers and unverified dependencies."""
    stamp = item.get("layout_evidence", {})
    require(stamp.get("mode") == "exact" and stamp.get("limited_sha256") == helpers["access_sha256"]
            and stamp.get("sha256") == item["sha256"] and stamp.get("id") == item["id"]
            and permitted(helpers, item["steam_build"], stamp.get("reference_sha256"))
            and not names.detached and not names.scalar_changes, "本次构建只可复测原样且完整的卡牌声明")
    permitted_calls = helpers["access"]["calls"]
    seen = set()
    for caller, pc, call, receiver, target in call_sites(routines, class_names(routines)):
        opcode = call[1]
        if target is not None:
            require(target in routines and opcode in (0x45, 0x1B, 0x46), "卡内调用未能定位")
            continue
        method = names.name(call)
        if opcode in (0x68, 0x1C) and call[2] < 0:
            require(receiver is None or receiver[0] == "object" and receiver[1] < 0,
                    f"段 {caller} 地址 {pc} 的外部接收者待核对")
            continue
        require(opcode in (0x45, 0x1B) and receiver and receiver[0] == "member" and
                names.members.get(receiver[1:]) == "cardFunction" and method in permitted_calls and
                permitted_calls[method] == len(call[3]), f"段 {caller} 地址 {pc} 调用 {method or '未知函数'} 的更新范围未核对")
        seen.add(method)
    for fn in routines.values():
        require(not fn.issue and not any(t[0] in ("delegate", "multicast", "bind", "invoke")
                for expr in fn.steps.values() for t in walk(expr)), "间接调用的共用依赖不明")
    names.reasons.append(f"共用库已更新。原样卡牌涉及 {len(seen)} 个可追踪的未变调用，仅可离线复测")
