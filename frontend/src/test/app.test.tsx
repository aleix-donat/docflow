import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { api, retry } from "../api/client";
import { admin, detail, docTypes, fieldSpecs, mockApi, renderApp, reviewer, stats, uploader } from "./utils";

const base = {
  "GET /auth/me": { body: reviewer },
  "GET /dashboard/activity": { body: [] },
  "GET /meta/document-types": { body: docTypes },
  "GET /meta/fields": { body: fieldSpecs },
  "GET /documents/d1/audit": { body: [] },
  // The navigation counts and the dashboard's "next up" list read these on every page.
  "GET /dashboard/stats": { body: stats },
  "GET /reviews/queue": { body: [] },
};

describe("authentication", () => {
  it("redirects to login and shows a server error on bad credentials", async () => {
    mockApi({ "POST /auth/login": { status: 401, body: { detail: "Invalid email or password" } } });
    renderApp("/", { loggedIn: false });
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Email"), "x@y.z");
    await user.type(screen.getByLabelText("Password"), "wrong");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Invalid email or password")).toBeInTheDocument();
    expect(sessionStorage.getItem("docflow.token")).toBeNull();
  });

  it("validates the sign-in form itself, in English, without calling the API", async () => {
    const { calls } = mockApi({});
    renderApp("/", { loggedIn: false });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Enter a valid email address.")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Email"), "x@y.z");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Enter your password.")).toBeInTheDocument();
    expect(calls.some((c) => c.url.includes("/auth/login"))).toBe(false);
  });

  it("logs in and lands on the dashboard", async () => {
    mockApi({ ...base, "POST /auth/login": { body: { access_token: "tok", expires_in: 3600 } }, "GET /dashboard/stats": { body: stats } });
    renderApp("/login", { loggedIn: false });
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Email"), reviewer.email);
    await user.type(screen.getByLabelText("Password"), "Correct-Horse-42");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("heading", { name: "Overview" })).toBeInTheDocument();
    expect(sessionStorage.getItem("docflow.token")).toBe("tok");
  });

  it("drops the session when the API returns 401", async () => {
    mockApi({ "GET /auth/me": { status: 401, body: { detail: "Not authenticated" } } });
    renderApp("/");
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(sessionStorage.getItem("docflow.token")).toBeNull();
  });

  it("keeps the session when the server fails for another reason", async () => {
    mockApi({ "GET /auth/me": { status: 503, body: { detail: "database unavailable" } } });
    renderApp("/");
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(sessionStorage.getItem("docflow.token")).not.toBeNull();
  });
});

describe("dashboard", () => {
  it("shows a loading state, then real statistics", async () => {
    mockApi({ ...base, "GET /dashboard/stats": { body: stats } });
    renderApp("/");
    expect(screen.getByRole("status")).toHaveTextContent(/Checking session|Loading/);
    expect(await screen.findByText("Possible duplicates")).toBeInTheDocument();
    expect(screen.getByText("12")).toBeInTheDocument();
    expect(screen.getByText((12345).toLocaleString("en-US"))).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /Uploads per day/ })).toBeInTheDocument();
  });

  it("shows an error with retry when the API fails", async () => {
    let fail = true;
    mockApi({
      ...base,
      "GET /dashboard/stats": () => (fail ? { status: 500, body: { detail: "Internal server error" } } : { body: stats }),
    });
    renderApp("/");
    expect(await screen.findByRole("alert")).toHaveTextContent("Internal server error");
    fail = false;
    await userEvent.setup().click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Possible duplicates")).toBeInTheDocument();
  });
});

describe("documents", () => {
  const page = {
    items: [
      { ...detail(), id: "d1" },
      { ...detail(), id: "d2", original_filename: "broken.pdf", status: "failed", failure_reason: "The PDF is malformed" },
    ],
    total: 2,
    page: 1,
    page_size: 20,
  };

  it("lists documents with status and failure reasons", async () => {
    mockApi({ ...base, "GET /documents?": { body: page } });
    renderApp("/documents");
    expect(await screen.findByText("northwind-invoice.pdf")).toBeInTheDocument();
    expect(screen.getByText("The PDF is malformed")).toBeInTheDocument();
    expect(screen.getAllByText("Failed").length).toBeGreaterThan(0);
  });

  it("uploads a PDF, rejects a non-PDF client-side and reports server errors", async () => {
    const { calls } = mockApi({
      ...base,
      "GET /documents?": { body: { items: [], total: 0, page: 1, page_size: 20 } },
      "POST /documents": (init) => {
        const file = (init?.body as FormData).get("file") as File;
        return file.name === "bad.pdf"
          ? { status: 422, body: { detail: "The PDF is malformed or corrupted and cannot be read" } }
          : { status: 202, body: { ...detail(), status: "queued" } };
      },
    });
    renderApp("/documents");
    await screen.findByText("No documents yet");
    const input = screen.getByTestId("file-input");
    const user = userEvent.setup({ applyAccept: false });
    await user.upload(input, [
      new File(["%PDF-1.7"], "good.pdf", { type: "application/pdf" }),
      new File(["MZ"], "virus.exe", { type: "application/octet-stream" }),
      new File(["%PDF-1.7"], "bad.pdf", { type: "application/pdf" }),
    ]);
    expect(await screen.findByText("Uploaded and queued for processing")).toBeInTheDocument();
    expect(screen.getByText("Only PDF files are accepted")).toBeInTheDocument();
    expect(screen.getByText(/malformed or corrupted/)).toBeInTheDocument();
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(2); // the .exe never left the browser
    const keys = calls.filter((c) => c.method === "POST").map((c) => c.key);
    expect(keys.every((k) => k && /^[0-9a-f-]{36}$/.test(k))).toBe(true);
    expect(new Set(keys).size).toBe(2); // one key per upload, never shared between files
  });
});

describe("idempotent requests", () => {
  it("re-sends a keyed request with the same key when the answer is lost, and only once it fails twice gives up", async () => {
    retry.delayMs = 1;
    const seen: (string | null)[] = [];
    let failures = 1; // how many of the next attempts lose their answer
    vi.spyOn(globalThis, "fetch").mockImplementation(async (_url, init) => {
      seen.push(new Headers(init?.headers).get("Idempotency-Key"));
      if (failures-- > 0) throw new TypeError("network down");
      return new Response(JSON.stringify({ id: "d1" }), { status: 202, headers: { "Content-Type": "application/json" } });
    });
    const doc = await api.upload(new File(["%PDF-1.7"], "a.pdf", { type: "application/pdf" }));
    expect(doc).toMatchObject({ id: "d1" });
    expect(seen).toHaveLength(2);
    expect(seen[0]).toBeTruthy();
    expect(seen[1]).toBe(seen[0]);

    failures = 99; // every attempt fails now
    seen.length = 0;
    await expect(api.upload(new File(["%PDF-1.7"], "b.pdf", { type: "application/pdf" }))).rejects.toThrow(/Cannot reach/);
    expect(seen).toHaveLength(retry.attempts);
  });

  it("never re-sends a request that carries no key", async () => {
    retry.delayMs = 1;
    const spy = vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("network down"));
    await expect(api.reprocess("d1")).rejects.toThrow(/Cannot reach/);
    expect(spy).toHaveBeenCalledTimes(1);
  });

  it("reuses the review key when the same decision is retried after an error and uses a new one after a change", async () => {
    let fail = true;
    const { calls } = mockApi({
      ...base,
      "GET /documents/d1": { body: detail() },
      "POST /documents/d1/review": () =>
        fail
          ? { status: 500, body: { detail: "boom" } }
          : { body: detail({ version: 4, blocking_issues: [], validation_results: [] }) },
    });
    renderApp("/documents/d1");
    const user = userEvent.setup();
    const total = await screen.findByLabelText("Total");
    await user.clear(total);
    await user.type(total, "1210.00");
    await user.click(screen.getByRole("button", { name: /Save corrections/ }));
    await screen.findByText("boom");
    await user.click(screen.getByRole("button", { name: /Save corrections/ }));
    await user.clear(total);
    await user.type(total, "1211.00");
    fail = false;
    await user.click(screen.getByRole("button", { name: /Save corrections/ }));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(3));
    const keys = calls.filter((c) => c.method === "POST").map((c) => c.key);
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]); // same decision, same key
    expect(keys[2]).not.toBe(keys[0]); // changed decision, new key
  });
});

describe("document detail & review", () => {
  it("shows extracted data, uncertainty, validation and anomalies", async () => {
    mockApi({ ...base, "GET /documents/d1": { body: detail() } });
    renderApp("/documents/d1");
    expect(await screen.findByRole("heading", { name: "northwind-invoice.pdf" })).toBeInTheDocument();
    expect(screen.getByText("Approval blocked")).toBeInTheDocument();
    expect(screen.getByText("Subtotal + tax does not equal total")).toBeInTheDocument();
    expect(screen.getByText("Possible prompt injection")).toBeInTheDocument();
    expect(await screen.findByLabelText("Total")).toHaveValue("1250.00");
    expect(screen.getByText("Uncertain")).toBeInTheDocument();
  });

  it("saves corrections with the expected version before approval is allowed", async () => {
    const { calls } = mockApi({
      ...base,
      "GET /documents/d1": { body: detail() },
      "POST /documents/d1/review": {
        body: detail({ version: 4, blocking_issues: [], validation_results: [] }),
      },
    });
    renderApp("/documents/d1");
    const user = userEvent.setup();
    const total = await screen.findByLabelText("Total");
    await user.clear(total);
    await user.type(total, "1210.00");
    // approving is only possible once the corrections are saved and their effects visible
    expect(screen.getByRole("button", { name: /Approve/ })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: /Save corrections/ }));
    await waitFor(() => expect(screen.queryByText("Approval blocked")).not.toBeInTheDocument());
    const review = calls.find((c) => c.method === "POST");
    expect(review?.body).toMatchObject({ action: "save", expected_version: 3, corrections: { total_amount: "1210.00" } });
    expect(screen.getByRole("button", { name: /Approve/ })).toBeEnabled();
  });

  it("shows the server's reason when approval is blocked", async () => {
    mockApi({
      ...base,
      "GET /documents/d1": { body: detail() },
      "POST /documents/d1/review": { status: 422, body: { detail: "Cannot approve while blocking issues remain" } },
    });
    renderApp("/documents/d1");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /Approve/ }));
    expect(await screen.findByText("Cannot approve while blocking issues remain")).toBeInTheDocument();
  });

  it("requires a comment before rejecting", async () => {
    const { calls } = mockApi({ ...base, "GET /documents/d1": { body: detail() } });
    renderApp("/documents/d1");
    await userEvent.setup().click(await screen.findByRole("button", { name: /Reject/ }));
    expect(await screen.findByText(/explain why/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("shows a not-found state for inaccessible documents", async () => {
    mockApi({ ...base, "GET /documents/zz": { status: 404, body: { detail: "Document not found" } } });
    renderApp("/documents/zz");
    expect(await screen.findByText("Document not found")).toBeInTheDocument();
  });

  it("shows processing failures clearly", async () => {
    mockApi({
      ...base,
      "GET /documents/d1": { body: detail({ status: "failed", failure_reason: "AI service unreachable or timed out", blocking_issues: [] }) },
    });
    renderApp("/documents/d1");
    const alert = await screen.findByText("Processing failed");
    expect(within(alert.closest(".alert") as HTMLElement).getByText(/AI service unreachable/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reprocess" })).toBeInTheDocument();
  });
});

describe("redesign behaviour", () => {
  it("shows supplier and amount in the list and sorts by amount through the API", async () => {
    const { calls } = mockApi({
      ...base,
      "GET /documents?": {
        body: { items: [{ ...detail(), supplier_name: "Northwind", total_amount: "1250.00", currency: "EUR" }], total: 1, page: 1, page_size: 20 },
      },
    });
    renderApp("/documents");
    expect(await screen.findByText("Northwind")).toBeInTheDocument();
    expect(screen.getByText("EUR")).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: /Amount/ }));
    await waitFor(() => expect(calls.some((c) => c.url.includes("sort=amount_desc"))).toBe(true));
  });

  it("filters by upload date typed as YYYY-MM-DD and rejects other formats", async () => {
    const { calls } = mockApi({
      ...base,
      "GET /documents?": { body: { items: [], total: 0, page: 1, page_size: 20 } },
    });
    renderApp("/documents");
    const user = userEvent.setup();
    await screen.findByText("Uploaded from");
    const fromInput = screen.getAllByPlaceholderText("YYYY-MM-DD")[0]!;
    await user.type(fromInput, "11/12/2026");
    expect(await screen.findByText("Use the format YYYY-MM-DD.")).toBeInTheDocument();
    await user.clear(fromInput);
    await user.type(fromInput, "2026-12-11");
    await waitFor(() => expect(calls.some((c) => c.url.includes("date_from=2026-12-11"))).toBe(true));
  });

  it("asks for a reason in a dialog before dismissing a duplicate", async () => {
    const dup = {
      id: "x1",
      document_id: "d1",
      candidate_document_id: "d9",
      candidate_filename: "older-invoice.pdf",
      score: 0.9,
      signals: [{ code: "same_number", strength: "strong" as const, weight: 0.6, description: "Same invoice number" }],
      reason: "Same invoice number",
      status: "open" as const,
      created_at: "2026-12-10T10:00:00Z",
    };
    const { calls } = mockApi({
      ...base,
      "GET /documents/d1": { body: detail({ duplicates: [dup] }) },
      "POST /duplicates/x1/resolve": { body: { ...dup, status: "dismissed" } },
    });
    renderApp("/documents/d1");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Not a duplicate" }));
    const dialog = await screen.findByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: "Not a duplicate" });
    expect(confirm).toBeDisabled(); // a reason is mandatory
    await user.type(within(dialog).getByLabelText(/explain why/), "Different billing period");
    await user.click(confirm);
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual({ status: "dismissed", comment: "Different billing period" }));
  });

  it("confirms reprocessing in a dialog instead of a browser prompt", async () => {
    const { calls } = mockApi({
      ...base,
      "GET /documents/d1": { body: detail({ status: "failed", failure_reason: "Timeout", blocking_issues: [] }) },
      "POST /documents/d1/reprocess": { status: 202, body: { ...detail(), status: "queued" } },
    });
    renderApp("/documents/d1");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Reprocess" }));
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Reprocess" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/reprocess"))).toBe(true));
    expect(await screen.findByText("Sent for reprocessing")).toBeInTheDocument();
  });

  it("shows extracted value per currency on the dashboard without mixing currencies", async () => {
    mockApi({ ...base });
    renderApp("/");
    expect(await screen.findByRole("heading", { name: "Value by currency" })).toBeInTheDocument();
    expect(screen.getAllByText((4840).toLocaleString("en-US", { minimumFractionDigits: 2 })).length).toBeGreaterThan(0);
  });
});

describe("review queue", () => {
  it("lists documents with issue counts", async () => {
    mockApi({
      ...base,
      "GET /reviews/queue": {
        body: [{ ...detail(), error_count: 2, warning_count: 1, anomaly_count: 1, duplicate_count: 0, priority: 5 }],
      },
    });
    renderApp("/review");
    expect(await screen.findByText("northwind-invoice.pdf")).toBeInTheDocument();
    expect(screen.getByText("Validation errors")).toBeInTheDocument();
  });

  it("handles network failure", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) return new Response(JSON.stringify(reviewer), { status: 200 });
      throw new TypeError("Failed to fetch");
    });
    renderApp("/review");
    expect(await screen.findByText(/Cannot reach the server/)).toBeInTheDocument();
  });
});

describe("account and data tools", () => {
  const list = { "GET /documents?": { body: { items: [], total: 0, page: 1, page_size: 20 } } };

  it("signing out asks the server to end the sessions, then clears the local one", async () => {
    const { calls } = mockApi({ ...base, ...list, "POST /auth/logout": { status: 204 } });
    renderApp("/documents");
    await userEvent.setup().click(await screen.findByRole("button", { name: "Sign out" }));
    await screen.findByRole("heading", { name: /sign in/i });
    expect(calls.some((c) => c.method === "POST" && c.url === "/auth/logout")).toBe(true);
    expect(sessionStorage.getItem("docflow.token")).toBeNull();
  });

  it("changes the password after checking the form itself, and keeps the session with the new token", async () => {
    const { calls } = mockApi({
      ...base,
      ...list,
      "POST /auth/change-password": { body: { access_token: "fresh-token", expires_in: 3600 } },
    });
    renderApp("/documents");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Change password" }));
    const dialog = await screen.findByRole("dialog");
    const fill = async (label: string, value: string) => user.type(within(dialog).getByLabelText(new RegExp(`^${label}`)), value);
    await user.click(within(dialog).getByRole("button", { name: "Change password" }));
    expect(await within(dialog).findByText("Enter your current password.")).toBeInTheDocument();
    await fill("Current password", "Old-Password-1");
    await fill("New password", "short");
    await user.click(within(dialog).getByRole("button", { name: "Change password" }));
    expect(await within(dialog).findByText(/at least 12 characters\./)).toBeInTheDocument();
    await user.clear(within(dialog).getByLabelText(/^New password/));
    await fill("New password", "Brand-New-Secret-9");
    await fill("Repeat the new password", "Brand-New-Secret-0");
    await user.click(within(dialog).getByRole("button", { name: "Change password" }));
    expect(await within(dialog).findByText("The two new passwords do not match.")).toBeInTheDocument();
    expect(calls.some((c) => c.url === "/auth/change-password")).toBe(false); // nothing was sent so far
    await user.clear(within(dialog).getByLabelText("Repeat the new password"));
    await fill("Repeat the new password", "Brand-New-Secret-9");
    await user.click(within(dialog).getByRole("button", { name: "Change password" }));
    await screen.findByText("Password changed");
    expect(calls.find((c) => c.url === "/auth/change-password")?.body).toEqual({
      current_password: "Old-Password-1",
      new_password: "Brand-New-Secret-9",
    });
    expect(sessionStorage.getItem("docflow.token")).toBe("fresh-token");
  });

  it("shows the server's reason when the current password is wrong and stays signed in", async () => {
    mockApi({ ...base, ...list, "POST /auth/change-password": { status: 422, body: { detail: "The current password is incorrect" } } });
    renderApp("/documents");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Change password" }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText("Current password"), "Wrong-One-123");
    await user.type(within(dialog).getByLabelText(/^New password/), "Brand-New-Secret-9");
    await user.type(within(dialog).getByLabelText("Repeat the new password"), "Brand-New-Secret-9");
    await user.click(within(dialog).getByRole("button", { name: "Change password" }));
    expect(await within(dialog).findByText("The current password is incorrect")).toBeInTheDocument();
    expect(sessionStorage.getItem("docflow.token")).toBe("test-token");
  });

  it("exports the CSV with the current filters, for reviewers only", async () => {
    URL.createObjectURL = vi.fn(() => "blob:csv");
    URL.revokeObjectURL = vi.fn();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const { calls } = mockApi({ ...base, ...list, "GET /documents/export.csv": { body: "id,file_name" } });
    renderApp("/documents?status=approved&q=acme");
    await userEvent.setup().click(await screen.findByRole("button", { name: /Export CSV/ }));
    await screen.findByText("CSV downloaded");
    const call = calls.find((c) => c.url.startsWith("/documents/export.csv"));
    expect(call?.url).toContain("status=approved");
    expect(call?.url).toContain("q=acme");
    expect(click).toHaveBeenCalledTimes(1);
    click.mockRestore();
  });

  it("does not offer the export to uploaders", async () => {
    mockApi({ ...base, ...list, "GET /auth/me": { body: uploader } });
    renderApp("/documents");
    await screen.findByText("No documents yet");
    expect(screen.queryByRole("button", { name: /Export CSV/ })).not.toBeInTheDocument();
  });

  it("reports an export the server refuses", async () => {
    mockApi({ ...base, ...list, "GET /documents/export.csv": { status: 422, body: { detail: "12,000 documents match; narrow the filters" } } });
    renderApp("/documents");
    await userEvent.setup().click(await screen.findByRole("button", { name: /Export CSV/ }));
    expect(await screen.findByText(/narrow the filters/)).toBeInTheDocument();
  });

  it("lets only an admin delete a document, and only with a reason", async () => {
    const { calls } = mockApi({
      ...base,
      ...list,
      "GET /auth/me": { body: admin },
      "GET /documents/d1": { body: detail() },
      "DELETE /documents/d1": { status: 204 },
    });
    renderApp("/documents/d1");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /^Delete/ }));
    const dialog = await screen.findByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: "Delete permanently" });
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText("Why is it being deleted?"), "no");
    expect(confirm).toBeDisabled(); // shorter than the 5 characters the server needs
    await user.type(within(dialog).getByLabelText("Why is it being deleted?"), " longer reason");
    await user.click(confirm);
    await screen.findByText("Document deleted");
    const del = calls.find((c) => c.method === "DELETE");
    expect(decodeURIComponent(del?.url ?? "")).toBe("/documents/d1?reason=no longer reason");
  });

  it("does not show Delete to reviewers", async () => {
    mockApi({ ...base, ...list, "GET /documents/d1": { body: detail() } });
    renderApp("/documents/d1");
    await screen.findByRole("heading", { name: "northwind-invoice.pdf" });
    expect(screen.queryByRole("button", { name: /^Delete/ })).not.toBeInTheDocument();
  });

  it("resets a colleague's password after checking the new one", async () => {
    const colleague = { ...uploader, id: "u9", email: "colleague@demo.local", full_name: "Colleague" };
    const { calls } = mockApi({
      ...base,
      "GET /auth/me": { body: admin },
      "GET /users": { body: [admin, colleague] },
      "POST /users/u9/reset-password": { body: colleague },
    });
    renderApp("/users");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Reset password" }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(/^New password/), "weak");
    await user.click(within(dialog).getByRole("button", { name: "Reset password" }));
    expect(await within(dialog).findByText(/at least 12 characters/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    await user.clear(within(dialog).getByLabelText(/^New password/));
    await user.type(within(dialog).getByLabelText(/^New password/), "Temporary-Pass-77");
    await user.click(within(dialog).getByRole("button", { name: "Reset password" }));
    await screen.findByText("Password reset for colleague@demo.local");
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ new_password: "Temporary-Pass-77" });
  });
});
