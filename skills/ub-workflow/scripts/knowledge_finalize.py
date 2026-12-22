#!/usr/bin/env python3
"""Crystallize durable UB workflow events into an episode and candidates."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from collections import OrderedDict
from pathlib import Path

try:  # Package import in tests; direct import when executed as a script.
    from .knowledge_capture import (
        EVENTS_FILE,
        LOCK_FILE,
        build_event,
        _append_event_unlocked,
        event_stream_lock,
        knowledge_directory,
        read_events,
    )
except ImportError:  # pragma: no cover - exercised by CLI smoke invocation.
    from knowledge_capture import (
        EVENTS_FILE,
        LOCK_FILE,
        build_event,
        _append_event_unlocked,
        event_stream_lock,
        knowledge_directory,
        read_events,
    )


SCHEMA_VERSION = 1
EPISODE_FILE = "episode.json"
CANDIDATES_FILE = "candidates.json"
FINAL_STATUSES = {"completed", "blocked", "aborted", "failed"}
FAILURE_OUTCOMES = {"failed", "blocked", "aborted"}
RESOLUTION_OUTCOMES = {"passed", "resolved", "completed"}
DIAGNOSTIC_FIELDS = ("symptom", "root_cause", "fix", "verification")


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _content_id(prefix: str, value: object) -> str:
    digest = hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()
    return f"{prefix}-{digest[:24]}"


def _workspace(value: Path | str) -> Path:
    workspace = Path(value).resolve()
    if not workspace.is_dir():
        raise ValueError(f"workspace does not exist or is not a directory: {workspace}")
    return workspace


def _unique_artifacts(events: list[dict]) -> list[dict]:
    records: dict[tuple[str, str], dict] = {}
    for event in events:
        for artifact in event.get("artifacts", []):
            records[(artifact["path"], artifact["sha256"])] = artifact
    return [records[key] for key in sorted(records)]


def _candidate_kind(events: list[dict]) -> str:
    event_types = {event["event_type"] for event in events}
    if any(value.startswith("review.") for value in event_types):
        return "review-pattern"
    if any(value.startswith("design.") for value in event_types):
        return "decision"
    return "failure-mode"


def _candidate_groups(events: list[dict]) -> OrderedDict[str, list[dict]]:
    """Group events by correlation, with namespaced keys.

    correlation_id and error_signature are two DIFFERENT namespaces: the
    former is a safe-id, the latter is free text (a compiler/make error
    line). Prefixing keeps an error-signature group from merging with an
    unrelated correlation group that happens to share the same string, and
    marks which derivation to use for the candidate's correlation_id.
    """
    groups: OrderedDict[str, list[dict]] = OrderedDict()
    for event in events:
        correlation_id = event.get("correlation_id")
        if correlation_id:
            groups.setdefault(f"corr:{correlation_id}", []).append(event)
            continue
        signature = event.get("error_signature")
        if signature:
            groups.setdefault(f"sig:{signature}", []).append(event)
    return groups


def _group_correlation_id(group_key: str) -> str:
    """Derive a registry-safe correlation_id from a namespaced group key.

    A raw error signature (spaces, colons, brackets) fails the registry's
    safe-id contract, which used to make every failure-mode candidate
    permanently unregistrable. Signature groups get a deterministic
    content-hash id instead.

    Migration note: episode_id is derived from events only, so existing
    registrations stay matched; new ingests simply use the new derivation.
    """
    if group_key.startswith("sig:"):
        digest = hashlib.sha256(group_key[4:].encode("utf-8")).hexdigest()
        return f"sig-{digest[:16]}"
    return group_key[len("corr:"):]


def extract_candidates(module: str, events: list[dict]) -> list[dict]:
    """Extract evidence-backed candidates without asking an LLM to self-score."""
    candidates: list[dict] = []
    for group_key, group in _candidate_groups(events).items():
        correlation_id = _group_correlation_id(group_key)
        failures = [event for event in group if event["outcome"] in FAILURE_OUTCOMES]
        resolutions = [
            event for event in group if event["outcome"] in RESOLUTION_OUTCOMES
        ]
        if not failures or not resolutions:
            continue
        last_failure_index = max(
            index
            for index, event in enumerate(group)
            if event["outcome"] in FAILURE_OUTCOMES
        )
        successful_resolutions = [
            event
            for index, event in enumerate(group)
            if index > last_failure_index and event["outcome"] in RESOLUTION_OUTCOMES
        ]
        if not successful_resolutions:
            continue

        # Merge diagnostics only from the last failure onward (the failure
        # itself plus its resolutions). Merging over the WHOLE group mixed
        # fields from an earlier, different failure — e.g. its root_cause —
        # into the current symptom, producing a statement that describes
        # neither failure.
        window = group[last_failure_index:]
        diagnostic: dict[str, str] = {}
        for event in window:
            for field_name, value in event.get("diagnostic", {}).items():
                if value:
                    diagnostic[field_name] = value
        if any(not diagnostic.get(field_name) for field_name in DIAGNOSTIC_FIELDS):
            continue

        artifacts = _unique_artifacts(successful_resolutions)
        if not artifacts:
            continue

        basis = ["observed-failure", "successful-resolution", "hashed-artifact"]
        score = 0.75
        if any(
            event["event_type"].startswith("review.")
            for event in successful_resolutions
        ):
            basis.append("independent-review-event")
            score = 0.85

        identity = {
            "module": module,
            "correlation_id": correlation_id,
            "kind": _candidate_kind(group),
            "diagnostic": diagnostic,
            "artifact_hashes": [artifact["sha256"] for artifact in artifacts],
        }
        candidates.append(
            {
                "schema_version": SCHEMA_VERSION,
                "candidate_id": _content_id("kc", identity),
                "kind": identity["kind"],
                "scope": "module",
                "module": module,
                "status": "candidate",
                "correlation_id": correlation_id,
                "statement": f"{diagnostic['symptom']}: {diagnostic['root_cause']}",
                "diagnostic": diagnostic,
                "confidence": {"score": score, "basis": basis},
                "evidence": {
                    "event_ids": [event["event_id"] for event in window],
                    "artifacts": artifacts,
                },
            }
        )
    return candidates


def build_episode(
    *, module: str, change_id: str, status: str, events: list[dict], candidates: list[dict]
) -> dict:
    if status not in FINAL_STATUSES:
        raise ValueError(f"status must be one of {sorted(FINAL_STATUSES)}")
    if any(event["module"] != module for event in events):
        raise ValueError("event stream contains a different module")
    if any(event["change_id"] != change_id for event in events):
        raise ValueError("event stream contains a different change_id")

    phase_rows: OrderedDict[str, dict] = OrderedDict()
    for event in events:
        row = phase_rows.setdefault(
            event["phase"],
            {"phase": event["phase"], "event_count": 0, "last_outcome": None},
        )
        row["event_count"] += 1
        row["last_outcome"] = event["outcome"]

    identity = {
        "module": module,
        "change_id": change_id,
        "status": status,
        "source_event_ids": [event["event_id"] for event in events],
    }
    failures = [
        {
            "event_id": event["event_id"],
            "phase": event["phase"],
            "event_type": event["event_type"],
            "summary": event["summary"],
            "correlation_id": event.get("correlation_id"),
        }
        for event in events
        if event["outcome"] in FAILURE_OUTCOMES
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "episode_id": _content_id("kep", identity),
        "module": module,
        "change_id": change_id,
        "session_ids": sorted({event["session_id"] for event in events}),
        "status": status,
        "started_at": min(event["occurred_at"] for event in events),
        "ended_at": max(event["occurred_at"] for event in events),
        "event_count": len(events),
        "phases": list(phase_rows.values()),
        "skills": sorted({event["skill"] for event in events}),
        "artifacts": _unique_artifacts(events),
        "failures": failures,
        "candidate_ids": [candidate["candidate_id"] for candidate in candidates],
        "source_event_ids": identity["source_event_ids"],
    }


def _atomic_write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _workflow_start(events: list[dict], module: str, change_id: str) -> dict:
    if not events:
        raise ValueError("workflow.started must be the first event")
    if any(event["module"] != module for event in events):
        raise ValueError("event stream contains a different module")
    if any(event["change_id"] != change_id for event in events):
        raise ValueError("event stream contains a different change_id")
    first = events[0]
    if not (
        first["phase"] == "workflow"
        and first["event_type"] == "workflow.started"
        and first["outcome"] == "started"
    ):
        raise ValueError("workflow.started must be the first event")
    starts = [
        event
        for event in events
        if event["phase"] == "workflow"
        and event["event_type"] == "workflow.started"
        and event["outcome"] == "started"
    ]
    if not starts:
        raise ValueError("event stream is missing workflow.started")
    return starts[-1]


def finalize_workspace(
    workspace: Path | str, *, module: str, change_id: str, status: str
) -> tuple[dict, list[dict]]:
    """Append the workflow terminal event and crystallize a validated stream."""
    if status not in FINAL_STATUSES:
        raise ValueError(f"status must be one of {sorted(FINAL_STATUSES)}")
    workspace_path = _workspace(workspace)
    knowledge_dir = knowledge_directory(workspace_path)
    with event_stream_lock(knowledge_dir / LOCK_FILE):
        existing_events = read_events(knowledge_dir / EVENTS_FILE)
        started = _workflow_start(existing_events, module, change_id)
        terminal_type = f"workflow.{status}"
        last = existing_events[-1] if existing_events else None
        if (
            last is not None
            and last["phase"] == "workflow"
            and last["event_type"] == terminal_type
            and last["outcome"] == status
        ):
            # Idempotent re-finalization: the stream already ends with this
            # terminal state and nothing followed it, so reuse that event
            # instead of appending a new one — a fresh identity here would
            # change the episode of an already-final, unchanged stream.
            terminal_event = last
        else:
            # Bind the terminal identity to the finalization round. A change
            # that resumes after a first blocked/failed/aborted terminal and
            # hits the SAME terminal status again would otherwise rebuild an
            # event with an identical event_id (session, type and summary are
            # unchanged and occurred_at is excluded from the identity): the
            # append-level dedup would swallow it, leaving the stream ending
            # on a round-two execution event, which the registry rejects at
            # ingest with "does not end with the episode status".
            round_index = sum(
                1
                for event in existing_events
                if event["phase"] == "workflow"
                and event["event_type"] != "workflow.started"
            )
            terminal_event = build_event(
                workspace_path,
                module=module,
                change_id=change_id,
                session_id=started["session_id"],
                phase="workflow",
                skill="ub-leader",
                event_type=terminal_type,
                outcome=status,
                summary=f"workflow finalized with status {status}",
                attempt=round_index or None,
            )
        _append_event_unlocked(knowledge_dir / EVENTS_FILE, terminal_event)
        events = read_events(knowledge_dir / EVENTS_FILE)
        candidates = extract_candidates(module, events)
        episode = build_episode(
            module=module,
            change_id=change_id,
            status=status,
            events=events,
            candidates=candidates,
        )
        _atomic_write_json(knowledge_dir / EPISODE_FILE, episode)
        _atomic_write_json(
            knowledge_dir / CANDIDATES_FILE,
            {
                "schema_version": SCHEMA_VERSION,
                "module": module,
                "change_id": change_id,
                "candidate_count": len(candidates),
                "candidates": candidates,
            },
        )
    return episode, candidates


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Crystallize <workspace>/.knowledge/events.ndjson into durable artifacts."
    )
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--module", required=True)
    parser.add_argument("--change-id", required=True)
    parser.add_argument("--status", required=True, choices=sorted(FINAL_STATUSES))
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        episode, candidates = finalize_workspace(
            args.workspace,
            module=args.module,
            change_id=args.change_id,
            status=args.status,
        )
    except (OSError, ValueError, TimeoutError) as exc:
        print(f"KNOWLEDGE FINALIZE FAIL: {exc}")
        return 2
    print(
        json.dumps(
            {
                "status": "crystallized",
                "episode_id": episode["episode_id"],
                "event_count": episode["event_count"],
                "candidate_count": len(candidates),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
