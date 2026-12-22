#!/usr/bin/env node
// SPDX-License-Identifier: MulanPSL-2.0
"use strict";

const { runCli } = require("../installer/cli");

process.exit(runCli(process.argv.slice(2)));
