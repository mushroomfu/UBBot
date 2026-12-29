# SPDX-License-Identifier: MulanPSL-2.0
"""Single-factor recovery evidence. No causality claims or handoff side effects."""
from __future__ import annotations

from engines.kdebug_runner import ProgressiveEvidenceOracle

from .contract import integer, items, label, obj, raw_hash, require


def counts(row):
    total = integer(row["total"], 1)
    return integer(row["successes"], 0, total), total


def analyze(policy, trials):
    obj(policy, ("baseline", "minimum_samples", "minimum_rate"), ("observed",))
    obj(trials, ("interventions", "observations"))
    baseline = obj(policy["baseline"])
    require(1 <= len(baseline) <= 64, "invalid number of factors")
    for factor, level in baseline.items():
        label(factor)
        label(level)
    if "observed" in policy:
        counts(obj(policy["observed"], ("successes", "total")))
    minimum = integer(policy["minimum_samples"], 1)
    ratio = items(policy["minimum_rate"], 2)
    require(len(ratio) == 2, "rate needs numerator and denominator")
    den = integer(ratio[1], 1)
    num = integer(ratio[0], 0, den)

    actions = {}
    for spec in items(trials["interventions"], 256):
        obj(spec, ("factor", "to", "action"))
        factor, to, action = (label(spec[k]) for k in ("factor", "to", "action"))
        require(factor in baseline and baseline[factor] != to, "invalid intervention")
        require((factor, to) not in actions and action not in actions.values(), "ambiguous intervention")
        actions[factor, to] = action
    accepted, seen, rows = set(), set(), []
    for trial in items(trials["observations"], 1024, empty=True):
        obj(trial, ("id", "levels", "successes", "total"))
        rid = label(trial["id"])
        require(rid not in seen, "duplicate observation")
        seen.add(rid)
        levels = obj(trial["levels"], baseline)
        successes, total = counts(trial)
        changes = [(k, label(levels[k])) for k in sorted(baseline) if levels[k] != baseline[k]]
        require(all(pair in actions for pair in changes), "unmapped intervention")
        # Integer cross products avoid rounding at either inclusive boundary.
        sample_margin = total - minimum
        rate_margin = successes * den - total * num
        action = actions[changes[0]] if len(changes) == 1 else None
        reasons = []
        if action is None:
            reasons.append("multiple_changes" if changes else "baseline")
        if sample_margin < 0:
            reasons.append("sample_count")
        if rate_margin < 0:
            reasons.append("success_rate")
        if not reasons:
            accepted.add(action)
        rows.append(dict(id=rid, changed=[k for k, _ in changes], action=action,
                         sample_margin=sample_margin, rate_margin=rate_margin, eligible=not reasons,
                         excluded_by=reasons))
    unique = len(accepted) == 1
    return dict(fields=dict(decision="supported" if unique else "insufficient",
                            action=next(iter(accepted)) if unique else None),
                trace=dict(policy=policy, rows=rows, qualifying_actions=sorted(accepted),
                           resolution="unique" if unique else "ambiguous" if accepted else "none"))


def run(records, *, oracle=None):
    # Imported records are fetched locally. Live triage uses only previous fetches.
    imported = oracle is None
    if imported:
        oracle = ProgressiveEvidenceOracle({
            r["id"]: dict(raw_bytes=r["source"].encode()) for r in records
        }, max_rounds=len(records))
        for r in records:
            oracle.request(r["id"])
    require(isinstance(oracle, ProgressiveEvidenceOracle), "observation oracle required")
    journal = {entry["artifact_id"]: entry for entry in oracle.export_fetch_journal()
               if entry["available"]}
    used = []
    for r in records:
        entry = journal.get(r["id"])
        require(entry and r["id"] in oracle.fetched, "observation was not fetched")
        raw = r["source"]
        if entry["digest_basis"] == "raw_content_utf8":
            raw = raw.replace("\r\n", "\n")
        require(entry["content_sha256"] == raw_hash(raw.encode()), "observation digest mismatch")
        used.append(entry)
    result = analyze(*(r["value"] for r in records))
    result["trace"].update(fetch_journal=used, source="imported" if imported else "previously_fetched")
    return result
