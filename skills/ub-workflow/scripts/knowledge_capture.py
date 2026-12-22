#!/usr/bin/env python3
"""Append validated, privacy-filtered workflow events to durable NDJSON."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import threading
import time
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


SCHEMA_VERSION = 1
KNOWLEDGE_DIR = ".knowledge"
EVENTS_FILE = "events.ndjson"
LOCK_FILE = ".events.lock"
LOCK_TIMEOUT_SECONDS = 10.0
STALE_LOCK_SECONDS = 60.0
# While a lock is held its mtime is refreshed at this interval: a holder
# doing slow work (registry migration replays, Windows fsync/os.replace
# retries) used to exceed the 60s stale threshold and get its lock stolen,
# running two writers concurrently.
LOCK_HEARTBEAT_SECONDS = 10.0

OUTCOMES = {
    "started",
    "completed",
    "passed",
    "failed",
    "blocked",
    "resolved",
    "aborted",
    "skipped",
}
DIAGNOSTIC_FIELDS = ("symptom", "root_cause", "fix", "verification")
REQUIRED_EVENT_FIELDS = {
    "schema_version",
    "module",
    "change_id",
    "session_id",
    "phase",
    "skill",
    "event_type",
    "outcome",
    "summary",
    "artifacts",
    "files",
    "symbols",
    "occurred_at",
    "event_id",
    "content_sha256",
}
OPTIONAL_EVENT_FIELDS = {
    "correlation_id",
    "attempt",
    "error_signature",
    "diagnostic",
}
ALLOWED_EVENT_FIELDS = REQUIRED_EVENT_FIELDS | OPTIONAL_EVENT_FIELDS
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

PRIVATE_BLOCK_RE = re.compile(r"<private>.*?</private>", re.IGNORECASE | re.DOTALL)
SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token)"
    r"(\s*[:=]\s*)([^\s,;]+)"
)
BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*")
PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----",
    re.DOTALL,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_timestamp(value: object, field_name: str = "occurred_at") -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty ISO-8601 timestamp")
    candidate = value.strip()
    if candidate.endswith("Z"):
        candidate = candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field_name} must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat()


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def redact_text(value: str) -> str:
    """Remove common credentials and explicit private blocks before persistence."""
    value = PRIVATE_BLOCK_RE.sub("[REDACTED_PRIVATE]", value)
    value = PRIVATE_KEY_RE.sub("[REDACTED_PRIVATE_KEY]", value)
    value = BEARER_RE.sub("Bearer [REDACTED]", value)
    return SECRET_ASSIGNMENT_RE.sub(
        lambda match: f"{match.group(1)}{match.group(2)}[REDACTED]", value
    )


def _safe_id(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not SAFE_ID_RE.fullmatch(value):
        raise ValueError(
            f"{field_name} must match {SAFE_ID_RE.pattern!r}: {value!r}"
        )
    return value


def _optional_text(value: object, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string when provided")
    return redact_text(value.strip())


def _persisted_text(value: object, field_name: str) -> str | None:
    if value is None:
        raise ValueError(f"{field_name} must be a non-empty string")
    normalized = _optional_text(value, field_name)
    if normalized != value:
        raise ValueError(f"{field_name} must already be trimmed and privacy-filtered")
    return normalized


def _string_list(value: object, field_name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{field_name} must be a list")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{field_name} must contain non-empty strings")
        result.append(redact_text(item.strip()))
    return list(dict.fromkeys(result))


def _persisted_string_list(value: object, field_name: str) -> list[str]:
    normalized = _string_list(value, field_name)
    if normalized != value:
        raise ValueError(
            f"{field_name} must already be deduplicated and privacy-filtered"
        )
    return normalized


def _workspace(value: Path | str) -> Path:
    workspace = Path(value).resolve()
    if not workspace.is_dir():
        raise ValueError(f"workspace does not exist or is not a directory: {workspace}")
    return workspace


def _workspace_file(workspace: Path, value: Path | str) -> tuple[Path, str]:
    raw = Path(value)
    resolved = raw.resolve() if raw.is_absolute() else (workspace / raw).resolve()
    try:
        relative = resolved.relative_to(workspace)
    except ValueError as exc:
        raise ValueError(f"artifact escapes workspace: {value!r}") from exc
    if not resolved.is_file():
        raise ValueError(f"artifact does not exist or is not a file: {value!r}")
    return resolved, relative.as_posix()


def _artifact_records(workspace: Path, paths: list[str] | None) -> list[dict]:
    records: list[dict] = []
    for value in paths or []:
        resolved, relative = _workspace_file(workspace, value)
        records.append(
            {
                "path": relative,
                "sha256": _sha256_file(resolved),
                "size": resolved.stat().st_size,
            }
        )
    unique = {record["path"]: record for record in records}
    return [unique[key] for key in sorted(unique)]


def _event_id(event: dict) -> str:
    identity = {
        key: value
        for key, value in event.items()
        if key not in {"event_id", "occurred_at", "content_sha256"}
    }
    return f"ke-{_sha256_bytes(_canonical_json(identity).encode('utf-8'))[:24]}"


def _content_sha256(event: dict) -> str:
    content = {
        key: value for key, value in event.items() if key != "content_sha256"
    }
    return _sha256_bytes(_canonical_json(content).encode("utf-8"))


def build_event(
    workspace: Path | str,
    *,
    module: str,
    change_id: str,
    phase: str,
    skill: str,
    event_type: str,
    outcome: str,
    summary: str,
    session_id: str | None = None,
    correlation_id: str | None = None,
    attempt: int | None = None,
    artifacts: list[str] | None = None,
    files: list[str] | None = None,
    symbols: list[str] | None = None,
    error_signature: str | None = None,
    symptom: str | None = None,
    root_cause: str | None = None,
    fix: str | None = None,
    verification: str | None = None,
    occurred_at: str | None = None,
) -> dict:
    """Build one schema-valid event without writing it."""
    workspace_path = _workspace(workspace)
    module = _safe_id(module, "module")
    change_id = _safe_id(change_id, "change_id")
    phase = _safe_id(phase, "phase")
    skill = _safe_id(skill, "skill")
    event_type = _safe_id(event_type, "event_type")
    if outcome not in OUTCOMES:
        raise ValueError(f"outcome must be one of {sorted(OUTCOMES)}: {outcome!r}")
    summary_text = _optional_text(summary, "summary")
    assert summary_text is not None

    if attempt is not None and (
        not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 0
    ):
        raise ValueError("attempt must be a non-negative integer")

    diagnostic = {
        name: value
        for name, value in {
            "symptom": _optional_text(symptom, "symptom"),
            "root_cause": _optional_text(root_cause, "root_cause"),
            "fix": _optional_text(fix, "fix"),
            "verification": _optional_text(verification, "verification"),
        }.items()
        if value is not None
    }

    event: dict = {
        "schema_version": SCHEMA_VERSION,
        "module": module,
        "change_id": change_id,
        "session_id": _safe_id(session_id or change_id, "session_id"),
        "phase": phase,
        "skill": skill,
        "event_type": event_type,
        "outcome": outcome,
        "summary": summary_text,
        "artifacts": _artifact_records(workspace_path, artifacts),
        "files": _string_list(files, "files"),
        "symbols": _string_list(symbols, "symbols"),
    }
    if correlation_id is not None:
        event["correlation_id"] = _safe_id(correlation_id, "correlation_id")
    if attempt is not None:
        event["attempt"] = attempt
    signature = _optional_text(error_signature, "error_signature")
    if signature is not None:
        event["error_signature"] = signature
    if diagnostic:
        event["diagnostic"] = diagnostic
    event["occurred_at"] = _normalize_timestamp(occurred_at or _utc_now())
    event["event_id"] = _event_id(event)
    event["content_sha256"] = _content_sha256(event)
    validate_event(event)
    return event


def validate_event(event: object) -> dict:
    """Validate a persisted event and return it unchanged."""
    if not isinstance(event, dict):
        raise ValueError("event must be a mapping")
    if any(not isinstance(field_name, str) for field_name in event):
        raise ValueError("event field names must be strings")
    missing = REQUIRED_EVENT_FIELDS - set(event)
    if missing:
        raise ValueError(f"event is missing required fields: {sorted(missing)}")
    unknown_fields = set(event) - ALLOWED_EVENT_FIELDS
    if unknown_fields:
        raise ValueError(f"event contains unknown fields: {sorted(unknown_fields)}")
    if type(event.get("schema_version")) is not int or event["schema_version"] != SCHEMA_VERSION:
        raise ValueError(f"unsupported event schema_version: {event.get('schema_version')!r}")
    for field_name in (
        "module",
        "change_id",
        "session_id",
        "phase",
        "skill",
        "event_type",
    ):
        _safe_id(event.get(field_name), field_name)
    if event.get("outcome") not in OUTCOMES:
        raise ValueError(f"invalid outcome: {event.get('outcome')!r}")
    _persisted_text(event.get("summary"), "summary")
    occurred_at = _normalize_timestamp(event.get("occurred_at"))
    if event.get("occurred_at") != occurred_at:
        raise ValueError("occurred_at must use canonical UTC ISO-8601 form")
    if "correlation_id" in event:
        _safe_id(event["correlation_id"], "correlation_id")
    if "attempt" in event and (
        not isinstance(event["attempt"], int)
        or isinstance(event["attempt"], bool) or event["attempt"] < 0
    ):
        raise ValueError("attempt must be a non-negative integer")
    if "error_signature" in event:
        _persisted_text(event["error_signature"], "error_signature")
    _persisted_string_list(event.get("files"), "files")
    _persisted_string_list(event.get("symbols"), "symbols")

    artifacts = event.get("artifacts")
    if not isinstance(artifacts, list):
        raise ValueError("artifacts must be a list")
    for index, artifact in enumerate(artifacts):
        if not isinstance(artifact, dict):
            raise ValueError(f"artifacts[{index}] must be a mapping")
        artifact_fields = set(artifact)
        if artifact_fields != {"path", "sha256", "size"}:
            raise ValueError(
                f"artifacts[{index}] fields must be path, sha256, and size"
            )
        path = artifact.get("path")
        if (
            not isinstance(path, str)
            or not path
            or Path(path).is_absolute()
            or ".." in Path(path).parts
            or Path(path).as_posix() != path
        ):
            raise ValueError(f"artifacts[{index}].path must be a safe relative path")
        if not isinstance(artifact.get("sha256"), str) or not SHA256_RE.fullmatch(
            artifact["sha256"]
        ):
            raise ValueError(f"artifacts[{index}].sha256 must be a SHA-256 hex digest")
        if (
            not isinstance(artifact.get("size"), int)
            or isinstance(artifact["size"], bool) or artifact["size"] < 0
        ):
            raise ValueError(f"artifacts[{index}].size must be a non-negative integer")

    diagnostic = event.get("diagnostic", {})
    if not isinstance(diagnostic, dict):
        raise ValueError("diagnostic must be a mapping")
    unknown = set(diagnostic) - set(DIAGNOSTIC_FIELDS)
    if unknown:
        raise ValueError(f"diagnostic contains unknown fields: {sorted(unknown)}")
    for field_name, value in diagnostic.items():
        _persisted_text(value, f"diagnostic.{field_name}")

    event_id = event.get("event_id")
    if not isinstance(event_id, str) or event_id != _event_id(event):
        raise ValueError("event_id does not match canonical event content")
    content_sha256 = event.get("content_sha256")
    if (
        not isinstance(content_sha256, str)
        or not SHA256_RE.fullmatch(content_sha256)
        or content_sha256 != _content_sha256(event)
    ):
        raise ValueError("content_sha256 does not match complete event content")
    return event


def knowledge_directory(workspace: Path | str) -> Path:
    """Return a real knowledge directory contained by the workspace."""
    workspace_path = _workspace(workspace)
    knowledge_dir = workspace_path / KNOWLEDGE_DIR
    if knowledge_dir.exists() and not knowledge_dir.is_dir():
        raise ValueError(f"knowledge path is not a directory: {knowledge_dir}")
    if knowledge_dir.exists():
        resolved = knowledge_dir.resolve()
        try:
            resolved.relative_to(workspace_path)
        except ValueError as exc:
            raise ValueError(
                f"knowledge directory escapes workspace: {knowledge_dir}"
            ) from exc
        if knowledge_dir.is_symlink() or resolved != knowledge_dir:
            raise ValueError(
                f"knowledge directory must not be a symlink or junction: {knowledge_dir}"
            )
    return knowledge_dir


def _scan_event_stream(event_path: Path) -> tuple[list[dict], int | None]:
    """Parse an NDJSON event stream; returns (events, torn_tail_offset).

    Physical lines are strictly LF-separated. This is deliberately NOT
    str.splitlines(): splitlines also breaks on U+2028/U+2029/U+0085, which
    json.dumps(ensure_ascii=False) writes as raw bytes inside string values
    (they are legal JSON) — one such event would be split into two
    unparseable fragments and permanently poison the stream. A torn FINAL
    line (crash mid-append) yields torn_tail_offset set to the byte offset
    where the garbage starts; corruption anywhere else is a hard error.
    None means the stream is intact — 0 is a VALID torn offset (the very
    first line crashed mid-write) and must not be read as "no corruption".
    """
    with open(event_path, encoding="utf-8", newline="") as handle:
        content = handle.read()
    lines = content.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    events: list[dict] = []
    seen: set[str] = set()
    torn_offset: int | None = None
    for line_number, raw in enumerate(lines, 1):
        stripped = raw.rstrip("\r")
        if not stripped.strip():
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError as exc:
            if line_number == len(lines):
                torn_offset = len(content.encode("utf-8")) - len(raw.encode("utf-8"))
                break
            raise ValueError(f"invalid NDJSON at line {line_number}: {exc}") from exc
        validate_event(event)
        if event["event_id"] in seen:
            raise ValueError(f"duplicate event_id at line {line_number}: {event['event_id']}")
        seen.add(event["event_id"])
        events.append(event)
    return events, torn_offset


def read_events(path: Path | str) -> list[dict]:
    """Read and validate an NDJSON event stream (torn final line ignored)."""
    event_path = Path(path)
    if not event_path.is_file():
        raise ValueError(f"knowledge event stream does not exist: {event_path}")
    events, torn_offset = _scan_event_stream(event_path)
    if torn_offset is not None:
        print(
            f"knowledge_capture: ignoring torn final line in {event_path}",
            file=sys.stderr,
        )
    return events


@contextmanager
def lock_guard(lock_path: Path, *, label: str = "knowledge") -> Iterator[None]:
    """Shared lockfile primitive (event stream + registry both use it).

    O_CREAT|O_EXCL creation, stale steal after STALE_LOCK_SECONDS, and an
    ownership-checked release. While held, a daemon thread refreshes the
    lock's mtime every LOCK_HEARTBEAT_SECONDS so a live holder doing slow
    work never crosses the stale threshold. Residual risk (documented):
    a forward clock jump larger than STALE_LOCK_SECONDS between two
    heartbeats can still make a live lock look stale.
    """
    deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    token = f"pid={os.getpid()}-{time.monotonic_ns()}"
    while True:
        try:
            descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(descriptor, (token + "\n").encode("ascii"))
            os.close(descriptor)
            break
        except FileExistsError:
            try:
                age = time.time() - lock_path.stat().st_mtime
                if age > STALE_LOCK_SECONDS:
                    lock_path.unlink()
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() >= deadline:
                raise TimeoutError(f"timed out waiting for {label} lock: {lock_path}")
            time.sleep(0.05)
    heartbeat_stop = threading.Event()

    def _heartbeat() -> None:
        while not heartbeat_stop.wait(LOCK_HEARTBEAT_SECONDS):
            try:
                os.utime(lock_path, None)
            except OSError:
                pass  # stolen/deleted meanwhile; release handles ownership

    heartbeat = threading.Thread(target=_heartbeat, daemon=True)
    heartbeat.start()
    try:
        yield
    finally:
        heartbeat_stop.set()
        heartbeat.join(timeout=1.0)
        # Ownership check: if this lock was stolen as "stale" while we still
        # held it, the file on disk now belongs to another process — deleting
        # it would break THEIR mutual exclusion (the old code let a third
        # process in right after that). The read is retried once: a transient
        # OSError (AV scan / sharing violation on Windows) used to skip our
        # own unlink and stall the next acquirer for the full stale window.
        current = ""
        for _ in range(2):
            try:
                current = lock_path.read_text(encoding="ascii").strip()
                break
            except OSError:
                time.sleep(0.1)
        if current == token:
            lock_path.unlink(missing_ok=True)


@contextmanager
def event_stream_lock(lock_path: Path) -> Iterator[None]:
    with lock_guard(lock_path, label="knowledge event"):
        yield


def _append_event_unlocked(events_path: Path, event: dict) -> bool:
    existing_ids: set[str] = set()
    if events_path.exists():
        existing_events, torn_offset = _scan_event_stream(events_path)
        if torn_offset is not None:
            # Drop the torn tail BEFORE appending: leaving it in place would
            # make it a non-final line on the next read — a permanent hard
            # error for the whole stream. Replace atomically so a second
            # crash during repair cannot truncate the valid prefix. An
            # offset of 0 (the first line itself crashed mid-write) repairs
            # to an empty prefix; `is not None`, not truthiness, is the
            # corruption test.
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{events_path.name}.", suffix=".tmp", dir=events_path.parent
            )
            temporary_path = Path(temporary_name)
            try:
                with os.fdopen(descriptor, "wb") as target, events_path.open("rb") as source:
                    remaining = torn_offset
                    while remaining:
                        chunk = source.read(min(65536, remaining))
                        if not chunk:
                            break
                        target.write(chunk)
                        remaining -= len(chunk)
                    target.flush()
                    os.fsync(target.fileno())
                os.replace(temporary_path, events_path)
            finally:
                temporary_path.unlink(missing_ok=True)
        existing_ids = {item["event_id"] for item in existing_events}
        # One workflow.started per change: a resumed change keeps its original
        # start event so the episode remains a single-change record.
        if event["event_type"] == "workflow.started" and any(
            item["event_type"] == "workflow.started"
            for item in existing_events
        ):
            print(
                "knowledge_capture: workflow.started already recorded for "
                "this change; resume keeps the original start event",
                file=sys.stderr,
            )
            return False
    if event["event_id"] in existing_ids:
        return False
    separator = ""
    if events_path.exists() and events_path.stat().st_size:
        with events_path.open("rb") as handle:
            handle.seek(-1, os.SEEK_END)
            last_byte = handle.read(1)
        if last_byte != b"\n":
            # A crash between a complete JSON line and its "\n" terminator:
            # the scan above accepted that line (torn_offset == 0), so a
            # direct append would glue two events into ONE line — and the
            # next scan's torn-line repair would then silently drop BOTH
            # (one of them already reported as durable to its caller). Heal
            # the missing separator before writing.
            separator = "\n"
    with events_path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(separator + _canonical_json(event) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return True


def append_event(workspace: Path | str, event: dict) -> bool:
    """Append one validated event. Return False when the event is a duplicate."""
    workspace_path = _workspace(workspace)
    validate_event(event)
    knowledge_dir = knowledge_directory(workspace_path)
    with event_stream_lock(knowledge_dir / LOCK_FILE):
        return _append_event_unlocked(knowledge_dir / EVENTS_FILE, event)


def emit_event(workspace: Path | str, **kwargs: object) -> tuple[dict, bool]:
    event = build_event(workspace, **kwargs)  # type: ignore[arg-type]
    return event, append_event(workspace, event)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Append a validated UB workflow event to <workspace>/.knowledge/events.ndjson."
    )
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--module", required=True)
    parser.add_argument("--change-id", required=True)
    parser.add_argument("--session-id")
    parser.add_argument("--phase", required=True)
    parser.add_argument("--skill", required=True)
    parser.add_argument("--event-type", required=True)
    parser.add_argument("--outcome", required=True, choices=sorted(OUTCOMES))
    parser.add_argument("--summary", required=True)
    parser.add_argument("--correlation-id")
    parser.add_argument("--attempt", type=int)
    parser.add_argument("--artifact", action="append", default=[])
    parser.add_argument("--file", action="append", default=[])
    parser.add_argument("--symbol", action="append", default=[])
    parser.add_argument("--error-signature")
    parser.add_argument("--symptom")
    parser.add_argument("--root-cause")
    parser.add_argument("--fix")
    parser.add_argument("--verification")
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        event, appended = emit_event(
            args.workspace,
            module=args.module,
            change_id=args.change_id,
            session_id=args.session_id,
            phase=args.phase,
            skill=args.skill,
            event_type=args.event_type,
            outcome=args.outcome,
            summary=args.summary,
            correlation_id=args.correlation_id,
            attempt=args.attempt,
            artifacts=args.artifact,
            files=args.file,
            symbols=args.symbol,
            error_signature=args.error_signature,
            symptom=args.symptom,
            root_cause=args.root_cause,
            fix=args.fix,
            verification=args.verification,
        )
    except (OSError, TimeoutError, ValueError) as exc:
        print(f"KNOWLEDGE CAPTURE FAIL: {exc}")
        return 2
    print(
        json.dumps(
            {"status": "appended" if appended else "duplicate", "event": event},
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
