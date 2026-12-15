"""Optional isolated KLink counterfactuals, separate from the inexpensive scan."""
from collections.abc import Mapping

from .. import alignment, analysis, bytecode, inventory, pool, static_actions
from ..bytecode import require
from ..inherited_actions import _driver, contrasts
from ..static_actions import scenes
from ..static_children import profiles as children
from ..storage import digest
from ._branch import PRIORITY


def driver_sha256(home=alignment.HOME):
    return _driver.signature(pool._local(home))


def _paired(trial, with_marker, without, profile, order):
    expected = contrasts._challenge(trial, [PRIORITY], profile, order)
    control = contrasts._challenge(trial, [], profile, order)
    require(digest(expected) == digest(with_marker) and digest(control) == digest(without),
            "unpredicted_priority_comparison")
    require(with_marker["cursor"] == without["cursor"] and with_marker["seed"] == without["seed"],
            "random_stream_divergence")
    if trial["skip"]:
        require(with_marker["selected"] == without["selected"], "skip_ignored")
    else:
        require(with_marker["selected"] == 31, "priority_not_observed")
    return dict(original=with_marker["selected"], masked=without["selected"],
                changed=with_marker["selected"] != without["selected"],
                cursor=with_marker["cursor"], final_seed=with_marker["seed"],
                sha256=digest([with_marker, without]))


def contrast(report, proof, *, home=alignment.HOME, manifest=inventory.STEAM, draws=16):
    """Contrast a pinned legacy marker against its omission. No user game is opened."""
    require(type(draws) is int and 1 <= draws <= 256, "bad_number_of_seeds")
    home, manifest = pool._local(home), pool._local(manifest)
    cards, catalog = report["cards"], report["catalog"]
    rows = []
    for item in cards.values() if isinstance(cards, Mapping) else cards:
        if item.get("official_id") and item["static"].get("has_local_functions") is False and "segments" not in item:
            current = dict(item, steam_build=catalog["steam_build"])
            item = dict(item, segments=len(bytecode.decode(analysis.read_record(current, manifest))))
        rows.append(item)
    candidate, seed = proof["candidate"], report["seed"]
    require(type(seed) is int and 0 <= seed < 2**64 and candidate.get("id")
            and proof["eligible"] is candidate["label_verified"] is candidate["default_enabled"] is False
            and candidate["label"] == PRIORITY and candidate["reference_agrees"] is True
            and proof["source"]["catalog_sha256"] == catalog["sha256"], "not_a_priority_hypothesis")
    subject = candidate["id"]
    index = children.audit(rows, catalog, manifest=manifest, home=home)
    require(index["registry_sha256"] == proof["source"]["registry_sha256"]
            and proof["source"]["identities_sha256"] == digest(sorted(
                (row["id"], row["sha256"]) for row in rows if row.get("official_id"))),
            "stale_priority_evidence")
    groups = static_actions._subjects(rows, index, children._tags(home), manifest)
    matched = [r for r in rows if r["id"] == subject]
    require(len(matched) == 1 and matched[0]["sha256"] == candidate["sha256"]
            and matched[0]["static"]["custom_name_indices"] == {"119": candidate["index"]},
            "candidate_and_profile_differ")
    neutral = scenes.fixtures(groups)["light"]
    fixtures = {k: groups[k] for k in (subject, neutral)}
    available, original, masked, markers, order = contrasts._records(rows, fixtures, home, manifest)
    require(available == fixtures.keys() and markers == {subject: [PRIORITY]} and subject != neutral
            and set(original) == set(masked) == {subject, neutral, order["id"]}
            and original[subject]["customName1"] == PRIORITY and not original[neutral].get("customName1"),
            "unreviewed_control_definitions")
    profiles = {k: g["profile"] for k, g in fixtures.items()}
    trials = [dict(id=subject, owner=owner, control=neutral, order=order["id"],
                   reverse=reverse, skip=skip, seed=(seed+j) % 2**64)
              for j in range(draws) for owner in (1, 2) for reverse in (False, True) for skip in (False, True)]
    signature = _driver.signature(home)
    samples = []
    for table in (original, masked):
        outputs = []
        for expected, (scene, a, b) in zip(trials, _driver.legacy(home, "fields", profiles, table, trials), strict=True):
            require(digest(expected) == digest(scene) and digest(a) == digest(b), "nonrepeatable_priority_trial")
            outputs.append(a)
        samples.append(outputs)
    deltas = [_paired(t, a, b, profiles[subject], order) for t, a, b in zip(trials, *samples, strict=True)]
    values = {(t["seed"], t["owner"], t["reverse"], t["skip"]): d for t, d in zip(trials, deltas)}
    for (s, side, rev, bypass), d in values.items():
        mirror = values[s, 3-side, rev, bypass]
        other = values[s, side, not rev, bypass]
        require(all(mirror[k] == d[k] for k in ("original", "masked", "cursor", "final_seed"))
                and {other["masked"], d["masked"]} == {31, 33}, "priority_order_or_side_bias")
    require(_driver.signature(home) == signature, "priority_driver_changed")
    stats = dict(draws=draws, owners=2, input_orders=2, marker_states=2, skip_states=2, repeats=2,
                 pairs=len(deltas), runs=4*len(deltas), changed=sum(d["changed"] for d in deltas),
                 bypass_changed=sum(d["changed"] for t, d in zip(trials, deltas) if t["skip"]))
    return dict(id=subject, sha256=candidate["sha256"], neutral=neutral, seed=seed, summary=stats, **stats,
                driver_sha256=signature, sample_sha256=digest(deltas), scope="legacy_only",
                label_verified=False, execution_verified=False, default_enabled=False, eligible=False)
