# SPDX-License-Identifier: MulanPSL-2.0
"""Adapted from preview.2. Return only binding and discrepancy evidence, never answers."""
import sys
from engines.report_schema import build_report, make_step_record
from . import changes
from .contract import MAX_INPUT, Stale, bind, canonical, check_json, digest, items, label, obj, parse, require

ROUTES = {
    "compare": ("code-review", "W02", ("change",)),
    "recheck": ("code-review", "W03", ("implementation", "observations")),
    "observations": ("code-review", "W03", ("implementation", "observations")),
    "recovery": ("kdebug", "W04", ("policy", "trials")),
    "candidates": ("ub-workflow", "W01", ("change",)),
    "gate": ("community-delivery", "W05", ("transitions", "events")),
}

def _measure(op, records, snapshot, oracle):
    require(oracle is None or op=="recovery", "oracle requires recovery")
    if op in ("recheck","observations"):
        from .recheck import isolated
        return isolated(op, records, snapshot)
    if op=="recovery":
        from .triage import run
        return run(records,oracle=oracle)
    return {"compare":changes.compare,"gate":changes.gate,"candidates":changes.candidates}[op](
        *(r["value"] for r in records))

def problem(workflow, why, *, stale=False, assessment="facts", subject="unbound"):
    step=make_step_record("verified:bind_or_replay", "stale" if stale else "blocked",
                          reason=why,recovery_condition="Verify original sources and rerun the check")
    return build_report(workflow_id=workflow,assessment_id=assessment,change_id=subject,
                        repo_commits={},steps=[step],metadata={"ticket":None,"audit":None,"delivery":None})

def execute(workflow, payload, *, oracle=None):
    """Two-pass side check. A successful invocation is not a business verdict."""
    subject,assessment="unbound","facts"
    try:
        check_json(payload)
        envelope=obj(parse(canonical(payload)), ("request",),("ticket","proposal"))
        request=obj(envelope["request"])
        op=label(request.get("operation"))
        require(op in ROUTES,"unknown operation")
        route,assessment,roles=ROUTES[op]
        require(workflow==route,"workflow mismatch")
        subject=label(request.get("subject"))
        snapshot=digest(request)
        if "proposal" in envelope:
            require("ticket" in envelope,"A prior ticket is required")
            proposal=obj(envelope["proposal"],("fields","evidence"))
            proposed=obj(proposal["fields"])
            citations=[label(s)for s in items(proposal["evidence"],256,empty=True)]
        if "ticket" in envelope and obj(envelope["ticket"]).get("input_sha256")!=snapshot:
            raise Stale("Source snapshot changed")
        records,bindings=bind(request,roles)
        result=_measure(op,records,snapshot,oracle)
        # Keep computed values and selected evidence on the checking side only.
        ticket=dict(schema="ubbot-audit/v1",workflow=workflow,operation=op,subject=subject,revision=request["revision"],
                    input_sha256=snapshot,measurement_sha256=digest(result),bindings_sha256=digest(bindings))
        if "ticket" in envelope and canonical(ticket)!=canonical(envelope["ticket"]):
            raise Stale("Ticket differs from independent recomputation")
        require(len(canonical(ticket))+len(canonical(request))<MAX_INPUT-4096,"Replay size limit")
        fields=result["fields"]
        incomplete=(not fields or (op=="observations"and not result["trace"]["witnesses"]))
        checked="proposal" in envelope
        conflicts=[]
        if checked:
            if sorted(citations)!=sorted(r["id"] for r in bindings):
                conflicts.append("evidence")
            if not incomplete:
                # Only fixed schema field names, with no candidate, result, reference or corrected value.
                for k in sorted(fields):
                    if k not in proposed or canonical(fields[k])!=canonical(proposed[k]):
                        conflicts.append("fields."+k)
                if set(proposed)-set(fields):conflicts.append("unexpected_fields")
        trace=result["trace"]
        audit=dict(mode="diagnostic_only",compared=bool(checked and not incomplete),
                   rechecked="ticket" in envelope,proposal_sha256=digest(proposal) if checked else None,
                   conflicts=conflicts,requires_review=bool(incomplete or conflicts or not checked),
                   source_count=len(bindings),supplied_count=sum(r["interpretation"]=="supplied" for r in bindings),
                   separate_process=bool(trace.get("worker",{}).get("separate_process")))
        if op=='recovery':audit["observation_source"]=trace["source"]
        receipt=dict(command="engines.verified.execute",exit_code=0,artifact=digest(ticket),
                     env_summary=dict(python=sys.version.split()[0],schema=ticket["schema"],operation=op,replayed=audit["rechecked"]))
        steps=[make_step_record("verified:compute","passed",receipt=receipt,input_digest=snapshot)]
        if incomplete:
            steps.append(make_step_record("verified:full_specification","not_run",
                                          reason="Insufficient specification or nonunique selection"))
        commit=request.get("basis",{}).get("commit")
        return build_report(workflow_id=workflow,assessment_id=assessment,change_id=subject,
                            repo_commits={"project":commit} if commit else {},steps=steps,
                            metadata=dict(ticket=ticket,audit=audit,delivery=None))
    except (ValueError,TypeError,RecursionError,OverflowError,IndexError,KeyError,AttributeError)as exc:
        return problem(workflow,"Source or receipt changed" if isinstance(exc,Stale)else "Invalid or unsupported evidence",
                       stale=isinstance(exc,Stale),assessment=assessment,subject=subject)
