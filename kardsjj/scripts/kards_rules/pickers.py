"""Prove an actual finite set of replies, independently of the wait-for-hand bit."""
from collections import Counter

from .analysis import recompile
from .bytecode import require
from .selection_scenes import fixed_pool, probe_selection_tree
from .storage import digest
from .validation import observed, unknowns, unresolved_dependencies


def plan(rows):
    subjects = {}
    for row in rows:
        scope = row.get("hand_scope", {})
        if not row.get("has_hand_entry") or not scope.get("complete"):
            continue
        if "selectCardToDraw" in scope.get("functions", []):
            subjects[row["id"]] = row["program_sha256"]
    if not subjects:
        return {}
    return {"pickers": dict(subjects=subjects,
                            candidates={r["id"]: r["program_sha256"] for r in rows if r.get("compiled")})}


def check_path(row, pool):
    """Every selection must be followed to completion inside a fresh state."""
    if not row.get("treeComplete") or not row.get("choiceVerified") or row.get("choiceIssue"):
        return False
    queries, answers = row.get("queries", []), row.get("replies", [])
    if len(queries) != len(answers) or not answers or row.get("continuationPending"):
        return False
    for prompt, answer in zip(queries, answers):
        if prompt.get("fn") != "selectCardToDraw" or prompt.get("sourceId") != 31:
            return False
        offers, index = answer.get("offers", []), answer.get("index")
        if type(index) is not int or not 0 <= index < len(offers) or answer.get("selected") != offers[index]:
            return False
        if answer["kind"] == "pool":
            if not pool or [o.get("name") for o in offers] != list(pool) or not answer.get("createdId"):
                return False
        elif answer["kind"] == "deck":
            if not prompt.get("fromDeck") or not offers or not all(
                    o.get("id") in row["before"]["decks"][0] for o in offers):
                return False
        else:
            return False
    return observed(row, experimental=True, dependencies=pool)


def run(payload, items, manifest, index, home, seed, helpers):
    programs, failed, pools = {}, {}, {}
    def compile_one(key, checksum):
        if key in failed or key in programs:
            return
        try:
            programs[key] = recompile(items[key], manifest, index, checksum, helpers=helpers)
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            failed[key] = str(exc)
    for key, checksum in payload["subjects"].items():
        compile_one(key, checksum)
        pools[key] = fixed_pool(programs.get(key, {})) or ()
    deps = set().union(*pools.values())
    for key in deps & payload["candidates"].keys():
        compile_one(key, payload["candidates"][key])
    known = deps & programs.keys()
    subjects = sorted(payload["subjects"].keys() & programs.keys())
    results = {key: dict(paths=[], status="compile_changed", error=failed[key], observed=0) for key in
               payload["subjects"].keys() - programs.keys()}
    batches = [probe_selection_tree(subjects, programs, home=home, seed=seed, mode="baseline",
                                    dependencies=sorted(known), max_depth=4, max_paths=64) for _ in range(2)]
    for key, first, replay in zip(subjects, *batches, strict=True):
        require(first["name"] == key == replay["name"], "提示树卡牌对应关系异常")
        pool, same = pools[key], digest(first) == digest(replay)
        paths, absent = [], sorted(set(pool) - known)
        complete = bool(first.get("treeComplete") and same and not absent)
        for p in first["paths"]:
            missing = set(unknowns(p)) | set(unresolved_dependencies(p, pool)) | set(absent)
            if p.get("choiceIssue") == "unproven_pool":
                missing.add("selectCardToDraw<动态候选池未核对>")
            ok = bool(complete and not missing and check_path(p, pool))
            status = p.get("status", "unverified")
            if not ok and status == "observed_effect":
                status = "choice_trace_incomplete"
            paths.append(dict(p, ok=ok, missing=sorted(missing), repeatable=same,
                              grade="yellow" if ok else "red", status=status))
        results[key] = dict(paths=paths, tree_complete=complete, pool=list(pool),
                            observed=sum(p["ok"] for p in paths), repeatable=same,
                            status=first["status"], digest=digest(first), missing=absent)
    return results


def attach(rows, batches):
    totals = Counter(tested=0, complete=0, paths=0, observed=0, cards=0, added=0)
    for c in rows:
        if c["id"] not in batches:
            continue
        tree = c["picker"] = batches[c["id"]]
        if c.get("trial", {}).get("status") == "unresolved_declaration":
            for t in tree["paths"]:
                t.update(ok=False, grade="red", status="unresolved_declaration")
            tree["observed"] = 0
        totals["tested"] += 1
        totals["complete"] += int(bool(tree.get("tree_complete")))
        totals["paths"] += len(tree["paths"])
        totals["observed"] += tree["observed"]
        if not tree["observed"]:
            continue
        require(tree.get("tree_complete") and tree.get("repeatable"), "选择树未完成，不能接受效果")
        totals["cards"] += 1
        if not c["executable"]:
            totals["added"] += 1
            c.update(executable=True, grade="yellow", reason="逐项核对候选、实际选择及去向，局面中的选择分支可重复")
    return dict(totals)
