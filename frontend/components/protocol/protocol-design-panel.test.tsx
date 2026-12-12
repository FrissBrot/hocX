import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { applyQuickChanges } from "@/lib/documents/simple";
import type { ProtocolDesign } from "@/lib/documents/api";
import { ProtocolDesignPanel } from "./protocol-design-panel";

const api = vi.hoisted(() => ({
  studioApi: { protocolDesign: vi.fn(), applyProtocolDesign: vi.fn(), exampleThumbnailUrl: (key: string) => `/thumb/${key}` },
  previewDocument: vi.fn(),
}));
vi.mock("@/lib/documents/api", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/documents/api")>()), ...api }));

function design(overrides: Partial<ProtocolDesign> = {}): ProtocolDesign {
  return {
    protocol_id: "p1",
    session_template: { id: "s1", name: "Vorstand" },
    design: {
      document_type: "protocol",
      template_id: "d1",
      template_name: "Gemeinsam",
      template_origin: "tenant",
      template_system_key: null,
      source: "protocol_template",
      owned: false,
      used_in: [{ id: "s1", name: "Vorstand" }, { id: "s2", name: "TK" }],
      editable: true,
    },
    draft: "none",
    can_apply: true,
    can_customize: true,
    content: {
      schema_version: 1,
      masters: [{ id: "default" }],
      body: [
        { id: "title", type: "text", role: "title", content: { default: [{ t: "text", v: "Protokoll" }] } },
        { id: "todos", type: "data_block", component: "todo_table" },
      ],
      settings: { brand_overrides: {} },
    } as never,
    sections: [
      { id: "title", block: "title", enabled: true },
      { id: "todos", block: "todos", enabled: true },
    ],
    styles: ["alpin", "kreide"],
    brand_name: "Organisation Muster",
    brand_colors: ["#174B7A", "#4F6D7A"],
    ...overrides,
  };
}

describe("ProtocolDesignPanel (Designer D4)", () => {
  beforeEach(() => {
    api.studioApi.protocolDesign.mockReset();
    api.studioApi.applyProtocolDesign.mockReset();
    api.previewDocument.mockReset().mockResolvedValue({ pages: ["data:image/png;base64,AA=="] });
  });

  it("applies style, colour and sections to the shared design and names the other session templates", async () => {
    api.studioApi.protocolDesign.mockResolvedValue(design());
    api.studioApi.applyProtocolDesign.mockResolvedValue(design());
    render(<ProtocolDesignPanel protocolId="p1" onClose={() => undefined} />);

    const apply = await screen.findByRole("button", { name: "So übernehmen" });
    expect(apply).toBeDisabled();
    expect(screen.getByRole("link", { name: "TK" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("radio", { name: /Alpin/ }));
    fireEvent.click(screen.getByRole("radio", { name: "#4f6d7a" }));
    fireEvent.click(screen.getByRole("button", { name: "Pendenzen", pressed: true }));
    expect(screen.getByRole("button", { name: "Pendenzen", pressed: false })).toBeInTheDocument();

    fireEvent.click(apply);
    await waitFor(() => expect(api.studioApi.applyProtocolDesign).toHaveBeenCalled());
    expect(api.studioApi.applyProtocolDesign).toHaveBeenCalledWith("p1", {
      template_id: "d1",
      scope: "design",
      changes: { appearance_base: "alpin", primary: "#4f6d7a", sections: { todos: false } },
      copy_name: null,
    });
    // Vorschau mit dem echten Protokoll und dem geänderten Stand
    await waitFor(() => expect(api.previewDocument).toHaveBeenCalledWith(expect.objectContaining({ protocol_id: "p1", data_mode: "data" }), 1, expect.anything()));
  });

  it("only offers the copy for this session template without the right to change a shared design", async () => {
    api.studioApi.protocolDesign.mockResolvedValue(design({ can_apply: false }));
    api.studioApi.applyProtocolDesign.mockResolvedValue(design({ can_apply: true, can_customize: false }));
    render(<ProtocolDesignPanel protocolId="p1" onClose={() => undefined} />);

    await screen.findByText(/deine Änderung gilt deshalb als eigene Kopie für «Vorstand»/);
    expect(screen.queryByRole("radiogroup", { name: "Wo soll die Änderung gelten?" })).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: /Kreide/ }));
    fireEvent.click(screen.getByRole("button", { name: "So übernehmen" }));
    await waitFor(() => expect(api.studioApi.applyProtocolDesign).toHaveBeenCalledWith("p1", expect.objectContaining({ scope: "session", copy_name: expect.stringContaining("Vorstand") })));
  });

  it("blocks applying to the shared design while someone else has an open draft", async () => {
    api.studioApi.protocolDesign.mockResolvedValue(design({ draft: "foreign", can_apply: false }));
    render(<ProtocolDesignPanel protocolId="p1" onClose={() => undefined} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("offener Entwurf einer anderen Person");
  });

  it("warns that someone else changed the own draft and blocks applying to the shared design", async () => {
    api.studioApi.protocolDesign.mockResolvedValue(design({ draft: "shared", can_apply: false }));
    render(<ProtocolDesignPanel protocolId="p1" onClose={() => undefined} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("hat inzwischen auch jemand anderes geändert");
  });
});

describe("applyQuickChanges", () => {
  it("sets primary and heading colour like the simple mode and toggles sections", () => {
    const content = design().content;
    const changed = applyQuickChanges(content, { primary: "#2f5f9e", sections: { todos: false } });
    expect(changed.settings.brand_overrides).toMatchObject({ primary: "#2f5f9e", heading: "#2f5f9e" });
    expect(changed.body.find((node) => node.id === "todos")?.enabled).toBe(false);
    expect(content.body.find((node) => node.id === "todos")?.enabled).toBeUndefined();
  });
});
