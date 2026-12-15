"""Read scoped UClass function and field evidence from normal local exports.

The function map is part of the ordinary serialized class. Its keys are local
FName pairs and may never be applied to a different card or external receiver.
The public mapping functions need no KLink reference, game process or network.
"""
from collections import Counter, defaultdict
import struct

from . import bytecode, inventory
from .bytecode import require


def _class_tables(body, routines):
    """Cross-check a UClass child permutation against its separate function map."""
    require(body.endswith(inventory.TAG) and body.count(inventory.MARKER) == 1,
            "类导出尾标记或蓝图类型锚点不唯一")
    end = body.index(inventory.MARKER)
    count = len(routines)
    require(0 < count <= 65535 and set(routines) == set(range(3, count + 3)),
            "本地函数声明编号不连续或为空")
    require(all(f.index == k and f.offset > end for k, f in routines.items()),
            "函数声明索引或范围异常")
    # The reviewed v21 class layout ends with 60 metadata bytes before
    # BPTYPE_Normal. Do not search elsewhere if the expected trailer changed.
    start = end - 72 - count * 12
    require(start >= 16 and struct.unpack_from("<III", body, start) == (0, 0, count),
            "类函数映射头部与本地声明数量不同")
    tail = struct.unpack_from("<15i", body, end - 60)
    require(tail[0] in (262144, 8651012) and tail[1] < 0 and not any(tail[3:7])
            and tail[8:12] == (0, 1, 2, 1) and tail[13:] == (0, 14), "未确认的类函数表尾部")
    mapping = {}
    for name, suffix, target in struct.iter_unpack("<iii", body[start + 12:end - 60]):
        key = name, suffix
        require(0 <= name < 100000 and 0 <= suffix < 100000 and key not in mapping,
                "类函数名称索引重复或异常")
        mapping[key] = target
    require(set(mapping.values()) == set(routines), "函数映射缺失或目标重复")
    # The ordinary card class has a 10- or 14-byte prefix before the child
    # count. The shared function class uses a 20-byte prefix.
    headers = []
    for position in (10, 14, 20):
        props = position + 4 + count * 4
        if props + 4 > start:
            continue
        parent, size = struct.unpack_from("<iI", body, position - 4)
        if parent >= 0 or size != count:
            continue
        children = struct.unpack_from(f"<{count}I", body, position + 4)
        if set(children) == set(routines):
            headers.append((parent, props))
    require(len(headers) == 1, "类的函数子项未独立确认")
    parent, props = headers[0]
    return mapping, parent, props, start


def function_map(body, routines=None):
    """Return {(local_name_index, numeric_suffix): routine_index} for this export only."""
    if routines is None:
        routines = bytecode.decode(body)
    return _class_tables(body, routines)[0]


def local_target(mapping, call, receiver=None):
    """Return the local declaration or None. Never resolve another object's method."""
    if receiver is not None and receiver != ("self",):
        return None
    if call[0] != "call":
        return None
    if call[1] in (0x1B, 0x45):
        return mapping.get((call[2], 0))
    if call[1] == 0x46 and call[2] in mapping.values():
        return call[2]
    return None


def call_sites(routines, mapping):
    """Yield (source_index, logical_pc, expression, receiver, local_target_or_None)."""
    for fn in routines.values():
        for pc, expr in fn.steps.items():
            nodes = list(bytecode.walk(expr))
            for call in nodes:
                if call[0] != "call":
                    continue
                receiver = next((node[1] for node in nodes if node[0] in ("on", "safe_on", "class_on")
                                 and node[2] is call), None)
                yield fn.index, pc, call, receiver, local_target(mapping, call, receiver)
