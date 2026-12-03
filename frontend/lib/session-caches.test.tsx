// Kontowechsel im selben Tab (Nachtlauf 2026-12-03): Abmelden und abgelaufene Sitzungen führen ohne
// Neuladen zur Anmeldung. Modulweite Zwischenspeicher mit Mandantendaten müssen dabei leer werden,
// sonst sieht das nächste Konto (anderer Mandant, weniger Rechte) die Daten des vorherigen.
import { render, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (url: string, init?: unknown) => api(url, init) };
});
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn(), push: vi.fn(), refresh: vi.fn() }) }));
vi.mock("@/lib/maintenance", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/maintenance")>();
  return { ...actual, useMaintenanceStatus: () => ({ status: null, loaded: true }) };
});
vi.mock("@/lib/webauthn", () => ({
  browserSupportsPasskeys: () => false,
  createPasskeyCredential: vi.fn(),
  getPasskeyAssertion: vi.fn(),
}));
const sources = vi.hoisted(() => vi.fn());
vi.mock("@/lib/documents/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/documents/api")>();
  return { ...actual, fetchSourceOptions: (...args: unknown[]) => sources(...args) };
});

import LoginPage from "@/app/login/page";
import { loadSource } from "@/components/documents/designer/component-params";
import { ChartBlock } from "@/components/protocol/chart-block";
import { useMatchingSources } from "@/components/template/element-editor/table-block-editor";
import { ConnectivityStatus } from "@/components/ui/connectivity-status";
import { DEFAULT_EVENT_FIELD_CONFIG, useEventFieldConfig } from "@/lib/hooks/use-event-field-config";
import { bindSessionCachesToUser, clearSessionCaches, registerSessionCache } from "@/lib/session-caches";
import { useSimilarityGroups } from "@/components/photos/use-similarity-groups";
import { refreshInboxCount, resetInboxStoreForTests, useInboxUnread } from "@/lib/inbox/inbox-store";

type Tenant = "a" | "b";
let tenant: Tenant = "a";

const TODO = { a: "Schlüssel bei Anna Muster holen", b: "Zelt trocknen" };
const LABEL = { a: "Küchenteam Verein A", b: "Fahrdienst Verein B" };

function todo(task: string) {
  return { id: `todo-${task}`, task, todo_status_code: "open", block_title: null };
}

function calls(prefix: string): number {
  return api.mock.calls.filter(([url]) => String(url).startsWith(prefix)).length;
}

beforeEach(() => {
  vi.clearAllMocks();
  clearSessionCaches();
  tenant = "a";
  api.mockImplementation((url: string) => {
    if (url === "/api/event-field-config") {
      return Promise.resolve({ ...DEFAULT_EVENT_FIELD_CONFIG, spezial1_ids: { label: LABEL[tenant], hidden: false } });
    }
    if (url.startsWith("/api/todos")) return Promise.resolve([todo(TODO[tenant])]);
    if (url.startsWith("/api/statistics/overview")) return Promise.resolve(null);
    if (url === "/api/auth/session") return Promise.resolve({ authenticated: false });
    return Promise.resolve(null);
  });
  sources.mockImplementation(() => Promise.resolve([{ value: `liste-${tenant}`, label: `Liste von Verein ${tenant.toUpperCase()}` }]));
});

/** Konto A wird abgemeldet bzw. seine Sitzung läuft ab: die Anmeldeseite erscheint ohne Neuladen. */
function showLoginPage() {
  render(<LoginPage />).unmount();
}

const TODO_FORM = { config: { repeat_source: "todo" } } as unknown as Parameters<typeof useMatchingSources>[0];

describe("Kontowechsel im selben Tab: nach der Anmeldeseite sieht das nächste Konto nichts vom vorherigen", () => {
  it("Feldnamen der Termine", async () => {
    const first = renderHook(() => useEventFieldConfig());
    await waitFor(() => expect(first.result.current.label("spezial1_ids", "Spezial 1")).toBe(LABEL.a));
    first.unmount();

    showLoginPage();
    tenant = "b";

    const second = renderHook(() => useEventFieldConfig());
    await waitFor(() => expect(second.result.current.label("spezial1_ids", "Spezial 1")).toBe(LABEL.b));
    expect(calls("/api/event-field-config")).toBe(2);
  });

  it("Pendenzen in der Vorschau der Vorlagen-Tabelle", async () => {
    const first = renderHook(() => useMatchingSources(TODO_FORM, []));
    await waitFor(() => expect(first.result.current).toHaveLength(1));
    first.unmount();

    showLoginPage();
    tenant = "b";

    const second = renderHook(() => useMatchingSources(TODO_FORM, []));
    await waitFor(() => expect(second.result.current).toHaveLength(1));
    const [item] = second.result.current;
    expect(item.kind === "todo" ? item.todo.task : null).toBe(TODO.b);
    expect(calls("/api/todos")).toBe(2);
  });

  it("Auswahllisten im Dokument-Designer", async () => {
    expect(await loadSource("lists")).toEqual([{ value: "liste-a", label: "Liste von Verein A" }]);

    showLoginPage();
    tenant = "b";

    expect(await loadSource("lists")).toEqual([{ value: "liste-b", label: "Liste von Verein B" }]);
    expect(sources).toHaveBeenCalledTimes(2);
  });

  it("Statistik der Diagramm-Blöcke", async () => {
    const first = render(<ChartBlock config={{}} editable={false} onSave={() => undefined} />);
    await waitFor(() => expect(calls("/api/statistics/overview")).toBe(1));
    first.unmount();

    showLoginPage();

    render(<ChartBlock config={{}} editable={false} onSave={() => undefined} />);
    await waitFor(() => expect(calls("/api/statistics/overview")).toBe(2));
  });
});

describe("Sitzung gehört plötzlich einem anderen Konto (ohne Anmeldeseite)", () => {
  it("verwirft die Zwischenspeicher, sobald die Shell das andere Konto kennt", async () => {
    render(<ConnectivityStatus userId="user-a" />).unmount();
    expect(await loadSource("lists")).toEqual([{ value: "liste-a", label: "Liste von Verein A" }]);

    tenant = "b";
    render(<ConnectivityStatus userId="user-b" />).unmount();

    expect(await loadSource("lists")).toEqual([{ value: "liste-b", label: "Liste von Verein B" }]);
  });

  it("behält sie für dasselbe Konto", async () => {
    render(<ConnectivityStatus userId="user-a" />).unmount();
    await loadSource("lists");
    render(<ConnectivityStatus userId="user-a" />).unmount();
    await loadSource("lists");
    expect(sources).toHaveBeenCalledTimes(1);
  });
});

describe("session-caches", () => {
  it("leert alle angemeldeten Speicher, auch wenn einer scheitert", () => {
    const broken = vi.fn(() => { throw new Error("kaputt"); });
    const reset = vi.fn();
    registerSessionCache(broken);
    registerSessionCache(reset);

    clearSessionCaches();

    expect(broken).toHaveBeenCalledTimes(1);
    expect(reset).toHaveBeenCalledTimes(1);
  });

  it("leert nur bei einem anderen Konto, nicht beim ersten Binden oder ohne Konto", () => {
    const reset = vi.fn();
    registerSessionCache(reset);
    clearSessionCaches();
    reset.mockClear();

    bindSessionCachesToUser("user-a");
    bindSessionCachesToUser("user-a");
    bindSessionCachesToUser(null);
    expect(reset).not.toHaveBeenCalled();

    bindSessionCachesToUser("user-b");
    expect(reset).toHaveBeenCalledTimes(1);
  });

  it("eine Antwort, die noch für das vorherige Konto unterwegs war, füllt den Speicher nicht mehr", async () => {
    let release: (value: unknown) => void = () => undefined;
    api.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    const first = renderHook(() => useEventFieldConfig());
    await waitFor(() => expect(calls("/api/event-field-config")).toBe(1));
    first.unmount();

    clearSessionCaches();
    tenant = "b";
    release({ ...DEFAULT_EVENT_FIELD_CONFIG, spezial1_ids: { label: LABEL.a, hidden: false } });
    await Promise.resolve();

    const second = renderHook(() => useEventFieldConfig());
    await waitFor(() => expect(second.result.current.label("spezial1_ids", "Spezial 1")).toBe(LABEL.b));
  });
});

describe("Nachträge Security-Review (1.12)", () => {
  it("ähnliche Fotos: eine verspätete Antwort des vorherigen Kontos füllt den Speicher nicht", async () => {
    let release: (value: unknown) => void = () => undefined;
    api.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    const first = renderHook(() => useSimilarityGroups("duplicate", "", [], "Fehler"));
    await waitFor(() => expect(calls("/api/files/similarity-groups")).toBe(1));
    first.unmount();

    clearSessionCaches();
    release({ status: "ready", computed_at: null, groups: [{ best_id: "foto-a", images: [{ id: "foto-a" }, { id: "foto-a2" }] }] });
    await Promise.resolve();

    api.mockImplementationOnce(() => Promise.reject(new Error("offline")));
    const second = renderHook(() => useSimilarityGroups("duplicate", "", [], "Fehler"));
    expect(second.result.current.groups).toBeNull();
    await waitFor(() => expect(second.result.current.error).toBe("Fehler"));
    expect(second.result.current.groups).toBeNull();
  });

  it("Glocke: der Zähler des vorherigen Kontos wird verworfen, auch eine Antwort unterwegs", async () => {
    resetInboxStoreForTests();
    api.mockImplementationOnce(() => Promise.resolve({ unread: 7 }));
    await refreshInboxCount();
    const view = renderHook(() => useInboxUnread(false));
    expect(view.result.current.unread).toBe(7);

    let release: (value: unknown) => void = () => undefined;
    api.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    const pending = refreshInboxCount();
    clearSessionCaches();
    await waitFor(() => expect(view.result.current).toEqual({ unread: 0, loaded: false }));
    release({ unread: 9 });
    await pending;
    expect(view.result.current).toEqual({ unread: 0, loaded: false });
    view.unmount();
    resetInboxStoreForTests();
  });

  it("meldet einen Kontowechsel nur bei einem anderen Konto", () => {
    clearSessionCaches();
    expect(bindSessionCachesToUser("user-a")).toBe(false);
    expect(bindSessionCachesToUser("user-a")).toBe(false);
    expect(bindSessionCachesToUser("user-b")).toBe(true);
    expect(bindSessionCachesToUser(null)).toBe(false);
  });
});
