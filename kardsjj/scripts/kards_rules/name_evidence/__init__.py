"""Read-only evidence. An inferred name never changes the simulator defaults."""
from collections import Counter
from collections.abc import Mapping

from .. import alignment, inventory, pool, rarity, static_evidence as static
from ..bytecode import require
from ..storage import digest
from . import _branch, _hypotheses, _scope
from ._controls import contrast, driver_sha256
from ._tags import attest


def _summary(sites):
    skip = Counter(s["skip_custom_always"] for group in sites.values() for s in group)
    modes = [set(s["skip_custom_always"] for s in group) for group in sites.values()]
    return dict(cards=len(sites), calls=sum(skip.values()), bypass=skip[True], consult=skip[False],
                bypass_only=modes.count({True}), consult_only=modes.count({False}), mixed=modes.count({True, False}))


def _extract(cards, catalog, helpers, manifest, home, index, full):
    home, manifest = pool._local(home), pool._local(manifest)
    if isinstance(cards, Mapping):
        cards = cards.values()
    build, faces, rows, _ = pool._members(cards, catalog, None)
    require(build == static.BUILD and catalog["sha256"] == rarity.SNAPSHOT, "unreviewed_name_catalog")
    source, branch = _branch.review(manifest)
    if helpers is None:
        from ..pipeline import helper_status
        helpers = helper_status(manifest)
    require(helpers.get("source") == source, "name_helper_source_changed")
    reference = static.load_reference(home)
    require(reference["pinned"], "unknown_name_reference")
    if index is None:
        index, _ = alignment.load_index(home)
    origin, groups, anchors, sites, tentative, missing = _scope.scan(rows, manifest, index, helpers, full)
    origin.update(helper_sha256=source["sha256"], catalog_sha256=catalog["sha256"],
                  reference_sha256=reference["hashes"]["live"])
    candidate, controls = _hypotheses.classify(groups, anchors, reference["live"], branch)
    native = sorted(k for k in anchors if not groups[k]["has_local_functions"] and groups[k]["kind"] in pool.UNIT)
    summary = dict(cards=len(rows), compiled=sum(bool(r.get("compiled")) for r in rows.values()),
                   custom_cards=len(anchors), native_custom=len(native), chooser=_summary(sites),
                   tentative=_summary(tentative), unparsed=len(missing), controls=controls,
                   label_verified=False, eligible=False)
    result = dict(source=origin, candidate=candidate, random_sites=sites, tentative_sites=tentative,
                  branch=branch, summary=summary, unparsed=missing, native_custom_ids=native,
                  site_sha256=digest(sorted((k, groups[k]["sha256"], groups[k]["program_sha256"], v)
                                             for k, v in sites.items())),
                  label_verified=False, execution_verified=False, default_enabled=False, eligible=False)
    if full:
        from . import _tags
        result.update(groups=groups)
        summary.update(_tags.audit(groups, faces, branch, home))
    return result


def priority(cards, catalog, helpers=None, *, manifest=inventory.STEAM, home=alignment.HOME, index=None):
    """Recompute the conditional random-pool hypothesis and all checked caller PCs."""
    return _extract(cards, catalog, helpers, manifest, home, index, False)


def observe(cards, catalog, helpers=None, *, manifest=inventory.STEAM, home=alignment.HOME, index=None):
    """Full local comparison, including independently held out tag-query shapes."""
    return _extract(cards, catalog, helpers, manifest, home, index, True)


def inspect_report(report, **kwargs):
    return observe(report["cards"], report["catalog"], **kwargs)
