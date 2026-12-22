// SPDX-License-Identifier: MulanPSL-2.0
"use strict";

const crypto = require("crypto");
const fs = require("fs");
const path = require("path");

const EXIT_OK = 0;
const EXIT_FAIL = 1;
const EXIT_USAGE = 2;
const EXIT_BLOCKED = 3;

const PKG_ROOT = path.resolve(__dirname, "..");
const PKG = JSON.parse(fs.readFileSync(path.join(PKG_ROOT, "package.json"), "utf8"));

class CliError extends Error {
  constructor(message, exitCode = EXIT_FAIL, details = null) {
    super(message);
    this.exitCode = exitCode;
    this.details = details;
  }
}

function sha256Buffer(buf) {
  return crypto.createHash("sha256").update(buf).digest("hex");
}

function sha256File(filePath) {
  return sha256Buffer(fs.readFileSync(filePath));
}

function ensureDir(dir) {
  fs.mkdirSync(dir, { recursive: true });
}

function rmrf(target) {
  if (fs.existsSync(target)) {
    fs.rmSync(target, { recursive: true, force: true });
  }
}

function readJson(filePath, fallback = null) {
  if (!fs.existsSync(filePath)) return fallback;
  return JSON.parse(fs.readFileSync(filePath, "utf8"));
}

function writeJsonAtomic(filePath, obj) {
  ensureDir(path.dirname(filePath));
  const tmp = `${filePath}.tmp-${process.pid}-${Date.now()}`;
  fs.writeFileSync(tmp, JSON.stringify(obj, null, 2) + "\n", "utf8");
  fs.renameSync(tmp, filePath);
}

// Prepare siblings on each destination filesystem, then publish in order. Keep
// the original files (including a replaced version tree) until the last rename.
function withInstallTransaction(prepare) {
  const changes = [];
  const createdDirs = new Set();
  const suffix = ".ubbot-" + crypto.randomUUID();

  function mkdir(dir) {
    const first = fs.mkdirSync(dir, { recursive: true });
    if (!first) return;
    for (let p = dir; ; p = path.dirname(p)) {
      createdDirs.add(p);
      if (p === first || p === path.dirname(p)) break;
    }
  }

  function stage(dest, directory = false, remove = false) {
    mkdir(path.dirname(dest));
    const existing = fs.statSync(dest, { throwIfNoEntry: false });
    if (existing && !(directory ? existing.isDirectory() : existing.isFile())) {
      throw new CliError(`Unexpected file type at ${dest}`);
    }
    const tmp = remove ? null : dest + suffix;
    changes.push({ dest, tmp, backup: existing ? dest + suffix + ".old" : null });
    if (directory) fs.mkdirSync(tmp);
    return tmp;
  }

  function write(dest, bytes) {
    fs.writeFileSync(stage(dest), bytes, { flag: "wx" });
  }

  try {
    const result = prepare({
      mkdir,
      directory: dest => stage(dest, true),
      write,
      json: (dest, obj) => write(dest, JSON.stringify(obj, null, 2) + "\n"),
      remove: dest => stage(dest, false, true),
    });
    for (const change of changes) {
      if (change.backup) {
        fs.renameSync(change.dest, change.backup);
        change.saved = true;
      }
      if (change.tmp) {
        fs.renameSync(change.tmp, change.dest);
        change.published = true;
      }
    }
    return result;
  } catch (error) {
    const failures = [];
    for (const change of changes.reverse()) {
      try {
        if (change.published) fs.renameSync(change.dest, change.tmp);
        if (change.saved) fs.renameSync(change.backup, change.dest);
        change.saved = false;
      } catch (restoreError) {
        change.keepBackup = true;
        failures.push(restoreError.message);
      }
    }
    if (failures.length) throw new CliError(error.message + " (restore failed)", EXIT_FAIL, { failures });
    throw error;
  } finally {
    // Cleanup cannot undo a committed switch. Never discard a failed restore.
    for (const change of changes) {
      for (const file of [change.tmp, change.keepBackup ? null : change.backup]) {
        if (!file) continue;
        try { rmrf(file); } catch (error) { console.error(error.message); }
      }
    }
    for (const dir of [...createdDirs].sort((a, b) => b.length - a.length)) {
      try { fs.rmdirSync(dir); } catch (error) {
        if (!["ENOENT", "ENOTEMPTY", "EEXIST"].includes(error.code)) console.error(error.message);
      }
    }
  }
}

function toPosixRel(root, fullPath) {
  return path.relative(root, fullPath).split(path.sep).join("/");
}

function walkFiles(rootDir, excludeFn = null) {
  const out = [];
  if (!fs.existsSync(rootDir)) return out;
  function visit(dir) {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      const rel = toPosixRel(rootDir, full);
      if (excludeFn && excludeFn(rel, entry)) continue;
      if (entry.isDirectory()) visit(full);
      else if (entry.isFile()) out.push(full);
    }
  }
  visit(rootDir);
  out.sort();
  return out;
}

function copyDirRecursive(srcDir, dstDir, excludeFn = null) {
  ensureDir(dstDir);
  for (const full of walkFiles(srcDir, excludeFn)) {
    const rel = toPosixRel(srcDir, full);
    const dest = path.join(dstDir, ...rel.split("/"));
    ensureDir(path.dirname(dest));
    fs.copyFileSync(full, dest);
  }
}

function safeResolveUnder(root, rel) {
  if (!rel || typeof rel !== "string" || rel.startsWith("/") || rel.includes("\\")) {
    throw new CliError(`Invalid relative path: ${rel}`, EXIT_FAIL);
  }
  const resolved = path.resolve(root, rel);
  const normRoot = path.resolve(root);
  if (resolved !== normRoot && !resolved.startsWith(normRoot + path.sep)) {
    throw new CliError(`Path escapes root: ${rel}`, EXIT_FAIL);
  }
  return resolved;
}

function resolveHome(opts) {
  if (opts && opts.home) return path.resolve(opts.home);
  const envHome = process.platform === "win32" ? process.env.USERPROFILE : process.env.HOME;
  if (!envHome) throw new CliError("Cannot determine user home directory", EXIT_FAIL);
  return path.resolve(envHome);
}

module.exports = {
  EXIT_OK,
  EXIT_FAIL,
  EXIT_USAGE,
  EXIT_BLOCKED,
  PKG_ROOT,
  PKG,
  CliError,
  sha256Buffer,
  sha256File,
  ensureDir,
  rmrf,
  readJson,
  writeJsonAtomic,
  withInstallTransaction,
  toPosixRel,
  walkFiles,
  copyDirRecursive,
  safeResolveUnder,
  resolveHome,
};
