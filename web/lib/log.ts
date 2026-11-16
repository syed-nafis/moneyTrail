/**
 * Client event log. `track()` queues an event and sends batches to POST /api/events,
 * where the backend writes them to the same JSON log as server events (as `client.<name>`).
 * Event names: lowercase, dot-separated, e.g. "capture.submit". Names ending in "error" log as warnings.
 */
type Value = string | number | boolean | null | undefined;
export type Fields = Record<string, Value>;
type ClientEvent = { name: string; at: string; page: string; session: string; fields: Fields };

const FLUSH_MS = 2000;
const MAX_BATCH = 50;
let queue: ClientEvent[] = [];
let timer: number | undefined;
let installed = false;

function sessionId(): string {
  try {
    let id = sessionStorage.getItem("hisab.session");
    if (!id) {
      id = Math.random().toString(36).slice(2, 12);
      sessionStorage.setItem("hisab.session", id);
    }
    return id;
  } catch {
    return "nostorage";
  }
}

export function requestId(): string {
  return Math.random().toString(16).slice(2, 14);
}

export function track(name: string, fields: Fields = {}) {
  if (typeof window === "undefined") return;
  install();
  const e = { name, at: new Date().toISOString(), page: location.pathname, session: sessionId(), fields };
  if (process.env.NODE_ENV !== "production") console.debug("[hisab]", name, fields);
  queue.push(e);
  if (queue.length >= MAX_BATCH) flush();
  else if (timer === undefined) timer = window.setTimeout(flush, FLUSH_MS);
}

export function flush() {
  window.clearTimeout(timer);
  timer = undefined;
  if (!queue.length) return;
  const body = JSON.stringify(queue.splice(0, MAX_BATCH));
  const blob = new Blob([body], { type: "application/json" });
  // sendBeacon survives page unload; fall back to fetch where it is missing or refuses.
  if (!navigator.sendBeacon?.("/api/events", blob)) {
    fetch("/api/events", { method: "POST", body, headers: { "content-type": "application/json" }, keepalive: true })
      .catch(() => {});
  }
  if (queue.length) timer = window.setTimeout(flush, FLUSH_MS);
}

function install() {
  if (installed) return;
  installed = true;
  addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") flush(); });
  addEventListener("pagehide", flush);
  addEventListener("error", (e) => track("app.error", { message: e.message, source: e.filename, line: e.lineno }));
  addEventListener("unhandledrejection", (e) => track("app.unhandled_rejection_error", { message: String(e.reason) }));
}
