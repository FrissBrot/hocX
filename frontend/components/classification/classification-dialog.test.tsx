import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/client";

const showToastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToastMock }));

import { ClassificationDialog } from "./classification-dialog";

// Gemeinsamer Dialog «Stufe ändern» (1.19, Design Nr. 102)
describe("ClassificationDialog", () => {
  beforeEach(() => showToastMock.mockReset());

  it("zeigt Objekt, aktuelle Stufe und zwei Karten; Pfeiltasten-Gruppe aus echten Radios", () => {
    render(<ClassificationDialog open onClose={vi.fn()} objectName="Lagerplan.pdf" current={1} onSubmit={vi.fn()} />);
    expect(screen.getByRole("dialog", { name: "Stufe ändern" })).toBeInTheDocument();
    expect(screen.getByText("Lagerplan.pdf")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Intern" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "Vertraulich" })).not.toBeChecked();
    expect(screen.getByText("Nie über Links, Abgabe-Links oder Partner")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Stufe speichern" })).toBeDisabled();
  });

  it("nennt bei 409 die Bindungen und bleibt offen", async () => {
    const onClose = vi.fn();
    const onSubmit = vi.fn().mockRejectedValue(new ApiError("bound", "conflict", 409, {
      code: "list_classification_bound",
      message: "bound",
      bindings: [{ kind: "submission", id: "x", name: "Lagerabgabe" }, { kind: "responsible_column", name: null }],
    }));
    render(<ClassificationDialog open onClose={onClose} current={1} onSubmit={onSubmit} />);
    fireEvent.click(screen.getByRole("radio", { name: "Vertraulich" }));
    fireEvent.click(screen.getByRole("button", { name: "Stufe speichern" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Speichern nicht möglich");
    expect(alert).toHaveTextContent("«Lagerabgabe»");
    expect(alert).toHaveTextContent("Spalte «Verantwortliche»");
    expect(onClose).not.toHaveBeenCalled();
    expect(showToastMock).not.toHaveBeenCalled();
  });

  it("andere Fehler als Toast", async () => {
    const onSubmit = vi.fn().mockRejectedValue(new Error("kaputt"));
    render(<ClassificationDialog open onClose={vi.fn()} current={1} onSubmit={onSubmit} />);
    fireEvent.click(screen.getByRole("radio", { name: "Vertraulich" }));
    fireEvent.click(screen.getByRole("button", { name: "Stufe speichern" }));
    await waitFor(() => expect(showToastMock).toHaveBeenCalledWith("kaputt", "error"));
  });
});
