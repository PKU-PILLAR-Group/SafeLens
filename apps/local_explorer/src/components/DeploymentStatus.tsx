import { useEffect, useState } from "react";
import { applicationRoot } from "../state/appPaths";

type Status = { phase: string; message: string; backendHealthy: boolean };

export function DeploymentStatus() {
  const [status, setStatus] = useState<Status | null>(null);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let active: AbortController | undefined;
    let disposed = false;
    let unsupported = false;
    let delay = 3000;
    const poll = async () => {
      if (disposed || unsupported || document.hidden || active) return;
      const controller = new AbortController();
      active = controller;
      try {
        const response = await fetch(`${applicationRoot()}api/deployment`, { signal: controller.signal, cache: "no-store" });
        if (response.status === 404) unsupported = true;
        if (response.ok) {
          const next = await response.json() as Status;
          if (!disposed && !controller.signal.aborted) {
            setStatus(next);
            delay = next.backendHealthy ? 30000 : 3000;
          }
        }
      } catch { /* The ordinary Explorer API does not expose this endpoint. */ }
      finally {
        active = undefined;
        if (!disposed && !unsupported && !document.hidden) timer = setTimeout(() => { void poll(); }, delay);
      }
    };
    const visibility = () => {
      if (timer !== undefined) clearTimeout(timer);
      if (document.hidden) active?.abort();
      else void poll();
    };
    document.addEventListener("visibilitychange", visibility);
    void poll();
    return () => {
      disposed = true;
      active?.abort();
      if (timer !== undefined) clearTimeout(timer);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, []);
  // Normal on-demand lifecycle progress belongs in the task UI, not a warning.
  if (!status || status.backendHealthy || status.phase !== "error") return null;
  return <div role="status" aria-live="polite" style={{ padding: "8px 16px", background: "#fef3c7", color: "#78350f" }}>
    GPU 后端：{status.message}
  </div>;
}
