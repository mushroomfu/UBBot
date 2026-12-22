// SPDX-License-Identifier: MulanPSL-2.0
// Resolve the account entry before forwarding. The caller supplies the trusted
// CANNBot origin and the model ID without its provider prefix. Never log the result.
export function selectAccountModel(data, origin, model) {
  if (typeof model !== "string" || !model.trim() || !origin) throw new Error("Missing route");
  const selected = (data.personalModels ?? []).filter(item => item.model === model && item.provider === "cannbot");
  if (selected.length !== 1) throw new Error("Expected a single account model");
  const [catalog] = selected;
  if (catalog.apiBase?.replace(/\/$/, "") !== origin + "/gateway/compatible-mode/v1") throw new Error("Account route mismatch");
  if (!catalog.apiKey) throw new Error("Account model not configured");
  return catalog;
}
