// Recover a lost progress channel by reading the SAME task. Never POST a retry.
export class JobProgressStream extends EventTarget {
  onerror: ((event: Event) => unknown) | null = null;
  private stream: EventSource;
  private closed = false;
  private timer?: ReturnType<typeof setTimeout>;
  private request?: AbortController;
  private failures = 0;

  constructor(private url: string) {
    super();
    this.stream = new EventSource(url);
    this.stream.addEventListener("job", (event) => {
      if (!this.closed && event instanceof MessageEvent) {
        this.dispatchEvent(new MessageEvent("job", { data: event.data }));
      }
    });
    this.stream.onerror = () => {
      this.stream.close();
      if (!this.closed) void this.poll();
    };
  }

  private async poll() {
    if (this.closed || this.request) return;
    this.request = new AbortController();
    const request = this.request;
    const timeout = setTimeout(() => request.abort(), 30000);
    try {
      const response = await fetch(this.url.replace(/\/events(?:\?.*)?$/, ""), {
        signal: this.request.signal, cache: "no-store"
      });
      if (response.status === 404 || response.status === 410) {
        this.onerror?.(new Event("error"));
        this.close();
        return;
      }
      if (!response.ok) throw new Error(`Progress HTTP ${response.status}`);
      const value = await response.json();
      if (!this.closed) this.dispatchEvent(new MessageEvent("job", { data: JSON.stringify(value) }));
      this.failures = 0;
    } catch {
      this.failures += 1; // Transient network failures are not computation failures.
    } finally {
      clearTimeout(timeout);
      this.request = undefined;
      if (!this.closed) this.timer = setTimeout(() => { void this.poll(); }, Math.min(15000, 2000 * (1 + this.failures)));
    }
  }

  close() {
    this.closed = true;
    this.stream.close();
    this.request?.abort();
    if (this.timer) clearTimeout(this.timer);
  }
}
