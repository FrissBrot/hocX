import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { nameOnlyParticipants } from "@/lib/participants/name-only";
import type { ProtocolElement, ProtocolSummary } from "@/types/api";

const api = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), back: vi.fn(), refresh: vi.fn() }) }));
vi.mock("@/lib/api/client", () => ({
  ApiError: class ApiError extends Error {},
  browserApiFetch: (url: string, init?: unknown) => api(url, init),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
const confirm = vi.hoisted(() => vi.fn());
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));
vi.mock("@/components/mobile/mobile-shell", () => ({ useMobileSession: () => ({ user: { id: "u-1", display: "Aktuar" } }) }));
vi.mock("@/lib/hooks/use-pdf-export", () => ({ usePdfExport: () => ({ busyByProtocol: {}, openOrGeneratePdf: vi.fn() }) }));
// Live-Ereignisse im Test auslösen: der Editor meldet seine Listener hier an.
const live = vi.hoisted(() => ({
  notes: [] as Array<(event: { session_notes: string }) => void>,
  resync: [] as Array<() => void>,
  markSynced: vi.fn(),
}));
vi.mock("@/lib/hooks/use-protocol-collaboration", () => {
  const subscribe = <T,>(list: T[]) => (listener: T) => {
    list.push(listener);
    return () => {
      list.splice(list.indexOf(listener), 1);
    };
  };
  const collab = {
    status: "live",
    hasOtherActiveEditors: () => false,
    otherPresence: [],
    isLockedByOther: () => false,
    lockField: vi.fn(),
    unlockField: vi.fn(),
    onFieldUpdate: () => () => {},
    onStatusChanged: () => () => {},
    onAgendaChanged: () => () => {},
    onListChanged: () => () => {},
    onStructureChanged: () => () => {},
    onNotesChanged: subscribe(live.notes),
    onResync: subscribe(live.resync),
    beginResync: vi.fn(),
    markSynced: live.markSynced,
    sendFieldUpdate: vi.fn(),
  };
  return { useProtocolCollaboration: () => collab, useFieldLocks: () => ({}) };
});

import { MobileProtocolEditor } from "./mobile-protocol-editor";


Element.prototype.scrollIntoView = vi.fn();

function block(id: string, code: string, config: Record<string, unknown>, extra: Record<string, unknown> = {}) {
  return {
    id, protocol_element_id: "e-1", template_element_block_id: null, element_definition_id: null,
    element_type_id: 1, render_type_id: 1, element_type_code: code, render_type_code: code,
    title_snapshot: code, display_title_snapshot: null, description_snapshot: null, block_title_snapshot: null,
    is_editable_snapshot: true, allows_multiple_values_snapshot: false, sort_index: 0, render_order: null,
    is_required_snapshot: false, is_visible_snapshot: true, export_visible_snapshot: true,
    configuration_snapshot_json: config, text_content: null, ...extra,
  };
}

function renderWith(blocks: ReturnType<typeof block>[], options: { canReadFinances?: boolean; participants?: ReturnType<typeof nameOnlyParticipants> }) {
  api.mockResolvedValue([]);
  const protocol = { id: "p-1", protocol_number: "P-7", title: "Hock", status: "durchgeführt", template_id: "t-1", protocol_date: "2026-11-18" } as unknown as ProtocolSummary;
  const element = {
    id: "e-1", protocol_id: "p-1", template_element_id: null, sort_index: 0, section_name_snapshot: "Traktandum",
    section_order_snapshot: null, is_required_snapshot: false, is_visible_snapshot: true, export_visible_snapshot: true,
    show_when_empty: true, blocks,
  } as unknown as ProtocolElement;
  render(
    <MobileProtocolEditor
      protocol={protocol}
      initialElements={[element]}
      initialTodos={{}}
      initialImages={{}}
      availableParticipants={options.participants ?? []}
      availableAccounts={[]}
      initialFinanceTransactions={{}}
      initialPendingTodos={[]}
      forceReadOnly
      canReadFinances={options.canReadFinances}
    />,
  );
}

// A-2: ohne finances.read fehlen die Konten - kein «Kein Konto ausgewählt» (falsche Anweisung)
it("shows a permission hint instead of a configuration error for finance blocks", () => {
  renderWith([block("b-1", "finance_balance", { finance_account_id: 4 }, { public_reference_ids: { finance_accounts: { "4": "acc-1" } } })], { canReadFinances: false });
  expect(screen.getByText("Kontodaten sind nur mit dem Recht «Kassenbuch ansehen» sichtbar.")).toBeTruthy();
  expect(screen.queryByText(/Kein Konto ausgewählt/)).toBeNull();
});

it("keeps the configuration hint when no account is chosen at all", () => {
  renderWith([block("b-1", "finance_balance", {})], { canReadFinances: false });
  expect(screen.getByText(/Kein Konto ausgewählt/)).toBeTruthy();
});

// A-1: Leser ohne participants.manage bekommen die Namensliste (attendance-roster) statt «0»
it("counts attendance from the name-only roster", () => {
  const roster = nameOnlyParticipants([
    { id: "a", display_name: "Anna", first_name: null, last_name: null },
    { id: "b", display_name: "Ben", first_name: null, last_name: null },
  ]);
  renderWith([block("b-1", "attendance", { attendance_entries: [
    { participant_id: "a", participant_name: "Anna", status: "present" },
    { participant_id: "b", participant_name: "Ben", status: "excused" },
  ] })], { participants: roster });
  expect(screen.getByText("Ben")).toBeTruthy();
  const present = document.querySelector(".mobile-attendance-stat-present strong");
  expect(present?.textContent).toBe("1");
});
