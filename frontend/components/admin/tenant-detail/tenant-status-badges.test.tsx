import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { TenantUserCount } from "./tenant-status-badges";

describe("TenantUserCount", () => {
  it("zeigt ohne Limit nur die Anzahl", () => {
    const { container } = render(<TenantUserCount tenant={{ user_count: 7, effective_user_limit: null }} />);
    expect(container).toHaveTextContent(/^7$/);
  });

  it("zeigt Anzahl und Limit, den Hinweis aber erst am Limit", () => {
    const { rerender } = render(<TenantUserCount tenant={{ user_count: 12, effective_user_limit: 15 }} />);
    expect(screen.getByText("12 / 15")).toBeInTheDocument();
    expect(screen.queryByText("Limit erreicht")).not.toBeInTheDocument();

    rerender(<TenantUserCount tenant={{ user_count: 15, effective_user_limit: 15 }} />);
    expect(screen.getByText("Limit erreicht")).toHaveClass("badge-warning");
    // Nach einer Limit-Senkung können mehr Konten bestehen als erlaubt.
    rerender(<TenantUserCount tenant={{ user_count: 6, effective_user_limit: 5 }} />);
    expect(screen.getByText("6 / 5")).toBeInTheDocument();
    expect(screen.getByText("Limit erreicht")).toBeInTheDocument();
  });
});
