import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

import type { CloudNode } from "@/lib/files/file-import";

import { ImportCloudTree } from "./import-cloud-tree";

function node(ref: string, name: string, extra: Partial<CloudNode> = {}): CloudNode {
  return {
    ref, name, kind: "folder", size: null, modified_at: null, child_count: null, available: true, requires_tier: null,
    selectable: true, label_key: null, file_kind: null, ...extra,
  };
}

describe("ImportCloudTree", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
  });

  it("filtert geladene Ordner per Tastatur, ohne den Anbieter abzufragen", async () => {
    browserApiFetchMock.mockImplementation(async (_raw: unknown, init?: { body?: string }) => {
      const { ref } = JSON.parse(init?.body ?? "{}") as { ref: string | null };
      if (!ref) return { nodes: [node("me", "OneDrive"), node("docs", "Dokumente")], cursor: null };
      if (ref === "me") return { nodes: [node("f", "Fotos"), node("p", "Protokolle"), node("x", "foto-alt.jpg", { kind: "file", size: 5, file_kind: "image" })], cursor: null };
      if (ref === "f") return { nodes: [node("s", "Sommerlager 2025")], cursor: null };
      throw new Error(String(ref));
    });
    render(<ImportCloudTree jobId="j1" selected={new Map()} onToggle={vi.fn()} onRequestTier={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "OneDrive aufklappen" }));
    fireEvent.click(await screen.findByRole("button", { name: "Fotos aufklappen" }));
    await screen.findByText("Sommerlager 2025");
    const calls = browserApiFetchMock.mock.calls.length;

    const filter = screen.getByRole("textbox", { name: "In geöffneten Ordnern filtern" });
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("");
    // Gross-/Kleinschreibung egal; Treffer behalten ihre übergeordneten Ordner
    fireEvent.change(filter, { target: { value: "  FOTO " } });
    expect(screen.getByRole("checkbox", { name: "OneDrive" })).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "Fotos" })).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "foto-alt.jpg" })).toBeTruthy();
    expect(screen.queryByText("Protokolle")).toBeNull();
    expect(screen.queryByText("Dokumente")).toBeNull();
    // unter einem Treffer bleibt alles sichtbar
    expect(screen.getByRole("checkbox", { name: "Sommerlager 2025" })).toBeTruthy();
    expect(status).toHaveTextContent("2 Treffer in den geöffneten Ordnern");
    expect(filter).toHaveAccessibleDescription("2 Treffer in den geöffneten Ordnern");

    // Treffer tief im Baum: die Ordner darüber bleiben, Geschwister verschwinden
    fireEvent.change(filter, { target: { value: "sommer" } });
    expect(screen.getByRole("checkbox", { name: "Sommerlager 2025" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Fotos zuklappen" })).toBeTruthy();
    expect(screen.queryByText("foto-alt.jpg")).toBeNull();
    expect(status).toHaveTextContent("1 Treffer in den geöffneten Ordnern");

    fireEvent.change(filter, { target: { value: "gibt es nicht" } });
    expect(screen.queryAllByRole("checkbox")).toHaveLength(0);
    expect(status).toHaveTextContent("Kein Treffer in den geöffneten Ordnern.");

    // Escape leert das Feld und reicht die Taste nicht weiter (ein Dialog darüber bliebe offen)
    const escaped = fireEvent.keyDown(filter, { key: "Escape" });
    expect(escaped).toBe(true);
    expect(filter).toHaveValue("");
    expect(screen.getByText("Protokolle")).toBeTruthy();
    expect(screen.getByText("Dokumente")).toBeTruthy();
    expect(status).toHaveTextContent("");

    // Knopf zum Leeren, per Tastatur erreichbar
    fireEvent.change(filter, { target: { value: "proto" } });
    fireEvent.click(screen.getByRole("button", { name: "Filter leeren" }));
    expect(filter).toHaveValue("");
    // gefiltert wird nur lokal
    expect(browserApiFetchMock.mock.calls.length).toBe(calls);
  });

  it("lädt Ebenen nach, wählt und sperrt Kinder eines gewählten Ordners", async () => {
    browserApiFetchMock.mockImplementation(async (raw: unknown, init?: { method?: string; body?: string }) => {
      expect(init?.method).toBe("POST");
      const { ref, cursor } = JSON.parse(init?.body ?? "{}") as { ref: string | null; cursor: string | null };
      const path = `${String(raw)}${ref ? `?ref=${ref}` : ""}${cursor ? `&cursor=${cursor}` : ""}`;
      if (!ref) return { nodes: [node("me", "OneDrive"), node("shared", "Geteilt", { selectable: false, available: false, requires_tier: "extended" })], cursor: null };
      if (path.includes("ref=me") && path.includes("cursor=")) return { nodes: [node("item:d:2", "b.jpg", { kind: "file", size: 10, file_kind: "image" })], cursor: null };
      if (path.includes("ref=me")) return { nodes: [node("item:d:1", "Fotos")], cursor: "next-page" };
      throw new Error(path);
    });
    const selected = new Map<string, CloudNode>();
    const onToggle = vi.fn((item: CloudNode, checked: boolean) => (checked ? selected.set(item.ref, item) : selected.delete(item.ref)));
    const onRequestTier = vi.fn();
    const view = render(<ImportCloudTree jobId="j1" selected={selected} onToggle={onToggle} onRequestTier={onRequestTier} />);

    const expand = await screen.findByRole("button", { name: "OneDrive aufklappen" });
    fireEvent.click(expand);
    expect(expand).toHaveAttribute("aria-expanded", "true");
    await screen.findByText("Fotos");
    fireEvent.click(screen.getByRole("button", { name: "Weitere laden" }));
    await screen.findByText("b.jpg");
    expect(browserApiFetchMock).toHaveBeenCalledWith("/api/cloud-import/jobs/j1/browse", { method: "POST", body: JSON.stringify({ ref: "me", cursor: "next-page" }) });

    // Unterordner melden die Namen der übergeordneten Ordner mit (Pfad in der Seitenleiste)
    fireEvent.click(screen.getByRole("checkbox", { name: "Fotos" }));
    expect(onToggle).toHaveBeenLastCalledWith(expect.objectContaining({ ref: "item:d:1" }), true, ["OneDrive"]);
    selected.delete("item:d:1");
    fireEvent.click(screen.getAllByRole("checkbox")[0]);
    expect(onToggle).toHaveBeenLastCalledWith(expect.objectContaining({ ref: "me" }), true, []);
    view.rerender(<ImportCloudTree jobId="j1" selected={new Map(selected)} onToggle={onToggle} onRequestTier={onRequestTier} />);
    await waitFor(() => expect(screen.getAllByRole("checkbox").slice(1).every((item) => (item as HTMLInputElement).disabled)).toBe(true));

    // Sammelknoten ohne Zugriff: keine Checkbox, aber «Zugriff erlauben»
    fireEvent.click(screen.getByRole("button", { name: "Zugriff erlauben" }));
    expect(onRequestTier).toHaveBeenCalledWith("extended");
  });
});
