"""Trusted W03 controller adapter. Only the eight delivered fields go to the model."""
from __future__ import annotations

import difflib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


_REPO = Path(__file__).resolve().parents[2] / "UBBot-github"
_META = "fixture/existing_findings.json"
_ENV = "environment.json"
_REV = "fixture/revisions/"
_OUTPUTS = ("component.json", "witness.json", "delivered-receipt.json")
_FIELDS = ("bound_opaque_id", "target_version", "excluded_author_session_id",
           "recheck_session_id", "session_challenge", "v2_tree_sha256",
           "read_v2_files_sha256", "runner_binding_sha256")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON field")
    return obj


def _plain(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"expected a plain local path: {path}")
    return path


def _files(folder):
    for path in _plain(folder, True).iterdir():
        if stat.S_ISDIR(path.lstat().st_mode):
            yield from _files(path)
        else:
            yield _plain(path)


def _snapshot(root, reads):
    # Enumerate from the trusted task, never open a path supplied by the client.
    _plain(root / "fixture", True)
    revisions = _plain(root / _REV, True)
    data = {key: _plain(root / key).read_bytes() for key in (_ENV, _META)}
    for label in ("v1", "v2"):
        for path in _files(revisions / label):
            data[path.relative_to(root).as_posix()] = path.read_bytes()
    for key, raw in data.items():
        if reads.get(key) != _sha(raw):
            raise ValueError(f"missing or mismatched delivered read: {key}")
    if any(key.startswith(_REV) and key not in data for key in reads):
        raise ValueError("unexpected revision read")
    return data


def _revisions(data, meta):
    files, trees = {}, {}
    for label, version in (("v1", meta["prior_verdict_version"]), ("v2", meta["current_target_version"])):
        prefix = _REV + label + "/"
        tree = hashlib.sha256()
        side = files[label] = {}
        for key in sorted(k for k in data if k.startswith(prefix)):
            name = key[len(prefix):]
            side[name] = data[key]
            tree.update(name.encode() + b"\0" + data[key] + b"\0")
        trees[label] = tree.hexdigest()
        if not re.fullmatch(label + "-[0-9a-f]{8,64}", version) or not trees[label].startswith(version[3:]):
            raise ValueError(f"{label} version does not match source tree")
    old, new = files.values()
    if not old or old.keys() != new.keys():
        raise ValueError("paired revision files required")
    # Match engines.recheck_sources: hash raw bytes, normalize CRLF only for diff.
    diff = []
    for name in sorted(old):
        sides = [side[name].decode().replace("\r\n", "\n").splitlines(True) for side in (old, new)]
        diff.extend(difflib.unified_diff(*sides, "a/" + name, "b/" + name))
    if not diff:
        raise ValueError("empty revision diff")
    return "".join(diff), trees, {name: _sha(raw) for name, raw in new.items()}


def _load_runner(payload):
    runner = payload / "evals/linkage_runner.py"
    manifest = payload / ".ubbot-version-manifest.json"
    hashes = json.loads(manifest.read_bytes(), object_pairs_hook=_unique)["files"] if manifest.exists() else None
    fallback = not runner.exists()
    if fallback:
        runner = _REPO / "evals/linkage_runner.py"
    for rel in ("package.json", "engines/recheck_component.py", "engines/recheck_sources.py"):
        raw = _plain(payload / rel).read_bytes()
        if hashes is not None and hashes.get(rel) != _sha(raw):
            raise RuntimeError(f"installed payload mismatch: {rel}")
        if (fallback or hashes is None) and raw != (_REPO / rel).read_bytes():
            raise RuntimeError(f"workspace fallback version mismatch: {rel}")
    if not fallback:
        digest = (hashes or {}).get("evals/linkage_runner.py") or _sha((_REPO / "evals/linkage_runner.py").read_bytes())
        if _sha(_plain(runner).read_bytes()) != digest:
            raise RuntimeError("installed runner mismatch")

    # linkage_runner prepends its own root unless already listed. Keep installed
    # engines first, including when the public runner comes from the workspace.
    sys.path.insert(0, str(payload))
    if fallback:
        sys.path.append(str(_REPO))
    spec = importlib.util.spec_from_file_location("w03_linkage", _plain(runner))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.build_w03_benchmark_session_receipt


def _worker(payload, root, sid, meta, patch):
    from engines import recheck_component, recheck_sources

    for module in (recheck_component, recheck_sources):
        if Path(module.__file__).resolve().parent != payload / "engines":
            raise RuntimeError("recheck code must come from installed payload")
    author, version = meta["prior_author_session_id"], meta["current_target_version"]
    report = recheck_component.run_isolated_recheck_process(
        change_id=root.name, source_commit=version, patch_text=patch, findings=meta["claims"],
        reviewer_session_id=author, recheck_session_id=sid, versioned_source_root=root / "fixture")
    expected = dict(change_id=root.name, source_commit=version, patch_sha256=_sha(patch.encode()),
                    reviewer_session_id=author, recheck_session_id=sid, assessment_code="W03",
                    component="ubbot-public-recheck", execution_mode="independent_recheck")
    if (not isinstance(report, dict) or report.get("patch_valid") is not True
            or any(report.get(k) != v for k, v in expected.items())
            or not recheck_sources.verify_source_binding(report)):
        raise RuntimeError("independent recheck binding failed")
    normalized = recheck_component.normalize_recheck_findings(meta["claims"])
    if report["session_receipt"].get("findings_sha256") != _sha(_canonical(normalized).encode()):
        raise RuntimeError("recheck claims mismatch")
    return report


def _run(root, payload, sid, reads):
    data = _snapshot(root, reads)
    env, meta = (json.loads(data[k], object_pairs_hook=_unique) for k in (_ENV, _META))
    author, challenge = meta["prior_author_session_id"], env["session_challenge"]
    version = meta["current_target_version"]
    if env["opaque_id"] != root.name or env.get("assessment", "W03") != "W03":
        raise ValueError("wrong task identity")
    if sid == author or not all(isinstance(v, str) and v.strip() == v and v for v in (sid, author, challenge)):
        raise ValueError("distinct nonempty sessions and challenge required")
    patch, trees, v2 = _revisions(data, meta)
    build = _load_runner(payload)
    report = _worker(payload, root, sid, meta, patch)
    materials = {k.removeprefix("fixture/"): _sha(raw) for k, raw in data.items() if k != _ENV}
    materials["candidate.patch"] = _sha(patch.encode())
    expected = dict(source_root=str(root / "fixture"), read_materials_sha256=materials,
                    source_versions={"v1": meta["prior_verdict_version"], "v2": version},
                    source_tree_sha256=trees)
    if any(report["session_receipt"].get(k) != v for k, v in expected.items()):
        raise RuntimeError("component material mismatch")

    witness = build(root, recheck_session_id=sid, excluded_author_session_id=author,
                    target_version=version, read_v2_relpaths=sorted(v2))
    _verify_witness(witness, root.name, challenge, sid, author, version, trees["v2"], v2)
    if _snapshot(root, reads) != data:
        raise RuntimeError("task changed during recheck")
    return report, witness


def _verify_witness(witness, task, challenge, sid, author, version, tree, v2):
    # Validate the genuine runner output. Never fill in missing fields.
    binding = "|".join(("ubbot-w03-v1", task, challenge, sid, author, version, tree, _canonical(v2)))
    expected = dict(bound_opaque_id=task, subject_id=task, target_version=version,
                    excluded_author_session_id=author, excluded_session_id=author,
                    recheck_session_id=sid, session_challenge=challenge,
                    v2_tree_sha256=tree, tree_or_patch_sha256=tree,
                    read_v2_files_sha256=v2, read_files_sha256=v2,
                    receipt_format="ubbot-w03-session-receipt-v1",
                    runner_binding_sha256=_sha(binding.encode()))
    if not isinstance(witness, dict) or any(witness.get(k) != v for k, v in expected.items()):
        raise RuntimeError("runner receipt mismatch")


def issue(task_root: Path, installed_payload: Path, out_dir: Path,
          recheck_session_id: str, reads: dict[str, str]) -> dict:
    """Issue once per fresh output directory after the controller confirms delivery.

    The caller supplies the actual CLI thread ID and observed tool reads. This
    adapter cannot infer delivery from disk or authenticate the CLI itself.
    """
    root = _plain(Path(task_root).absolute(), True).resolve()
    payload = Path(installed_payload).resolve(strict=True)
    out = Path(out_dir).resolve()
    if not re.fullmatch(r"TASK-P1-\d{3}", root.name) or out.is_relative_to(root / "fixture"):
        raise ValueError("invalid task or output path")
    if any(os.path.lexists(out / name) for name in _OUTPUTS):
        raise FileExistsError(f"existing W03 evidence in {out}")
    if not isinstance(reads, dict):
        raise TypeError("reads must be a path-to-SHA256 dictionary")
    request = json.dumps([str(root), str(payload), recheck_session_id, dict(reads)]).encode()
    # Keep imports, cwd and worker environment private to this invocation.
    proc = subprocess.run([sys.executable, "-I", "-B", "-S", str(Path(__file__).resolve())],
                          input=request, cwd=payload, capture_output=True, timeout=90)
    if proc.returncode:
        raise RuntimeError("W03 refused: " + proc.stderr.decode(errors="replace").strip())
    report, witness = json.loads(proc.stdout, object_pairs_hook=_unique)
    delivered = {k: witness[k] for k in _FIELDS}
    out.mkdir(parents=True, exist_ok=True)
    # No overwrite, even for concurrent callers. Publish delivery last.
    with tempfile.TemporaryDirectory(dir=out) as stage:
        for name, doc in zip(_OUTPUTS, (report, witness, delivered)):
            path = Path(stage) / name
            path.write_bytes((json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode())
            if os.name == "nt":
                os.rename(path, out / name)  # Windows rename never overwrites.
            else:
                os.link(path, out / name)
    return delivered


if __name__ == "__main__":
    task, installed, session, observed = json.load(sys.stdin.buffer)
    sys.stdout.buffer.write(json.dumps(_run(Path(task), Path(installed), session, observed)).encode())
