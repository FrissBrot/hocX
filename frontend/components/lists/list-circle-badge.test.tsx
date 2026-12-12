import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

import { ApiError } from "@/lib/api/client";
import { ListCircleBadge, ListCircleNotice, useBoundListErrorMessage } from "./list-circle-badge";
import type { ListCircleBinding } from "@/types/api";

const circle = (id: string, name: string) => ({ id, name, archived: false, entry_id: null });
const BINDING: ListCircleBinding = { list_id: "l-1", circles: [circle("k-1", "TK"), circle("k-2", "Leitung")], columns: ["c-people"], requires_mfa: true };

it("zeigt «Steuert Lesekreise» mit Namen; Link nur für Kreis-Verwaltende", () => {
  const { rerender } = render(<ListCircleBadge binding={BINDING} />);
  expect(screen.getByText("Steuert Lesekreise: TK, Leitung")).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Lesekreise verwalten" })).not.toBeInTheDocument();
  rerender(<ListCircleBadge binding={BINDING} canManageCircles />);
  expect(screen.getByRole("link", { name: "Lesekreise verwalten" })).toHaveAttribute("href", "/users/reading-circles");
});

it("kürzt lange Kreislisten und bleibt ohne Bindung leer", () => {
  const many = { ...BINDING, circles: ["A", "B", "C", "D", "E"].map((name) => circle(name, name)) };
  const { rerender, container } = render(<ListCircleBadge binding={many} />);
  expect(screen.getByText("Steuert Lesekreise: A, B, C +2")).toBeInTheDocument();
  rerender(<ListCircleBadge binding={null} />);
  expect(container).toBeEmptyDOMElement();
});

it("Hinweis im Bearbeiten-Dialog nennt Wirkung und zweiten Faktor", () => {
  render(<ListCircleNotice binding={BINDING} />);
  expect(screen.getByText(/ändern, wer Protokolle lesen darf/)).toBeInTheDocument();
});

it("übersetzt die Sperren gebundener Listen, andere Fehler bleiben unverändert", () => {
  let message: ((error: unknown) => string | null) | null = null;
  function Probe() {
    message = useBoundListErrorMessage();
    return null;
  }
  render(<Probe />);
  const selfEnroll = new ApiError("x", "forbidden", 403, { code: "circle_self_enrollment", message: "x" });
  expect(message!(selfEnroll)).toMatch(/selbst in einen Lesekreis/);
  expect(message!(new ApiError("x", "forbidden", 403, { code: "other", message: "x" }))).toBeNull();
});
