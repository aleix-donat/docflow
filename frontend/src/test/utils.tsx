import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import { App } from "../App";
import type { DocumentDetail, Stats, User } from "../api/types";
import { AuthProvider } from "../auth/AuthContext";

export const reviewer: User = {
  id: "u1",
  email: "rev@demo.local",
  full_name: "Rev",
  role: "reviewer",
  is_active: true,
  org_id: "o1",
};

export const admin: User = { ...reviewer, id: "u0", email: "admin@demo.local", full_name: "Admin", role: "admin" };
export const uploader: User = { ...reviewer, id: "u2", email: "up@demo.local", full_name: "Up", role: "uploader" };

type Handler = (init: RequestInit | undefined, url: string) => { status?: number; body?: unknown } | undefined;

/** Mock fetch: routes are "METHOD /path-prefix" -> handler. Unmatched calls fail the test loudly. */
export function mockApi(routes: Record<string, Handler | { status?: number; body?: unknown }>) {
  const calls: { method: string; url: string; body: unknown; key: string | null }[] = [];
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const method = (init?.method ?? "GET").toUpperCase();
    const path = url.replace(/^\/api\/v1/, "");
    let body: unknown = init?.body;
    if (typeof body === "string") body = JSON.parse(body);
    calls.push({ method, url: path, body, key: new Headers(init?.headers).get("Idempotency-Key") });
    const key = Object.keys(routes)
      .filter((k) => {
        const [m, p] = k.split(" ");
        return m === method && path.startsWith(p!);
      })
      .sort((a, b) => b.length - a.length)[0];
    if (!key) throw new Error(`Unmocked request: ${method} ${path}`);
    const route = routes[key]!;
    const res = typeof route === "function" ? route(init, path) : route;
    if (res?.status === 204) return new Response(null, { status: 204 }); // a 204 cannot carry a body
    return new Response(JSON.stringify(res?.body ?? {}), {
      status: res?.status ?? 200,
      headers: { "Content-Type": "application/json", "X-Request-ID": "req-1" },
    });
  });
  return { spy, calls };
}

export function renderApp(path: string, { loggedIn = true } = {}) {
  if (loggedIn) sessionStorage.setItem("docflow.token", "test-token");
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

export const stats: Stats = {
  total_documents: 12,
  by_status: { queued: 1, processing: 0, needs_review: 4, approved: 5, rejected: 1, failed: 1 },
  by_type: { invoice: 8, receipt: 2, contract: 2 },
  needs_review: 4,
  failed: 1,
  validation_errors: 3,
  validation_warnings: 6,
  open_anomalies_by_level: { low: 1, medium: 2, high: 1 },
  open_duplicates: 2,
  uploads_last_14_days: Array.from({ length: 14 }, (_, i) => ({ date: `2026-12-${String(i + 1).padStart(2, "0")}`, count: i % 3 })),
  tokens_used: { input: 12345, output: 2345 },
  decisions_last_14_days: Array.from({ length: 14 }, (_, i) => ({
    date: `2026-12-${String(i + 1).padStart(2, "0")}`,
    approved: i % 2,
    rejected: 0,
  })),
  value_by_currency: [
    { status: "needs_review", currency: "EUR", count: 4, total: "4840.00" },
    { status: "approved", currency: "EUR", count: 5, total: "6050.50" },
  ],
};

export function detail(overrides: Partial<DocumentDetail> = {}): DocumentDetail {
  return {
    id: "d1",
    original_filename: "northwind-invoice.pdf",
    status: "needs_review",
    document_type: "invoice",
    size_bytes: 20480,
    page_count: 1,
    review_reasons: ["validation_errors"],
    failure_reason: null,
    created_at: "2026-12-10T10:00:00Z",
    updated_at: "2026-12-10T10:01:00Z",
    version: 3,
    sha256: "a".repeat(64),
    is_scanned: false,
    text_chars: 640,
    uploaded_by_email: "up@demo.local",
    classification: {
      id: "c1",
      document_type: "invoice",
      confidence: 0.97,
      rationale: "Has invoice number",
      source: "ai",
      is_current: true,
      created_at: "2026-12-10T10:01:00Z",
    },
    classification_history: [],
    extraction: {
      id: "e1",
      version: 1,
      source: "ai",
      model: "claude-opus-5-5",
      input_tokens: 1200,
      output_tokens: 300,
      llm_notes: null,
      created_at: "2026-12-10T10:01:00Z",
      fields: [
        { name: "supplier_name", label: "Supplier", value: "Northwind", raw_value: "Northwind", confidence: 0.98, status: "extracted", note: null },
        { name: "total_amount", label: "Total", value: "1250.00", raw_value: "1250.00", confidence: 0.6, status: "uncertain", note: "low_confidence" },
      ],
    },
    extraction_versions: 1,
    validation_results: [
      { id: "v1", rule_code: "total_mismatch", severity: "error", field: "total_amount", message: "Subtotal + tax does not equal total" },
    ],
    anomalies: [
      { id: "a1", kind: "possible_prompt_injection", level: "high", explanation: "Document contains instructions", details: {} },
    ],
    duplicates: [],
    reviews: [],
    jobs: [],
    blocking_issues: ["1 validation error(s)"],
    expected_fields: ["supplier_name", "total_amount"],
    ...overrides,
  };
}

export const docTypes = [{ type: "invoice", fields: ["supplier_name", "total_amount"], mandatory: ["supplier_name"] }];
export const fieldSpecs = [
  { name: "supplier_name", label: "Supplier", kind: "text", description: "" },
  { name: "total_amount", label: "Total", kind: "amount", description: "" },
];
