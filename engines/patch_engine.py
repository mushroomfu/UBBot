#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""Unified Patch Generation, Metadata Validation & License Verification Engine (P02).

Consolidates rules from ub-drv-develop/skills/ub-patch, skills/ub-patch-generate,
and skills/ub-patch-validate into a single reusable component shared by W01 and W05.
"""
from __future__ import annotations

import re
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engines.license_resolver import check_file_license
from engines.publication_labels import has_internal_label

IDENTITY_RE = re.compile(r"([^<>\r\n]+?)\s*<([^<>\s@]+@[^<>\s@]+)>")
FROM_RE = re.compile(r"^From:\s+(.+<[^>\s]+@[^>\s]+>)\s*$", re.M)
DIFF_FILE_RE = re.compile(r"^\+\+\+ b/(.+)$", re.M)


def git_identity(value: str) -> str:
    """A Git ident is one name and address, not an RFC address list."""
    match = IDENTITY_RE.fullmatch(value.strip())
    if not match:
        return ""
    name = unicodedata.normalize("NFC", " ".join(match[1].split()))
    return f"{name} <{match[2].casefold()}>" if name else ""


@dataclass(frozen=True)
class PatchMail:
    author: str
    subject: str
    date: str
    body: str
    patch: str
    trailers: tuple[str, ...]

    @property
    def signed_off_by(self) -> list[str]:
        return [line for line in self.trailers if line.lower().startswith("signed-off-by:")]

    def attribution(self) -> dict[str, Any]:
        return {
            "author": git_identity(self.author),
            "signoffs": [git_identity(line.partition(":")[2]) for line in self.signed_off_by],
        }


def parse_patch_mail(patch_text: str) -> PatchMail:
    """Use Git's in-body headers, MIME decoding, patch boundary and trailer rules."""
    with tempfile.TemporaryDirectory(prefix="ubbot-mail-") as tmp:
        def git(*args: str, data: str) -> str:
            result = subprocess.run(["git", *args], input=data.encode("utf-8"),
                                    cwd=tmp, capture_output=True)
            if result.returncode:
                raise ValueError(f"git {args[0]} failed: {result.stderr.decode('utf-8', 'replace').strip()}")
            return result.stdout.decode("utf-8")

        # -k keeps subject tags available to the template. mailinfo puts the
        # divider, diffstat and diff together in the patch output.
        info = git("mailinfo", "-k", "--encoding=UTF-8", "message", "patch", data=patch_text)
        fields = unfold_rfc2822_headers(info)
        author = f"{fields.get('author', '')} <{fields.get('email', '')}>"
        subject = fields.get("subject", "")
        body = Path(tmp, "message").read_text(encoding="utf-8").strip("\n")
        patch = Path(tmp, "patch").read_bytes().decode("utf-8")
        # Include the subject even for a commit consisting solely of trailers.
        trailers = git("interpret-trailers", "--parse", "--no-divider", data=f"{subject}\n\n{body}\n")
        return PatchMail(author, subject, fields.get("date", ""), body, patch, tuple(trailers.splitlines()))


def unfold_rfc2822_headers(patch_text: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    current_key: str | None = None
    for line in patch_text.splitlines():
        if line == "":
            break
        if line.startswith((" ", "\t")) and current_key:
            headers[current_key] = headers[current_key] + " " + line.strip()
        elif ":" in line:
            k, v = line.split(":", 1)
            key = k.strip().lower()
            headers[key] = v.strip()
            current_key = key
    return headers


def extract_added_files_content(patch_text: str) -> dict[str, str]:
    """Extract added lines per target path for SPDX / license checks."""
    files: dict[str, list[str]] = {}
    cur_path: str | None = None
    in_hunk = False
    for line in patch_text.splitlines():
        if line.startswith("+++ b/"):
            cur_path = line[6:].strip()
            files.setdefault(cur_path, [])
            in_hunk = False
        elif line.startswith("@@ "):
            in_hunk = True
        elif in_hunk and cur_path:
            if line.startswith("+") and not line.startswith("+++"):
                files[cur_path].append(line[1:])
            elif line.startswith("diff --git "):
                in_hunk = False
                cur_path = None
    return {p: "\n".join(lines) for p, lines in files.items()}


def validate_patch(
    patch_text: str,
    *,
    target_repo: str = "openeuler/kernel",
    require_signoff: bool = True,
    require_ai_attribution: bool = False,
    check_new_file_licenses: bool = True,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []

    headers = unfold_rfc2822_headers(patch_text)
    try:
        mail = parse_patch_mail(patch_text)
    except (OSError, ValueError) as exc:
        errors.append(f"cannot parse patch mail: {exc}")
        mail = PatchMail("", "", "", "", "", ())
    subject = mail.subject
    author = mail.author

    if not FROM_RE.fullmatch(f"From: {headers.get('from', '')}") or not git_identity(author):
        errors.append("missing or malformed From: author header")
    if not headers.get("subject") or not subject:
        errors.append("missing Subject: header")
    else:
        clean_subj = re.sub(r"^\[PATCH[^\]]*\]\s*", "", subject).strip()
        if len(clean_subj) > 75:
            warnings.append(f"subject exceeds 75 chars ({len(clean_subj)} chars)")
        if not clean_subj:
            errors.append("empty subject after [PATCH] prefix")

    sob_matches = mail.signed_off_by
    if require_signoff and not any(line.startswith("Signed-off-by:") for line in sob_matches):
        errors.append("missing required Signed-off-by trailer")
    if not all(mail.attribution()["signoffs"]):
        errors.append("malformed Signed-off-by trailer")

    if require_ai_attribution:
        if not any(re.match(r"^(Assisted-by|Co-authored-by|AI-Assisted-by):", t) for t in mail.trailers):
            errors.append("missing AI attribution trailer required by openEuler AI contribution rule")

    if not re.search(r"^diff --git ", mail.patch, re.M):
        errors.append("patch contains no unified git diff section")

    # Strip-check for forbidden internal fields
    if "Change-Id:" in patch_text:
        errors.append("internal-only marker found in public patch: Change-Id:")
    if has_internal_label(patch_text):
        errors.append("internal-only marker found in public patch")

    license_results: list[dict[str, Any]] = []
    if check_new_file_licenses:
        # Check files created from /dev/null or carrying SPDX headers in added lines
        added_map = extract_added_files_content(mail.patch)
        is_new_file = set()
        lines = mail.patch.splitlines()
        for i, line in enumerate(lines):
            if line.strip() == "--- /dev/null" and i + 1 < len(lines) and lines[i + 1].startswith("+++ b/"):
                is_new_file.add(lines[i + 1][6:].strip())
        for path, content in added_map.items():
            if path in is_new_file or "SPDX-License-Identifier:" in content:
                lres = check_file_license(target_repo, path, content)
                license_results.append(lres)
                if not lres["ok"]:
                    errors.append(f"license check failed for {path}: {lres['reason']}")

    return {
        "ok": len(errors) == 0,
        "target_repo": target_repo,
        "author": author,
        "subject": subject,
        "signed_off_by": sob_matches,
        "touched_files": DIFF_FILE_RE.findall(mail.patch),
        "license_audit": license_results,
        "errors": errors,
        "warnings": warnings,
    }
