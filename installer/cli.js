// SPDX-License-Identifier: MulanPSL-2.0
"use strict";

const fs = require("fs");
const path = require("path");
const { spawnSync } = require("child_process");
const {
  EXIT_OK,
  EXIT_FAIL,
  EXIT_USAGE,
  EXIT_BLOCKED,
  PKG_ROOT,
  PKG,
  CliError,
  ensureDir,
  rmrf,
  readJson,
  writeJsonAtomic,
  sha256File,
  resolveHome,
  safeResolveUnder,
  withInstallTransaction,
} = require("./util");
const { resolveClients, projectClient, uninstallClient, inspectProjection, resolveEntry } = require("./platforms");
const {
  getGlobalPaths,
  getProjectConfigPath,
  loadGlobalConfig,
  loadProjectConfig,
  currentProject,
  versionDirectory,
  resolveSelection,
  resolveEffectiveConfig,
  assertPinnedVersionAvailable,
} = require("./config");
const {
  collectPayloadFiles,
  detectGitCommit,
  packOfflineRelease,
  loadAndVerifyReleaseBundle,
} = require("./bundle");
const { adviseUpgrade, evaluateMaintenanceWindow } = require("./lifecycle");

const ALIAS_MAP = {
  ub_dev_entry: { id: "ub-workflow", kind: "workflow", assessment: "W01" },
  "ub-entry": { id: "ub-workflow", kind: "workflow", assessment: "W01" },
  "ub-workflow": { id: "ub-workflow", kind: "workflow", assessment: "W01" },
  W01: { id: "ub-workflow", kind: "workflow", assessment: "W01" },
  review: { id: "code-review", kind: "workflow", assessment: "W02" },
  "code-review": { id: "code-review", kind: "workflow", assessment: "W02" },
  W02: { id: "code-review", kind: "workflow", assessment: "W02" },
  W03: { id: "code-review", kind: "capability", action: "recheck", assessment: "W03", standalone_entrypoint: false },
  "second-review": { id: "code-review", kind: "capability", action: "recheck", assessment: "W03", standalone_entrypoint: false },
  kdebug: { id: "kdebug", kind: "workflow", assessment: "W04" },
  troubleshooting: { id: "kdebug", kind: "workflow", assessment: "W04" },
  W04: { id: "kdebug", kind: "workflow", assessment: "W04" },
  "community-delivery": { id: "community-delivery", kind: "workflow", assessment: "W05" },
  delivery: { id: "community-delivery", kind: "workflow", assessment: "W05" },
  "patch-delivery": { id: "community-delivery", kind: "workflow", assessment: "W05" },
  W05: { id: "community-delivery", kind: "workflow", assessment: "W05" },
  "ub-patch": { id: "ub-patch", kind: "skill" },
  "ub-patch-generate": { id: "ub-patch", kind: "skill", aliased_from: "ub-patch-generate" },
  "ub-patch-validate": { id: "ub-patch", kind: "skill", aliased_from: "ub-patch-validate" },
  "ub-compile": { id: "ub-compile", kind: "skill" },
  "kernel-verify": { id: "ub-compile", kind: "skill", aliased_from: "kernel-verify" },
  "ub-deploy": { id: "ub-deploy", kind: "skill" },
  "kernel-deploy-and-reset": { id: "ub-deploy", kind: "skill", aliased_from: "kernel-deploy-and-reset" },
  "init-after-iso-install": { id: "init-after-iso-install", kind: "skill" },
  init_after_ISO_install: { id: "init-after-iso-install", kind: "skill", aliased_from: "init_after_ISO_install" },
  "openeuler-iso-install": { id: "openeuler-iso-install", kind: "skill" },
  "ub-commit-log-convert": { id: "ub-commit-log-convert", kind: "skill" },
  "openeuler-auto-push": { id: "openeuler-auto-push", kind: "skill" },
  "ub-backport": { id: "ub-backport", kind: "skill" },
  "track-ub-community-commits": { id: "track-ub-community-commits", kind: "skill" },
};

function parseArgs(argv) {
  const opts = {
    command: null,
    positional: [],
    home: null,
    project: null,
    platform: null,
    channel: "git",
    fromRelease: null,
    sourceDir: null,
    outDir: null,
    version: null,
    releaseType: "monthly_preview",
    quarter: "2026-Q4",
    registryFile: null,
    offline: false,
    json: false,
    all: false,
    strict: false,
    purge: false,
    noArchive: false,
    simulateOfflineFail: false,
    help: false,
  };
  const validCommands = new Set([
    "install",
    "uninstall",
    "doctor",
    "catalog",
    "enable",
    "disable",
    "check-update",
    "upgrade",
    "rollback",
    "resolve-id",
    "resolve-entry",
    "verify-facts",
    "status",
    "pack-release",
  ]);
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (!opts.command && validCommands.has(a)) {
      opts.command = a;
    } else if (a === "--home") opts.home = requireVal(argv, ++i, "--home");
    else if (a === "--project") opts.project = requireVal(argv, ++i, "--project");
    else if (a === "--platform") opts.platform = requireVal(argv, ++i, "--platform");
    else if (a === "--channel") opts.channel = requireVal(argv, ++i, "--channel");
    else if (a === "--from-release") opts.fromRelease = requireVal(argv, ++i, "--from-release");
    else if (a === "--source") opts.sourceDir = requireVal(argv, ++i, "--source");
    else if (a === "--out") opts.outDir = requireVal(argv, ++i, "--out");
    else if (a === "--version") opts.version = requireVal(argv, ++i, "--version");
    else if (a === "--release-type") opts.releaseType = requireVal(argv, ++i, "--release-type");
    else if (a === "--quarter") opts.quarter = requireVal(argv, ++i, "--quarter");
    else if (a === "--registry-file") opts.registryFile = requireVal(argv, ++i, "--registry-file");
    else if (a === "--offline") opts.offline = true;
    else if (a === "--json") opts.json = true;
    else if (a === "--all") opts.all = true;
    else if (a === "--strict") opts.strict = true;
    else if (a === "--purge") opts.purge = true;
    else if (a === "--no-archive") opts.noArchive = true;
    else if (a === "--simulate-network-timeout") opts.simulateOfflineFail = true;
    else if (a === "-h" || a === "--help") opts.help = true;
    else if (a.startsWith("-")) throw new CliError(`Unknown option: ${a}`, EXIT_USAGE);
    else opts.positional.push(a);
  }
  return opts;
}

function requireVal(argv, idx, flag) {
  const val = argv[idx];
  if (!val || val.startsWith("--")) {
    throw new CliError(`Option ${flag} requires a value`, EXIT_USAGE);
  }
  return val;
}

function emit(opts, obj, humanLines) {
  if (opts.json) {
    // The bin wrapper exits immediately. Flush multi-client JSON to pipes
    // before returning, even when the report exceeds a pipe buffer.
    fs.writeFileSync(1, JSON.stringify(obj, null, 2) + "\n");
  } else {
    for (const line of humanLines) console.log(line);
  }
}

function stageVersionPayload(home, opts, tx) {
  const gp = getGlobalPaths(home);

  let payloadDir;
  let channel = opts.channel;
  let gitCommit = null;
  let manifestMeta = null;
  let cleanupDir = null;

  if (opts.fromRelease) {
    channel = "release_offline";
    const tmpParent = path.join(gp.root, "state", "tmp");
    tx.mkdir(tmpParent);
    const verified = loadAndVerifyReleaseBundle(opts.fromRelease, tmpParent);
    payloadDir = verified.payloadDir;
    manifestMeta = verified.manifest;
    gitCommit = manifestMeta.git_commit || null;
    cleanupDir = verified.cleanupDir;
  } else {
    payloadDir = opts.sourceDir ? path.resolve(opts.sourceDir) : PKG_ROOT;
    gitCommit = detectGitCommit(payloadDir);
  }

  try {
    // All channels install the version declared by the payload itself.
    const version = readJson(path.join(payloadDir, "package.json"))?.version;
    if (typeof version !== "string" || !version.trim()) {
      throw new CliError("Invalid payload: missing package.json version", EXIT_FAIL);
    }
    if (manifestMeta && manifestMeta.version !== version) {
      throw new CliError(`Release manifest version ${manifestMeta.version} differs from package.json ${version}`, EXIT_FAIL);
    }
    if (opts.version && opts.version !== version) {
      throw new CliError(`Expected version ${opts.version}, received ${version}. Supply a matching package.`, EXIT_BLOCKED);
    }
    const lockPath = path.join(payloadDir, "catalog", "lock.json");
    const catalogLock = readJson(lockPath, null);
    if (!catalogLock || !Array.isArray(catalogLock.entrypoints)) {
      throw new CliError(`Invalid payload: missing catalog/lock.json in ${payloadDir}`, EXIT_FAIL);
    }
    if (catalogLock.entrypoints.some((e) => e.workflow_code === "W03")) {
      throw new CliError("Invalid catalog: W03 must never be a standalone entrypoint", EXIT_FAIL);
    }

    const targetVersionDir = versionDirectory(home, version);
    // A project may import an absent version, never replace shared bytes.
    const reuse = opts.project && fs.existsSync(targetVersionDir);
    const stagingDir = reuse ? targetVersionDir : tx.directory(targetVersionDir);
    const files = collectPayloadFiles(payloadDir);
    const installedHashes = {};
    for (const f of files) {
      const dest = safeResolveUnder(stagingDir, f.rel);
      if (reuse) {
        if (!fs.existsSync(dest) || sha256File(dest) !== sha256File(f.full)) {
          throw new CliError(`Project install cannot replace shared version ${version}: ${f.rel}`, EXIT_BLOCKED);
        }
      } else {
        ensureDir(path.dirname(dest));
        fs.copyFileSync(f.full, dest);
      }
      installedHashes[f.rel] = sha256File(dest);
    }
    const installed = {
      version,
      channel,
      git_commit: gitCommit,
      file_count: Object.keys(installedHashes).length,
      installed_at: new Date().toISOString(),
    };
    if (!reuse) writeJsonAtomic(path.join(stagingDir, ".ubbot-version-manifest.json"), {
      ...installed, files: installedHashes,
    });
    return { ...installed, stagingDir };
  } finally {
    if (cleanupDir) rmrf(cleanupDir);
  }
}

function validateSelection(selection) {
  const { effective } = selection;
  assertPinnedVersionAvailable(effective);
  if (!effective.effective_version) throw new CliError("Install UBBot first", EXIT_BLOCKED);
  for (const id of effective.enabled_workflows) resolveEntry(selection, id);
}

function projectSelection(tx, clients, selection, { activating = false, switching = activating, registered = [] } = {}) {
  validateSelection(selection);
  const targets = new Set(clients);
  if (switching) {
    // A shared version switch must refresh existing projections in its own
    // scope. A project can also inherit global entries, which stay read-only.
    const { home, project, effective_version: version } = selection.effective;
    const usable = new Map([[version, true]]);
    function inspect(client, scope) {
      const retained = inspectProjection(client, home, scope, usable);
      if (activating && retained.errors.length && (retained.present || registered.includes(client.id))) {
        throw new CliError(`Cannot activate ${version} for ${client.id}: ${retained.errors.join("; ")}`);
      }
      return retained;
    }
    for (const client of resolveClients()) {
      const inherited = project ? inspect(client, null) : null;
      if (targets.has(client)) continue;
      const current = inspect(client, project);
      if (current.present || (!project && registered.includes(client.id))) {
        targets.add(client);
      } else if (project && (inherited.present || registered.includes(client.id)) &&
                 selection.effective.enabled_workflows.some(id => !inherited.workflows.includes(id))) {
        // Only create a local entry if the new pin needs a workflow that
        // the inherited dispatcher does not offer.
        targets.add(client);
      }
    }
  }
  return [...targets].map(client => projectClient(client, selection, tx, { activating }));
}

function rememberClients(globalCfg, clients) {
  globalCfg.installed_clients = [...new Set([
    ...(globalCfg.installed_clients || []), ...clients.map(c => c.id),
  ])].sort();
}

function cmdInstallOrUpgrade(opts, isUpgrade = false) {
  const home = resolveHome(opts);
  const gp = getGlobalPaths(home);
  const clients = resolveClients(opts.platform);
  const globalCfg = loadGlobalConfig(home);
  const projectCfg = loadProjectConfig(opts.project) || { schema_version: 1 };
  const previous = projectCfg.pinned_version || globalCfg.active_version;
  const action = isUpgrade ? "upgrade" : "install";
  const result = withInstallTransaction(tx => {
    // Plain project refresh follows the selected installation, even when
    // invoked from a newer checkout. Explicit imports verify their source.
    const requested = opts.version || (!isUpgrade && previous);
    const refresh = opts.project && requested && !opts.fromRelease && !opts.sourceDir &&
      fs.existsSync(versionDirectory(home, requested));
    const staged = refresh ? null : stageVersionPayload(home, opts, tx);
    const version = staged?.version || requested;
    let savePin = false;
    if (opts.project) {
      if (projectCfg.pinned_version && projectCfg.pinned_version !== version) {
        throw new CliError(`Project pins ${projectCfg.pinned_version}. Supply that version or change the project pin.`, EXIT_BLOCKED);
      }
      if (!projectCfg.pinned_version && (opts.version || version !== globalCfg.active_version)) {
        projectCfg.pinned_version = version;
        savePin = true;
      }
    } else {
      const { stagingDir, ...record } = staged;
      globalCfg.active_version = version;
      globalCfg.channel = record.channel;
      globalCfg.installed_versions = { ...globalCfg.installed_versions, [version]: record };
      globalCfg.magpie_required = false;
      rememberClients(globalCfg, clients);
    }

    const selection = resolveSelection(home, opts.project, { globalCfg, projectCfg: opts.project ? projectCfg : null, staged });
    // A refresh or a recovery rollback may preserve an edited stub. A new
    // activation must not publish an index pointing at an unusable entry.
    // A configured pin may still be awaiting its first local import.
    const activating = isUpgrade || previous !== version || savePin || !fs.existsSync(selection.root);
    const projections = projectSelection(tx, clients, selection, { activating, registered: globalCfg.installed_clients });
    if (opts.project) {
      if (savePin) tx.json(getProjectConfigPath(opts.project), projectCfg);
    } else {
      if (previous && previous !== version) {
        const history = readJson(gp.historyFile, { entries: [] });
        history.entries.push({
          from_version: previous, to_version: version, action,
          channel: staged.channel, timestamp: new Date().toISOString(),
        });
        tx.json(gp.historyFile, history);
      }
      tx.json(gp.configFile, globalCfg);
    }
    const { effective, manifest } = selection;
    return {
      status: "ok",
      action,
      scope: opts.project ? "project" : "global",
      previous_version: previous,
      active_version: effective.effective_version,
      channel: effective.channel,
      git_commit: manifest.git_commit,
      offline: opts.offline || effective.channel === "release_offline",
      magpie_required: false,
      official_default_workflows: effective.official_default_workflows,
      enabled_workflows: effective.enabled_workflows,
      clients: projections,
    };
  });
  emit(opts, result, [
    `UBBot ${action} (${result.scope}): v${result.active_version} (channel=${result.channel})`,
    `Enabled workflows: ${result.enabled_workflows.join(", ") || "(none)"}`,
    `Projected clients: ${result.clients.map(p => p.client).join(", ")}`,
  ]);
  return EXIT_OK;
}

function cmdRollback(opts) {
  if (opts.project) {
    throw new CliError("Rollback uses global install history. To select a project version set pinned_version in .ubbot/project.json.", EXIT_BLOCKED);
  }
  const home = resolveHome(opts);
  const gp = getGlobalPaths(home);
  const clients = resolveClients(opts.platform);
  const globalCfg = loadGlobalConfig(home);
  const history = readJson(gp.historyFile, { entries: [] });
  const target = opts.version || history.entries.at(-1)?.from_version;
  if (!target) throw new CliError("No previous version recorded for rollback", EXIT_BLOCKED);

  const previous = globalCfg.active_version;
  globalCfg.active_version = target;
  const selection = resolveSelection(home, null, { globalCfg });
  globalCfg.channel = selection.effective.channel;
  rememberClients(globalCfg, clients);
  const projections = withInstallTransaction(tx => {
    const projected = projectSelection(tx, clients, selection, { switching: true, registered: globalCfg.installed_clients });
    if (!opts.version) {
      history.entries.pop();
      tx.json(gp.historyFile, history);
    }
    tx.json(gp.configFile, globalCfg);
    return projected;
  });
  emit(opts, {
    status: "ok", action: "rollback", from_version: previous, active_version: target,
    enabled_workflows: selection.effective.enabled_workflows, clients: projections,
  }, [`Rolled back UBBot from v${previous} to v${target}`]);
  return EXIT_OK;
}

function cmdToggleWorkflow(opts, enable) {
  const wfId = opts.positional[0];
  if (!wfId) throw new CliError(`Usage: ubbot ${enable ? "enable" : "disable"} <workflow-id>`, EXIT_USAGE);
  const resolved = ALIAS_MAP[wfId];
  if (!resolved || resolved.kind !== "workflow") {
    if (resolved && resolved.assessment === "W03") {
      throw new CliError("W03 is an on-demand recheck capability under code-review (W02) and cannot be enabled/disabled as a standalone top-level entrypoint", EXIT_USAGE);
    }
    throw new CliError(`Unknown top-level workflow ID: ${wfId}`, EXIT_USAGE);
  }
  const canonicalId = resolved.id;
  const home = resolveHome(opts);
  const gp = getGlobalPaths(home);

  const clients = resolveClients(opts.platform);
  const globalCfg = loadGlobalConfig(home);
  const projectCfg = opts.project ? loadProjectConfig(opts.project) || { schema_version: 1 } : null;
  const cfg = projectCfg || globalCfg;
  const en = projectCfg ? "enable_workflows" : "enabled_workflows";
  const dis = projectCfg ? "disable_workflows" : "disabled_workflows";
  for (const key of [en, dis]) {
    const values = new Set(cfg[key] || []);
    if (enable === (key === en)) values.add(canonicalId);
    else values.delete(canonicalId);
    cfg[key] = [...values].sort();
  }

  const selection = resolveSelection(home, opts.project, { globalCfg, projectCfg });
  const { effective } = selection;
  assertPinnedVersionAvailable(effective);
  if (effective.effective_version && !Object.hasOwn(effective.workflow_sources, canonicalId)) {
    throw new CliError(`Workflow unavailable in version ${effective.effective_version}: ${canonicalId}`, EXIT_BLOCKED);
  }
  const projections = withInstallTransaction(tx => {
    const projected = effective.effective_version ? projectSelection(tx, clients, selection) : [];
    if (projectCfg) tx.json(getProjectConfigPath(opts.project), projectCfg);
    else {
      if (projected.length) rememberClients(globalCfg, clients);
      tx.json(gp.configFile, globalCfg);
    }
    return projected;
  });

  const res = {
    status: "ok",
    scope: opts.project ? "project" : "global",
    workflow_id: canonicalId,
    enabled: enable,
    effective_enabled_workflows: effective.enabled_workflows,
    workflow_sources: effective.workflow_sources,
    projections_updated: projections.length,
    clients: projections,
  };
  emit(opts, res, [`${enable ? "Enabled" : "Disabled"} ${canonicalId} (${res.scope})`]);
  return EXIT_OK;
}

function cmdCatalog(opts) {
  const home = resolveHome(opts);
  const selection = resolveSelection(home, opts.project);
  const { effective } = selection;
  assertPinnedVersionAvailable(effective);
  const lock = selection.lock || readJson(path.join(PKG_ROOT, "catalog", "lock.json"), null);
  const entries = (lock?.entrypoints || []).map((wf) => ({
    id: wf.id,
    workflow_code: wf.workflow_code,
    maturity: wf.maturity,
    enabled: effective.enabled_workflows.includes(wf.id),
    source: effective.workflow_sources[wf.id] || "uninstalled",
    capabilities: wf.capabilities || {},
  }));
  const filtered = opts.all ? entries : entries.filter((e) => e.enabled || e.maturity === "official");
  const out = {
    status: "ok",
    effective_version: effective.effective_version || PKG.version,
    official_count: entries.filter((e) => e.maturity === "official").length,
    entrypoints: filtered,
    assessments: lock?.assessments || {},
  };
  emit(opts, out, [
    `UBBot Catalog (v${out.effective_version}, official=${out.official_count}):`,
    ...filtered.map((e) => `  - ${e.workflow_code} ${e.id} [${e.maturity}] enabled=${e.enabled} (${e.source})`),
  ]);
  return EXIT_OK;
}

function cmdDoctor(opts) {
  const home = resolveHome(opts);
  const globalCfg = loadGlobalConfig(home);
  const selection = resolveSelection(home, opts.project, { globalCfg });
  const { effective } = selection;
  const clients = resolveClients(opts.platform);

  const checks = [];
  let blocked = false;
  let failed = false;

  if (!effective.effective_version) {
    checks.push({ id: "global_install", status: "blocked", detail: "UBBot is not installed under --home" });
    blocked = true;
  } else if (effective.version_missing) {
    const id = effective.version_source === "project_pin" ? "pinned_version" : "active_version";
    checks.push({ id, status: "blocked", detail: effective.missing_version_remediation });
    blocked = true;
  } else {
    checks.push({ id: "active_version", status: "ok", detail: `${effective.effective_version} (${effective.version_source})` });
  }

  // Magpie must NOT be required
  checks.push({ id: "magpie_independence", status: "ok", detail: "Magpie is optional and not required by UBBot" });

  // Inventory unselected clients too, without failing a deliberate subset install.
  const routes = [];
  if (!blocked) {
    for (const id of effective.enabled_workflows) {
      try {
        routes.push(resolveEntry(selection, id));
      } catch (error) {
        checks.push({ id, status: "failed", detail: error.message });
        failed = true;
      }
    }
  }
  const clientStatus = [];
  const usableVersions = new Map([[effective.effective_version, Boolean(selection.lock)]]);
  for (const c of clients) {
    const global = inspectProjection(c, home, null, usableVersions);
    const local = opts.project ? inspectProjection(c, home, opts.project, usableVersions) : null;
    const present = global.present || Boolean(local?.present);
    const errors = [...global.errors, ...(local?.errors || [])];
    const expected = opts.platform || globalCfg.installed_clients?.includes(c.id) || present || errors.length;
    if (expected && !blocked) {
      if (!present) errors.push("Missing client projection");
      if (global.present && global.version !== globalCfg.active_version) errors.push("Stale global projection");
      for (const id of effective.enabled_workflows) {
        if (!local?.workflows.includes(id) && !global.workflows.includes(id)) errors.push(`No entrypoint for ${id}`);
      }
      if (errors.length) {
        failed = true;
        checks.push({ id: c.id, status: "failed", detail: errors.join("; ") });
      }
    }
    const onPath = spawnSync(process.platform === "win32" ? "where" : "which", [c.cli], { encoding: "utf8" }).status === 0;
    clientStatus.push({
      id: c.id,
      label: c.label,
      tier: c.tier,
      cli_on_path: onPath,
      projected: present && !errors.length,
      projected_version: local?.version || global.version,
      global_projection: global,
      project_projection: local,
      errors,
      resolved_entrypoints: !present || errors.length ? [] : routes.map(route => ({
        id: route.workflow_id,
        scope: local?.workflows.includes(route.workflow_id) ? "project" : "global",
        version: route.effective_version, payload_root: route.payload_root, manifest_path: route.manifest_path,
      })),
    });
  }

  const out = {
    status: failed ? "failed" : (blocked ? "blocked" : "ok"),
    effective_config: effective,
    checks,
    clients: clientStatus,
  };
  emit(opts, out, [
    `UBBot Doctor (${out.status})`,
    ...checks.map((c) => `  [${c.status}] ${c.id}: ${c.detail}`),
    ...clientStatus.map((c) => `  [client:${c.id}/${c.tier}] projected=${c.projected} cli_on_path=${c.cli_on_path}`),
  ]);
  if (failed) return EXIT_FAIL;
  if (blocked) return EXIT_BLOCKED;
  return EXIT_OK;
}

function cmdStatus(opts) {
  const home = resolveHome(opts);
  const effective = resolveEffectiveConfig(home, opts.project);
  assertPinnedVersionAvailable(effective);
  const globalCfg = loadGlobalConfig(home);
  const installed = new Set(Object.keys(globalCfg.installed_versions || {}));
  if (effective.effective_version) installed.add(effective.effective_version);
  const out = {
    status: "ok",
    effective_config: effective,
    installed_versions: [...installed].sort(),
  };
  emit(opts, out, [
    `Active version: ${effective.effective_version} (source=${effective.version_source})`,
    `Enabled workflows: ${effective.enabled_workflows.join(", ") || "(none)"}`,
  ]);
  return EXIT_OK;
}

function cmdCheckUpdate(opts) {
  const home = resolveHome(opts);
  const selection = resolveSelection(home, opts.project);
  const curVer = selection.effective.effective_version;
  try {
    validateSelection(selection);
  } catch (error) {
    if (!(error instanceof CliError) || error.exitCode !== EXIT_BLOCKED) throw error;
    emit(opts, {
      status: "blocked", error: error.message, exit_code: EXIT_BLOCKED,
      current_version: curVer, current_usable: false, auto_downloaded: false, auto_switched: false,
    }, [error.message]);
    return EXIT_BLOCKED;
  }

  if (opts.offline) {
    const res = {
      status: "skipped_offline",
      current_version: curVer,
      current_usable: true,
      auto_downloaded: false,
      auto_switched: false,
    };
    emit(opts, res, ["Offline mode: skipped remote update check; current version remains usable."]);
    return EXIT_OK;
  }

  if (opts.simulateOfflineFail || !opts.registryFile) {
    const res = {
      status: "check_failed_unreachable",
      current_version: curVer,
      current_usable: true,
      auto_downloaded: false,
      auto_switched: false,
      reason: opts.simulateOfflineFail ? "simulated network timeout" : "no release registry configured",
    };
    emit(opts, res, [`Update check unreachable (${res.reason}); current v${curVer} remains usable.`]);
    return EXIT_OK;
  }

  const reg = readJson(path.resolve(opts.registryFile), null);
  if (!reg || !Array.isArray(reg.releases)) {
    throw new CliError(`Invalid release registry file: ${opts.registryFile}`, EXIT_FAIL);
  }
  const advice = adviseUpgrade(curVer, reg.releases);
  const windowInfo = evaluateMaintenanceWindow(reg.releases);
  const out = { ...advice, current_usable: true, dist_tags: windowInfo.dist_tags };
  emit(opts, out, [
    `Update check: ${out.status} (current=${curVer}, maintenance=${out.current_maintenance_status})`,
    `Same-line patch: ${out.same_line_patch_available || "none"}; Latest stable: ${out.cross_quarter_latest_stable || "none"}`,
  ]);
  return EXIT_OK;
}

function cmdUninstall(opts) {
  const home = resolveHome(opts);
  const gp = getGlobalPaths(home);
  const clients = resolveClients(opts.platform);
  if (opts.project && opts.purge) throw new CliError("Cannot purge the global store from a project", EXIT_USAGE);
  const results = clients.map((c) => uninstallClient(c, home, opts.project));
  if (opts.purge) {
    rmrf(gp.root);
  } else if (!opts.project) {
    const cfg = loadGlobalConfig(home);
    if (cfg.installed_clients) {
      cfg.installed_clients = cfg.installed_clients.filter(id => !clients.some(c => c.id === id));
      writeJsonAtomic(gp.configFile, cfg);
    }
  }
  const out = {
    status: "ok",
    purged_global_store: opts.purge,
    project_workspaces_untouched: true,
    clients: results,
  };
  emit(opts, out, [
    `Uninstalled UBBot projections across ${results.length} client(s).`,
    "Project workspaces (.ubbot-workspace) and user-modified files were preserved.",
  ]);
  return EXIT_OK;
}

function cmdResolveEntry(opts) {
  const alias = ALIAS_MAP[opts.positional[0]];
  if (alias?.kind !== "workflow") throw new CliError("Expected a top-level workflow ID", EXIT_USAGE);
  const project = opts.project ? path.resolve(opts.project) : currentProject(process.cwd());
  const selection = resolveSelection(resolveHome(opts), project);
  const entry = resolveEntry(selection, alias.id);
  const manifest = fs.readFileSync(entry.manifest_path, "utf8");
  emit(opts, {
    status: "ok", ...entry, manifest,
    module_params: selection.effective.module_params,
    repositories: selection.effective.repositories,
    runtime_workspace: selection.effective.runtime_workspace,
  }, [`Workflow: ${entry.workflow_id} (${entry.effective_version})`, entry.manifest_path, manifest]);
  return EXIT_OK;
}

function cmdVerifyFacts(opts) {
  const alias = ALIAS_MAP[opts.positional[0]];
  if (opts.positional.length !== 1 || alias?.kind !== "workflow") {
    throw new CliError("Usage: ubbot verify-facts <workflow> --project <dir> --json", EXIT_USAGE);
  }
  const project = opts.project ? path.resolve(opts.project) : currentProject(process.cwd());
  const selection = resolveSelection(resolveHome(opts), project);
  const entry = resolveEntry(selection, alias.id);
  const root = entry.payload_root;
  const files = selection.manifest.files;
  if (!files["engines/verified/__main__.py"]) {
    throw new CliError("Selected version lacks verified delivery", EXIT_BLOCKED);
  }
  for (const [rel, sha] of Object.entries(files)) {
    if (!rel.startsWith("engines/")) continue;
    const file = safeResolveUnder(root, rel);
    if (!fs.lstatSync(file, { throwIfNoEntry: false })?.isFile() || sha256File(file) !== sha) {
      throw new CliError("Changed or missing engine file: " + rel, EXIT_BLOCKED);
    }
  }
  // Preserve signed integers and duplicate-key detection by passing raw bytes.
  const child = spawnSync(process.env.UBBOT_PYTHON || (process.platform === "win32" ? "python" : "python3"),
    ["-E", "-s", "-S", "-B", "-m", "engines.verified", entry.workflow_id],
    { cwd: root, stdio: [0, "pipe", "pipe"], timeout: 45000, maxBuffer: 4 * 1024 * 1024 });
  if (child.error || ![EXIT_OK, EXIT_BLOCKED].includes(child.status) || !child.stdout?.length) {
    throw new CliError("Cannot run verified delivery. Check Python 3.10+ and UBBOT_PYTHON.", EXIT_BLOCKED);
  }
  fs.writeFileSync(1, child.stdout);
  return child.status;
}

function cmdResolveId(opts) {
  const raw = opts.positional[0];
  if (!raw) throw new CliError("Usage: ubbot resolve-id <id-or-alias>", EXIT_USAGE);
  const hit = ALIAS_MAP[raw];
  if (!hit) {
    throw new CliError(`Unknown public workflow or skill ID: ${raw}`, EXIT_FAIL);
  }
  const out = { status: "ok", query: raw, ...hit };
  emit(opts, out, [`${raw} -> ${hit.id} (${hit.kind})`]);
  return EXIT_OK;
}

function cmdPackRelease(opts) {
  if (!opts.outDir) throw new CliError("Usage: ubbot pack-release --out <dir> [--version <ver>]", EXIT_USAGE);
  const res = packOfflineRelease({
    sourceRoot: opts.sourceDir ? path.resolve(opts.sourceDir) : PKG_ROOT,
    outDir: opts.outDir,
    version: opts.version,
    releaseType: opts.releaseType,
    quarter: opts.quarter,
    archive: !opts.noArchive,
  });
  emit(opts, { status: "ok", ...res }, [`Packed release v${res.version} (${res.file_count} files) -> ${res.archive_path || res.bundle_dir}`]);
  return EXIT_OK;
}

function usageText() {
  return [
    `ubbot v${PKG.version} — Unified Bus AI Workflow Installer & CLI`,
    "Commands: install | uninstall | doctor | catalog | enable | disable | check-update | upgrade | rollback | resolve-id | resolve-entry | verify-facts | status | pack-release",
    "Facts: verify-facts <workflow> --project <dir> --json < request.json (read-only, Python 3.10+)",
    "Trigger: resolve-entry <workflow> [--project <root>] [--home <home>] --json (defaults to nearest .ubbot/project.json)",
    "Exit codes: 0=ok, 1=failure, 2=usage, 3=blocked",
  ];
}

function runCli(argv) {
  let opts;
  try {
    opts = parseArgs(argv);
    if (opts.help || !opts.command) {
      for (const line of usageText()) console.log(line);
      return opts.help ? EXIT_OK : EXIT_USAGE;
    }
    switch (opts.command) {
      case "install": return cmdInstallOrUpgrade(opts, false);
      case "upgrade": return cmdInstallOrUpgrade(opts, true);
      case "uninstall": return cmdUninstall(opts);
      case "doctor": return cmdDoctor(opts);
      case "status": return cmdStatus(opts);
      case "catalog": return cmdCatalog(opts);
      case "enable": return cmdToggleWorkflow(opts, true);
      case "disable": return cmdToggleWorkflow(opts, false);
      case "check-update": return cmdCheckUpdate(opts);
      case "rollback": return cmdRollback(opts);
      case "resolve-id": return cmdResolveId(opts);
      case "resolve-entry": return cmdResolveEntry(opts);
      case "verify-facts": return cmdVerifyFacts(opts);
      case "pack-release": return cmdPackRelease(opts);
      default:
        throw new CliError(`Unknown command: ${opts.command}`, EXIT_USAGE);
    }
  } catch (err) {
    const code = err instanceof CliError ? err.exitCode : EXIT_FAIL;
    if (opts && opts.json) {
      console.log(JSON.stringify({ status: code === EXIT_BLOCKED ? "blocked" : "error", error: err.message, exit_code: code, details: err.details || null }, null, 2));
    } else {
      console.error(`[ubbot] ${err.message}`);
    }
    return code;
  }
}

module.exports = { runCli, ALIAS_MAP };
