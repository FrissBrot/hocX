import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/api/client")>()), browserApiFetch: api }));

import { UploadTargetFields, useUploadTarget } from "./upload-target-fields";

let captured: ReturnType<typeof useUploadTarget> | null = null;
function Harness() {
  const target = useUploadTarget();
  captured = target;
  return (
    <>
      <button type="button" onClick={() => target.setTargetKind("cycle")}>cycle</button>
      <UploadTargetFields target={target} />
    </>
  );
}

function mockConfigs(configs: unknown[]) {
  api.mockImplementation((url: string) => Promise.resolve(url === "/api/cycle-configs" ? configs : []));
}

describe("Bilder hochladen mit Bezug «Zyklus»", () => {
  beforeEach(() => {
    api.mockReset();
    captured = null;
  });

  it("nimmt bei nur einem Jahreszyklus diesen ohne Auswahl", async () => {
    mockConfigs([{ id: "only", name: "Scharjahr", is_primary: true }]);
    render(<Harness />);
    fireEvent.click(screen.getByRole("button", { name: "cycle" }));
    await waitFor(() => expect(captured?.selectedCycleConfigId).toBe("only"));
    expect(screen.queryByText("Zyklus wählen…")).toBeNull();
    expect(captured?.incomplete).toBe(false);
    const body = new FormData();
    captured!.appendTo(body);
    expect(body.get("cycle_config_id")).toBe("only");
  });

  it("wählt bei mehreren den Hauptzyklus vor und zeigt die Auswahl", async () => {
    mockConfigs([{ id: "p", name: "Scharjahr", is_primary: true }, { id: "k", name: "Kalenderjahr", is_primary: false }]);
    render(<Harness />);
    fireEvent.click(screen.getByRole("button", { name: "cycle" }));
    await waitFor(() => expect(captured?.selectedCycleConfigId).toBe("p"));
    expect(screen.getByText("Scharjahr")).toBeTruthy();
  });
});
