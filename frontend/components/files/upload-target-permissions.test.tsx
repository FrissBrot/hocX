import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/api/client")>()), browserApiFetch: api }));

import { ApiError } from "@/lib/api/client";
import { UploadTargetFields, targetCategoryOptions, useUploadTarget } from "./upload-target-fields";

let captured: ReturnType<typeof useUploadTarget> | null = null;
function Harness() {
  const target = useUploadTarget();
  captured = target;
  return <UploadTargetFields target={target} />;
}

const forbidden = () => Promise.reject(new ApiError("Forbidden", "auth", 403));

describe("Bezug beim Hochladen ohne Leserechte (1.12.2, A-11)", () => {
  beforeEach(() => {
    api.mockReset();
    captured = null;
  });

  it("blendet Kategorien aus, deren Auswahl der Server verweigert (403)", async () => {
    // Nur Abgaben lesbar: Termine und Zyklen ergeben 403
    api.mockImplementation((url: string) =>
      url.startsWith("/api/submission-assignments") ? Promise.resolve([{ id: "a1", title: "Lagerfotos" }]) : forbidden()
    );
    render(<Harness />);
    await waitFor(() => expect(captured?.hiddenKinds.size).toBe(2));
    expect([...captured!.hiddenKinds].sort()).toEqual(["cycle", "event"]);

    fireEvent.click(document.querySelector(".mini-menu-trigger") as HTMLButtonElement);
    const labels = screen.getAllByRole("option").map((option) => option.textContent);
    expect(labels).toContain("Abgabe-Element");
    expect(labels).not.toContain("Termin");
    expect(labels).not.toContain("Zyklus");
  });

  it("lässt Kategorien bei anderen Fehlern stehen", async () => {
    api.mockImplementation(() => Promise.reject(new ApiError("down", "backend", 503)));
    render(<Harness />);
    await waitFor(() => expect(api).toHaveBeenCalledTimes(3));
    expect(captured?.hiddenKinds.size).toBe(0);
  });

  it("targetCategoryOptions filtert nur die ausgeblendeten Kategorien", () => {
    const t = (key: string) => key;
    expect(targetCategoryOptions(t).map((option) => option.id)).toEqual(["none", "event", "submission_element", "cycle"]);
    expect(targetCategoryOptions(t, new Set(["event"] as const)).map((option) => option.id)).toEqual(["none", "submission_element", "cycle"]);
  });
});
