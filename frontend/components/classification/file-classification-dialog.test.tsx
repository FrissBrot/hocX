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

    fireEvent.click(screen.getByRole("radio", { name: "Vertraulich" }));
    fireEvent.click(screen.getByRole("button", { name: "Stufe speichern" }));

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

    fireEvent.click(screen.getByRole("radio", { name: "Intern" }));
    // Senken im selben Dialog (1.19, Design Nr. 102): Pflichtfeld und Hinweis auf den zweiten Faktor
    expect(screen.getByRole("button", { name: "Stufe speichern" })).toBeDisabled();
    expect(screen.getByText("Bestätigung mit dem zweiten Faktor")).toBeInTheDocument();

    const reason = screen.getByRole("textbox");
    fireEvent.change(reason, { target: { value: "Versehen" } });
    fireEvent.click(screen.getByRole("button", { name: "Stufe speichern" }));

    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalled());
    const [, init] = browserApiFetchMock.mock.calls[0];
    expect(JSON.parse(init.body)).toEqual({ file_ids: ["a"], classification: 1, reason: "Versehen" });
    expect(init.stepUpDescription).toBeTruthy();
  });
});
