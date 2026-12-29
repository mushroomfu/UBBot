# SPDX-License-Identifier: MulanPSL-2.0
"""Deterministic change comparisons, candidate witnesses and read-only gate projections."""
from __future__ import annotations

from .contract import digest, items, label, obj, require
from .integers import Domain, difference


def witness(delta):
    return delta["first"] or dict(input=None, before=None, after=None)


def compare(change):
    obj(change, ("domain", "before", "after"))
    domain = Domain(change["domain"])
    diff = difference(domain, domain.compile(change["before"]), domain.compile(change["after"]))
    return dict(fields=dict(equivalent=not diff["differences"], **witness(diff)), trace=diff)


def candidates(change):
    obj(change, ("domain", "before", "candidates"), ("specification",))
    domain = Domain(change["domain"])
    before = domain.compile(change["before"])
    require(1 <= len(obj(change["candidates"])) <= 32, "invalid candidate count")
    spec = domain.compile(change["specification"]) if "specification" in change else None
    deltas, accepted = {}, []
    for name, text in sorted(change["candidates"].items()):
        label(name)
        expression = domain.compile(text)
        delta = difference(domain, before, expression)
        if spec is not None:
            proof = difference(domain, spec, expression)
            delta["against_spec"] = proof
            if not proof["differences"]:
                accepted.append(name)
        deltas[name] = delta
    selected = accepted[0] if len(accepted) == 1 else None
    fields = dict(candidate=selected, **witness(deltas[selected])) if selected else {}
    return dict(fields=fields, trace=dict(deltas=deltas, accepted=accepted,
                                         specification_checked=spec is not None))


def sequence(change):
    from engines.delivery_preview import check_dependency_order

    obj(change, ("base", "steps"))
    state = change["base"]
    require(type(state) is str and state.strip(), "invalid initial state")
    transitions, names, history = {}, set(), {state}
    for step in items(change["steps"], 256):
        obj(step, ("id", "from", "to"))
        name = label(step["id"])
        src, dest = step["from"], step["to"]
        require(all(type(x) is str and x.strip() for x in (src, dest)), "invalid transition")
        require(src not in transitions and name not in names, "ambiguous transition")
        transitions[src] = (name, dest)
        names.add(name)
    chain = []
    while transitions:
        require(state in transitions, "disconnected transitions")
        name, state = transitions.pop(state)
        require(state not in history, "cyclic transitions")
        history.add(state)
        chain.append(dict(patch_id=name, depends_on=[chain[-1]["patch_id"]] if chain else []))
    valid, errors = check_dependency_order(chain)
    require(valid, ", ".join(errors))
    return [step["patch_id"] for step in chain], digest(state)


def gate(change, stream):
    from engines.delivery_preview import evaluate_platform_state

    order, state_hash = sequence(change)
    obj(stream, ("events",), ("policy",))
    policy = stream.get("policy", "current_head")
    require(policy in ("current_head", "latest_global"), "unrecognized event policy")
    head = None
    signals = []
    for event in items(stream["events"], 1024):
        obj(event, ("kind", "commit"), ("status",))
        kind = label(event["kind"])
        commit = label(event["commit"])
        if kind == "push":
            require("status" not in event, "unexpected push status")
            head = commit
        else:
            valid = {"ci": ("passed", "failed", "pending", "not_started"),
                     "review": ("approved", "changes_requested", "dismissed", "awaiting_review")}
            require(kind in valid and event.get("status") in valid[kind], "invalid signal")
            signals.append(event)
    require(head is not None, "missing head")
    latest = {e["kind"]: e for e in signals if policy == "latest_global" or e["commit"] == head}
    # Platform semantics stay current-head only. Global streams are reduced first.
    platform = evaluate_platform_state(current_head_commit=head, platform_events=list(latest.values()))
    blockers = []
    if platform["ci_status"] != "passed":
        blockers.append("CI")
    if platform["review_status"] != "approved":
        blockers.append("approval")
    return dict(fields=dict(order=order, head=head, gate="blocked" if blockers else "ready", blockers=blockers),
                trace=dict(policy=policy, latest=latest, platform=platform, final_state_sha256=state_hash,
                           scope="projection_only"))
