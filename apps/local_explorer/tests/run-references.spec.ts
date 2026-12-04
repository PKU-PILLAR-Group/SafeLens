import { expect, test } from "@playwright/test";
import { realRun } from "../src/realRunData";
import { compactJobRun, forgetWorkspaceRun, rememberWorkspaceRun, serializeRunJob } from "../src/state/runReferences";
import type { ExplorerRun } from "../src/types";

test("saved run submissions omit matrices without mutating the run", () => {
  const run: ExplorerRun = { ...realRun, runId: "reference-large", attentionHeads: [{
    ...realRun.attentionHeads[0],
    distributionByToken: Array.from({ length: 512 }, () => Array<number>(768).fill(0.123456789))
  }] };
  const input = { run, layer: 0, scale: 1, desiredPrompt: "safe", undesiredPrompt: "unsafe" };
  const before = Buffer.byteLength(JSON.stringify(input));
  rememberWorkspaceRun(run, `generated/${run.runId}.explorer.json`);
  const body = serializeRunJob(input);
  const after = Buffer.byteLength(body);
  console.log(`Synthetic run payload: ${before} -> ${after} bytes (${(100 * (1 - after / before)).toFixed(2)}% smaller)`);
  expect(after).toBeLessThan(before / 100);
  const parsed = JSON.parse(body);
  expect(parsed.run._workspaceReference).toBe(true);
  expect(parsed.run._workspaceGenerated).toBe(true);
  expect(parsed.run.attentionHeads).toBeUndefined();
  expect(parsed.run.mlpNeurons).toBeUndefined();
  expect(parsed.run.tokens).toEqual(run.tokens);
  expect(parsed.scale).toBe(1);
  expect(run.attentionHeads[0].distributionByToken).toHaveLength(512);
});

test("unregistered imports keep their original complete payload", () => {
  const run = { ...realRun, runId: "reference-import" };
  expect(compactJobRun(run)).toBe(run);
  rememberWorkspaceRun(run);
  forgetWorkspaceRun(run);
  expect(compactJobRun(run)).toBe(run);
});

test("changed prompts or token identities are not resolved to stale server data", () => {
  const run = { ...realRun, runId: "reference-changed" };
  rememberWorkspaceRun(run);
  const changed = { ...run, prompt: "edited locally" };
  expect(compactJobRun(changed)).toBe(changed);
  const metadataOnly = { ...run, metadata: { ...run.metadata, conversationId: "new-ui-context" } };
  expect(compactJobRun(metadataOnly)).toHaveProperty("_workspaceReference", true);
});

test("source identities are bounded and unknown source paths do not use canonical lookup", () => {
  const run = { ...realRun, runId: "reference-oldest" };
  rememberWorkspaceRun(run, "imported/external.explorer.json");
  expect(compactJobRun(run)).not.toHaveProperty("_workspaceGenerated");
  for (let index = 0; index < 256; index += 1) {
    rememberWorkspaceRun({ ...realRun, runId: `reference-fill-${index}` });
  }
  expect(compactJobRun(run)).toBe(run);
});
