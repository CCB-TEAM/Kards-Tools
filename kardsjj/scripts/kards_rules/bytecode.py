"""Structural reader for plaintext Kismet function bodies. No name-table assumptions."""
from collections import Counter
from dataclasses import dataclass, replace
import re
import struct


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


class Reader:
    """The reviewed export uses separate serialized and in-memory jump offsets."""
    def __init__(self, body):
        self.body = body
        self.at = self.pc = 0
        self.owners = Counter()

    def take(self, length, memory=None):
        start = self.at
        self.at += length
        self.pc += length if memory is None else memory
        require(self.at <= len(self.body), "表达式超出指令段")
        return self.body[start:self.at]

    def number(self, length=4, memory=None):
        return int.from_bytes(self.take(length, memory), "little", signed=length == 4)

    def field(self):
        count = self.number(4, 0)
        require(0 <= count <= 16, "无法解释的字段路径")
        parts = tuple((self.number(4, 0), self.number(4, 0)) for _ in range(count))
        key = (parts[0] if count == 1 else parts) if count else None
        owner = self.number(4, 8)
        if owner > 0:
            self.owners[owner] += 1
        return key

    def sequence(self, end):
        args = []
        while self.at < len(self.body) and self.body[self.at] != end:
            args.append(self.expr())
        self.take(1)
        return args

    def expr(self):
        op = self.number(1)
        if op in (0x00, 0x48):  # local or out variable
            return ("var", self.field())
        if op in (0x01, 0x02):
            key = self.field()
            require(key is not None and isinstance(key[0], int), "缺少唯一对象字段")
            return ("member" if op == 1 else "default", key[0], *([key[1]] if key[1] else []))
        if op in (0x0B, 0x2A, 0x27, 0x28):
            return ("const", {0x0B: None, 0x2A: None, 0x27: True, 0x28: False}[op])
        if op == 0x17:
            return ("self",)
        if op == 0x53:
            return ("end",)
        if op == 0x04:
            return ("return", self.expr())
        if op == 0x06:
            return ("jump", self.number())
        if op == 0x07:
            return ("unless", self.number(), self.expr())
        if op == 0x4E:
            return ("dispatch", self.expr())
        if op == 0x4C:
            return ("push", self.number())
        if op == 0x4D:
            return ("pop",)
        if op == 0x4F:
            return ("pop_unless", self.expr())
        if op == 0x64:
            return ("save", self.field(), self.expr())
        if op in (0x0F, 0x14, 0x5F, 0x60):
            if op == 0x0F:
                self.field()
            return ("set", self.expr(), self.expr())
        if op in (0x19, 0x1A, 0x12):
            target = self.expr()
            self.take(4)
            self.field()
            return ({0x19: "on", 0x1A: "safe_on", 0x12: "class_on"}[op], target, self.expr())
        if op in (0x45, 0x1B, 0x1C, 0x46, 0x68):
            name = self.number(4, 8)
            if op in (0x45, 0x1B):
                require(self.number() == 0, "不支持带后缀的调用名")
            return ("call", op, name, self.sequence(0x16))
        if op == 0x20:
            return ("object", self.number(4, 8))
        if op == 0x21:
            return ("name", self.number(4, 8), self.number())
        if op in (0x22, 0x23):
            return ("vector", op, struct.unpack("<ddd", self.take(24)))
        if op == 0x29:
            category = self.number(1)
            require(category <= 4, "文本常量类别未知")
            table = self.number(4, 8) if category == 4 else None
            return ("text", category, table, [self.expr() for _ in range((0, 3, 1, 1, 2)[category])])
        if op == 0x61:
            return ("bind", self.number(4, 8), self.number(), self.expr(), self.expr())
        if op in (0x5C, 0x62):
            return ("delegate", op, self.expr(), self.expr())
        if op == 0x63:
            return ("multicast", self.number(4, 8), self.expr(), self.sequence(0x16))
        if op in (0x35, 0x36):
            return ("const", int.from_bytes(self.take(8), "little", signed=op == 0x35))
        if op in (0x39, 0x3B):
            return ("set_collection", op, self.expr(), self.number(), self.sequence(op + 1))
        if op in (0x25, 0x26):
            return ("const", op - 0x25)
        if op in (0x1E, 0x37):
            return ("const", struct.unpack("<f" if op == 0x1E else "<d",
                                           self.take(4 if op == 0x1E else 8))[0])
        if op == 0x38:
            return ("cast", self.number(1), self.expr())
        if op in (0x13, 0x2E, 0x52, 0x54, 0x55):
            return ("typed_cast", op, self.number(4, 8), self.expr())
        if op == 0x42:
            return ("struct_member", self.field(), self.expr())
        if op == 0x2F:
            return ("struct", self.number(4, 8), self.number(), self.sequence(0x30))
        if op == 0x31:
            return ("set_array", self.expr(), self.sequence(0x32))
        if op == 0x65:
            return ("array", self.field(), self.number(), self.sequence(0x66))
        if op == 0x6B:
            return ("array_get", self.expr(), self.expr())
        if op == 0x34:
            start = self.at
            while self.take(2) != b"\x00\x00":
                pass
            return ("const", self.body[start:self.at - 2].decode("utf-16-le"))
        if op == 0x1F:
            return ("const", self.take(self.body.index(0, self.at) - self.at + 1)[:-1].decode())
        if op in (0x24, 0x1D, 0x2C):
            return ("const", self.number(4 if op == 0x1D else 1))
        if op == 0x69:  # expression switch, distinct from a player prompt
            size, end, test = self.number(2), self.number(), self.expr()
            cases = []
            for _ in range(size):
                value, following, result = self.expr(), self.number(), self.expr()
                require(self.pc == following, "条件分支的后继位置不匹配")
                cases.append((value, following, result))
            default = self.expr()
            require(self.pc == end, "多路选择的出口位置不匹配")
            return ("switch", test, cases, default, end)
        raise ValueError(f"未支持的表达式 {op:#x}")

    def read(self, memory_size):
        steps = {}
        while self.at < len(self.body):
            pc = self.pc
            steps[pc] = self.expr()
        require(self.pc == memory_size and steps.get(memory_size - 1) == ("end",),
                "指令段长度或末尾不匹配")
        for expr in steps.values():
            if expr[0] in ("unless", "jump", "push"):
                require(expr[1] in steps, "跳转未落在指令边界上")
        return steps


@dataclass(frozen=True)
class Routine:
    index: int
    offset: int
    size: int
    compiled: int
    parent: int | None
    inputs: tuple
    outputs: tuple
    types: dict
    steps: dict
    issue: str = ""
    local_name: tuple | None = None

    @property
    def graph(self):
        pc = 5 if self.steps.get(0, ("",))[0] == "push" else 0
        return self.steps.get(pc, ("",))[0] == "dispatch"

    @property
    def wrapper(self):
        # Entry functions copy arguments to the graph's persistent frame and
        # dispatch with a logical offset. A body with extra actions is not a wrapper.
        calls = [node for node in self.steps.values() if node[0] == "call"]
        if len(calls) != 1 or any(node[0] not in ("save", "call", "return", "end")
                                  for node in self.steps.values()):
            return None
        _, op, group, params = calls[0]
        if (op == 0x46 and len(params) == 1 and params[0][0] == "const"
                and type(params[0][1]) is int):
            return group, params[0][1]
        return None


def walk(node):
    """Walk expressions without treating variable indices as opcodes."""
    if not isinstance(node, (list, tuple)) or not node:
        return
    if isinstance(node[0], str):
        yield node
        node = node[1:]
    for child in node:
        yield from walk(child)


def calls(fn):
    for pc, expr in fn.steps.items():
        for part in walk(expr):
            if part[0] == "call":
                yield pc, part


def strings(fn):
    return {e[1] for expr in fn.steps.values() for e in walk(expr)
            if e[0] == "const" and isinstance(e[1], str) and e[1]}


def _signature(data, lo, end):
    """Locate the declaration by its header and property count, not by a name index."""
    # Fields have an FName pair, flags, dimension, width, property flags
    # and a type-specific tail. Inner properties of arrays/enums are also present.
    for m in re.finditer(rb"\x01\0\0\0\0(?=.{4}\0\0\0\0)", data[lo:end], re.DOTALL):
        pos = lo + m.start()
        if pos + 17 > end:
            break
        parent, count = struct.unpack_from("<i4xI", data, pos + 5)
        first = pos + 17
        if parent > 0 or parent < -100000 or not count * 47 <= end - first <= count * 230:
            continue
        if count == 0:
            return parent, (), (), {}
        keys = []
        # The high bits of the flags may vary, but the array dimension is one
        # in the cooked declarations currently accepted by this reader.
        for tag in re.finditer(rb"\x01\0\0\0\x01\0\0\0", data[first:end]):
            j = first + tag.start() - 16
            if j < first or j + 47 > end or (keys and j - keys[-1] < 47):
                continue
            typ, ext, name, suffix, width = struct.unpack_from("<4I8xI", data, j)
            # The first package-local name can be ArrayProperty. Only admit
            # index 0 with a matching inner field and an intact dimension tag.
            if typ == 0 and not (width == 16 and any(
                    inner + 47 <= end and data[inner + 8:inner + 16] == data[j + 8:j + 16]
                    and data[inner + 16:inner + 24] == data[j + 16:j + 24]
                    and 0 < struct.unpack_from("<I", data, inner + 24)[0] <= 8192
                    for inner in (j + 47, j + 48))):
                continue
            if ext == 0 and typ < 100000 and name < 100000 and suffix < 100000 and 0 < width <= 8192:
                keys.append(j)
        if not keys or keys[0] != first or len(keys) < count:
            continue
        inputs, outputs, types = [], [], {}
        for j, nxt in zip(keys, keys[1:] + [end]):
            name, suffix, width, flags = struct.unpack_from("<II8xIQ", data, j + 8)
            length = nxt - j
            key = (name, suffix)
            # Inner fields may share an identifier with their enclosing field.
            category = {(1, 53): "bool", (8, 51): "object", (4, 47): "num",
                        (16, 47): "string_like", (1, 51): "byte"}.get((width, length), "other")
            if (width == 16 and nxt + 16 <= end
                    and data[nxt + 8:nxt + 16] == data[j + 8:j + 16]):
                category = "list"
            if width == 12 and length == 47:
                category = "name"
            types.setdefault(key, category)
            if flags & 0x80:
                # Reference pins are supplied by the caller, even when the
                # engine also sets OutParm. Keep real return pins separate.
                is_output = bool(flags & 0x100) and not flags & (0x8000000 | 0x2)
                (outputs if is_output else inputs).append(key)
        return parent, tuple(inputs), tuple(outputs), types
    return None, (), (), {}


def regions(data):
    """Return structurally plausible functions. Later checks validate each body."""
    # Serialized length and logical bytecode size end in two zeros for most
    # cards. Search the complete blob, including the rare >64K routines.
    for match in re.finditer(rb"(?=...\0...\0)", data, re.DOTALL):
        at = match.start()
        memory, size = struct.unpack_from("<II", data, at)
        end = at + size + 8
        if not (3 <= memory and 3 <= size <= memory * 4 and memory <= size * 3
                and end + 16 <= len(data) and data[end - 1] == 0x53):
            continue
        if end + 16 != len(data) and data[end + 13:end + 18] != b"\x01\0\0\0\0":
            continue
        yield at, memory, size


def decode(data):
    """Decode a single intact plaintext export. Keep failures local and explicit."""
    require(data.endswith(b"\xc1\x83\x2a\x9e"), "导出未完整结束")
    routines = {}
    lo = 0
    # Some property declarations contain integers which, by coincidence, can
    # look like a length pair ending at exactly the same terminator.
    alternatives = {}
    for pos, memory, size in regions(data):
        alternatives.setdefault(pos + size + 8, []).append((pos, memory, size))
    for end, possibilities in sorted(alternatives.items()):
        candidates = [(p, a, b, _signature(data, lo, p)) for p, a, b in possibilities if p >= lo]
        if not candidates:
            continue
        declared = [c for c in candidates if c[3][0] is not None]
        if len(declared) > 1:
            # Matching data lengths can occur inside a property declaration.
            # Trust only an unambiguous, fully decoded set of logical addresses.
            checked = []
            for c in declared:
                try:
                    Reader(data[c[0] + 8:end]).read(c[1])
                    checked.append(c)
                except (ValueError, IndexError, KeyError, struct.error, RecursionError):
                    pass
            require(len(checked) == 1, f"函数段结尾 {end} 的声明匹配冲突")
            declared = checked
        pos, memory, size, signature = declared[0] if declared else candidates[-1]
        parent, ins, outs, types = signature
        if parent is None and not routines:
            # Strings may happen to contain a plausible length pair.
            continue
        reader = Reader(data[pos + 8:end])
        issue = ""
        try:
            steps = reader.read(memory)
        except (ValueError, IndexError, KeyError, struct.error, RecursionError) as exc:
            steps = {}
            issue = f"{exc} @ {reader.pc}"
        if parent is None:
            issue = issue or "函数参数声明无法校验"
        index = 3 + len(routines)
        routines[index] = Routine(index, pos, size, memory, parent, ins, outs, types, steps, issue)
        lo = end
    if routines:
        from .field_evidence import function_map
        try:
            names = function_map(data, routines)
        except (ValueError, KeyError, IndexError, struct.error):
            # A standalone instruction sample can be decoded independently.
            # It supplies no evidence for numeric virtual call targets.
            pass
        else:
            for key, index in names.items():
                routines[index] = replace(routines[index], local_name=key)
    return routines


def class_names(routines):
    names = {f.local_name: f.index for f in routines.values() if f.local_name is not None}
    return names if len(names) == len(routines) and set(names.values()) == routines.keys() else {}
