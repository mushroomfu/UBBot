// SPDX-License-Identifier: MulanPSL-2.0
"use strict";

/**
 * SemVer 2.0.0 & 2-Quarterly-Stable-Line Maintenance Window Calculator (§8.5–§8.8, U20, U21).
 */

const SEMVER_RE = /^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+([0-9A-Za-z.-]+))?$/;

function parseSemver(raw) {
  const m = SEMVER_RE.exec(String(raw || "").trim().replace(/^v/, ""));
  if (!m) return null;
  const pre = m[4] ? m[4].split(".").map((p) => (/^\d+$/.test(p) ? Number(p) : p)) : [];
  return {
    raw: `${m[1]}.${m[2]}.${m[3]}${m[4] ? "-" + m[4] : ""}`,
    major: Number(m[1]),
    minor: Number(m[2]),
    patch: Number(m[3]),
    prerelease: pre,
    isPrerelease: pre.length > 0,
    line: `${m[1]}.${m[2]}`,
    gitTag: `v${m[1]}.${m[2]}.${m[3]}${m[4] ? "-" + m[4] : ""}`,
  };
}

function compareSemver(aRaw, bRaw) {
  const a = typeof aRaw === "string" ? parseSemver(aRaw) : aRaw;
  const b = typeof bRaw === "string" ? parseSemver(bRaw) : bRaw;
  if (!a || !b) throw new Error(`Invalid SemVer comparison: ${aRaw} vs ${bRaw}`);
  for (const field of ["major", "minor", "patch"]) {
    if (a[field] !== b[field]) return a[field] > b[field] ? 1 : -1;
  }
  if (!a.isPrerelease && !b.isPrerelease) return 0;
  if (!a.isPrerelease && b.isPrerelease) return 1;
  if (a.isPrerelease && !b.isPrerelease) return -1;
  const len = Math.max(a.prerelease.length, b.prerelease.length);
  for (let i = 0; i < len; i++) {
    if (i >= a.prerelease.length) return -1;
    if (i >= b.prerelease.length) return 1;
    const x = a.prerelease[i];
    const y = b.prerelease[i];
    if (x === y) continue;
    if (typeof x === "number" && typeof y === "number") return x > y ? 1 : -1;
    if (typeof x === "number") return -1;
    if (typeof y === "number") return 1;
    return String(x) > String(y) ? 1 : -1;
  }
  return 0;
}

/**
 * Given a list of published release records:
 *   [{ version, release_type: "quarterly_stable"|"patch"|"monthly_preview", quarter, released_at, eol_estimate }]
 * Determines:
 *   - maintained_lines: at most the 2 most recent quarterly stable lines (major.minor)
 *   - latest_stable: highest version on the newest quarterly stable line (old-line patches do NOT replace latest!)
 *   - latest_preview: highest preview version
 *   - status per version: "maintained" | "preview" | "eol_archived"
 */
function evaluateMaintenanceWindow(releases) {
  const parsed = (releases || []).map((r) => ({ ...r, sv: parseSemver(r.version) })).filter((r) => r.sv);

  // Identify quarterly stable lines (major.minor) ordered by their initial stable release (or SemVer major/minor)
  const stableLinesMap = new Map();
  for (const r of parsed) {
    if (r.sv.isPrerelease) continue;
    const line = r.sv.line;
    if (!stableLinesMap.has(line)) {
      stableLinesMap.set(line, { line, major: r.sv.major, minor: r.sv.minor, versions: [], quarter: r.quarter || null });
    }
    stableLinesMap.get(line).versions.push(r);
  }

  const linesSorted = Array.from(stableLinesMap.values()).sort((a, b) => {
    if (a.major !== b.major) return b.major - a.major;
    return b.minor - a.minor;
  });

  const maintainedLines = linesSorted.slice(0, 2).map((l) => l.line);
  const eolLines = linesSorted.slice(2).map((l) => l.line);

  // Determine highest version per line
  const latestPerLine = {};
  for (const l of linesSorted) {
    l.versions.sort((a, b) => compareSemver(b.sv, a.sv));
    latestPerLine[l.line] = l.versions[0].sv.raw;
  }

  // npm `latest` points to latest patch on the newest quarterly stable line (NOT an older line's newer patch)
  const latestStable = linesSorted.length > 0 ? latestPerLine[linesSorted[0].line] : null;
  const previews = parsed.filter((r) => r.sv.isPrerelease).sort((a, b) => compareSemver(b.sv, a.sv));
  const latestPreview = previews.length > 0 ? previews[0].sv.raw : null;

  const versions = {};
  for (const r of parsed) {
    let maintenanceStatus = "preview";
    if (!r.sv.isPrerelease) {
      maintenanceStatus = maintainedLines.includes(r.sv.line) ? "maintained" : "eol_archived";
    }
    versions[r.sv.raw] = {
      version: r.sv.raw,
      git_tag: r.sv.gitTag,
      line: r.sv.line,
      is_prerelease: r.sv.isPrerelease,
      quarter: r.quarter || null,
      maintenance_status: maintenanceStatus,
      same_line_latest: r.sv.isPrerelease ? null : latestPerLine[r.sv.line],
      recommended_latest: latestStable,
      download_and_rollback_retained: true,
    };
  }

  return {
    maintained_lines: maintainedLines,
    eol_lines: eolLines,
    latest_stable: latestStable,
    latest_preview: latestPreview,
    dist_tags: {
      latest: latestStable,
      preview: latestPreview,
    },
    versions,
  };
}

function adviseUpgrade(currentVersion, registryReleases) {
  const cur = parseSemver(currentVersion);
  if (!cur) return { status: "invalid_current_version" };
  const windowInfo = evaluateMaintenanceWindow(registryReleases);
  const currentMeta = windowInfo.versions[cur.raw] || {
    version: cur.raw,
    line: cur.line,
    is_prerelease: cur.isPrerelease,
    maintenance_status: cur.isPrerelease ? "preview" : (windowInfo.maintained_lines.includes(cur.line) ? "maintained" : "eol_archived"),
  };

  const sameLineLatest = !cur.isPrerelease ? windowInfo.versions[cur.raw]?.same_line_latest || null : null;
  const hasSameLinePatch = sameLineLatest && compareSemver(sameLineLatest, cur.raw) > 0;
  const hasStableUpgrade = windowInfo.latest_stable && compareSemver(windowInfo.latest_stable, cur.raw) > 0;
  const hasPreviewUpgrade = cur.isPrerelease && !windowInfo.latest_stable && windowInfo.latest_preview && compareSemver(windowInfo.latest_preview, cur.raw) > 0;

  let status = "up_to_date";
  if (hasStableUpgrade || hasSameLinePatch || hasPreviewUpgrade) {
    status = "update_available";
  }

  return {
    status,
    current_version: cur.raw,
    current_maintenance_status: currentMeta.maintenance_status,
    maintained_lines: windowInfo.maintained_lines,
    same_line_patch_available: hasSameLinePatch ? sameLineLatest : null,
    cross_quarter_latest_stable: hasStableUpgrade ? windowInfo.latest_stable : null,
    preview_available: windowInfo.latest_preview,
    auto_downloaded: false,
    auto_switched: false,
  };
}

module.exports = {
  parseSemver,
  compareSemver,
  evaluateMaintenanceWindow,
  adviseUpgrade,
};
