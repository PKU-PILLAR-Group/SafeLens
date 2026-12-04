import { applicationRoot } from "./appPaths";

const API_BASE = `${applicationRoot()}api`;
let pending: Promise<void> | undefined;
let unsupported = false;

export async function backendFetch(input: RequestInfo | URL, init?: RequestInit, readinessSignal?: AbortSignal) {
  if (init?.method?.toUpperCase() === "POST") {
    await ensureBackendReady(readinessSignal ?? init.signal ?? undefined);
    // Once a job POST is sent, its response is needed to cancel by job ID.
    readinessSignal?.throwIfAborted();
  }
  return globalThis.fetch(input, init);
}

export function ensureBackendReady(signal?: AbortSignal): Promise<void> {
  signal?.throwIfAborted();
  if (unsupported) return Promise.resolve();
  if (!pending) pending = waitForBackend().finally(() => { pending = undefined; });
  if (!signal) return pending;
  const shared = pending;
  return new Promise((resolve, reject) => {
    const abort = () => reject(new DOMException("Submission cancelled", "AbortError"));
    signal.addEventListener("abort", abort, { once: true });
    shared.then(() => { signal.removeEventListener("abort", abort); resolve(); },
      (error) => { signal.removeEventListener("abort", abort); reject(error); });
  });
}

async function waitForBackend() {
  const start = await fetch(`${API_BASE}/deployment/start`, { method: "POST" });
  if (start.status === 404 || start.status === 405) { unsupported = true; return; }
  if (!start.ok) throw new Error(`Backend startup request returned HTTP ${start.status}`);
  if (!start.headers.get("content-type")?.includes("application/json")) { unsupported = true; return; }
  const initial = await start.json() as { backendHealthy?: boolean };
  if (initial.backendHealthy) return;
  const deadline = Date.now() + 35 * 60_000;
  while (Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 2000));
    let response: Response;
    try { response = await fetch(`${API_BASE}/deployment`, { cache: "no-store" }); }
    catch { continue; }
    if (!response.ok) continue;
    const status = await response.json() as { phase: string; message: string; backendHealthy: boolean };
    if (status.backendHealthy) return;
    if (status.phase === "error") throw new Error(status.message);
    if (status.phase === "idle" || status.phase === "offline") {
      const retry = await fetch(`${API_BASE}/deployment/start`, { method: "POST" });
      if (!retry.ok) throw new Error(`Backend startup request returned HTTP ${retry.status}`);
    }
  }
  throw new Error("Backend startup is still pending. Check deployment status before retrying.");
}
