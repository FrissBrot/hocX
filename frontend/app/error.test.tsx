import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { ADMIN_SESSION_REJECTED_DIGEST } from "@/lib/admin-gate";

import GlobalError from "./error";

it("zeigt bei abgelehnter Admin-Sitzungsprüfung keinen Verbindungsabbruch (1.10.2)", () => {
  const error = Object.assign(new Error("x"), { digest: ADMIN_SESSION_REJECTED_DIGEST });
  render(<GlobalError error={error} reset={vi.fn()} />);
  expect(screen.getByRole("heading", { name: "Admin-Sitzung konnte nicht geprüft werden" })).toBeTruthy();
  expect(screen.queryByText("Verbindung unterbrochen")).toBeNull();
});

it("zeigt sonst «Verbindung unterbrochen»", () => {
  render(<GlobalError error={Object.assign(new Error("x"), { digest: "12345" })} reset={vi.fn()} />);
  expect(screen.getByRole("heading", { name: "Verbindung unterbrochen" })).toBeTruthy();
});
