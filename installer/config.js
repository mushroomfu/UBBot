// SPDX-License-Identifier: MulanPSL-2.0
"use strict";

const fs = require("fs");
const path = require("path");
const { CliError, EXIT_BLOCKED, readJson, writeJsonAtomic, sha256File, safeResolveUnder } = require("./util");

/**
 * Global vs Project configuration resolver (§7.1).
 *
 * Precedence rules:
 * 1. Global install stores active_version, default_enabled_workflows (Official by default),
 *    explicit global enables/disables, and read-only versioned payloads under `<home>/.ubbot/versions/<ver>/`.
 * 2. Project config `<project>/.ubbot/project.json` overrides global settings item-by-item:
 *    - `pinned_version` overrides global active version; if missing locally -> BLOCKED (exit 3), never silently switches!
 *    - `disable_workflows` overrides global enable; `enable_workflows` activates Community workflows only for this project.
 *    - `module_params` & `repositories` are merged per-project without polluting other projects.
 * 3. Runtime artifacts stay in `<project>/.ubbot-workspace/changes/<change_id>/`, never in `<home>/.ubbot/`.
 */

function getGlobalPaths(homeDir) {
  const root = path.join(homeDir, ".ubbot");
  return {
    root,
    versionsDir: path.join(root, "versions"),
    configFile: path.join(root, "config.json"),
    historyFile: path.join(root, "state", "install-history.json"),
    registryCache: path.join(root, "state", "release-index.json"),
  };
}

function getProjectConfigPath(projectDir) {
  return path.join(path.resolve(projectDir), ".ubbot", "project.json");
}

function currentProject(cwd) {
  const start = path.resolve(cwd);
  for (let dir = start; ; dir = path.dirname(dir)) {
    if (fs.existsSync(getProjectConfigPath(dir))) return dir;
    if (dir === path.dirname(dir)) return start;
  }
}

function loadGlobalConfig(homeDir) {
  const gp = getGlobalPaths(homeDir);
  return readJson(gp.configFile, {
    schema_version: 1,
    active_version: null,
    channel: null,
    installed_versions: {},
    enabled_workflows: [],
    disabled_workflows: [],
    module_params: {},
    magpie_required: false,
  });
}

function saveGlobalConfig(homeDir, cfg) {
  const gp = getGlobalPaths(homeDir);
  writeJsonAtomic(gp.configFile, cfg);
}

function loadProjectConfig(projectDir) {
  if (!projectDir) return null;
  const p = getProjectConfigPath(projectDir);
  return readJson(p, null);
}

function saveProjectConfig(projectDir, cfg) {
  const p = getProjectConfigPath(projectDir);
  writeJsonAtomic(p, cfg);
}

function computeDefaultEnabledWorkflows(catalogLock) {
  const official = [];
  for (const wf of (catalogLock.entrypoints || [])) {
    if (wf.maturity === "official") {
      official.push(wf.id);
    }
  }
  return official;
}

function versionDirectory(homeDir, version) {
  if (typeof version !== "string" || !version || path.basename(version) !== version || [".", ".."].includes(version)) {
    throw new CliError(`Invalid version: ${version}`, EXIT_BLOCKED);
  }
  return safeResolveUnder(getGlobalPaths(homeDir).versionsDir, version);
}

// A leftover directory alone does not constitute an installed version.
function readVersion(root, version) {
  try {
    const manifest = readJson(path.join(root, ".ubbot-version-manifest.json"));
    if (manifest?.version !== version) return null;
    const required = [
      "catalog/lock.json", "package.json", "bin/ubbot.js", "installer/cli.js", "installer/util.js",
      "installer/platforms.js", "installer/config.js", "installer/bundle.js", "installer/lifecycle.js",
    ];
    for (const rel of required) {
      const file = path.join(root, rel);
      if (!fs.statSync(file, { throwIfNoEntry: false })?.isFile() || sha256File(file) !== manifest.files?.[rel]) return null;
    }
    // Older stores can have valid file hashes under a relabelled directory.
    if (readJson(path.join(root, "package.json"))?.version !== version) return null;
    const lock = readJson(path.join(root, "catalog", "lock.json"));
    if (!Array.isArray(lock?.entrypoints) || lock.entrypoints.some(w => w.workflow_code === "W03")) return null;
    return { lock, manifest };
  } catch (error) {
    if (error instanceof SyntaxError || ["ENOENT", "ENOTDIR", "EISDIR"].includes(error.code)) return null;
    throw error;
  }
}

// Use the same precedence and catalog for staged changes, diagnostics and
// invocation. Only a matching staged version may supply the selected catalog.
function resolveSelection(homeDir, projectDir, {
  globalCfg = loadGlobalConfig(homeDir), projectCfg: projCfg = loadProjectConfig(projectDir), staged = null,
} = {}) {
  const gp = getGlobalPaths(homeDir);
  const effectiveVersion = projCfg?.pinned_version || globalCfg.active_version;
  const versionSource = projCfg?.pinned_version ? "project_pin" : "global";
  const root = effectiveVersion ? versionDirectory(homeDir, effectiveVersion) : null;
  const readRoot = staged && staged.version === effectiveVersion ? staged.stagingDir : root;
  const installed = readRoot && readVersion(readRoot, effectiveVersion);
  const versionMissing = Boolean(effectiveVersion && !installed);
  const catalogLock = installed?.lock;

  const allWorkflows = (catalogLock?.entrypoints || []).map((w) => w.id);
  const defaultOfficial = catalogLock ? computeDefaultEnabledWorkflows(catalogLock) : [];

  const effectiveSet = new Set(defaultOfficial);
  const sources = {};
  for (const wid of allWorkflows) {
    sources[wid] = effectiveSet.has(wid) ? "default_official" : "optional_community_disabled";
  }

  // Apply global explicit enables/disables
  for (const wid of (globalCfg.enabled_workflows || [])) {
    if (allWorkflows.includes(wid)) {
      effectiveSet.add(wid);
      sources[wid] = "global_enabled";
    }
  }
  for (const wid of (globalCfg.disabled_workflows || [])) {
    if (allWorkflows.includes(wid)) {
      effectiveSet.delete(wid);
      sources[wid] = "global_disabled";
    }
  }

  // Apply project explicit enables/disables (project wins over global!)
  if (projCfg) {
    for (const wid of (projCfg.enable_workflows || [])) {
      if (allWorkflows.includes(wid)) {
        effectiveSet.add(wid);
        sources[wid] = "project_enabled";
      }
    }
    for (const wid of (projCfg.disable_workflows || [])) {
      if (allWorkflows.includes(wid)) {
        effectiveSet.delete(wid);
        sources[wid] = "project_disabled";
      }
    }
  }

  const mergedModuleParams = {
    ...(globalCfg.module_params || {}),
    ...(projCfg?.module_params || {}),
  };

  const effective = {
    home: homeDir,
    project: projectDir ? path.resolve(projectDir) : null,
    effective_version: effectiveVersion,
    version_source: versionSource,
    version_missing: versionMissing,
    missing_version_remediation: versionMissing
      ? `${projCfg?.pinned_version ? "Pinned" : "Active"} version ${effectiveVersion} is missing or incomplete under ${gp.versionsDir}. Install or import offline release bundle for ${effectiveVersion} without changing project pin.`
      : null,
    channel: installed?.manifest.channel ?? globalCfg.channel,
    official_default_workflows: defaultOfficial,
    enabled_workflows: Array.from(effectiveSet).sort(),
    workflow_sources: sources,
    module_params: mergedModuleParams,
    repositories: projCfg?.repositories || {},
    runtime_workspace: projectDir ? path.join(path.resolve(projectDir), ".ubbot-workspace") : null,
    has_project_override: Boolean(projCfg),
    magpie_required: false,
  };
  return { effective, root, readRoot, lock: catalogLock, manifest: installed?.manifest };
}

function resolveEffectiveConfig(homeDir, projectDir) {
  return resolveSelection(homeDir, projectDir).effective;
}

function assertPinnedVersionAvailable(effective) {
  if (effective.version_missing) {
    throw new CliError(effective.missing_version_remediation, EXIT_BLOCKED, {
      pinned_version: effective.effective_version,
      version_source: effective.version_source,
    });
  }
}

module.exports = {
  getGlobalPaths,
  getProjectConfigPath,
  currentProject,
  versionDirectory,
  readVersion,
  resolveSelection,
  loadGlobalConfig,
  saveGlobalConfig,
  loadProjectConfig,
  saveProjectConfig,
  computeDefaultEnabledWorkflows,
  resolveEffectiveConfig,
  assertPinnedVersionAvailable,
};
