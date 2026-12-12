import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const showToastMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToastMock }));

import { FileClassificationDialog } from "./file-classification-dialog";

describe("FileClassificationDialog (1.16, K5)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    showToastMock.mockReset();
  });

  it("stuft die Auswahl hoch und meldet Dateien, die dem Protokoll folgen", async () => {
    browserApiFetchMock.mockResolvedValue({ updated_ids: ["a"], skipped_ids: ["b"], unchanged_ids: [] });
    const onDone = vi.fn();
    const onClose = vi.fn();
    render(<FileClassificationDialog open fileIds={["a", "b"]} current={null} onClose={onClose} onDone={onDone} />);
    expect(screen.getByText("Stufe für 2 Dateien ändern")).toBeInTheDocument();

    fireEvent.change(screen.getByRole("combobox"), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));

    await waitFor(() => expect(onDone).toHaveBeenCalledWith(2, ["a"]));
    const [url, init] = browserApiFetchMock.mock.calls[0];
    expect(url).toBe("/api/files/bulk-classification");
    expect(JSON.parse(init.body)).toEqual({ file_ids: ["a", "b"], classification: 2, reason: null });
    expect(showToastMock).toHaveBeenCalledWith("Stufe für 1 Datei gespeichert", "success");
    expect(showToastMock).toHaveBeenCalledWith(expect.stringContaining("folgt dem Protokoll"), "info");
    expect(onClose).toHaveBeenCalled();
  });

  it("fragt beim Herabstufen eine Begründung ab", async () => {
    browserApiFetchMock.mockResolvedValue({ updated_ids: ["a"], skipped_ids: [], unchanged_ids: [] });
    render(<FileClassificationDialog open fileIds={["a"]} current={2} onClose={() => {}} />);

    fireEvent.change(screen.getByRole("combobox"), { target: { value: "1" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));

    const reason = await screen.findByRole("textbox");
    fireEvent.change(reason, { target: { value: "Versehen" } });
    fireEvent.click(screen.getByRole("button", { name: "Stufe senken" }));

    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalled());
    const [, init] = browserApiFetchMock.mock.calls[0];
    expect(JSON.parse(init.body)).toEqual({ file_ids: ["a"], classification: 1, reason: "Versehen" });
    expect(init.stepUpDescription).toBeTruthy();
  });
});
