import type { ExplorerRun } from "../types";

// Keep only small identities, never a second copy of activation/attention data.
const savedIdentities = new Map<string, { identity: string; canonicalGenerated: boolean }>();
const MAX_SAVED_IDENTITIES = 256;

function key(run: ExplorerRun) {
  return JSON.stringify([run.runId, run.sampleId]);
}

function identity(run: ExplorerRun) {
  return JSON.stringify([
    run.runId, run.sampleId, run.modelName, run.modelSource,
    run.prompt, run.tokens, run.layers
  ]);
}

export function rememberWorkspaceRun(run: ExplorerRun, sourceName?: string) {
  const id = key(run);
  savedIdentities.delete(id);
  savedIdentities.set(id, { identity: identity(run),
    canonicalGenerated: sourceName === `generated/${run.runId}.explorer.json` });
  while (savedIdentities.size > MAX_SAVED_IDENTITIES) {
    savedIdentities.delete(savedIdentities.keys().next().value!);
  }
}

export function forgetWorkspaceRun(run: ExplorerRun) {
  savedIdentities.delete(key(run));
}

export function compactJobRun(run: ExplorerRun): ExplorerRun | Record<string, unknown> {
  const saved = savedIdentities.get(key(run));
  if (!saved || saved.identity !== identity(run)) return run;
  // These fields match the existing backend hydration identity check, so old
  // API images can also resolve the saved artifact. NLA/JLens preflight needs
  // nlaCompatibility before the legacy handler hydrates the source run.
  return {
    _workspaceReference: true,
    ...(saved.canonicalGenerated ? { _workspaceGenerated: true } : {}),
    runId: run.runId,
    sampleId: run.sampleId,
    modelName: run.modelName,
    modelSource: run.modelSource,
    prompt: run.prompt,
    tokens: run.tokens,
    layers: run.layers,
    ...(run.nlaCompatibility ? { nlaCompatibility: run.nlaCompatibility } : {})
  };
}

export function serializeRunJob<T extends { run: ExplorerRun }>(input: T) {
  return JSON.stringify({ ...input, run: compactJobRun(input.run) });
}
