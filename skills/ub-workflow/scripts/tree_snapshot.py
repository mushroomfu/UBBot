#!/usr/bin/env python3
"""Change-evidence snapshots: source tree + llt repo + workspace patch/delta.

角色分工（与 skills/ub-workflow/scripts/source_snapshot.py 双轨）：
- source_snapshot.py = review/verify 前后的源码完整性门禁（R6-1 时序，
  可信摘要锚点、原始字节/index blob 防篡改）。
- 本脚本 = change 级证据快照：llt 全仓与 workspace patch/delta 指纹，
  供 leader 在 dispatch 前后留存 change 证据链（change_context 双基线核验用）。

Replaces the old HEAD + ``git status --porcelain`` comparison, which could not
detect in-place content changes of files that were already ``M``/``??`` (the
status string and HEAD stay identical while the content changes).

Design points (each verified against real git behavior):

- Enumeration uses ``git status --porcelain --untracked-files=all``:
  ``git ls-files -m`` is blind to staged-only tampering (it compares index to
  worktree only), and default porcelain collapses untracked directories into
  a single ``?? dir/`` entry.
- HEAD is a comparison key, not just a diagnostic: committing a tampered tree
  empties the dirty-file set, leaving HEAD as the only signal.
- Rename entries (``R  old -> new``) carry two paths; both are recorded.
- Deleted entries record ``sha256: null``.
- Status-string changes with identical content (e.g. ``??`` → ``A``) are NOT
  differences — the contract cares about content integrity, not staging area
  bookkeeping.
- Index blob content and mode are comparison keys.  The only allowed staged-only
  transition is a pure ``git add`` of an untracked file whose filtered content
  and mode are unchanged; replacing the staged blob while restoring the worktree
  is a difference.
- Every tracked file under the pathspec is recorded, even when Git hides it from
  ``status`` through ``assume-unchanged`` or ``skip-worktree``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

SCHEMA_VERSION = 3


def _die(message: str) -> None:
    print(f"tree_snapshot: {message}", file=sys.stderr)
    raise SystemExit(1)


def _run(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        _die(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def _run_bytes(repo: Path, *args: str) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        _die(
            f"git {' '.join(args)} failed: "
            f"{result.stderr.decode('utf-8', 'replace').strip()}"
        )
    return result.stdout


def _git_blob_oid(repo: Path, path: str, data: bytes) -> str:
    """Return the blob OID Git would create for ``path`` with its filters."""
    result = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "--path", path, "--stdin"],
        input=data,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        _die(
            f"git hash-object --path {path} failed: "
            f"{result.stderr.decode('utf-8', 'replace').strip()}"
        )
    return result.stdout.decode("ascii").strip()


def _worktree_mode(target: Path) -> str | None:
    """Return a Git-compatible mode string for a worktree path."""
    if target.is_symlink():
        return "120000"
    if not target.is_file():
        return None
    executable = bool(target.stat().st_mode & 0o111)
    return "100755" if executable else "100644"


def _gitlink_commit(repo: Path, path: str) -> str | None:
    """Return the checked-out commit of a submodule, if available."""
    result = subprocess.run(
        ["git", "-C", str(repo), "submodule", "status", "--", path],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0 or not result.stdout.strip():
        return None
    token = result.stdout.strip().split()[0]
    return token.lstrip("+-")


def _core_filemode(repo: Path) -> bool:
    """Return whether Git trusts executable bits in this worktree.

    An unset key (exit 1 from `git config --bool`) is normal for repos
    cloned on the Linux side — the key is only written by git on platforms
    where it matters. Fall back to the platform default instead of dying:
    trust exec bits on POSIX, ignore them on Windows.
    """
    result = subprocess.run(
        ["git", "-C", str(repo), "config", "--bool", "core.filemode"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return os.name != "nt"
    return result.stdout.strip().lower() != "false"


def _literal_pathspecs(pathspec: list[str] | None) -> list[str]:
    """Convert user-provided pathspecs to literal Git pathspecs."""
    if pathspec is None:
        return []
    for item in pathspec:
        if any(character in item for character in "*?[]"):
            _die(f"glob pathspecs are not supported, use a literal path: {item}")
    return [f":(literal){item}" for item in pathspec]


def _index_entries(repo: Path, pathspec: list[str] | None) -> dict[str, dict]:
    """Return stage-0 metadata for every tracked file under the pathspec."""
    args = ["ls-files", "-s", "-z"]
    literal = _literal_pathspecs(pathspec)
    if literal:
        args += ["--", *literal]
    raw = _run_bytes(repo, *args)
    entries: dict[str, dict] = {}
    for token in raw.split(b"\0"):
        if not token:
            continue
        metadata, separator, path_bytes = token.partition(b"\t")
        if not separator:
            continue
        parts = metadata.split(b" ")
        if len(parts) != 3:
            continue
        mode_bytes, object_id_bytes, stage_bytes = parts
        if stage_bytes != b"0":
            continue
        path = path_bytes.decode("utf-8", errors="surrogateescape")
        entries[path] = {
            "mode": mode_bytes.decode("ascii"),
            "object_id": object_id_bytes.decode("ascii"),
        }
    return entries


def _porcelain_entries(repo: Path, pathspec: list[str] | None) -> list[tuple[str, str]]:
    """Parse ``git status --porcelain -z`` into (status, path) pairs.

    The -z format is mandatory here: porcelain v1 quotes/escapes paths
    containing spaces or non-ASCII bytes (``?? "a b.c"``, octal escapes for
    Chinese), which the snapshot would otherwise record as non-existent
    paths — making in-place tampering of exactly those files invisible.
    -z emits paths raw, NUL-separated. Rename/copy records carry their
    second path (the source) as the next NUL field.
    """
    args = ["status", "--porcelain", "-z", "--untracked-files=all"]
    literal = _literal_pathspecs(pathspec)
    if literal:
        args += ["--", *literal]
    raw = _run_bytes(repo, *args)
    tokens = raw.decode("utf-8", errors="surrogateescape").split("\0")
    entries: list[tuple[str, str]] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if not token:
            continue
        status, path = token[:2], token[3:]
        if status[:1] in ("R", "C"):
            # Second path (rename/copy source) is the next NUL field.
            if index < len(tokens) and tokens[index]:
                entries.append((status, tokens[index]))
                index += 1
            entries.append((status, path))
        else:
            entries.append((status, path))
    return entries


def _record_file(
    repo: Path, path: str, *, compute_blob_oid: bool = False
) -> dict:
    target = repo / path
    if not target.exists() and not target.is_symlink():
        # Deleted between the status call and here, or a rename source.
        return {
            "sha256": None,
            "git_blob_sha1": None,
            "kind": "deleted",
            "mode": None,
        }
    if target.is_dir() and not target.is_symlink():
        commit = _gitlink_commit(repo, path)
        return {
            "sha256": hashlib.sha256(commit.encode("ascii")).hexdigest()
            if commit
            else None,
            "git_blob_sha1": None,
            "kind": "gitlink",
            "mode": "160000",
        }
    if target.is_symlink():
        link_target = str(target.readlink()).encode("utf-8")
        return {
            "sha256": hashlib.sha256(link_target).hexdigest(),
            "git_blob_sha1": _git_blob_oid(repo, path, link_target)
            if compute_blob_oid
            else None,
            "kind": "symlink",
            "mode": "120000",
        }
    content = target.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    kind = "file" if target.is_file() else "other"
    return {
        "sha256": digest,
        "git_blob_sha1": _git_blob_oid(repo, path, content)
        if compute_blob_oid
        else None,
        "kind": kind,
        "mode": _worktree_mode(target),
    }


def capture(repo: Path, pathspec: list[str] | None) -> dict:
    entries = _porcelain_entries(repo, pathspec)
    indexed = _index_entries(repo, pathspec)
    statuses = {path: status for status, path in entries if path}
    files: dict[str, dict] = {}
    porcelain_lines: list[str] = []

    # Status only reports paths Git currently considers dirty.  Include every
    # tracked path as well so assume-unchanged/skip-worktree cannot hide edits.
    paths = sorted(set(indexed) | {path for _, path in entries if path})
    if pathspec and not paths:
        _die(f"pathspec matched no tracked or dirty paths: {pathspec}")

    for path in paths:
        status = statuses.get(path, "  ")
        porcelain_lines.append(f"{status} {path}")
        if "D" in status:
            files[path] = {
                "sha256": None,
                "git_blob_sha1": None,
                "kind": "deleted",
                "mode": None,
                "status": status,
                "index": indexed.get(path),
            }
            continue
        record = _record_file(
            repo,
            path,
            compute_blob_oid=indexed.get(path) is None,
        )
        record["status"] = status
        record["index"] = indexed.get(path)
        files[path] = record
    head = _run(repo, "rev-parse", "HEAD").strip()
    return {
        "schema_version": SCHEMA_VERSION,
        "repo": str(repo),
        "head": head,
        "core_filemode": _core_filemode(repo),
        "files": files,
        # Diagnostic only — comparison keys are head + worktree/index records.
        "porcelain": porcelain_lines,
    }


def compare(before: dict, after: dict) -> list[str]:
    differences: list[str] = []
    if before.get("schema_version") != after.get("schema_version"):
        differences.append(
            f"schema version changed: {before.get('schema_version')} -> "
            f"{after.get('schema_version')}"
        )
    if before.get("head") != after.get("head"):
        differences.append(
            f"HEAD changed: {before.get('head')} -> {after.get('head')} "
            "(committing during a read-only phase is a violation)"
        )
    before_files = before.get("files", {})
    after_files = after.get("files", {})
    for path in sorted(set(before_files) - set(after_files)):
        differences.append(f"path disappeared from dirty set: {path}")
    for path in sorted(set(after_files) - set(before_files)):
        differences.append(f"new dirty/untracked path: {path}")
    for path in sorted(set(before_files) & set(after_files)):
        before_record = before_files[path]
        after_record = after_files[path]
        worktree_changed = (
            before_record.get("sha256") != after_record.get("sha256")
            or before_record.get("kind") != after_record.get("kind")
            or before_record.get("mode") != after_record.get("mode")
        )
        if worktree_changed:
            differences.append(
                f"content changed: {path} "
                f"({before_record.get('sha256')} -> {after_record.get('sha256')}, "
                f"kind {before_record.get('kind')} -> {after_record.get('kind')}, "
                f"mode {before_record.get('mode')} -> {after_record.get('mode')})"
            )

        before_index = before_record.get("index")
        after_index = after_record.get("index")
        if before_index != after_index:
            after_mode = after_index.get("mode") if after_index is not None else None
            mode_compatible = (
                before_record.get("mode") == after_mode
                or not (
                    before.get("core_filemode", True)
                    and after.get("core_filemode", True)
                )
            )
            pure_add = (
                before_index is None
                and after_index is not None
                and before_record.get("status") == "??"
                and after_index.get("object_id") == before_record.get("git_blob_sha1")
                and mode_compatible
            )
            if not pure_add:
                differences.append(
                    f"index changed: {path} ({before_index} -> {after_index})"
                )
    return differences


def _atomic_write(path: Path, value: object) -> None:
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary_path = Path(temporary_name)
    try:
        with open(descriptor, "w", encoding="utf-8") as handle:
            # ensure_ascii=True: paths are decoded with errors="surrogateescape"
            # when a filename carries non-UTF-8 bytes, and a strict UTF-8 stream
            # cannot encode lone surrogates — the ASCII escapes round-trip them
            # safely (json.loads restores the surrogate, comparisons keep
            # working). The old raw write crashed capture outright.
            json.dump(value, handle, ensure_ascii=True, indent=2)
            handle.write("\n")
        temporary_path.replace(path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def cmd_capture(args: argparse.Namespace) -> None:
    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        _die(f"repo does not exist or is not a directory: {repo}")
    pathspec = [item.strip() for item in args.pathspec.split(",") if item.strip()] \
        if args.pathspec else None
    snapshot = capture(repo, pathspec)
    output = Path(args.output)
    _atomic_write(output, snapshot)
    print(f"snapshot={output} head={snapshot['head']} files={len(snapshot['files'])}")


def cmd_compare(args: argparse.Namespace) -> None:
    before_path = Path(args.before)
    after_path = Path(args.after)
    for label, path in (("before", before_path), ("after", after_path)):
        if not path.is_file():
            _die(f"{label} snapshot missing: {path}")
    before = json.loads(before_path.read_text(encoding="utf-8"))
    after = json.loads(after_path.read_text(encoding="utf-8"))
    if (
        before.get("schema_version") != SCHEMA_VERSION
        or after.get("schema_version") != SCHEMA_VERSION
    ):
        _die(
            "snapshot schema version mismatch; recapture both snapshots with "
            f"the current tool (expected {SCHEMA_VERSION})"
        )
    differences = compare(before, after)
    if differences:
        print("TREE CHANGED:")
        for difference in differences:
            print(f"  - {difference}")
        raise SystemExit(1)
    print("TREE UNCHANGED: no head, path, content, or kind differences")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Content-level tree snapshots (L3)")
    subparsers = parser.add_subparsers(dest="command", required=True)

    take = subparsers.add_parser("capture", help="record a content-level snapshot")
    take.add_argument("--repo", required=True)
    take.add_argument(
        "--pathspec",
        default="",
        help="comma-separated pathspecs (code_roots); empty = whole repo",
    )
    take.add_argument("--output", required=True)
    take.set_defaults(func=cmd_capture)

    diff_cmd = subparsers.add_parser("compare", help="compare two snapshots")
    diff_cmd.add_argument("--before", required=True)
    diff_cmd.add_argument("--after", required=True)
    diff_cmd.set_defaults(func=cmd_compare)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
