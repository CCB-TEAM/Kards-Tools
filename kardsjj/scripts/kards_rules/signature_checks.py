"""Identify call candidates and isolate any direct trials of reconstructed entries."""
from collections import Counter, defaultdict

from . import analysis, diagnostics, revision, shared_signatures as shared, native_signatures as native
from . import entry_guards as guards, signature_bodies as bodies
from .bytecode import require
from .storage import digest

KEY = "confirmation/external-signatures"
NATIVE = "confirmation/native-signatures"
BODIES = "confirmation/recovered-entries"
GUARDS = "confirmation/entry-guards"


def _targets(rows):
    return sorted(r["id"] for r in rows if r.get("official_id") and r.get("parsed") and not r.get("generated"))


def plan(rows,jobs,catalog):
    if catalog.get("steam_build")!=revision.BASE or "veteran-actions" not in jobs or not (ids:=_targets(rows)):
        return {}
    plan = shared.input_summary(rows,catalog,targets=ids)
    return {key:dict(jobs["veteran-actions"], signatures=plan) for key in (KEY, NATIVE)}


def run(payload,items,catalog,manifest,index,home,helpers,reference, *, imports=False):
    source_api = native if imports else shared
    _,rows = diagnostics.roster_for_task(payload,items,catalog,manifest,home,reference)
    for r in rows:
        key = r["id"]
        r.update(payload["programs"].get(key,{}),compiled=key in payload["programs"])
    source = payload["signatures"]
    require(source==shared.input_summary(rows,catalog,targets=source["targets"]), "signature_inputs_changed")
    proof = source_api.observe(rows,catalog,helpers,manifest=manifest,home=home,index=index,targets=source["targets"])
    require(proof["inputs"]==source,"signature_source_changed")
    # Read back each call site from the current client file. Check parameter
    # positions, output directions, leave-one-card-out support and label order.
    receipts = {}
    roster = {row["id"]:row for row in rows}
    for k in source["targets"]:
        item = roster[k]
        bindings = source_api.bindings(proof,item,analysis.read_record(item,manifest),
                                   allow_context=True,manifest=manifest)
        clean = {str(slot):v for (op,slot),v in bindings.items()
                 if op in ((0x1C,0x68) if imports else (0x45,))}
        require(len(clean)==len(bindings) and clean.keys()=={
            slot for slot,m in proof["groups"][k]["methods"].items() if m["compiler_candidate"]},
            "signature_recheck_incomplete")
        receipts[k] = digest(clean)
    return dict(proof=proof,receipts=receipts)


def _group(key,card,g,proof):
    require(g["sha256"]==card["sha256"] and not g["eligible"] and not g["execution_verified"]
            and not g["whole_card"] and g["methods_sha256"]==digest(g["methods"])
            and g["select_target"]==card["static"]["select_target"],"signature_card_changed")
    accepted, sites, labels = {}, set(), set()
    for slot, info in g["methods"].items():
        require(str(int(slot))==slot and info["sites"] and not info["eligible"]
                and not info["execution_verified"],"signature_slot")
        for loc in info["sites"]:
            address = loc["routine"],loc["pc"]
            require(address not in sites,"signature_site_duplicate")
            sites.add(address)
        if not info["compiler_candidate"]:
            continue
        name,decl,route = info["name"],info["declaration"],info["evidence"]
        validation = proof["validation"]["methods"][route][name]
        meta = proof["declarations"][str(decl)]
        require(name not in labels and validation["cards"]>=2 and validation["wrong"]==0
                and decl in info["declaration_candidates"] and info["signature"]==meta["signature"]
                and info["contract"]["status"]=="matched" and meta["outputs"]==info["contract"]["outputs"]
                and info["route"] in ("declaration","conditional"), "signature_binding_unsupported")
        labels.add(name)
        accepted[slot] = dict(name=name,declaration=decl,receiver=info["receiver"],signature=info["signature"],
                              outputs=info["contract"]["outputs"],sites=info["sites"],evidence=route,
                              adapter=None,conditional=info["route"]=="conditional",
                              eligible=False,execution_verified=False)
    return accepted


def attach_native(report,result,catalog,helpers):
    proof, receipts = result["proof"],result["receipts"]
    cards = report["cards"]
    rows = {r["id"]:r for r in cards if r.get("official_id")}
    targets = _targets(cards)
    groups,source = proof["groups"],proof["source"]
    validation = proof["validation"]
    require(proof["inputs"]==native.input_summary(cards,catalog,targets=targets)
            and proof["binding_scope"]=="native_imports_only"
            and proof["eligible"] is proof["execution_verified"] is proof["default_enabled"] is False
            and validation["grouping"]=="one_complete_card" and validation["execution_verified"] is False
            and validation["held_cards"]>0 and validation["consensus"]["calls"]>0
            and validation["same_structure"]["consensus"]["calls"]>0
            and set(targets)==groups.keys()==receipts.keys()
            and source["catalog_sha256"]==catalog["sha256"] and source["steam_build"]==revision.BASE
            and all(source[k]==v for k,v in helpers["source"].items())
            and source["targets_sha256"]==digest(sorted((k,rows[k]["sha256"]) for k in targets))
            and proof["proof_sha256"]==digest({k:v for k,v in proof.items() if k!="proof_sha256"}),
            "native_signature_provenance")
    require(all(proof["summary"][k]==v for k,v in native.totals(groups).items()),
            "native_signature_counts")
    consumers = defaultdict(set)
    for k in targets:
        require(groups[k]["select_target"]==rows[k]["static"]["select_target"],"native_signature_profile")
        bindings = native.reconstruct(proof,rows[k],allow_context=True)
        normalized = {str(slot):v for (op,slot),v in bindings.items() if op in (0x1C,0x68)}
        require(len(normalized)==len(bindings) and digest(normalized)==receipts[k],"native_signature_receipt")
        for m in normalized.values():
            consumers[m["name"]].add(k)
    for k in targets:
        rows[k]["native_signatures"]=groups[k]
    report["native_signature_checks"] = dict({k:v for k,v in proof.items() if k!="groups"},
        consumers={n:sorted(ids) for n,ids in sorted(consumers.items(),key=lambda x:(-len(x[1]),x[0]))},
        receipts_sha256=digest(receipts))


def attach(report,result,catalog,helpers):
    proof,receipts = result["proof"],result["receipts"]
    rows = report["cards"]
    index = {r["id"]:r for r in rows if r.get("official_id")}
    targets = _targets(rows)
    groups,source = proof["groups"],proof["source"]
    validation,summary = proof["validation"],proof["summary"]
    require(proof["inputs"]==shared.input_summary(rows,catalog,targets=targets)
            and proof["binding_scope"]=="external_shared_only"
            and proof["eligible"] is proof["execution_verified"] is proof["default_enabled"] is False
            and validation["grouping"]=="one_complete_card" and validation["execution_verified"] is False
            and validation["held_cards"]>0 and set(targets)==groups.keys()==receipts.keys()
            and source["catalog_sha256"]==catalog["sha256"] and source["steam_build"]==revision.BASE
            and all(source[k]==v for k,v in helpers["source"].items())
            and source["targets_sha256"]==digest(sorted((k,index[k]["sha256"]) for k in targets))
            and proof["proof_sha256"]==digest({k:v for k,v in proof.items() if k!="proof_sha256"}),
            "signature_provenance")
    totals = shared._resolver.totals(groups)
    for k,v in totals.items():
        if k=="remaining":
            require(Counter(map(digest,summary[k]))==Counter(map(digest,v)), "signature_declaration_counts")
        else:
            require(summary[k]==v, "signature_counts")
    by_label,checked = defaultdict(set), {}
    for k in targets:
        candidates = _group(k,index[k],groups[k],proof)
        require(digest(candidates)==receipts[k],"signature_receipt")
        for m in candidates.values():
            by_label[m["name"]].add(k)
        checked[k] = groups[k]
    for k,g in checked.items():
        index[k]["external_signatures"] = g
    report["signature_checks"] = dict({k:v for k,v in proof.items() if k!="groups"},
        consumers={n:sorted(ids) for n,ids in sorted(by_label.items(),key=lambda x:(-len(x[1]),x[0]))},
        receipts_sha256=digest(receipts))


def sources(report):
    """Reassemble lossless proofs, excluding indexes added only for the viewer."""
    for key, field in (("signature_checks", "external_signatures"), ("native_signature_checks", "native_signatures")):
        proof = {k:v for k,v in report[key].items() if k not in ("consumers", "receipts_sha256")}
        proof["groups"] = {row["id"]:row[field] for row in report["cards"] if field in row}
        require(proof["proof_sha256"] == digest({k:v for k,v in proof.items() if k != "proof_sha256"}),
                "changed_signature_groups")
        yield proof


def entry_jobs(report, jobs, catalog):
    if not all(k in report for k in ("signature_checks", "native_signature_checks")):
        return {}
    shared_proof, native_proof = sources(report)
    inputs = bodies.input_summary(report["cards"], catalog, shared_proof, native_proof)
    # Store both inputs, so this job can restart before the earlier phases are reattached.
    base = dict(jobs["veteran-actions"], body_inputs=inputs, shared=shared_proof, native=native_proof)
    return {BODIES: base, GUARDS: base}


def run_entries(payload, items, catalog, manifest, index, home, helpers, reference, seed, *, queries=False):
    _, rows = diagnostics.roster_for_task(payload, items, catalog, manifest, home, reference)
    for row in rows:
        key = row["id"]
        row.update(payload["programs"].get(key, {}), compiled=key in payload["programs"])
    inspector = guards if queries else bodies
    proof = inspector.observe(rows, catalog, payload["shared"], payload["native"], helpers, manifest=manifest,
                           home=home, index=index, seed=seed)
    require(proof["inputs"] == payload["body_inputs"], "different_entry_inputs")
    return proof


def _direct(key, entry, seed):
    trial = entry["trial"]
    if trial["status"] != "observed":
        require("cases" not in trial and trial["status"] in (
            "conditional_only", "no_independent_control", "unreviewed_inputs", "unconfirmed"),
            "unexpected_direct_trial")
        return
    samples = trial["cases"]
    require(not entry["conditional"] and trial["repeatable"] is True
            and trial["execution_verified"] is trial["legal_play_verified"] is False
            and trial["family"] in ("choice_damage", "exchange")
            and len(samples) == (16 if trial["family"] == "choice_damage" else 12)
            and len(set(x["case"]["index"] for x in samples)) == len(samples)
            and trial["outcomes"] == Counter(x["outcome"] for x in samples)
            and trial["tested_edges"] <= trial["edges"] == 2*len(entry["branches"]), "incomplete_direct_trial")
    methods = {(m["pc"], m["name"]) for m in entry["effects"]}
    matched = defaultdict(list)
    for sample in samples:
        case, route = sample["case"], sample["paths"]
        require(case["key"] == key and case["name"] == entry["name"] and case["seed"] == seed
                and route[0] == entry["entry"] and set(route) <= set(entry["addresses"])
                and sample["calls"] and all(c["handled"] and c["pc"] in route and (c["pc"], c["name"]) in methods
                                          for c in sample["calls"]), "unbound_direct_trace")
        before, after = sample["before"], sample["after"]
        require([v["id"] for v in before] == [v["id"] for v in after] == [42, 43]
                and all(v["owner"] == (1 if case["mirror"] else 2) for v in before+after)
                and [v["hp"] for v in before] == case["health"], "changed_direct_actors")
        matched[digest({k:v for k,v in case.items() if k not in ("index", "mirror")})].append(case["mirror"])
        if trial["family"] == "choice_damage":
            targets = case["targets"][:1+case["choice"]]
            amount = entry["default"]["value"] if case["override"] is None else case["override"]
            expected = [dict(u, hp=u["hp"]-amount*targets.count(u["id"])) for u in before]
            require(sample["amount"] == amount and sample["hits"] == targets
                    and sample["outcome"] == "damage" and after == expected, "unbound_direct_damage")
        else:
            a, b = (n-42 for n in case["targets"])
            pair = lambda slot: [before[slot]["zone"], before[slot]["slot"]]
            require(sample["copied"] == pair(b) and sample["old_location"] == pair(a)
                    and [v["hp"] for v in after] == case["health"], "different_saved_locations")
            if a == b:
                expected = "same_object_no_change"
                require(before == after, "moved_self_exchange")
            elif not case["front"]:
                expected = "same_row_unchanged" if before == after else "same_row_changed"
            else:
                require(before[a]["zone"] == after[b]["zone"] and before[b]["zone"] == after[a]["zone"],
                        "different_exchange_lines")
                expected = ("exchanged" if before[a]["slot"] == after[b]["slot"]
                            and before[b]["slot"] == after[a]["slot"] else "rows_exchanged_position_differs")
            require(expected == sample["outcome"], "different_exchange_slots")
    require(all(sorted(m) == [False, True] for m in matched.values()), "unpaired_direct_cases")


def _entry_source(report, proof, catalog, seed, module):
    old, engine = sources(report)
    cards = {r["id"]:r for r in report["cards"] if r.get("official_id")}
    targets = _targets(report["cards"])
    require(proof["inputs"] == bodies.input_summary(report["cards"], catalog, old, engine)
            and proof["proof_sha256"] == digest({k:v for k,v in proof.items() if k != "proof_sha256"})
            and proof["seed"] == seed
            and proof["source"] == {k:v for k,v in old["source"].items() if k in proof["source"]}
            and all(proof["source"][k] == old["source"][k] for k in
                    ("catalog_sha256", "targets_sha256", "manifest_sha256", "registry_sha256", "steam_build", "sha256"))
            and set(targets) == proof["cards"].keys() and proof["summary"] == module.totals(proof["cards"])
            and proof["default_enabled"] is proof["execution_verified"] is proof["eligible"] is
            proof["normal_play_verified"] is False, "different_entry_evidence")
    return cards


def attach_entries(report, proof, catalog, home, seed):
    """Display entry-only evidence without changing any card's grade or executable status."""
    cards = _entry_source(report, proof, catalog, seed, bodies)
    require(proof["kernel"] == bodies._probe.info(home) and proof["direct_event_only"] is True
            and proof["training"]["training_cards"] == report["native_signature_checks"]["summary"]["training_cards"],
            "different_entry_training")
    for key, info in proof["cards"].items():
        require(info["sha256"] == cards[key]["sha256"] and info["eligible"] is info["whole_card"]
                is info["execution_verified"] is False, "different_entry_card")
        for name, entry in info["entries"].items():
            require(name == entry["name"] and "program" not in entry and entry["entry"] in entry["addresses"]
                    and set(entry["branches"]) <= set(entry["addresses"]) and entry["eligible"] is
                    entry["whole_card"] is entry["normal_play_verified"] is entry["execution_verified"] is False,
                    "unguarded_direct_entry")
            _direct(key, entry, seed)
    for key, info in proof["cards"].items():
        cards[key]["signature_bodies"] = info
    report["signature_body_checks"] = {k:v for k,v in proof.items() if k != "cards"}


def _guard(row, minimum):
    entry = row["entry"]
    if not entry:
        require(row["status"] in ("blocked", "no_declaration"), "unaccounted_query")
        return
    t = entry["trial"]
    require(row["status"] == "projected" and not row["dual"] and entry["name"] == "CanPlayFromHand"
            and entry["shape_sha256"] == row["shape_sha256"] and entry["layout_sha256"] == row["layout_sha256"]
            and entry["support"] >= minimum and "program" not in entry and entry["wrapper"] == row["wrapper"]
            and entry["eligible"] is entry["whole_card"] is entry["normal_play_verified"] is
            entry["execution_verified"] is t["normal_play_verified"] is t["live_verified"] is t["effect_verified"]
            is False and t["scope"] == "synthetic_direct_query" and t["depends_on_symbols"] is True,
            "unverified_guard_entry")
    if t["status"] == "blocked":
        require(not t.get("query_verified"), "blocked_query_marked_verified")
        return
    require(t["status"] in ("conditional", "no_signal") and t["replay_equal"] is True
            and t["host_restored_override"] == bool(entry["member_writes"])
            and t["missing_target"] == [dict(side=o, accepted=False) for o in (1, 2)]
            and t["samples"] == 2 + 2*len(t["outcomes"]) and t["outcomes"]
            and len({(r["owner"], r["kind"]) for r in t["outcomes"]}) == len(t["outcomes"])
            and all(type(r["accepted"]) is bool for r in t["outcomes"])
            and t["query_verified"] == (t["status"] == "conditional")
            == (len({r["accepted"] for r in t["outcomes"]}) == 2), "guard_results_changed")


def attach_guards(report, proof, catalog, home, seed):
    cards = _entry_source(report, proof, catalog, seed, guards)
    validation = proof["validation"]
    library = proof["pair_library"]
    require(proof["direct_query_only"] is True and validation["grouping"] == "one_complete_card"
            and not set(validation["cards"]).intersection(proof["cards"])
            and validation["minimum_cards"] >= 3 and validation["counts"].get("exact_matched", 0) > 0
            and validation["counts"].get("exact_wrong", 0) == 0
            and library["execution_verified"] is library["callback_names_confirmed"] is False
            and (not proof["summary"]["samples"] or proof["kernel"] == guards._trial.queries._driver.signature(home)),
            "changed_guard_provenance")
    for key, row in proof["cards"].items():
        require(row["sha256"] == cards[key]["sha256"] and row["eligible"] is row["execution_verified"]
                is row["whole_card"] is False, "changed_query_subject")
        _guard(row, validation["minimum_cards"])
        if dual := row["dual"]:
            require(dual["status"] in ("blocked", "dispatch_only") and dual["eligible"] is
                    dual["execution_verified"] is False and not row["entry"], "unverified_dual_call")
            if dual["status"] == "dispatch_only":
                require(dual["unresolved_callbacks"] and dual["unknown_sites"] > 0 and dual["outcomes"]
                        and all(type(x["accepted"]) is bool for x in dual["outcomes"])
                        and len({x["path"] for x in dual["outcomes"]}) == len(dual["outcomes"]),
                        "incomplete_dual_flow")
    for key, row in proof["cards"].items():
        cards[key]["entry_guard"] = row
        if row["dual"]:
            cards[key]["pair_dependencies"] = ["routine/" + str(library[k]) for k in ("dual", "chooser")]
    report["entry_guard_checks"] = {k:v for k,v in proof.items() if k != "cards"}
