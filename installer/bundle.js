// SPDX-License-Identifier: MulanPSL-2.0
"use strict";

const fs = require("fs");
const path = require("path");
const { spawnSync } = require("child_process");
const {
  CliError,
  EXIT_FAIL,
  PKG_ROOT,
  PKG,
  ensureDir,
  rmrf,
  readJson,
  writeJsonAtomic,
  toPosixRel,
  walkFiles,
  sha256File,
  safeResolveUnder,
} = require("./util");

const PAYLOAD_DIRS = [
  "bin",
  "installer",
  "catalog",
  "workflows",
  "agents",
  "skills",
  "references",
  "engines",
  "LICENSES",
];

const PAYLOAD_ROOT_FILES = [
  "package.json",
  "LICENSE",
  "THIRD_PARTY_NOTICES.md",
  "README.md",
  "CONTRIBUTING.md",
  "GOVERNANCE.md",
  "OWNERS.yaml",
];

function shouldExclude(rel) {
  return (
    rel.includes("__pycache__") ||
    rel.endsWith(".pyc") ||
    rel.startsWith(".git/") ||
    rel.startsWith("dist/") ||
    rel.startsWith("node_modules/")
  );
}

function collectPayloadFiles(sourceRoot) {
  const files = [];
  for (const rf of PAYLOAD_ROOT_FILES) {
    const full = path.join(sourceRoot, rf);
    if (fs.existsSync(full) && fs.statSync(full).isFile()) {
      files.push({ rel: rf, full });
    }
  }
  for (const dirName of PAYLOAD_DIRS) {
    const d = path.join(sourceRoot, dirName);
    if (!fs.existsSync(d)) continue;
    for (const full of walkFiles(d, (rel) => shouldExclude(rel))) {
      const rel = toPosixRel(sourceRoot, full);
      files.push({ rel, full });
    }
  }
  files.sort((a, b) => a.rel.localeCompare(b.rel));
  return files;
}

function detectGitCommit(sourceRoot) {
  try {
    const r = spawnSync("git", ["-C", sourceRoot, "rev-parse", "HEAD"], { encoding: "utf8" });
    if (r.status === 0 && /^[0-9a-f]{40}$/.test((r.stdout || "").trim())) {
      return r.stdout.trim();
    }
  } catch (_) {
    // Non-git source (e.g. extracted npm tarball or release archive)
  }
  return null;
}

function packOfflineRelease({
  sourceRoot = PKG_ROOT,
  outDir,
  version = null,
  releaseType = "monthly_preview",
  quarter = "2026-Q4",
  eolEstimate = null,
  archive = true,
}) {
  const pkg = readJson(path.join(sourceRoot, "package.json"), PKG);
  const ver = version || pkg.version;
  const resolvedOut = path.resolve(outDir);
  const bundleDir = path.join(resolvedOut, `ubbot-release-${ver}-offline`);
  const payloadDir = path.join(bundleDir, "payload");

  rmrf(bundleDir);
  ensureDir(payloadDir);

  const items = collectPayloadFiles(sourceRoot);
  const fileHashes = {};
  for (const item of items) {
    const dest = safeResolveUnder(payloadDir, item.rel);
    ensureDir(path.dirname(dest));
    fs.copyFileSync(item.full, dest);
    fileHashes[item.rel] = sha256File(dest);
  }

  // Override package.json version in packed payload if explicit version requested
  if (version && version !== pkg.version) {
    const destPkgPath = path.join(payloadDir, "package.json");
    const patchedPkg = { ...pkg, version };
    writeJsonAtomic(destPkgPath, patchedPkg);
    fileHashes["package.json"] = sha256File(destPkgPath);
  }

  const catalogLock = readJson(path.join(payloadDir, "catalog", "lock.json"), {});
  const manifest = {
    schema_version: 1,
    product: "UBBot",
    package_name: pkg.name,
    version: ver,
    git_tag: `v${ver}`,
    git_commit: detectGitCommit(sourceRoot),
    release_type: releaseType,
    quarter,
    eol_estimate: eolEstimate,
    offline_capable: true,
    magpie_required: false,
    license: "MulanPSL-2.0",
    file_count: Object.keys(fileHashes).length,
    catalog_summary: {
      entrypoints: (catalogLock.entrypoints || []).map((e) => ({
        id: e.id,
        workflow_code: e.workflow_code,
        maturity: e.maturity,
      })),
    },
    files: fileHashes,
    generated_at: new Date().toISOString(),
  };

  const manifestPath = path.join(bundleDir, "release-manifest.json");
  writeJsonAtomic(manifestPath, manifest);

  let archivePath = null;
  let archiveSha256 = null;
  if (archive) {
    archivePath = path.join(resolvedOut, `ubbot-release-${ver}-offline.tar.gz`);
    rmrf(archivePath);
    const tarRes = spawnSync(
      "tar",
      ["-czf", archivePath, "-C", resolvedOut, path.basename(bundleDir)],
      { encoding: "utf8" }
    );
    if (tarRes.status !== 0) {
      throw new CliError(`Failed to pack tar.gz archive: ${tarRes.stderr || tarRes.error}`, EXIT_FAIL);
    }
    archiveSha256 = sha256File(archivePath);
    // Also place top-level release-manifest.json alongside archive
    writeJsonAtomic(path.join(resolvedOut, `release-manifest-${ver}.json`), {
      ...manifest,
      archive_file: path.basename(archivePath),
      archive_sha256: archiveSha256,
    });
  }

  return {
    version: ver,
    bundle_dir: bundleDir,
    manifest_path: manifestPath,
    archive_path: archivePath,
    archive_sha256: archiveSha256,
    file_count: manifest.file_count,
  };
}

function loadAndVerifyReleaseBundle(bundlePath, tempExtractParent) {
  const resolved = path.resolve(bundlePath);
  if (!fs.existsSync(resolved)) {
    throw new CliError(`Release bundle not found: ${resolved}`, EXIT_FAIL);
  }

  let bundleDir = resolved;
  let cleanupDir = null;
  if (fs.statSync(resolved).isFile()) {
    // Extract tar.gz archive into tempExtractParent
    cleanupDir = path.join(tempExtractParent, `extract-${Date.now()}-${process.pid}`);
    ensureDir(cleanupDir);
    const tarRes = spawnSync("tar", ["-xzf", resolved, "-C", cleanupDir], { encoding: "utf8" });
    if (tarRes.status !== 0) {
      rmrf(cleanupDir);
      throw new CliError(`Failed to extract release archive: ${tarRes.stderr || tarRes.error}`, EXIT_FAIL);
    }
    const entries = fs.readdirSync(cleanupDir);
    if (entries.length === 1 && fs.statSync(path.join(cleanupDir, entries[0])).isDirectory()) {
      bundleDir = path.join(cleanupDir, entries[0]);
    } else {
      bundleDir = cleanupDir;
    }
  }

  const manifestPath = path.join(bundleDir, "release-manifest.json");
  const payloadDir = path.join(bundleDir, "payload");
  if (!fs.existsSync(manifestPath) || !fs.existsSync(payloadDir)) {
    if (cleanupDir) rmrf(cleanupDir);
    throw new CliError(`Invalid release bundle (missing release-manifest.json or payload/): ${bundleDir}`, EXIT_FAIL);
  }

  const manifest = readJson(manifestPath);
  const files = manifest.files || {};
  const mismatches = [];

  for (const [rel, expectedHash] of Object.entries(files)) {
    let target;
    try {
      target = safeResolveUnder(payloadDir, rel);
    } catch (err) {
      mismatches.push(`${rel}: ${err.message}`);
      continue;
    }
    if (!fs.existsSync(target)) {
      mismatches.push(`${rel}: missing file`);
      continue;
    }
    const actualHash = sha256File(target);
    if (actualHash !== expectedHash) {
      mismatches.push(`${rel}: sha256 mismatch (expected ${expectedHash.slice(0, 12)}, got ${actualHash.slice(0, 12)})`);
    }
  }

  if (mismatches.length > 0) {
    if (cleanupDir) rmrf(cleanupDir);
    throw new CliError(
      `Release bundle integrity check failed (${mismatches.length} mismatch(es)): ${mismatches.slice(0, 5).join("; ")}`,
      EXIT_FAIL,
      { mismatches }
    );
  }

  return { manifest, payloadDir, cleanupDir };
}

module.exports = {
  collectPayloadFiles,
  detectGitCommit,
  packOfflineRelease,
  loadAndVerifyReleaseBundle,
};
