"""Local report storage. Immutable snapshots plus a replaceable local pointer."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data/kards-rules"

# One allow-list for the live source fingerprint and the checkpoint reader.
# Never recursively archive scratch directories or installed kernel files.
DRIVER_PACKAGES = ("experimental", "kernel", "choices", "event_scenes", "actions", "selection_scenes",
                   "random_trials", "reactions", "pool_trials", "keyword_trials", "pool_choices", "innate_trials",
                   "event_contexts", "catalog_contexts", "novel_trials", "veteran_trials", "creation_evidence",
                   "entry_extensions", "static_children", "reaction_contexts", "entry_conditions", "passive_events",
                   "veteran_contexts", "predicate_trials", "hand_replies", "entry_collections", "receiver_evidence",
                   "conversion_contexts", "receiver_contexts", "collection_sources", "choice_sources",
                   "damage_contexts", "reveal_contexts", "guard_changes", "operand_sources", "counter_contexts",
                   "turn_contexts", "draw_contexts", "paid_contexts", "self_draw_contexts", "deck_contexts", "static_actions",
                   "selection_contexts", "current_entries", "inherited_actions",
                   "native_signatures", "graph_deltas", "shared_signatures", "position_trials", "name_evidence", "hand_targets", "movement_contexts", "hand_catalog", "combat_contexts", "targeted_contexts", "progress_contexts", "forecast_trials", "entry_observers", "signature_bodies", "entry_guards", "conditional_plays", "weather_choices", "battlefield_spawns", "catalog_deliveries", "catalog_battlefield", "exit_contexts", "summon_contexts", "pool_spawns")


def fingerprint(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return fingerprint(canonical(value))


def read(path):
    return json.loads(Path(path).read_bytes())


def _replace_pointer(tmp, path):
    # Windows can deny an atomic rename while a reader briefly has active.json
    # open. Reuse the already flushed file. Never unlink the previous pointer.
    for delay in (0.01, 0.02, 0.04, 0.08, 0.16, 0.32, None):
        try:
            os.replace(tmp, path)
            return
        except OSError as exc:
            if delay is None or getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(delay)


def save(path, value, *, immutable=False, compact=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = canonical(value) if compact else (json.dumps(value, ensure_ascii=False, indent=2,
                                                          allow_nan=False) + "\n").encode()
    if immutable and path.exists():
        if canonical(read(path)) != canonical(value):
            raise ValueError(f"已有结果内容不同，拒绝覆盖 {path}")
        return path
    with tempfile.NamedTemporaryFile(prefix=".partial-", dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        out.write(payload)
        out.flush()
        os.fsync(out.fileno())
    try:
        if immutable:
            try:
                os.link(tmp, path)
            except FileExistsError:
                if canonical(read(path)) != canonical(value):
                    raise ValueError(f"结果文件冲突 {path}")
        else:
            _replace_pointer(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def snapshot(root, label, value):
    return save(Path(root) / str(value["build"]) / f"{label}-{digest(value)[:16]}.json",
                value, immutable=True)
