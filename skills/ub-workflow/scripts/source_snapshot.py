#!/usr/bin/env python3
"""Source-tree integrity snapshot for edit:deny subagents (WF-10).

Replaces the brittle "git diff must be empty" L3 check with a before/after
snapshot comparison.  The leader captures a snapshot of the source-tree
repository immediately BEFORE dispatching an edit:deny subagent
(ub-review / ub-verify) and again immediately AFTER it returns:

  capture --repo <source-tree> --out <json> [--label <text>]
          [--exclude <path>]...
  compare --before <json> --after <json> --expected-before-digest <trusted-sha256>

A snapshot records, for the repository at capture time:

  head            git rev-parse HEAD ("(unborn)" when no commit exists yet)
  entries         every path in the staged set (git diff --cached
                  --name-status --no-renames), the unstaged set (git diff
                  --name-status --no-renames) or the untracked list (git
                  ls-files --others --exclude-standard, minus the excluded
                  locations described below), each with:
                    staged    index-vs-HEAD status letter or ""
                    unstaged  worktree-vs-index status letter or ""
                    untracked bool
                    sha256    digest of working-tree bytes (null when the
                              path is deleted / absent); a symlink
                              fingerprints the link-target text as
                              "symlink:<sha256>" and NEVER the followed
                              content (R6-3), so repointing a link - even
                              at identical content or a dangling target -
                              diverges
                    index     staged index records [{mode, blob, stage}]
                              from git ls-files --stage (null when the path
                              is not in the index, e.g. untracked): catches
                              staging-area tampering that keeps the status
                              letters and working-tree bytes identical
  index_digest    sha256 over the canonical JSON of the FULL staging area
                  (git ls-files --stage -z), covering index records outside
                  the change set as well
  tracked_bytes   {path: sha256-of-raw-worktree-bytes or null} for EVERY
                  tracked file (git ls-files), not just the change set
                  (symlinks fingerprint the link itself, R6-3):
                  git status/diff is blind to normalization-invisible edits
                  (LF -> CRLF under core.autocrlf yields an EMPTY diff), so
                  the gate cannot rely on the change set alone
  summary_digest  sha256 over canonical JSON of {repo, version, exclusions,
                  head, entries, index_digest, tracked_bytes, tracked_modes}

Untracked exclusion: only the exact output, its before/after sibling, explicit
--exclude paths and catalog-defined --verify-workspace outputs are excluded.
Arbitrary .integrity directories or snapshot-named JSON files remain visible.
Tracked files are never excluded. Filesystem modes are captured separately.

The Leader must retain the full before summary_digest in trusted dispatch state
BEFORE starting the child, then supply it to compare. Reading this anchor back
from a child-writable file after execution does not authenticate the baseline.
This is a point-in-time check, not an OS sandbox: stop/join child/background
writers before after-capture and use a trusted copy of this checker. Cross-host
receipt/snapshot transfer is unsupported; filesystem modes are host-specific.

compare exit codes:

  0  snapshots identical at capture time with an authenticated baseline.
     Pre-existing uncommitted modifications are NOT a failure: the check
     is before/after CONSISTENCY, never emptiness.  A source tree that
     was already dirty before dispatch still correctly proves the
     reviewer did not touch it.
  1  divergence -> treat the dispatched agent as having modified code:
     the round is void, its PASS/summary must not be accepted, and the
     next round must use a different individual.
  2  bad inputs (missing / unparsable / foreign snapshot files).

capture exit codes: 0 success; 1 git or filesystem failure.

All console output is ASCII-only: host consoles and parent processes may
use a GBK locale, where non-ASCII UTF-8 bytes break decoding.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import stat
import tempfile
from collections.abc import Iterable
from datetime import datetime, timezone
from fnmatch import fnmatch
from pathlib import Path

SNAPSHOT_VERSION = 5

class SnapshotError(Exception):
    """git invocation or snapshot I/O failure."""


# ── git helpers ───────────────────────────────────────────

def _run_git(repo: Path, *args: str) -> bytes:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise SnapshotError(
            f"git {' '.join(args)} failed (exit {proc.returncode}): {detail}")
    return proc.stdout


def _parse_name_status_z(raw: bytes) -> dict:
    """Parse `git diff --name-status --no-renames -z` output.

    -z emits NUL-separated records and never quotes paths, so non-ASCII
    filenames survive verbatim.  Rename/copy records are defensive-only:
    --no-renames decomposes them into D + A/untracked.
    """
    tokens = raw.split(b"\0")
    if tokens and tokens[-1] == b"":
        tokens.pop()
    out: dict[str, str] = {}
    i = 0
    while i < len(tokens):
        status = tokens[i].decode("utf-8", "replace")
        i += 1
        if status[:1] in ("R", "C") and i + 1 < len(tokens):
            src = tokens[i].decode("utf-8", "replace")
            dst = tokens[i + 1].decode("utf-8", "replace")
            i += 2
            out[src] = status
            out[dst] = status
        elif i < len(tokens):
            path = tokens[i].decode("utf-8", "replace")
            i += 1
            out[path] = status
    return out


def _parse_untracked_z(raw: bytes) -> list:
    return [t.decode("utf-8", "replace")
            for t in raw.split(b"\0") if t]


def _parse_index_z(raw: bytes) -> dict:
    """Parse `git ls-files --stage -z` into {path: [{mode, blob, stage}, ...]}.

    Each NUL-separated record is "MODE SP BLOB SP STAGE TAB PATH".  Merge
    conflicts yield several stages for one path; the list keeps them all
    (sorted by stage) so digests are stable.  The blob sha records the
    STAGED content, which the working-tree sha256 cannot see: an agent can
    rewrite the index entry and restore the worktree file, leaving every
    other observable identical while `git commit` would pick up tampered
    code.
    """
    out: dict[str, list] = {}
    for token in raw.split(b"\0"):
        if not token:
            continue
        record = token.decode("utf-8", "replace")
        meta, _, path = record.partition("\t")
        fields = meta.split()
        if len(fields) != 3 or not path:
            continue
        mode, blob, stage = fields
        out.setdefault(path, []).append(
            {"mode": mode, "blob": blob, "stage": stage})
    for records in out.values():
        records.sort(key=lambda r: r["stage"])
    return out


# ── capture ───────────────────────────────────────────────

def _normalize_excludes(repo: Path,
                        excludes: Iterable[Path | str] | None) -> set:
    """Normalize exclude paths to repo-relative posix prefixes (R5-1).

    Relative paths resolve against the current directory like any other CLI
    argument; paths outside the repo can never match a git-reported entry
    and are dropped.
    """
    root = repo.resolve()
    rels: set[str] = set()
    for item in excludes or ():
        try:
            rel = Path(item).resolve().relative_to(root).as_posix()
        except (OSError, ValueError):
            continue  # not under repo (or unresolvable): cannot match
        if rel not in ("", "."):
            rels.add(rel)
    return rels


def _normalize_exclude_globs(exclude_globs: Iterable[str] | None) -> tuple:
    """Split repo-relative posix "dir/pattern" globs into (dirname, pattern).

    An empty dirname anchors the pattern at the repository root.  Patterns
    match direct children of `dirname` only (fnmatch over the basename), so
    a glob can never silently exclude a whole subtree.
    """
    pairs: list[tuple[str, str]] = []
    for item in exclude_globs or ():
        text = str(item).replace("\\", "/").strip("/")
        parent, _, pattern = text.rpartition("/")
        if pattern:
            pairs.append((parent, pattern))
    return tuple(pairs)


def _is_excluded(path: str, exclude_rels: set,
                 exclude_globs: tuple = ()) -> bool:
    """Apply only the caller's explicit prefix/glob exclusions."""
    if any(path == rel or path.startswith(rel + "/")
           for rel in exclude_rels):
        return True
    dirname, _, base = path.rpartition("/")
    return any(parent == dirname and fnmatch(base, pattern)
               for parent, pattern in exclude_globs)


def _snapshot_pair(out: Path) -> Path | None:
    """The before/after counterpart of a snapshot --out file name (R6-2).

    `snapshot-review-before.json` <-> `snapshot-review-after.json`: each
    capture excludes BOTH names, so the pre-capture's output can never
    enter the post-capture's untracked set (and vice versa) even when the
    pair does not live in .integrity/.
    """
    name = out.name
    for src, dst in (("after", "before"), ("before", "after")):
        if src in name:
            return out.with_name(name.replace(src, dst))
    return None


def _fingerprint_path(file_path: Path) -> str | None:
    """Digest of the path's OWN state; symlinks fingerprint the link itself (R6-3).

    Following a symlink would let a repoint evade the gate: a link
    redirected at a different file with identical content - or at a
    dangling target - would keep the same followed-content digest (or None
    on both sides).  The link-target text is therefore hashed as
    "symlink:<sha256>", deterministic even for dangling links; an unreadable
    link degrades to "symlink:<broken>".  Regular files hash their raw
    bytes; absent paths are None.
    """
    if file_path.is_symlink():
        try:
            target = os.readlink(file_path)
        except OSError:
            return "symlink:<broken>"
        return "symlink:" + hashlib.sha256(
            target.encode("utf-8", "replace")).hexdigest()
    if file_path.is_file():
        return hashlib.sha256(file_path.read_bytes()).hexdigest()
    return None


def capture(repo: Path, label: str = "",
            excludes: Iterable[Path | str] | None = None,
            exclude_globs: Iterable[str] | None = None,
            exact_excludes: Iterable[Path | str] | None = None) -> dict:
    """Build the snapshot dict for `repo` (raises SnapshotError on failure).

    `excludes` names files/directories whose UNTRACKED entries are omitted
    from the snapshot (R5-1): typically the snapshot's own --out file and
    controlled build/report artifacts inside the source tree.
    `exclude_globs` takes repo-relative "dirname/pattern" globs matched
    against direct children of dirname. There are no implicit directory
    exclusions; the CLI uses exact before/after output paths only.
    """
    _run_git(repo, "rev-parse", "--git-dir")  # validates: is a git repo
    exclude_rels = _normalize_excludes(repo, excludes)
    exact_rels = _normalize_excludes(repo, exact_excludes)
    glob_pairs = _normalize_exclude_globs(exclude_globs)
    head_proc = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    head = (head_proc.stdout.decode("utf-8", "replace").strip()
            if head_proc.returncode == 0 else "(unborn)")

    staged = _parse_name_status_z(
        _run_git(repo, "diff", "--cached", "--name-status", "--no-renames", "-z"))
    unstaged = _parse_name_status_z(
        _run_git(repo, "diff", "--name-status", "--no-renames", "-z"))
    untracked = _parse_untracked_z(
        _run_git(repo, "ls-files", "--others", "--exclude-standard", "-z"))
    index_map = _parse_index_z(_run_git(repo, "ls-files", "--stage", "-z"))

    entries: dict[str, dict] = {}

    def _entry(path: str) -> dict:
        return entries.setdefault(
            path, {"staged": "", "unstaged": "", "untracked": False,
                   "sha256": None, "index": None})

    for path, status in staged.items():
        _entry(path)["staged"] = status
    for path, status in unstaged.items():
        _entry(path)["unstaged"] = status
    for path in untracked:
        # Workflow artifacts are not source changes: without this filter a
        # workspace living inside the source tree makes the first capture's
        # before.json enter the second capture's untracked set, and compare
        # fails with a false "new untracked file" (R5-1).
        if path in exact_rels or _is_excluded(path, exclude_rels, glob_pairs):
            continue
        _entry(path)["untracked"] = True

    for path, entry in entries.items():
        # Symlinks fingerprint the link itself, never the followed content
        # (R6-3); None means deleted or otherwise absent.
        entry["sha256"] = _fingerprint_path(repo / path)
        # Staged blob/mode as recorded in the index (None when not indexed):
        # independent of the working-tree bytes, so restoring the worktree
        # after tampering with the staging area still leaves a visible trace.
        entry["index"] = index_map.get(path)

    index_digest = hashlib.sha256(
        json.dumps(index_map, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    # Raw worktree bytes of EVERY tracked file (index_map keys = git ls-files):
    # a line-ending-only rewrite under core.autocrlf normalizes away in git
    # diff/status, never enters the change set, and would otherwise evade the
    # gate while Linux consumers later choke on the changed bytes.
    tracked_bytes: dict[str, str | None] = {}
    for path in index_map:
        tracked_bytes[path] = _fingerprint_path(repo / path)

    tracked_modes = {path: stat.S_IMODE((repo / path).lstat().st_mode)
                     if (repo / path).exists() or (repo / path).is_symlink() else None
                     for path in index_map}
    summary_digest = hashlib.sha256(
        json.dumps({"repo": str(repo.resolve()), "version": SNAPSHOT_VERSION,
                    "exclusions": {"paths": sorted(exclude_rels), "exact": sorted(exact_rels), "globs": sorted([list(x) for x in glob_pairs])},
                    "head": head, "entries": entries,
                    "index_digest": index_digest,
                    "tracked_bytes": tracked_bytes,
                    "tracked_modes": tracked_modes},
                   sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    return {
        "version": SNAPSHOT_VERSION,
        "exclusions": {"paths": sorted(exclude_rels), "exact": sorted(exact_rels), "globs": sorted([list(x) for x in glob_pairs])},
        "label": label,
        "repo": str(repo.resolve()),
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "head": head,
        "entries": entries,
        "index_digest": index_digest,
        "index_records": index_map,
        "tracked_bytes": tracked_bytes,
        "tracked_modes": tracked_modes,
        "summary_digest": summary_digest,
    }


# ── compare ───────────────────────────────────────────────

def _describe(entry: dict) -> str:
    parts = []
    if entry.get("staged"):
        parts.append(f"staged={entry['staged']}")
    if entry.get("unstaged"):
        parts.append(f"unstaged={entry['unstaged']}")
    if entry.get("untracked"):
        parts.append("untracked")
    digest = entry.get("sha256")
    parts.append("sha256=" + (digest[:12] if digest else "absent"))
    index = entry.get("index")
    if index:
        parts.append("index=" + ",".join(
            f"{r.get('blob', '')[:12]}({r.get('mode', '')})" for r in index))
    else:
        parts.append("index=none")
    return ", ".join(parts)


def compare(before: dict, after: dict) -> list:
    """Compare validated data; authentication of the before anchor is CLI-only."""
    for label, snap in (("before", before), ("after", after)):
        problem = _validate_snapshot(snap, label)
        if problem:
            raise SnapshotError(problem)
    if before["exclusions"] != after["exclusions"]:
        raise SnapshotError("snapshot exclusion policies differ")
    if before["repo"] != after["repo"]:
        raise SnapshotError("snapshot repositories differ")
    diffs: list[str] = []
    if before["tracked_modes"] != after["tracked_modes"]:
        diffs.append("tracked filesystem modes changed")
    if before.get("head") != after.get("head"):
        diffs.append(f"head changed: {before.get('head')} -> {after.get('head')} "
                     "(a commit appeared or disappeared during the round)")
    before_entries = before.get("entries") or {}
    after_entries = after.get("entries") or {}
    for path in sorted(set(before_entries) | set(after_entries)):
        old = before_entries.get(path)
        new = after_entries.get(path)
        if old is None:
            diffs.append(f"new change after dispatch: {path} ({_describe(new)})")
        elif new is None:
            diffs.append(f"change disappeared after dispatch: {path} "
                         f"(was {_describe(old)}) - reverting or committing "
                         "someone else's change is also a modification")
        elif (old.get("staged") != new.get("staged")
              or old.get("unstaged") != new.get("unstaged")
              or old.get("untracked") != new.get("untracked")):
            diffs.append(f"status changed: {path} "
                         f"({_describe(old)} -> {_describe(new)})")
        elif old.get("sha256") != new.get("sha256"):
            diffs.append(f"content changed: {path} "
                         f"({_describe(old)} -> {_describe(new)})")
        elif old.get("index") != new.get("index"):
            diffs.append(f"index blob/mode changed: {path} "
                         f"({_describe(old)} -> {_describe(new)}) - staging "
                         "area tampered while status letters and working-tree "
                         "bytes were kept identical; a later git commit would "
                         "pick up the tampered staged content")
    if (before.get("index_digest") != after.get("index_digest")
            and not any(line.startswith("index blob/mode changed")
                        for line in diffs)):
        diffs.append(
            f"index digest changed: {str(before.get('index_digest'))[:12]} -> "
            f"{str(after.get('index_digest'))[:12]} (the staging area differs "
            "beyond the recorded change-set entries)")

    # Raw-byte sweep over ALL tracked files, covering exactly the blind spot
    # of the change-set comparison: paths git reports as clean (e.g. an
    # LF -> CRLF rewrite that core.autocrlf normalizes out of every diff).
    # Change-set paths are skipped: their entries already compare raw bytes.
    before_tree = before.get("tracked_bytes") or {}
    after_tree = after.get("tracked_bytes") or {}
    known = set(before_entries) | set(after_entries)
    for path in sorted(set(before_tree) | set(after_tree)):
        if path in known:
            continue
        old_raw = before_tree.get(path)
        new_raw = after_tree.get(path)
        if old_raw != new_raw:
            diffs.append(
                f"tracked-file worktree bytes changed outside the change set: "
                f"{path} ({_short_digest(old_raw)} -> {_short_digest(new_raw)})"
                " - invisible to git status/diff under core.autocrlf "
                "normalization (e.g. LF->CRLF tampering); a Linux consumer or "
                "later commit would see different bytes")
    return diffs


def _short_digest(value) -> str:
    return value[:12] if value else "absent"


def _validate_snapshot(snap, path_label: str) -> str | None:
    if not isinstance(snap, dict):
        return f"{path_label}: snapshot is not a JSON object"
    if snap.get("version") != SNAPSHOT_VERSION:
        return (f"{path_label}: unsupported snapshot version "
                f"{snap.get('version')!r} (expected {SNAPSHOT_VERSION})")
    required = {"exclusions", "version", "label", "repo", "captured_at", "head", "entries", "index_digest", "index_records", "tracked_bytes", "tracked_modes", "summary_digest"}
    if set(snap) != required:
        return f"{path_label}: missing or unknown snapshot fields"
    if not isinstance(snap["exclusions"], dict) or set(snap["exclusions"]) != {"paths", "exact", "globs"}:
        return f"{path_label}: invalid exclusion policy"
    policy = snap["exclusions"]
    if not isinstance(policy["exact"], list) or any(not isinstance(x, str) for x in policy["exact"]):
        return f"{path_label}: invalid exact exclusions"
    if not isinstance(policy["paths"], list) or any(not isinstance(x, str) for x in policy["paths"]) or not isinstance(policy["globs"], list) or any(not isinstance(x, list) or len(x) != 2 or any(not isinstance(v, str) for v in x) for x in policy["globs"]):
        return f"{path_label}: invalid exclusion values"
    for field in ("entries", "tracked_bytes", "index_records"):
        values = snap.get(field)
        if not isinstance(values, dict) or any(not isinstance(x, str) or not x or Path(x).is_absolute() or ".." in Path(x).parts for x in values):
            return f"{path_label}: invalid paths"
    if any(not isinstance(snap[k], str) for k in ("label", "repo", "captured_at", "head", "index_digest", "summary_digest")):
        return f"{path_label}: invalid string fields"
    try:
        datetime.fromisoformat(snap["captured_at"])
    except ValueError:
        return f"{path_label}: invalid capture timestamp"
    if not Path(snap["repo"]).is_absolute() or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64}|\(unborn\))", snap["head"]):
        return f"{path_label}: invalid repo/head"
    if any(not isinstance(snap[k], dict) for k in ("entries", "tracked_bytes", "index_records")):
        return f"{path_label}: invalid maps"
    def digest(value):
        return value is None or isinstance(value, str) and re.fullmatch(r"(?:symlink:)?[0-9a-f]{64}", value)
    if not isinstance(snap["tracked_modes"], dict) or set(snap["tracked_modes"]) != set(snap["tracked_bytes"]):
        return f"{path_label}: invalid tracked modes"
    if any(v is not None and (type(v) is not int or not 0 <= v <= 0o7777) for v in snap["tracked_modes"].values()):
        return f"{path_label}: invalid filesystem mode"
    for path, value in snap["tracked_bytes"].items():
        if not isinstance(path, str) or not digest(value):
            return f"{path_label}: invalid tracked fingerprint"
    for path, value in snap["entries"].items():
        if not isinstance(value, dict) or set(value) != {"staged", "unstaged", "untracked", "sha256", "index"}:
            return f"{path_label}: invalid entry"
        if type(value["untracked"]) is not bool or not digest(value["sha256"]) or any(not isinstance(value[k], str) for k in ("staged", "unstaged")):
            return f"{path_label}: invalid entry values"
        if value["index"] != snap["index_records"].get(path):
            return f"{path_label}: inconsistent entry index"
    if set(snap["tracked_bytes"]) != set(snap["index_records"]):
        return f"{path_label}: tracked/index paths differ"
    for path, records in snap["index_records"].items():
        if not isinstance(records, list) or not records:
            return f"{path_label}: invalid index records"
        for r in records:
            if not isinstance(r, dict) or set(r) != {"mode", "blob", "stage"} or r["mode"] not in ("100644", "100755", "120000", "160000") or r["stage"] not in ("0", "1", "2", "3") or not isinstance(r["blob"], str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", r["blob"]):
                return f"{path_label}: invalid index record"
    def sha(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if sha(snap["index_records"]) != snap["index_digest"]:
        return f"{path_label}: index digest mismatch"
    payload = {k: snap[k] for k in ("repo", "version", "exclusions", "head", "entries", "index_digest", "tracked_bytes", "tracked_modes")}
    if sha(payload) != snap["summary_digest"]:
        return f"{path_label}: summary digest mismatch"
    return None


# ── CLI ───────────────────────────────────────────────────

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="source_snapshot.py",
        description="Before/after source-tree integrity snapshot for "
                    "edit:deny subagents (replaces 'git diff must be empty').")
    sub = parser.add_subparsers(dest="command", required=True)

    cap = sub.add_parser("capture", help="snapshot a git repository state")
    cap.add_argument("--repo", required=True,
                     help="source-tree repository path (NOT the workflow bundle repo)")
    cap.add_argument("--out", required=True,
                     help="snapshot JSON output path (e.g. <workspace>/.integrity/"
                          "snapshot-review-before.json)")
    cap.add_argument("--verify-workspace", help="exclude exact catalog verify outputs from untracked files")
    cap.add_argument("--label", default="",
                     help="free-text label recorded in the snapshot (e.g. stage/round)")
    cap.add_argument("--exclude", action="append", default=None, metavar="PATH",
                     help="file or directory to omit from the untracked set "
                          "(repeatable; relative paths resolve against the "
                          "current directory). The --out file (plus its "
                          "before/after pair) is excluded exactly; other .integrity "
                          "or snapshot-named paths remain visible.")

    cmp = sub.add_parser("compare",
                         help="compare two snapshots; exit 0 identical, "
                              "1 divergent, 2 bad input")
    cmp.add_argument("--before", required=True, help="pre-dispatch snapshot JSON")
    cmp.add_argument("--after", required=True, help="post-return snapshot JSON")

    cmp.add_argument("--expected-before-digest", required=True,
                     help="full digest retained by Leader BEFORE dispatch, never re-read from a child-writable file")
    args = parser.parse_args(argv)

    try:
        # Keep the locale encoding (parent processes on this host decode GBK);
        # never let an unencodable path character crash the console stream.
        sys.stdout.reconfigure(errors="backslashreplace")
        sys.stderr.reconfigure(errors="backslashreplace")
    except AttributeError:
        pass

    if args.command == "capture":
        repo = Path(args.repo)
        out = Path(args.out)
        # The snapshot's own output must never enter the snapshot: when the
        # workspace lives inside the source tree, the pre-capture's before.json
        # would otherwise show up as a "new untracked file" in the post-return
        # capture and void a perfectly clean round (R5-1).  Snapshots outside
        # .integrity/ get the same protection (R6-2): the before/after pair
        # sibling is also excluded, derived symmetrically in both captures.
        excludes = list(args.exclude or ())
        pair = _snapshot_pair(out)
        exact_excludes = [out] + ([pair] if pair is not None else [])
        if args.verify_workspace:
            from verification_contract import artifact_path
            for aid in ("deploy_report", "stc_exec_report", "knowledge_events"):
                exact_excludes.append(artifact_path(Path(args.verify_workspace), aid))
        exclude_globs = []
        try:
            snapshot = capture(repo, args.label, excludes=excludes,
                               exclude_globs=exclude_globs, exact_excludes=exact_excludes)
            repository_root = Path(_run_git(repo, "rev-parse", "--show-toplevel").decode("utf-8").strip()).resolve()
        except SnapshotError as exc:
            print(f"SNAPSHOT FAIL: {exc}", file=sys.stderr)
            return 1
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            # Keep crash leftovers outside the monitored repository, on the
            # destination volume so publication remains an atomic rename.
            temporary_dir = out.parent.resolve()
            if temporary_dir.is_relative_to(repository_root):
                temporary_dir = repository_root.parent
            if temporary_dir.is_relative_to(repository_root):
                raise OSError("no external temporary directory on the output volume")
            fd, temporary = tempfile.mkstemp(prefix=out.name + ".", dir=temporary_dir)
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                    json.dump(snapshot, stream, indent=2, ensure_ascii=False)
                os.replace(temporary, out)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        except OSError as exc:
            print(f"SNAPSHOT FAIL: cannot write {out}: {exc}", file=sys.stderr)
            return 1
        print(f"snapshot captured: {len(snapshot['entries'])} change-set "
              f"entr(ies), {len(snapshot['tracked_bytes'])} tracked file(s) "
              f"raw-byte fingerprinted, head={snapshot['head'][:12]}, "
              f"digest={snapshot['summary_digest']} -> {out}")
        return 0

    # compare
    snapshots = []
    for path_label, raw_path in (("before", args.before), ("after", args.after)):
        path = Path(raw_path)
        try:
            from verification_contract import read_json
            snapshots.append(read_json(path))
        except (OSError, ValueError) as exc:
            print(f"COMPARE FAIL: cannot load {path_label} snapshot {path}: {exc}",
                  file=sys.stderr)
            return 2
    before, after = snapshots
    for path_label, snap in (("before", before), ("after", after)):
        problem = _validate_snapshot(snap, path_label)
        if problem:
            print(f"COMPARE FAIL: {problem}", file=sys.stderr)
            return 2

    if not re.fullmatch(r"[0-9a-f]{64}", args.expected_before_digest) or before["summary_digest"] != args.expected_before_digest:
        print("COMPARE FAIL: before snapshot does not match Leader's pre-dispatch digest", file=sys.stderr)
        return 2
    if before["exclusions"] != after["exclusions"]:
        print("COMPARE FAIL: snapshot exclusion policies differ", file=sys.stderr)
        return 2
    if before["repo"] != after["repo"]:
        print("COMPARE FAIL: snapshot repositories differ", file=sys.stderr)
        return 2

    if before.get("summary_digest") == after.get("summary_digest"):
        print("SOURCE INTEGRITY PASS: before/after snapshots identical "
              f"(digest={str(before.get('summary_digest'))[:12]}); the dispatched "
              "source state matches the trusted pre-dispatch baseline at capture time. Pre-existing changes are "
              "unchanged and are NOT a failure (consistency, not emptiness).")
        return 0

    diffs = compare(before, after)
    if not diffs:
        diffs = [f"summary digest differs: {before.get('summary_digest')} -> "
                 f"{after.get('summary_digest')}"]
    print(f"SOURCE INTEGRITY FAIL: {len(diffs)} divergence(s) between "
          "before/after snapshots:")
    for line in diffs:
        print(f"  - {line}")
    print("Treat the dispatched agent as having modified code: this round is "
          "void, its PASS/summary must not be accepted; re-dispatch with a "
          "different individual (a reviewer who touched code can never be "
          "re-used for the next round).")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
