#!/usr/bin/env python3
"""Change-level baseline lifecycle for the develop dispatch loop.

Backs the dual-baseline contract in dispatch-protocol.md:

- ``change_base_commit``: frozen once when a change first enters develop and
  never re-frozen. Every attempt (initial implementation, compile-fix commits,
  test-fix / review-fix / STC-fix resumes) exports the final patch series from
  this single baseline, so a resumed change still delivers its full series.
- ``attempt_start_commit``: recorded per dispatch/resume round; the "this
  round actually edited source" evidence uses this, not the change baseline.

The immutability of the change baseline is enforced programmatically:
``init`` refuses to run when change-context.json already exists.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1
CONTEXT_FILE = "change-context.json"
# initial: first implementation round.
# test-fix / review-fix / stc-fix: failure-evidence resumes of ub-develop.
# re-develop: fresh implementation round after a design_defect rollback went
# back through ub-design and design-gate (a rewritten design is new work,
# not a fix of the previous implementation).
ATTEMPT_KINDS = ("initial", "test-fix", "review-fix", "stc-fix", "re-develop")


def _die(message: str) -> None:
    print(f"change_context: {message}", file=sys.stderr)
    raise SystemExit(1)


def _run_git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        _die(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def _workspace(value: Path | str) -> Path:
    workspace = Path(value).resolve()
    if not workspace.is_dir():
        _die(f"workspace does not exist or is not a directory: {workspace}")
    return workspace


def _context_path(workspace: Path) -> Path:
    return workspace / CONTEXT_FILE


def _load(workspace: Path) -> dict:
    path = _context_path(workspace)
    if not path.is_file():
        _die(f"change context not initialized: {path} missing (run init first)")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as ex:
        _die(f"change context is not valid JSON: {path} ({ex})")
    for field in ("module", "change_id", "change_base_commit", "attempts"):
        if field not in doc:
            _die(f"change context missing required field '{field}': {path}")
    return doc


def _atomic_write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary_path = Path(temporary_name)
    try:
        with open(descriptor, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        temporary_path.replace(path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def _head(repo: Path) -> str:
    return _run_git(repo, "rev-parse", "HEAD")


def cmd_init(args: argparse.Namespace) -> None:
    workspace = _workspace(args.workspace)
    path = _context_path(workspace)
    if path.exists():
        _die(
            "change base commit already frozen "
            f"({path.relative_to(workspace.parent)}); resume must reuse it, "
            "re-freezing would drop the initial implementation from the patch series"
        )
    repo = Path(args.source_tree).resolve()
    if not repo.is_dir():
        _die(f"source tree does not exist or is not a directory: {repo}")
    base = _head(repo)
    doc = {
        "schema_version": SCHEMA_VERSION,
        "module": args.module,
        "change_id": args.change_id,
        "change_base_commit": base,
        "frozen_at": datetime.now(timezone.utc).isoformat(),
        "frozen_by": args.frozen_by,
        "attempts": [],
    }
    _atomic_write_json(path, doc)
    print(f"change_base_commit={base}")
    print(f"context={path}")


def cmd_begin_attempt(args: argparse.Namespace) -> None:
    workspace = _workspace(args.workspace)
    doc = _load(workspace)
    if args.kind not in ATTEMPT_KINDS:
        _die(f"unknown attempt kind: {args.kind} (expected one of {ATTEMPT_KINDS})")
    repo = Path(args.source_tree).resolve()
    if not repo.is_dir():
        _die(f"source tree does not exist or is not a directory: {repo}")
    attempts = doc["attempts"]
    # The first registered attempt must be the initial implementation round.
    if not attempts and args.kind != "initial":
        _die("first attempt must be kind=initial")
    if attempts and args.kind == "initial":
        _die("kind=initial is only valid for the first attempt")
    start = _head(repo)
    attempts.append(
        {
            "attempt": len(attempts) + 1,
            "kind": args.kind,
            "start_commit": start,
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    _atomic_write_json(_context_path(workspace), doc)
    print(f"attempt={len(attempts)} kind={args.kind} attempt_start_commit={start}")


def cmd_show(args: argparse.Namespace) -> None:
    workspace = _workspace(args.workspace)
    doc = _load(workspace)
    attempts = doc["attempts"]
    latest = attempts[-1] if attempts else None
    print(f"change_base_commit={doc['change_base_commit']}")
    if latest:
        print(
            f"latest_attempt={latest['attempt']} kind={latest['kind']} "
            f"attempt_start_commit={latest['start_commit']}"
        )
    else:
        print("latest_attempt=none (begin-attempt not run yet)")


def _diff_payload_hash(patch_bytes: bytes, label: str) -> str:
    """Hash a patch's diff payload, ignoring commit-message/community headers.

    ``git patch-id --stable`` intentionally ignores whitespace, which makes it
    unsuitable for proving that reviewed code and delivered code are identical:
    removing a space inside a C string can leave the patch-id unchanged.  This
    helper instead hashes every byte from the first line-initial ``diff --git``
    marker to EOF.  Line endings are intentionally preserved: a CR inside source
    code is content, not transport noise.
    """
    marker = b"\ndiff --git "
    index = patch_bytes.find(marker)
    if index >= 0:
        payload = patch_bytes[index + 1:]
    elif patch_bytes.startswith(b"diff --git "):
        payload = patch_bytes
    else:
        _die(f"{label} contains no line-initial diff --git payload")
    return hashlib.sha256(payload).hexdigest()


def cmd_verify_series(args: argparse.Namespace) -> None:
    workspace = _workspace(args.workspace)
    doc = _load(workspace)
    repo = Path(args.source_tree).resolve()
    if not repo.is_dir():
        _die(f"source tree does not exist or is not a directory: {repo}")
    code_roots = [root.strip() for root in args.code_roots.split(",") if root.strip()]
    if not code_roots:
        _die("no code roots given (comma-separated --code-roots)")

    base = doc["change_base_commit"]
    with tempfile.TemporaryDirectory() as temporary:
        output_dir = Path(temporary)
        series = subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "format-patch",
                "-o",
                str(output_dir),
                base,
                "--",
                *code_roots,
            ],
            capture_output=True,
            check=False,
        )
        if series.returncode != 0:
            _die(f"git format-patch {base} failed: {series.stderr.decode().strip()}")
        expected_files = sorted(output_dir.glob("*.patch"))
        if not expected_files:
            _die(
                f"no commits between change_base_commit {base[:12]} and HEAD touch "
                "code_roots; the change series is empty (did the implementation land?)"
            )
        expected_payloads = [
            _diff_payload_hash(path.read_bytes(), path.name)
            for path in expected_files
        ]

    patch_dir = workspace / "patch"
    patch_files = sorted(patch_dir.glob("*.patch"))
    if not patch_files:
        _die(f"no patch files found in {patch_dir}")
    actual_payloads = [
        _diff_payload_hash(path.read_bytes(), path.name)
        for path in patch_files
    ]

    if expected_payloads != actual_payloads:
        if len(expected_payloads) != len(actual_payloads):
            _die(
                "patch series length does not match git format-patch "
                f"<change_base_commit> -- <code_roots> (expected "
                f"{len(expected_payloads)} patches, got {len(actual_payloads)})"
            )
        for index, (expected, actual) in enumerate(
            zip(expected_payloads, actual_payloads), start=1
        ):
            if expected != actual:
                _die(
                    f"patch {index} diff payload mismatch; expected hash "
                    f"{expected}, got {actual}"
                )

    fingerprint = hashlib.sha256(
        "\n".join(actual_payloads).encode("ascii")
    ).hexdigest()
    print(f"change_base_commit={base}")
    print(f"series_patches={len(patch_files)}")
    print(f"series_fingerprint={fingerprint}")
    print("SERIES OK: patch series covers the full change range")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser(
        "init", help="freeze the immutable change-level base commit (once)"
    )
    init.add_argument("--workspace", required=True)
    init.add_argument("--source-tree", required=True)
    init.add_argument("--module", required=True)
    init.add_argument("--change-id", required=True)
    init.add_argument(
        "--frozen-by",
        default="ub-leader",
        choices=["ub-leader", "ub-develop"],
        help="who froze the baseline (leader pre-dispatch, or develop when the "
        "source tree is discovered mid-flight)",
    )
    init.set_defaults(func=cmd_init)

    begin = subparsers.add_parser(
        "begin-attempt", help="register a per-round attempt start commit"
    )
    begin.add_argument("--workspace", required=True)
    begin.add_argument("--source-tree", required=True)
    begin.add_argument(
        "--kind",
        required=True,
        choices=ATTEMPT_KINDS,
    )
    begin.set_defaults(func=cmd_begin_attempt)

    show = subparsers.add_parser(
        "show", help="print the change baseline and latest attempt"
    )
    show.add_argument("--workspace", required=True)
    show.set_defaults(func=cmd_show)

    verify = subparsers.add_parser(
        "verify-series",
        help="verify patch/*.patch matches the change-baseline diff range",
    )
    verify.add_argument("--workspace", required=True)
    verify.add_argument("--source-tree", required=True)
    verify.add_argument("--code-roots", required=True, help="comma-separated roots")
    verify.set_defaults(func=cmd_verify_series)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
