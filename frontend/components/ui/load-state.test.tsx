import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { LoadState } from "./load-state";

it("zeigt beim Laden den Ladetext und keinen Knopf", () => {
  render(<LoadState failed={false} onRetry={vi.fn()} loadingLabel="Wird geladen …" />);
  expect(screen.getByText("Wird geladen …")).toBeInTheDocument();
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
});

it("zeigt nach einem Fehler Text und «Erneut laden» (per Tastatur erreichbar)", () => {
  const retry = vi.fn();
  render(<LoadState failed="Server nicht erreichbar" onRetry={retry} />);
  expect(screen.getByRole("status")).toHaveTextContent("Server nicht erreichbar");
  const button = screen.getByRole("button", { name: "Erneut laden" });
  button.focus();
  expect(button).toHaveFocus();
  fireEvent.click(button);
  expect(retry).toHaveBeenCalledTimes(1);
});

it("nutzt ohne eigenen Text den Standard-Fehlertext", () => {
  render(<LoadState failed onRetry={vi.fn()} />);
  expect(screen.getByText("Konnte nicht geladen werden.")).toBeInTheDocument();
});
