#!/usr/bin/env node
// SPDX-License-Identifier: MulanPSL-2.0
"use strict";

/**
 * Safety guard inherited from ub-drv-develop/guard-no-publish.js (§7.1, §8.8.1).
 * Blocks accidental `npm publish` until @ubbot org ownership, package visibility,
 * and release authorization are explicitly confirmed.
 */
if (process.env.UBBOT_ALLOW_PUBLIC_NPM_PUBLISH !== "1") {
  console.error(
    "[guard-no-publish] Blocked: public npm publish for @ubbot/cli requires verified @ubbot npm org ownership, " +
    "U08 release approval, and explicit UBBOT_ALLOW_PUBLIC_NPM_PUBLISH=1."
  );
  process.exit(1);
}
console.log("[guard-no-publish] Explicit public publish flag detected.");
