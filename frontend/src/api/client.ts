import type {
  AnomalyListItem,
  AuditEvent,
  DocTypeSpec,
  DocumentDetail,
  DocumentPage,
  DocumentSummary,
  Duplicate,
  FieldSpec,
  QueueItem,
  ReviewRequest,
  Stats,
  User,
} from "./types";

const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "/api/v1";
const TOKEN_KEY = "docflow.token";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public requestId?: string,
  ) {
    super(message);
  }
}

// Token kept in sessionStorage (cleared when the tab closes). See SECURITY.md for
// the trade-off versus httpOnly cookies.
export const tokenStore = {
  get: () => sessionStorage.getItem(TOKEN_KEY),
  set: (t: string) => sessionStorage.setItem(TOKEN_KEY, t),
  clear: () => sessionStorage.removeItem(TOKEN_KEY),
};

let onUnauthorized: () => void = () => {};
export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorized = fn;
}

function messageFrom(body: unknown, status: number): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) return d.map((e) => (e as { msg?: string }).msg ?? "Invalid input").join("; ");
  }
  return status >= 500 ? "The server encountered an error. Please try again." : `Request failed (${status})`;
}

/** Pause before re-sending a request whose answer was lost. Only used for requests that carry an idempotency key. */
export const retry = { delayMs: 400, attempts: 2 };

/** A fresh key for one user action. Re-sending the same action with the same key can never do it twice. */
export const newIdempotencyKey = (): string => crypto.randomUUID();

async function request<T>(path: string, init: RequestInit = {}, idempotencyKey?: string): Promise<T> {
  const headers = new Headers(init.headers);
  const token = tokenStore.get();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  if (idempotencyKey) headers.set("Idempotency-Key", idempotencyKey);
  let res: Response | undefined;
  // Without a key a lost answer cannot be retried safely (the first attempt may have worked), so only keyed
  // requests are sent again; the server then returns the original result instead of repeating the action.
  for (let attempt = 0; res === undefined; attempt++) {
    try {
      res = await fetch(`${BASE}${path}`, { ...init, headers });
    } catch {
      if (!idempotencyKey || attempt + 1 >= retry.attempts) {
        throw new ApiError(0, "Cannot reach the server. Check your connection.");
      }
      await new Promise((r) => setTimeout(r, retry.delayMs));
    }
  }
  if (res.status === 401 && path !== "/auth/login") {
    tokenStore.clear();
    onUnauthorized();
  }
  if (!res.ok) {
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(res.status, messageFrom(body, res.status), res.headers.get("X-Request-ID") ?? undefined);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** Downloads the filtered document list as CSV. The browser cannot send the bearer token with a plain link. */
async function exportCsv(params: Record<string, string | undefined>): Promise<{ blob: Blob; filename: string }> {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v) qs.set(k, v);
  const headers = new Headers();
  const token = tokenStore.get();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let res: Response;
  try {
    res = await fetch(`${BASE}/documents/export.csv?${qs.toString()}`, { headers });
  } catch {
    throw new ApiError(0, "Cannot reach the server. Check your connection.");
  }
  if (res.status === 401) {
    tokenStore.clear();
    onUnauthorized();
  }
  if (!res.ok) {
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(res.status, messageFrom(body, res.status), res.headers.get("X-Request-ID") ?? undefined);
  }
  const match = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "");
  return { blob: await res.blob(), filename: match?.[1] ?? "docflow-documents.csv" };
}

const json = (body: unknown): RequestInit => ({ method: "POST", body: JSON.stringify(body) });

export const api = {
  login: (email: string, password: string) =>
    request<{ access_token: string; expires_in: number }>("/auth/login", json({ email, password })),
  me: () => request<User>("/auth/me"),
  stats: () => request<Stats>("/dashboard/stats"),
  activity: (limit = 20) => request<AuditEvent[]>(`/dashboard/activity?limit=${limit}`),
  documents: (params: Record<string, string | number | undefined>) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") qs.set(k, String(v));
    return request<DocumentPage>(`/documents?${qs.toString()}`);
  },
  document: (id: string) => request<DocumentDetail>(`/documents/${encodeURIComponent(id)}`),
  documentAudit: (id: string) => request<AuditEvent[]>(`/documents/${encodeURIComponent(id)}/audit`),
  upload: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<DocumentSummary>("/documents", { method: "POST", body: fd }, newIdempotencyKey());
  },
  review: (id: string, body: ReviewRequest, idempotencyKey?: string) =>
    request<DocumentDetail>(`/documents/${encodeURIComponent(id)}/review`, json(body), idempotencyKey),
  logout: () => request<void>("/auth/logout", { method: "POST" }),
  changePassword: (current_password: string, new_password: string) =>
    request<{ access_token: string; expires_in: number }>("/auth/change-password", json({ current_password, new_password })),
  resetPassword: (id: string, new_password: string) =>
    request<User>(`/users/${encodeURIComponent(id)}/reset-password`, json({ new_password })),
  deleteDocument: (id: string, reason: string) =>
    request<void>(`/documents/${encodeURIComponent(id)}?reason=${encodeURIComponent(reason)}`, { method: "DELETE" }),
  exportCsv: exportCsv,
  reprocess: (id: string) =>
    request<DocumentSummary>(`/documents/${encodeURIComponent(id)}/reprocess`, { method: "POST" }),
  queue: () => request<QueueItem[]>("/reviews/queue"),
  anomalies: (level?: string) => request<AnomalyListItem[]>(`/anomalies${level ? `?level=${level}` : ""}`),
  duplicates: () => request<Duplicate[]>("/duplicates"),
  resolveDuplicate: (id: string, status: "confirmed" | "dismissed", comment = "") =>
    request<Duplicate>(`/duplicates/${encodeURIComponent(id)}/resolve`, json({ status, comment })),
  docTypes: () => request<DocTypeSpec[]>("/meta/document-types"),
  fields: () => request<FieldSpec[]>("/meta/fields"),
  users: () => request<User[]>("/users"),
  createUser: (body: { email: string; full_name: string; password: string; role: string }) =>
    request<User>("/users", json(body)),
  deactivateUser: (id: string) => request<User>(`/users/${encodeURIComponent(id)}/deactivate`, { method: "POST" }),

  /** Fetch the original PDF with the auth header and return it as a blob (for the inline viewer). */
  async fileBlob(id: string): Promise<Blob> {
    const token = tokenStore.get();
    let res: Response;
    try {
      res = await fetch(`${BASE}/documents/${encodeURIComponent(id)}/file`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
    } catch {
      throw new ApiError(0, "Cannot reach the server. Check your connection.");
    }
    if (res.status === 401) {
      // Same as every other call: an expired session goes back to sign-in.
      tokenStore.clear();
      onUnauthorized();
      throw new ApiError(401, "Your session has ended. Sign in again.");
    }
    if (res.status === 404) throw new ApiError(404, "The original file is not in storage");
    if (!res.ok) throw new ApiError(res.status, "Could not load the original document");
    return new Blob([await res.blob()], { type: "application/pdf" });
  },
};
