"""Bind current rarity to independently obtained public metadata, without card text."""
from collections import Counter
import hashlib
import json
from pathlib import Path

from . import catalog
from .bytecode import require
from .storage import digest


NAMES = {"Standard": "Common", "Limited": "Uncommon", "Special": "Rare", "Elite": "Unique"}
PUBLIC_SOURCE = "b5017374ca3478d86d31b81bd332dbc662cef3174da8efbb0f9746b189e8066a"
SNAPSHOT = "17d1ba7412bb0e3041fefb75e8873cdae4ec08c71643c8a8cf8f4d20a28c804b"
PROFILE = "50d3346194eae365062e8381427f2b15e833f27057b3a0ab7e7def0fb434d20f"


def attest(path):
    """Reproduce the older snapshot's missing column from its original local source."""
    raw = Path(path).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == PUBLIC_SOURCE, "官网输入内容不同")
    nodes = json.loads(raw)
    faces = catalog.load_snapshot("27198077")
    require(faces["sha256"] == SNAPSHOT, "已有官网清单不是核对时的版本")
    current = catalog.snapshot(nodes.values(), "27198077", observed=faces["observed"])
    reduced = [{k: v for k, v in row.items() if k != "rarity"} for row in current["cards"]]
    require(reduced == faces["cards"], "既有官网字段不同")
    result = [(row["id"], row["official_id"], row["import_id"], NAMES[row["rarity"]])
              for row in current["cards"]]
    fingerprint = digest(sorted(result))
    require(fingerprint == PROFILE, "官方稀有度复核不一致")
    return dict(steam_build="27198077", fingerprint=fingerprint, source_sha256=PUBLIC_SOURCE,
                catalog_sha256=SNAPSHOT, count=len(result), counts=dict(Counter(t[3] for t in result)))


def comparison(build, snapshot_sha, faces, definitions):
    entries = sorted((key, face["official_id"], face["import_id"], definitions[key].get("rarity"))
                     for key, face in faces.items())
    fingerprint = digest(entries)
    counts = dict(Counter(row[3] for row in entries if row[3] in NAMES.values()))
    if build == "27198077" and snapshot_sha == SNAPSHOT:
        return dict(matched=fingerprint == PROFILE and len(entries) == 1745, source_sha256=PUBLIC_SOURCE,
                    fingerprint=fingerprint, counts=counts)
    # Newly downloaded snapshots retain a public rarity column. It is usable
    # only after a complete identity join and agreement with the client.
    matched = bool(entries) and all(face.get("rarity") in NAMES and
                      definitions[key].get("rarity") == NAMES[face["rarity"]] for key, face in faces.items())
    return dict(matched=matched, source_sha256=snapshot_sha, fingerprint=fingerprint, counts=counts)


def bind(pool, faces):
    proof = comparison(pool["build"], pool["catalog_sha256"], faces, pool["definitions"])
    proof["recovered"] = 0
    if proof["matched"]:
        for key, fields in list(pool["unknown"].items()):
            if fields.get("rarity") == "no_comparison":
                fields.pop("rarity")
                proof["recovered"] += 1
                if not fields:
                    del pool["unknown"][key]
    pool["rarity_evidence"] = proof
