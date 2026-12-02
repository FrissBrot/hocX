import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AccessLogModal } from "@/components/claude-access/access-log-modal";
import type { ClaudeLogPage } from "@/lib/claude-access/types";

const PAGE: ClaudeLogPage = {
  items: [
    { at: "2026-12-02T10:00:00Z", tool: "photo_get_original", area: "photos", outcome: "limited", deny_reason: "busy", object_count: 0 },
    { at: "2026-12-02T09:59:00Z", tool: "photo_get_original", area: "photos", outcome: "denied", deny_reason: "image_too_large", object_count: 0 },
  ],
  next_before: null,
};

describe("AccessLogModal", () => {
  it("zeigt «Ausgelastet» ohne «Limit erreicht» (1.10.2), andere Gründe mit Ergebnis", async () => {
    render(<AccessLogModal open connectionName="Vorstand" load={vi.fn().mockResolvedValue(PAGE)} onClose={vi.fn()} />);
    expect(await screen.findByText("Ausgelastet")).toBeInTheDocument();
    expect(screen.queryByText(/Limit erreicht/)).not.toBeInTheDocument();
    expect(screen.getByText("Abgelehnt: Bild zu gross")).toBeInTheDocument();
  });
});
