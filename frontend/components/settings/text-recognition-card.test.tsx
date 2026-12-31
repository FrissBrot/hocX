import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => fetchMock(...args) }));

import { TextRecognitionCard } from "./text-recognition-card";

describe("TextRecognitionCard (Design Nr. 85, Sammelstatus)", () => {
  beforeEach(() => fetchMock.mockReset());

  it("zeigt Fortschritt und Zahlen je Zustand", async () => {
    fetchMock.mockResolvedValue({ searchable: 302, no_text: 31, unreadable: 7, pending: 860, read: 340, total: 1200 });
    render(<TextRecognitionCard />);
    expect(await screen.findByText("Dateien: 340 von 1'200 gelesen")).toBeInTheDocument();
    expect(screen.getByText("läuft")).toBeInTheDocument();
    expect(screen.getByText("302")).toBeInTheDocument();
    expect(screen.getByText("Nicht lesbar")).toBeInTheDocument();
  });

  it("ohne Dateien keine Karte", async () => {
    fetchMock.mockResolvedValue({ searchable: 0, no_text: 0, unreadable: 0, pending: 0, read: 0, total: 0 });
    const { container } = render(<TextRecognitionCard />);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(container).toBeEmptyDOMElement();
  });
});
