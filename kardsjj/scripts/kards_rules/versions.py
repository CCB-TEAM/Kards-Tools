"""Immutable local candidates and a transactional selection history.

Scopes are named effects or scenarios, not a claim about the whole card pool.
Edges point from each consumer to the nodes it uses. A changed dependency
invalidates consumers in the candidate only. Old runs keep their snapshot.
"""
from collections import defaultdict, deque
from hashlib import sha256
import json
from pathlib import Path
import re
import time

from .jobs import _connect, _json, _transaction


def affected(changed, dependencies):
    """Transitive reverse closure including changed nodes, even with cycles."""
    reverse = defaultdict(set)
    for consumer, deps in dependencies.items():
        for dep in deps:
            reverse[dep].add(consumer)
    found = set(changed)
    pending = deque(found)
    while pending:
        for parent in reverse[pending.popleft()]:
            if parent not in found:
                found.add(parent)
                pending.append(parent)
    return found


def _nodes(fingerprints, dependencies):
    return set(fingerprints) | dependencies.keys() | {dep for deps in dependencies.values() for dep in deps}


def _normalize(mapping):
    result = {}
    for key, items in mapping.items():
        if isinstance(items, str) or not isinstance(items, (set, list, tuple)):
            raise ValueError(f"{key} 需要名称列表")
        if any(not isinstance(item, str) or not item.strip() for item in items):
            raise ValueError(f"{key} 的依赖或测试名称不明确")
        result[key] = sorted(set(items))
    return result


def _live_ok(proof, build):
    return (isinstance(proof, dict) and str(proof.get("build")) == build
            and proof.get("independent") is True and proof.get("matched") is True
            and re.fullmatch("[0-9a-fA-F]{64}", str(proof.get("record_sha256", ""))))


def _reasons(candidate):
    build, rules = candidate["build"], candidate["rules"]
    grades, proofs = candidate["grades"], candidate["live_evidence"]
    required, checks = candidate["required"], candidate["checks"]
    fingerprints, deps = candidate["fingerprints"], candidate["dependencies"]
    if not build.isdecimal() or int(build) <= 0:
        yield "Steam 构建号缺失或无效"
    if not rules:
        yield "缺少有效规则"
    for name in sorted(_nodes(fingerprints, deps) | rules.keys()):
        value = fingerprints.get(name)
        if not isinstance(value, str) or not value.strip():
            yield f"未核对指纹 {name}"
    for scope in sorted(rules):
        if not scope.strip() or not rules[scope]:
            yield f"规则内容为空 {scope}"
        if not required.get(scope):
            yield f"缺少必测项 {scope}"
        if scope not in grades:
            yield f"缺少证据等级 {scope}"
    for scope, level in sorted(grades.items()):
        if level not in ("blue", "green"):
            yield f"证据等级未通过 {scope} ({level})"
        if level == "green" and not _live_ok(proofs.get(scope), build):
            yield f"缺少同构建独立实战凭据 {scope}"
    for test in sorted(set(checks) | {t for tests in required.values() for t in tests}):
        if checks.get(test) is not True:
            yield f"测试未通过或缺失 {test}"


class VersionStore:
    """Run tests before publish. Historical test outcomes are never carried forward."""

    def __init__(self, db_path):
        self.db = _connect(Path(db_path).resolve())
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS jj_versions(
              version_id TEXT PRIMARY KEY, report TEXT NOT NULL, digest TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS jj_selection(
              seq INTEGER PRIMARY KEY, version_id TEXT NOT NULL REFERENCES jj_versions(version_id),
              action TEXT NOT NULL, at REAL NOT NULL);
        """)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.db.close()

    def get(self, version_id):
        row = self.db.execute("SELECT report,digest FROM jj_versions WHERE version_id=?",
                              (version_id,)).fetchone()
        if row is None:
            return None
        if sha256(row["report"].encode()).hexdigest() != row["digest"]:
            raise ValueError(f"版本快照校验失败 {version_id}")
        report = json.loads(row["report"])
        if report.get("version_id") != version_id:
            raise ValueError(f"版本身份不符 {version_id}")
        return report

    def current(self):
        row = self.db.execute("SELECT version_id FROM jj_selection ORDER BY seq DESC LIMIT 1").fetchone()
        if row is None:
            return None
        report = self.get(row["version_id"])
        if not report or not report["accepted"]:
            raise ValueError("选定版本不可用，须核对本地版本记录")
        return report

    def plan(self, fingerprints, dependencies, *, build=None):
        """Nodes to retest. Include removed edges so their old consumers cannot escape."""
        return self._plan(self.current(), fingerprints, _normalize(dependencies), build)

    @staticmethod
    def _plan(selected, fingerprints, new, build):
        if selected is None:
            return _nodes(fingerprints, new)
        old_fp = selected["fingerprints"]
        old = selected["dependencies"]
        all_nodes = _nodes(fingerprints, new) | _nodes(old_fp, old)
        if build is not None and str(build) != selected["build"]:
            return all_nodes
        changed = {k for k in all_nodes if old_fp.get(k) != fingerprints.get(k)
                   or old.get(k, []) != new.get(k, []) or not fingerprints.get(k)}
        merged = {k: set(old.get(k, [])) | set(new.get(k, [])) for k in new.keys() | old.keys()}
        return affected(changed, merged)

    def publish(self, version_id, build, *, rules, grades, fingerprints, dependencies,
                required, checks, live_evidence=None, activate=True):
        """Append a snapshot, selecting it atomically only if all gates pass.

        required maps each rule ID to its test names. checks maps fresh test
        names to booleans. Every rule and dependency must carry a fingerprint.
        Set activate=False when a caller must first durably publish its report.
        Repeating publish never changes a prior selection or activates a staged row.
        """
        if not isinstance(version_id, str) or not version_id.strip():
            raise ValueError("版本编号不能为空")
        if type(activate) is not bool:
            raise ValueError("选用版本的开关须为布尔值")
        candidate = dict(version_id=version_id, build=str(build), rules=rules, grades=grades,
                         fingerprints=fingerprints, dependencies=_normalize(dependencies),
                         required=_normalize(required), checks=checks, live_evidence=live_evidence or {})
        candidate = json.loads(_json(candidate))  # preserve the exact immutable values
        with _transaction(self.db):
            existing = self.get(version_id)
            if existing is not None:
                if _json({k: existing[k] for k in candidate}) != _json(candidate):
                    raise ValueError(f"不能覆盖已存在的版本 {version_id}")
                return existing
            reasons = list(_reasons(candidate))
            selected = self.current()
            invalidated = self._plan(selected, fingerprints, candidate["dependencies"], build)
            # Parser or test changes can affect an unchanged source fingerprint.
            if selected is not None:
                modified = {name for field in ("rules", "grades", "required")
                            for name in selected[field].keys() | candidate[field].keys()
                            if _json(selected[field].get(name)) != _json(candidate[field].get(name))}
                invalidated.update(affected(modified, candidate["dependencies"]))
            report = dict(candidate, accepted=not reasons, reasons=reasons,
                          invalidated=sorted(invalidated), created=time.time())
            if not activate:
                # A rollback to the same ID also advances the selection sequence.
                report["selection_base"] = self._selection_seq()
            body = _json(report)
            self.db.execute("INSERT INTO jj_versions VALUES(?,?,?)",
                            (version_id, body, sha256(body.encode()).hexdigest()))
            if activate and report["accepted"]:
                self._choose(version_id, "publish")
            return report

    def _selection_seq(self):
        return self.db.execute("SELECT COALESCE(MAX(seq), 0) FROM jj_selection").fetchone()[0]

    def activate(self, version_id):
        """Select a staged candidate after the caller verified the durable report.

        A later selection or manual rollback takes priority over an interrupted
        attempt. Repeating a successful call never adds a second history entry.
        """
        with _transaction(self.db):
            report = self.get(version_id)
            if not report or report["accepted"] is not True or any(_reasons(report)):
                raise ValueError(f"不能选用未通过的版本 {version_id}")
            current = self.current()
            if current and current["version_id"] == version_id:
                return True
            if report.get("selection_base") != self._selection_seq():
                return False
            self._choose(version_id, "publish")
            return True

    def _choose(self, version_id, action):
        self.db.execute("INSERT INTO jj_selection(version_id,action,at) VALUES(?,?,?)",
                        (version_id, action, time.time()))

    def rollback(self, version_id):
        with _transaction(self.db):
            report = self.get(version_id)
            if report is None or not report["accepted"]:
                raise ValueError(f"不能选用未通过的版本 {version_id}")
            if not self.db.execute("SELECT 1 FROM jj_selection WHERE version_id=? LIMIT 1",
                                   (version_id,)).fetchone():
                raise ValueError(f"不能回退到尚未正式选用的候选 {version_id}")
            self._choose(version_id, "rollback")
            return report

    def history(self):
        return [dict(row) for row in self.db.execute("SELECT * FROM jj_selection ORDER BY seq")]
