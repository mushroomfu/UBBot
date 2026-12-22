// SPDX-License-Identifier: MulanPSL-2.0
import assert from "node:assert/strict";
import test from "node:test";
import { selectAccountModel } from "./select-account-model.mjs";

const model = "deepseek-v4.1-flash";
const origin = "https://fixture.invalid";
const entry = {
  model, provider: "cannbot", apiBase: origin + "/gateway/compatible-mode/v1",
  apiKey: Symbol("fixture"),
};
const builtinModels = [{ ...entry, title: "builtin" }];
function resolve(personalModels) {
  return selectAccountModel({ builtinModels, personalModels }, origin, model);
}

test("a same-name built-in cannot shadow the account model", () => {
  for (const apiBase of [entry.apiBase, entry.apiBase + "/"]) {
    const exact = { ...entry, apiBase };
    assert.equal(resolve([{ ...entry, provider: "other" }, { ...entry, model: "other" }, exact]), exact);
  }
});

test("never fall back when account selection is ambiguous or unavailable", () => {
  for (const items of [undefined, [], [entry, entry], [{ ...entry, provider: "other" }], [{ ...entry, model: "other" }]]) {
    assert.throws(() => resolve(items), /single account model/);
  }
  assert.throws(() => selectAccountModel({}, origin, ""), /Missing route/);
});

test("reject a wrong endpoint or an unconfigured entry", () => {
  for (const apiBase of [undefined, origin, origin + "/gateway/compatible-mode/v2",
                         "https://different.invalid/gateway/compatible-mode/v1"]) {
    assert.throws(() => resolve([{ ...entry, apiBase }]), /route mismatch/);
  }
  assert.throws(() => resolve([{ ...entry, apiKey: null }]), /not configured/);
});
