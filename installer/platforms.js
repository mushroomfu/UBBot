// SPDX-License-Identifier: MulanPSL-2.0
"use strict";

const fs = require("fs");
const path = require("path");
const { CliError, EXIT_USAGE, EXIT_BLOCKED, readJson, sha256Buffer, sha256File, safeResolveUnder } = require("./util");
const { versionDirectory, readVersion, assertPinnedVersionAvailable } = require("./config");

/**
 * 7-Client Adapter Registry (P10 / §7.1):
 * Core (4): opencode, dsh, codex, claude
 * Compatibility (3): zcode, kimi, agy
 *
 * Startup Lazy-Loading Invariant:
 * Projects ONLY lightweight entrypoint index stubs (SKILL.md + index.json) for enabled
 * top-level workflows (W01, W02, W04, W05). Full skill bodies, agents, module references,
 * and knowledge packages remain read-only inside `<home>/.ubbot/versions/<ver>/` and load
 * strictly on-demand when an entrypoint is triggered. W03 NEVER gets a top-level entrypoint.
 */

const CLIENTS = [
  {
    id: "opencode",
    label: "OpenCode",
    tier: "core",
    cli: "opencode",
    aliases: [],
    entryDir: (home) => path.join(home, ".config", "opencode", "skills"),
    projectDir: (root) => path.join(root, ".opencode", "skills"),
  },
  {
    id: "dsh",
    label: "DSH",
    tier: "core",
    cli: "dsh",
    aliases: ["deepseek-harness"],
    entryDir: (home) => path.join(home, ".config", "dsh", "skills"),
    projectDir: (root) => path.join(root, ".dsh", "skills"),
  },
  {
    id: "codex",
    label: "Codex",
    tier: "core",
    cli: "codex",
    aliases: [],
    entryDir: (home) => path.join(home, ".codex", "skills"),
  },
  {
    id: "claude",
    label: "Claude Code",
    tier: "core",
    cli: "claude",
    aliases: ["claude-code", "claude code"],
    entryDir: (home) => path.join(home, ".claude", "skills"),
  },
  {
    id: "zcode",
    label: "Zcode",
    tier: "compatibility",
    cli: "zcode",
    aliases: ["z-code"],
    entryDir: (home) => path.join(home, ".zcode", "skills"),
  },
  {
    id: "kimi",
    label: "Kimi Code",
    tier: "compatibility",
    cli: "kimi",
    aliases: ["kimi-code", "kimi code"],
    entryDir: (home) => path.join(home, ".kimi", "skills"),
  },
  {
    id: "agy",
    label: "Antigravity CLI (agy)",
    tier: "compatibility",
    cli: "agy",
    aliases: ["antigravity"],
    entryDir: (home) => path.join(home, ".agents", "skills"),
  },
];

function getClients() {
  return CLIENTS.slice();
}

function resolveClients(raw) {
  if (!raw || raw === "all") return CLIENTS.slice();
  const tokens = String(raw).split(",").map((t) => t.trim().toLowerCase()).filter(Boolean);
  const picked = [];
  const seen = new Set();
  for (const tok of tokens) {
    const match = CLIENTS.find((c) => c.id === tok || c.aliases.includes(tok));
    if (!match) {
      throw new CliError(`Unknown client platform: ${tok}. Allowed: ${CLIENTS.map((c) => c.id).join(", ")}, all`, EXIT_USAGE);
    }
    if (!seen.has(match.id)) {
      seen.add(match.id);
      picked.push(match);
    }
  }
  if (!picked.length) throw new CliError("Expected at least one platform", EXIT_USAGE);
  return picked;
}

const INDEX = ".ubbot-entrypoints-index.json";
const MANIFEST = ".ubbot-install-manifest.json";

function entryDirectory(client, home, project) {
  if (!project) return client.entryDir(home);
  const dir = (client.projectDir || client.entryDir)(path.resolve(project));
  if (path.relative(home, path.resolve(project)) === "") {
    throw new CliError("Project and home must be separate directories", EXIT_BLOCKED);
  }
  return dir;
}

// The version in an index identifies the installed CLI used to dispatch. Only
// resolve-entry can select a payload, including for a cached or inherited stub.
function resolverArgs(home, version, id) {
  return ["node", path.join(versionDirectory(home, version), "bin", "ubbot.js"),
    "resolve-entry", id, "--home", home, "--json"];
}

function buildEntrypointStub(wf, home, version) {
  const argv = resolverArgs(home, version, wf.id);
  const command = argv.map((arg, i) => i === 1 || i === 5 ? `"${arg}"` : arg).join(" ");
  return [
    "---",
    `name: ubbot-${wf.id}`,
    `description: "UBBot ${wf.workflow_code} entrypoint (${wf.id}). Resolve this project's enabled workflow on demand."`,
    "---",
    "",
    `# UBBot ${wf.id} (${wf.workflow_code})`,
    "",
    "Run this command from the target project on every invocation. It checks",
    "the nearest .ubbot/project.json and global settings before loading the manifest.",
    "",
    "```sh",
    command,
    "```",
    "",
    "Stop on nonzero exit or blocked status. Never fall back to another version.",
    "Follow the returned manifest and read agent_path. Resolve references under",
    "payload_root and read only the skill_paths needed for the requested stage.",
    "Use the returned capability grades. Run on-demand actions only on explicit request.",
    "",
    "<!-- ubbot-managed-entrypoint-stub -->",
    "",
  ].join("\n");
}

// The offline CLI has no YAML dependency. Read the manifest's stage dependency
// fields (identifier lists or a workflow reference), excluding optional fields.
function stageDependencies(source) {
  const deps = { agents: new Set(), skills: new Set(), reuses_workflow: new Set() };
  let stages = false;
  let list = null;
  function add(key, value) {
    const match = /^(["']?)([\w.-]+)\1$/.exec(value.trim());
    if (!match) throw new CliError(`Invalid stage dependency: ${key} ${value}`, EXIT_BLOCKED);
    deps[key].add(match[2]);
  }
  for (const raw of source.split(/\r?\n/)) {
    const line = raw.replace(/\s+#.*$/, "").trimEnd();
    if (!line || line.startsWith("#")) continue;
    if (!line.startsWith(" ")) {
      stages = line === "stages:";
      list = null;
      continue;
    }
    if (!stages) continue;
    const field = line.trimStart();
    if (list && field.startsWith("- ")) {
      add(list, field.slice(2));
      continue;
    }
    list = null;
    const match = /^(agents|skills|reuses_workflow):\s*(.*)$/.exec(field);
    if (!match) continue;
    const [, key, value] = match;
    if (key === "reuses_workflow") add(key, value);
    else if (!value) list = key;
    else if (value.startsWith("[") && value.endsWith("]")) {
      const items = value.slice(1, -1).trim().replace(/,$/, "");
      if (items) for (const item of items.split(",")) add(key, item);
    } else {
      throw new CliError(`Invalid stage dependency list: ${field}`, EXIT_BLOCKED);
    }
  }
  return deps;
}

function resolveEntry(selection, id) {
  const { effective, lock, manifest, root, readRoot } = selection;
  assertPinnedVersionAvailable(effective);
  const wf = lock?.entrypoints.find(item => item.id === id);
  if (!wf || !effective.enabled_workflows.includes(id)) {
    throw new CliError(`Workflow unavailable or disabled: ${id}`, EXIT_BLOCKED, {
      workflow_id: id, source: effective.workflow_sources[id], project: effective.project,
    });
  }
  function required(rel, lockedHash) {
    const file = safeResolveUnder(readRoot, rel);
    const expected = manifest.files[rel];
    if (!fs.statSync(file, { throwIfNoEntry: false })?.isFile() ||
        (lockedHash && lockedHash !== expected) || sha256File(file) !== expected) {
      throw new CliError(`Missing or changed workflow file: ${rel}`, EXIT_BLOCKED);
    }
    return safeResolveUnder(root, rel);
  }

  // Reuse requires the other workflow's files, not its standalone activation.
  // Validate against the selected (possibly staged) version, never PKG_ROOT.
  const visited = new Set();
  function validateWorkflow(workflow) {
    if (visited.has(workflow.id)) return;
    visited.add(workflow.id);
    const rel = `workflows/${workflow.id}/manifest.yaml`;
    const manifestPath = required(rel, workflow.manifest_sha256);
    const deps = stageDependencies(fs.readFileSync(safeResolveUnder(readRoot, rel), "utf8"));
    deps.agents.add(workflow.entry_agent);
    for (const agent of deps.agents) required(`agents/${agent}.md`);
    for (const sid of workflow.required_skills || []) deps.skills.add(sid);
    const skills = new Map();
    for (const sid of deps.skills) {
      const skill = lock.skills?.[sid];
      skills.set(sid, required(skill?.path || `skills/${sid}/SKILL.md`, skill?.sha256));
    }
    for (const ref of deps.reuses_workflow) {
      const other = lock.entrypoints.find(item => item.workflow_code === ref || item.id === ref);
      if (!other) throw new CliError(`Missing workflow dependency: ${ref}`, EXIT_BLOCKED);
      validateWorkflow(other);
    }
    return {
      manifest_path: manifestPath,
      agent_path: safeResolveUnder(root, `agents/${workflow.entry_agent}.md`),
      skill_paths: Object.fromEntries((workflow.required_skills || []).map(sid => [sid, skills.get(sid)])),
    };
  }
  return {
    workflow_id: wf.id,
    workflow_code: wf.workflow_code,
    maturity: wf.maturity,
    capabilities: wf.capabilities,
    effective_version: effective.effective_version,
    version_source: effective.version_source,
    project: effective.project,
    payload_root: root,
    ...validateWorkflow(wf),
  };
}

function projectClient(client, selection, tx, { activating = false } = {}) {
  const { effective, lock } = selection;
  const { home, project, effective_version: version, enabled_workflows: enabled } = effective;
  const dir = entryDirectory(client, home, project);
  const manifestFile = path.join(dir, MANIFEST);
  const prevManifest = readJson(manifestFile);
  if (prevManifest && (prevManifest.client !== client.id || !prevManifest.entries)) {
    throw new CliError(`Unexpected install manifest: ${manifestFile}`);
  }
  const prevEntries = prevManifest?.entries || {};
  const nextEntries = {};
  const preservedUserFiles = [];
  const writtenEntries = [];
  const removedEntries = [];
  const targets = lock.entrypoints.filter(wf => enabled.includes(wf.id));
  const index = {
    schema_version: 1,
    client: client.id,
    version,
    scope: project ? "project" : "global",
    lazy_loading: true,
    magpie_required: false,
    enabled_entrypoints: targets.map(wf => ({
      id: wf.id,
      workflow_code: wf.workflow_code,
      maturity: wf.maturity || "community",
      capabilities: wf.capabilities || {},
      stub_path: `ubbot-${wf.id}/SKILL.md`,
      resolver_argv: resolverArgs(home, version, wf.id),
    })),
    optional_catalog: lock.entrypoints.filter(wf => !enabled.includes(wf.id)).map(wf => ({
      id: wf.id, workflow_code: wf.workflow_code, maturity: wf.maturity || "community", enabled: false,
    })),
  };

  function writeManaged(rel, content) {
    const dest = safeResolveUnder(dir, rel);
    const hash = sha256Buffer(content);
    if (fs.existsSync(dest)) {
      const actual = sha256File(dest);
      if (actual !== prevEntries[rel] && actual !== hash) {
        if (rel === INDEX) throw new CliError(`Preserving modified client index: ${dest}`);
        if (activating) {
          throw new CliError(`Cannot activate ${version}: preserving modified entrypoint ${dest}`);
        }
        preservedUserFiles.push(rel);
        // A rollback changes the expected stub. A later manual restoration
        // must match the selected version, without adopting the user's bytes.
        nextEntries[rel] = prevEntries[rel] ? hash : null;
        return;
      }
    }
    tx.write(dest, content);
    nextEntries[rel] = hash;
    if (rel !== INDEX) writtenEntries.push(rel);
  }

  writeManaged(INDEX, JSON.stringify(index, null, 2) + "\n");
  for (const wf of targets) {
    writeManaged(`ubbot-${wf.id}/SKILL.md`, buildEntrypointStub(wf, home, version));
  }
  for (const [rel, oldHash] of Object.entries(prevEntries)) {
    if (Object.hasOwn(nextEntries, rel)) continue;
    const full = safeResolveUnder(dir, rel);
    if (!fs.existsSync(full)) continue;
    if (oldHash && sha256File(full) === oldHash) {
      tx.remove(full);
      removedEntries.push(rel);
    } else {
      preservedUserFiles.push(rel);
    }
  }

  tx.json(manifestFile, { schema_version: 1, client: client.id, version, entries: nextEntries });
  return {
    client: client.id,
    label: client.label,
    tier: client.tier,
    entry_dir: dir,
    enabled_count: targets.length,
    written: writtenEntries,
    removed: removedEntries,
    preserved_user_files: preservedUserFiles,
  };
}

function inspectProjection(client, home, project, usableVersions) {
  const dir = entryDirectory(client, home, project);
  const info = { entry_dir: dir, version: null, workflows: [], errors: [], present: false };
  try {
    const dirStat = fs.statSync(dir, { throwIfNoEntry: false });
    if (dirStat && !dirStat.isDirectory()) throw new Error(`Client entry directory unavailable: ${dir}`);
    const indexPath = path.join(dir, INDEX);
    const manifestPath = path.join(dir, MANIFEST);
    info.present = fs.existsSync(manifestPath) || fs.existsSync(indexPath);
    if (!info.present) return info;
    const manifest = readJson(manifestPath);
    const index = readJson(indexPath);
    if (!index || !manifest || manifest.client !== client.id || index.client !== client.id ||
        manifest.version !== index.version || index.scope !== (project ? "project" : "global") ||
        sha256File(indexPath) !== manifest.entries?.[INDEX]) {
      throw new Error("Missing or inconsistent installation manifest or index");
    }
    info.version = index.version;
    if (!usableVersions.has(index.version)) {
      const root = versionDirectory(home, index.version);
      usableVersions.set(index.version, Boolean(readVersion(root, index.version)));
    }
    if (!usableVersions.get(index.version)) throw new Error(`Dispatcher unavailable: ${index.version}`);
    for (const item of index.enabled_entrypoints) {
      const argv = resolverArgs(home, index.version, item.id);
      const stub = safeResolveUnder(dir, item.stub_path);
      if (item.stub_path !== `ubbot-${item.id}/SKILL.md` ||
          JSON.stringify(item.resolver_argv) !== JSON.stringify(argv) ||
          !fs.existsSync(stub) || sha256File(stub) !== manifest.entries[item.stub_path]) {
        info.errors.push(`Missing or modified entrypoint: ${item.id}`);
      } else {
        info.workflows.push(item.id);
      }
    }
  } catch (error) {
    info.errors.push(error.message);
  }
  return info;
}

function uninstallClient(client, home, project) {
  const dir = entryDirectory(client, home, project);
  const manifestFile = path.join(dir, MANIFEST);
  const prev = readJson(manifestFile, null);
  const removed = [];
  const preserved = [];
  if (!prev) return { client: client.id, removed, preserved };

  for (const [rel, expectedHash] of Object.entries(prev.entries || {})) {
    const full = safeResolveUnder(dir, rel);
    if (!fs.existsSync(full)) continue;
    const actualHash = sha256File(full);
    if (expectedHash && actualHash === expectedHash) {
      fs.unlinkSync(full);
      const parent = path.dirname(full);
      if (parent !== dir && fs.existsSync(parent) && fs.readdirSync(parent).length === 0) {
        fs.rmdirSync(parent);
      }
      removed.push(rel);
    } else {
      preserved.push(rel);
    }
  }
  if (fs.existsSync(manifestFile)) fs.unlinkSync(manifestFile);
  return { client: client.id, removed, preserved };
}

module.exports = {
  CLIENTS,
  getClients,
  resolveClients,
  resolveEntry,
  inspectProjection,
  projectClient,
  uninstallClient,
};
