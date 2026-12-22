#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""U08 & U11 Release Compliance, 3-Channel Parity & Leak Verification Gate (P12).

Verifies:
1. Strict catalog validation (`catalog_validator.py --strict`, 4 entrypoints, W03 under W02, 36 candidates).
2. 3-channel managed payload SHA-256 parity across:
   - UBBot Git tree (`HEAD`, clean managed payload)
   - `dist-public/ubbot-release-<ver>-offline.tar.gz` (`payload/` + `release-manifest.json`, `git_commit == HEAD`)
   - `dist-public/ubbot-cli-<ver>.tgz` (`package/` managed payload files)
3. Required license & third-party notices present in all 3 channels.
4. Zero pending-license candidate files (`check-patch-format`, `ub-code-analyze`) in any channel.
5. Zero forbidden internal markers across all 3 channels, `dist-public/UB-knowledge-public/`,
   and `dist-public/ub-benchmark-public/`.
6. Zero held-out benchmark tasks (`TASK-P1-036..050`) or `evaluator/workflow-v1/` in public artifacts.
7. Standalone no-credential external verification passes on `dist-public/UB-knowledge-public/`
   (`wiki.py validate`) and `dist-public/ub-benchmark-public/` (`python -m ubbench verify`).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Any

import yaml

UBBOT_ROOT = Path(__file__).resolve().parents[1]
WS_ROOT = UBBOT_ROOT.parent
DIST_PUBLIC = WS_ROOT / "dist-public"

if str(UBBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(UBBOT_ROOT))

from engines.catalog_validator import validate_catalog_data
from engines.publication_labels import has_internal_label

PAYLOAD_ROOT_FILES = (
    "package.json",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "README.md",
    "CONTRIBUTING.md",
    "GOVERNANCE.md",
    "OWNERS.yaml",
)
PAYLOAD_DIRS = (
    "bin",
    "installer",
    "catalog",
    "workflows",
    "agents",
    "skills",
    "references",
    "engines",
    "LICENSES",
)
REQUIRED_LICENSE_FILES = (
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "LICENSES/MIT.txt",
    "LICENSES/Apache-2.0.txt",
    "LICENSES/GPL-2.0-Linux-syscall-note.md",
)
PENDING_LICENSE_PATHS = ("skills/check-patch-format", "skills/ub-code-analyze")
# Reject concrete machine-specific home directories while allowing templates.
_USER_HOME = re.compile(r"(?i)(?:[a-z]:)?[/\\]Users[/\\]+[a-z0-9_.-]+")

HELD_OUT_IDS = tuple(f"TASK-P1-{i:03d}" for i in range(36, 51))
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _is_sha256(val: Any) -> bool:
    return isinstance(val, str) and bool(_SHA256_RE.fullmatch(val))


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _should_exclude(rel: str) -> bool:
    return (
        "__pycache__" in rel
        or rel.endswith(".pyc")
        or rel.startswith(".git/")
        or rel.startswith("dist/")
        or rel.startswith("node_modules/")
    )


def _collect_git_payload(root: Path) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    for rf in PAYLOAD_ROOT_FILES:
        p = root / rf
        if p.is_file():
            out[rf] = p.read_bytes()
    for dname in PAYLOAD_DIRS:
        d = root / dname
        if not d.is_dir():
            continue
        for f in sorted(d.rglob("*")):
            if f.is_file():
                rel = f.relative_to(root).as_posix()
                if not _should_exclude(rel):
                    out[rel] = f.read_bytes()
    return out


def _read_tar_members(tar_path: Path, strip_prefix: str) -> tuple[dict[str, bytes], dict[str, bytes]]:
    managed: dict[str, bytes] = {}
    all_files: dict[str, bytes] = {}
    with tarfile.open(tar_path, "r:gz") as tf:
        for m in tf.getmembers():
            if not m.isfile():
                continue
            name = m.name.lstrip("./")
            fobj = tf.extractfile(m)
            if fobj is None:
                continue
            data = fobj.read()
            all_files[name] = data
            if name.startswith(strip_prefix):
                rel = name[len(strip_prefix):]
                managed[rel] = data
    return managed, all_files


def _scan_text_bytes(label: str, data: bytes) -> list[str]:
    text = data.decode("utf-8", errors="ignore")
    if has_internal_label(text) or _USER_HOME.search(text):
        return [f"{label}: matched forbidden marker"]
    return []


def _is_nonempty_str(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


def _read_json_dict(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not path.is_file():
        return None, f"missing JSON file: {path}"
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"invalid JSON in {path}: {exc}"
    if not isinstance(doc, dict):
        return None, f"JSON root is not an object: {path}"
    return doc, None


def _verify_public_snapshot_cleanliness(
    kb_pub: Path,
    kb_manifest_doc: dict[str, Any] | None,
    bench_pub: Path,
) -> tuple[bool, list[str]]:
    """Verify public snapshots contain zero bytecode/cache/hidden artifacts and satisfy UB-knowledge cleanliness gate."""
    clean_errors: list[str] = []
    kb_clean = True

    if kb_pub.is_dir():
        actual_kb_files: dict[str, Path] = {}
        for path in sorted(kb_pub.rglob("*")):
            rel_path = path.relative_to(kb_pub)
            parts = rel_path.parts
            rel = rel_path.as_posix()
            if parts and parts[0] == ".git":
                continue
            if "__pycache__" in parts or path.suffix.lower() in (".pyc", ".pyo"):
                kb_clean = False
                clean_errors.append(f"UB-knowledge-public forbidden cache artifact: {rel}")
                continue
            if any(p.startswith(".") for p in parts):
                kb_clean = False
                clean_errors.append(f"UB-knowledge-public forbidden hidden path: {rel}")
                continue
            if "wiki/benchmark" in rel or "wiki/tests" in rel:
                kb_clean = False
                clean_errors.append(f"UB-knowledge-public forbidden exported path: {rel}")
                continue
            if not path.is_file():
                continue
            if rel != "public-release-manifest.json":
                actual_kb_files[rel] = path
            raw = path.read_bytes()
            if b"\x00" not in raw[:8192] and b"\r\n" in raw:
                kb_clean = False
                clean_errors.append(f"UB-knowledge-public CRLF line ending found: {rel}")

        if isinstance(kb_manifest_doc, dict) and isinstance(kb_manifest_doc.get("files_sha256"), dict):
            manifest_files = kb_manifest_doc["files_sha256"]
            actual_set = set(actual_kb_files.keys())
            manifest_set = set(manifest_files.keys())
            extra = sorted(actual_set - manifest_set)
            missing = sorted(manifest_set - actual_set)
            if extra:
                kb_clean = False
                clean_errors.append(f"UB-knowledge-public untracked files not in manifest ({len(extra)}): {extra[:5]}")
            if missing:
                kb_clean = False
                clean_errors.append(f"UB-knowledge-public manifest files missing on disk ({len(missing)}): {missing[:5]}")
            for rel, expected_sha in sorted(manifest_files.items()):
                disk_path = actual_kb_files.get(rel)
                if disk_path is None:
                    continue
                if _sha256_bytes(disk_path.read_bytes()) != expected_sha:
                    kb_clean = False
                    clean_errors.append(f"UB-knowledge-public sha256 mismatch: {rel}")
        else:
            kb_clean = False
            clean_errors.append("UB-knowledge-public public-release-manifest.json missing files_sha256 mapping")

        exporter_path = WS_ROOT / "UB-knowledge" / "scripts" / "export_public_snapshot.py"
        if exporter_path.is_file():
            prev_dont_write = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                spec = importlib.util.spec_from_file_location("ubbot_verify_kb_exporter", exporter_path)
                if spec is not None and spec.loader is not None:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    verify_fn = getattr(mod, "_verify_clean_public_export", None)
                    if callable(verify_fn):
                        verify_fn(kb_pub)
            except Exception as exc:
                kb_clean = False
                clean_errors.append(f"UB-knowledge-public _verify_clean_public_export failed: {exc}")
            finally:
                sys.dont_write_bytecode = prev_dont_write
    else:
        kb_clean = False

    if bench_pub.is_dir():
        for path in sorted(bench_pub.rglob("*")):
            rel_path = path.relative_to(bench_pub)
            parts = rel_path.parts
            rel = rel_path.as_posix()
            if parts and parts[0] == ".git":
                continue
            if "__pycache__" in parts or path.suffix.lower() in (".pyc", ".pyo"):
                clean_errors.append(f"ub-benchmark-public forbidden cache artifact: {rel}")
                continue

    return kb_clean, clean_errors


def run_compliance_check(
    *,
    bench_pub_override: Path | None = None,
    lock_path_override: Path | None = None,
    kb_pub_override: Path | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    pkg = json.loads((UBBOT_ROOT / "package.json").read_text(encoding="utf-8"))
    ver = pkg["version"]
    head_sha = subprocess.check_output(["git", "-C", str(UBBOT_ROOT), "rev-parse", "HEAD"], text=True).strip()

    # 1. Strict catalog check
    wf_doc = yaml.safe_load((UBBOT_ROOT / "catalog" / "workflows.yaml").read_text(encoding="utf-8"))
    sk_doc = yaml.safe_load((UBBOT_ROOT / "catalog" / "skills.yaml").read_text(encoding="utf-8"))
    cat_res = validate_catalog_data(wf_doc, sk_doc, root=UBBOT_ROOT, strict_files=True, strict_license=True)
    if not cat_res["ok"]:
        errors.extend(f"catalog: {e}" for e in cat_res["errors"])

    # 2. Collect managed payload from Git working tree, Release offline .tar.gz, and npm .tgz
    git_payload = _collect_git_payload(UBBOT_ROOT)
    git_hashes = {k: _sha256_bytes(v) for k, v in git_payload.items()}

    rel_tar = DIST_PUBLIC / f"ubbot-release-{ver}-offline.tar.gz"
    npm_tgz = DIST_PUBLIC / f"ubbot-cli-{ver}.tgz"
    rel_manifest_copy = DIST_PUBLIC / f"release-manifest-{ver}.json"

    rel_payload: dict[str, bytes] = {}
    rel_all: dict[str, bytes] = {}
    npm_all: dict[str, bytes] = {}
    npm_payload: dict[str, bytes] = {}
    manifest_git_commit = None

    if not rel_tar.is_file():
        errors.append(f"missing offline release archive: {rel_tar}")
    else:
        rel_payload, rel_all = _read_tar_members(rel_tar, f"ubbot-release-{ver}-offline/payload/")
        m_key = f"ubbot-release-{ver}-offline/release-manifest.json"
        if m_key not in rel_all:
            errors.append("offline release archive missing release-manifest.json")
        else:
            manifest = json.loads(rel_all[m_key].decode("utf-8"))
            manifest_git_commit = manifest.get("git_commit")
            if manifest_git_commit != head_sha:
                errors.append(f"release-manifest git_commit {manifest_git_commit} != HEAD {head_sha}")
            if manifest.get("files") != git_hashes:
                errors.append("release-manifest file hashes do not match UBBot Git HEAD payload")
        rel_hashes = {k: _sha256_bytes(v) for k, v in rel_payload.items()}
        if rel_hashes != git_hashes:
            errors.append("offline release payload SHA-256 map differs from Git HEAD payload")

    if not rel_manifest_copy.is_file():
        errors.append(f"missing standalone release manifest copy: {rel_manifest_copy}")

    if not npm_tgz.is_file():
        errors.append(f"missing npm candidate tarball: {npm_tgz}")
    else:
        npm_stripped, npm_all = _read_tar_members(npm_tgz, "package/")
        # Compare all managed payload files present in Git against npm package/
        npm_payload = {k: npm_stripped[k] for k in git_hashes if k in npm_stripped}
        missing_in_npm = sorted(set(git_hashes) - set(npm_payload))
        if missing_in_npm:
            errors.append(f"npm tarball missing managed payload files: {missing_in_npm[:5]}")
        else:
            npm_hashes = {k: _sha256_bytes(v) for k, v in npm_payload.items()}
            if npm_hashes != git_hashes:
                diffs = [k for k in git_hashes if npm_hashes.get(k) != git_hashes[k]]
                errors.append(f"npm tarball SHA-256 mismatch vs Git HEAD on: {diffs[:5]}")

    # 3. License files & zero pending-license leak across all 3 channels
    for ch_name, ch_map in (("git", git_payload), ("release_offline", rel_payload), ("npm", npm_payload)):
        if not ch_map:
            continue
        for lic in REQUIRED_LICENSE_FILES:
            if lic not in ch_map:
                errors.append(f"{ch_name} channel missing required license file: {lic}")
        for rel_path in ch_map:
            for pend in PENDING_LICENSE_PATHS:
                if rel_path.startswith(pend):
                    errors.append(f"{ch_name} channel leaked pending-license component: {rel_path}")

    # 4. Forbidden internal markers scan across 3 UBBot channels + UB-knowledge-public + ub-benchmark-public
    for rel_path, data in git_payload.items():
        errors.extend(_scan_text_bytes(f"git:{rel_path}", data))
    for rel_path, data in rel_all.items():
        errors.extend(_scan_text_bytes(f"release:{rel_path}", data))
    for rel_path, data in npm_all.items():
        errors.extend(_scan_text_bytes(f"npm:{rel_path}", data))

    kb_pub = Path(kb_pub_override) if kb_pub_override is not None else (DIST_PUBLIC / "UB-knowledge-public")
    bench_pub = Path(bench_pub_override) if bench_pub_override is not None else (DIST_PUBLIC / "ub-benchmark-public")
    lock_path = Path(lock_path_override) if lock_path_override is not None else (UBBOT_ROOT / "evals" / "benchmark-lock.json")
    for label, pub_dir in (("UB-knowledge-public", kb_pub), ("ub-benchmark-public", bench_pub)):
        if not pub_dir.is_dir():
            errors.append(f"missing public snapshot directory: {pub_dir}")
            continue
        for f in sorted(pub_dir.rglob("*")):
            if f.is_file():
                rel = f.relative_to(pub_dir).as_posix()
                errors.extend(_scan_text_bytes(f"{label}:{rel}", f.read_bytes()))

    # 5. Held-out benchmark leak check
    if bench_pub.is_dir():
        if (bench_pub / "evaluator" / "workflow-v1").exists():
            errors.append("ub-benchmark-public leaked evaluator/workflow-v1/")
        wf_tasks_dir = bench_pub / "datasets" / "workflow-v1" / "tasks"
        if wf_tasks_dir.is_dir():
            for hid in HELD_OUT_IDS:
                if (wf_tasks_dir / hid).exists():
                    errors.append(f"ub-benchmark-public leaked held-out task {hid}")

    # 6. Standalone no-credential verification of UB-knowledge-public & ub-benchmark-public
    #    plus 4-way knowledge_release_pin parity gate
    kb_wiki_ok = False
    bench_verify_ok = False
    workflow_v1_verify_ok = False
    kb_pin_parity_ok = False

    lock_doc, lock_err = _read_json_dict(lock_path)
    if lock_err:
        errors.append(f"benchmark lock error: {lock_err}")
    lock_pub_sha: Any = lock_doc.get("public_manifest_sha256") if isinstance(lock_doc, dict) else None
    lock_exp_sha: Any = lock_doc.get("public_export_manifest_sha256") if isinstance(lock_doc, dict) else None
    lock_kb_pin: str | None = (
        lock_doc.get("knowledge_release_id").strip()
        if isinstance(lock_doc, dict) and _is_nonempty_str(lock_doc.get("knowledge_release_id"))
        else None
    )
    if lock_kb_pin is None:
        errors.append("benchmark-lock.json missing or empty knowledge_release_id")

    kb_manifest_doc, kb_manifest_err = _read_json_dict(kb_pub / "public-release-manifest.json")
    if kb_manifest_err:
        errors.append(f"UB-knowledge-public manifest error: {kb_manifest_err}")
    kb_snapshot_pin: str | None = (
        kb_manifest_doc.get("release_id").strip()
        if isinstance(kb_manifest_doc, dict) and _is_nonempty_str(kb_manifest_doc.get("release_id"))
        else None
    )
    if kb_snapshot_pin is None:
        errors.append("UB-knowledge-public public-release-manifest.json missing or empty release_id")

    bench_manifest_doc, bench_manifest_err = _read_json_dict(
        bench_pub / "datasets" / "workflow-v1" / "manifest.json"
    )
    if bench_manifest_err:
        errors.append(f"ub-benchmark-public manifest error: {bench_manifest_err}")
    bench_manifest_pin: str | None = (
        bench_manifest_doc.get("knowledge_release_pin").strip()
        if isinstance(bench_manifest_doc, dict) and _is_nonempty_str(bench_manifest_doc.get("knowledge_release_pin"))
        else None
    )
    if bench_manifest_pin is None:
        errors.append("ub-benchmark-public datasets/workflow-v1/manifest.json missing or empty knowledge_release_pin")

    task_pins_checked = 0
    task_pin_mismatches: list[str] = []
    distinct_task_pins: set[str | None] = set()
    wf_tasks_dir = bench_pub / "datasets" / "workflow-v1" / "tasks"
    if not wf_tasks_dir.is_dir():
        errors.append(f"missing public workflow-v1 tasks directory: {wf_tasks_dir}")
    else:
        task_dirs = sorted(
            p for p in wf_tasks_dir.iterdir() if p.is_dir() and p.name != "__pycache__"
        )
        if not task_dirs:
            errors.append("ub-benchmark-public datasets/workflow-v1/tasks contains no task directories")
        for tdir in task_dirs:
            task_pins_checked += 1
            env_doc, env_err = _read_json_dict(tdir / "environment.json")
            if env_err or env_doc is None:
                distinct_task_pins.add(None)
                task_pin_mismatches.append(f"{tdir.name}:missing_or_invalid_environment_json")
                continue
            raw_tpin = env_doc.get("knowledge_release_pin")
            tpin = raw_tpin.strip() if _is_nonempty_str(raw_tpin) else None
            distinct_task_pins.add(tpin)
            if tpin is None or (lock_kb_pin is not None and tpin != lock_kb_pin):
                task_pin_mismatches.append(f"{tdir.name}:{tpin!r}")

    expected_kb_pin = lock_kb_pin or kb_snapshot_pin
    four_way_pins = {lock_kb_pin, kb_snapshot_pin, bench_manifest_pin} | distinct_task_pins
    kb_pin_parity_ok = (
        lock_kb_pin is not None
        and kb_snapshot_pin is not None
        and bench_manifest_pin is not None
        and task_pins_checked > 0
        and len(task_pin_mismatches) == 0
        and len(four_way_pins) == 1
    )
    if not kb_pin_parity_ok:
        errors.append(
            "knowledge_release_pin 4-way parity mismatch: "
            f"lock={lock_kb_pin!r}, kb_snapshot={kb_snapshot_pin!r}, "
            f"bench_manifest={bench_manifest_pin!r}, "
            f"task_pins_checked={task_pins_checked}, "
            f"task_mismatches={task_pin_mismatches[:5]}"
        )

    kb_clean_ok, clean_errors = _verify_public_snapshot_cleanliness(kb_pub, kb_manifest_doc, bench_pub)
    errors.extend(clean_errors)

    sub_env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    if kb_pub.is_dir():
        r_kb = subprocess.run(
            [sys.executable, "-B", str(kb_pub / "wiki" / "scripts" / "wiki.py"), "validate"],
            cwd=str(kb_pub / "wiki"),
            env=sub_env,
            capture_output=True, text=True, check=False,
        )
        kb_wiki_ok = r_kb.returncode == 0
        if not kb_wiki_ok:
            errors.append(f"UB-knowledge-public standalone wiki.py validate failed: {r_kb.stderr.strip()}")
    if bench_pub.is_dir():
        r_bm = subprocess.run(
            [sys.executable, "-B", "-m", "ubbench", "verify"],
            cwd=str(bench_pub),
            env=sub_env,
            capture_output=True, text=True, check=False,
        )
        bench_verify_ok = r_bm.returncode == 0
        if not bench_verify_ok:
            errors.append(f"ub-benchmark-public standalone ubbench verify failed: {r_bm.stderr.strip()}")

        locks_valid = _is_sha256(lock_pub_sha) and _is_sha256(lock_exp_sha)
        if not locks_valid:
            errors.append("benchmark-lock.json missing public_manifest_sha256 or public_export_manifest_sha256")

        wf_cmd = [
            sys.executable,
            "-B",
            "-m",
            "ubbench.workflow_v1.verify_public",
            "--root",
            str(bench_pub),
            "--require-export-manifest",
        ]
        if _is_sha256(lock_pub_sha):
            wf_cmd.extend(["--expected-manifest-sha256", lock_pub_sha])
        if _is_sha256(lock_exp_sha):
            wf_cmd.extend(["--expected-export-manifest-sha256", lock_exp_sha])
        if expected_kb_pin is not None:
            wf_cmd.extend(["--expected-knowledge-release-pin", expected_kb_pin])
        r_wf = subprocess.run(wf_cmd, cwd=str(bench_pub), env=sub_env, capture_output=True, text=True, check=False)
        wf_json: dict[str, Any] | None = None
        if r_wf.stdout.strip():
            try:
                parsed = json.loads(r_wf.stdout)
                if isinstance(parsed, dict):
                    wf_json = parsed
            except json.JSONDecodeError:
                wf_json = None

        wf_pin_ok = (
            expected_kb_pin is not None
            and isinstance(wf_json, dict)
            and wf_json.get("knowledge_release_pin") == expected_kb_pin
        )
        wf_export_ok = (
            isinstance(wf_json, dict)
            and wf_json.get("ok") is True
            and wf_json.get("export_manifest_checked") is True
            and type(wf_json.get("export_files_verified")) is int
            and int(wf_json.get("export_files_verified", 0)) >= 300
            and wf_pin_ok
        )
        workflow_v1_verify_ok = r_wf.returncode == 0 and locks_valid and wf_export_ok and kb_pin_parity_ok
        if r_wf.returncode != 0:
            detail = (r_wf.stdout or r_wf.stderr).strip()
            errors.append(f"ub-benchmark-public standalone workflow-v1 verify_public failed: {detail[:400]}")
        elif not wf_export_ok:
            errors.append(
                "ub-benchmark-public verify_public did not verify export-manifest payload or knowledge_release_pin "
                f"(export_manifest_checked={wf_json.get('export_manifest_checked') if isinstance(wf_json, dict) else None}, "
                f"export_files_verified={wf_json.get('export_files_verified') if isinstance(wf_json, dict) else None}, "
                f"knowledge_release_pin={wf_json.get('knowledge_release_pin') if isinstance(wf_json, dict) else None})"
            )

    return {
        "ok": len(errors) == 0,
        "version": ver,
        "git_head": head_sha,
        "manifest_git_commit": manifest_git_commit,
        "managed_payload_files": len(git_hashes),
        "three_channel_parity": (
            bool(rel_payload) and bool(npm_payload)
            and {k: _sha256_bytes(v) for k, v in rel_payload.items()} == git_hashes
            and {k: _sha256_bytes(v) for k, v in npm_payload.items()} == git_hashes
        ),
        "knowledge_release_pin_parity": kb_pin_parity_ok,
        "knowledge_release_pins": {
            "benchmark_lock": lock_kb_pin,
            "kb_public_manifest": kb_snapshot_pin,
            "bench_public_manifest": bench_manifest_pin,
            "bench_public_tasks_checked": task_pins_checked,
            "bench_public_task_distinct_pins": sorted(p for p in distinct_task_pins if p is not None),
        },
        "kb_public_snapshot_clean": kb_clean_ok,
        "standalone_kb_wiki_validate": kb_wiki_ok,
        "standalone_bench_verify": bench_verify_ok,
        "standalone_workflow_v1_verify": workflow_v1_verify_ok,
        "error_count": len(errors),
        "errors": errors,
    }


def main() -> int:
    res = run_compliance_check()
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
